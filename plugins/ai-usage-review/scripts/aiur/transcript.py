"""Read a transcript (jsonl) into time-ordered Events.

The format is internal to Claude Code and may change between versions.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_IDE_TAG = re.compile(r"<(ide_\w+)>.*?</\1>", re.S)
_OTHERS_TAG = "<artifact-content-authored-by-others/>"
_MACHINE_PREFIXES = (
    "<side-sessions-event",
    "<artifact-view-context",
    "<bash-stdout",
    "<bash-input",
    "[SYSTEM NOTIFICATION",
)
_CMD_NAME = re.compile(r"<command-name>\s*(.*?)\s*</command-name>", re.S)
_CMD_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
# Commands are only used to count facts; the classifier does not see them
_COMMAND_LIMIT = 4000
_EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
_DEDUP_SECONDS = 120
_ANSWER_LIMIT = 500
_QUESTION_LIMIT = 80  # so that a long question leaves room for the answer
# Claude Code's fixed wording when a permission is refused or waited for (not the OS's Permission
# denied). Matched only at the start of a result
_PERMISSION_PREFIXES = (
    "permission for this",
    "permission to use ",
    "the user doesn't want to proceed with this tool use",
    "the server-side auto mode classifier",
    "claude requested permissions",
)


@dataclass
class Event:
    kind: str
    ts: datetime
    sender: str = ""
    text: str = ""
    tools: list = field(default_factory=list)
    is_error: bool = False
    message_id: str = ""
    model: str = ""
    effort: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    marker: str = ""
    skills: list = field(default_factory=list)  # names of the skills and commands called


@dataclass
class Session:
    session_id: str
    path: Path
    events: list
    bad_lines: int = 0

    def user_turns(self) -> list:
        return [e for e in self.events if e.kind == "user"]


def _parse_ts(s) -> datetime:
    dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _sender(text: str) -> str:
    if "<cross-session-message" in text or text.startswith(
        "Background (from the session that started this one)"
    ):
        return "claude"
    if text.startswith("Stop hook feedback"):
        return "hook"
    return "self"


def _classify_user_text(raw: str, is_meta: bool, is_summary: bool, origin: str = ""):
    """(kind, sender, text) of a user message. kind is "turn", "interrupt" or None."""
    text = _IDE_TAG.sub("", _REMINDER.sub("", raw)).replace(_OTHERS_TAG, "").strip()
    if not text:
        return None, "", ""
    if text.startswith("[Request interrupted by user"):
        return "interrupt", "", text
    if text.startswith(_MACHINE_PREFIXES) or "<agent-message from=" in text:
        return None, "", ""
    if is_summary or text.startswith("This session is being continued from a previous conversation"):
        return None, "", ""
    if text.startswith("Base directory for this skill") or text.startswith("<task-notification>"):
        return None, "", ""
    if text.startswith("<local-command-"):
        return None, "", ""
    m = _CMD_NAME.search(text) if text.startswith(("<command-name>", "<command-message>")) else None
    if m:
        a = _CMD_ARGS.search(text)
        args = a.group(1).strip() if a else ""
        text = (m.group(1) + (" " + args if args else "")).strip()
        if is_meta and origin != "scheduled":
            return None, "", ""
        return _by_origin("self", text, origin)
    sender = _sender(text)
    if is_meta and sender == "self" and origin != "scheduled":
        return None, "", ""
    return _by_origin(sender, text, origin)


def _by_origin(sender: str, text: str, origin: str):
    """Text that looks like "self" but has a turnOrigin other than human is not from the user.

    Scheduled text is kept as sender="scheduled" to end the request before it; the rest is dropped.
    """
    if sender == "self" and origin not in ("", "human"):
        if origin == "scheduled":
            return "turn", "scheduled", text
        return None, "", ""
    return "turn", sender, text


def _command_names(raw: str) -> list:
    """The name, without /, if the message calls a command."""
    if not raw.lstrip().startswith(("<command-name>", "<command-message>")):
        return []
    m = _CMD_NAME.search(raw)
    return [m.group(1).lstrip("/")] if m else []


def _skill_names(blocks: list) -> list:
    inputs = [b.get("input") for b in blocks if isinstance(b, dict)
              and b.get("type") == "tool_use" and b.get("name") == "Skill"]
    return [str(i["skill"]).lstrip("/") for i in inputs if isinstance(i, dict) and i.get("skill")]


def _content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
        )
    return ""


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(b.get("text", "")) for b in content if isinstance(b, dict)
        )
    return ""


def _answers_text(res) -> str:
    """"question → answer" from an AskUserQuestion toolUseResult. Empty without structured answers."""
    if not isinstance(res, dict) or not isinstance(res.get("answers"), dict):
        return ""
    answers = res["answers"]
    order = [q.get("question") for q in res.get("questions") or [] if isinstance(q, dict)]
    order += [k for k in answers if k not in order]
    parts = []
    for q in order:
        if q in answers:
            a = answers[q]
            a = ", ".join(str(x) for x in a) if isinstance(a, list) else str(a)
            parts.append("%s → %s" % (str(q)[:_QUESTION_LIMIT], a))
    return " / ".join(parts)[:_ANSWER_LIMIT]


def _brief(block: dict) -> str:
    inp = block.get("input") or {}
    if not isinstance(inp, dict):
        return ""
    name = block.get("name", "")
    if name in ("Bash", "PowerShell"):
        return str(inp.get("command", ""))[:_COMMAND_LIMIT]
    if name in _EDIT_TOOLS:
        return str(inp.get("file_path") or inp.get("notebook_path") or "")
    return ""


_READ_BYTES = 1 << 20


def load(path: Path) -> Session:
    path = Path(path)
    events: list = []
    bad = 0
    seen_ids: set = set()
    tool_names: dict = {}
    queued: list = []  # messages typed while Claude was working, with duplicates to remove

    # As bytes, because text mode reads 8 KB at a time whatever the buffer size. From WSL, each
    # read of a file on a Windows drive is slow, so that took 20 times as long
    with path.open("rb", buffering=_READ_BYTES) as f:
        for raw_line in f:
            line = raw_line.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError
                typ = row.get("type")
                if row.get("isSidechain") is True:
                    continue
                if typ == "queue-operation":
                    if (
                        row.get("operation") == "remove"
                        and row.get("reason") == "absorbed_mid_turn"
                        and isinstance(row.get("content"), str)
                    ):
                        kind, sender, text = _classify_user_text(row["content"], False, False)
                        if kind == "turn":
                            queued.append(
                                ("op", Event("user", _parse_ts(row["timestamp"]), sender=sender, text=text))
                            )
                        elif kind == "interrupt":
                            events.append(Event("marker", _parse_ts(row["timestamp"]), marker="interrupt"))
                    continue
                if typ == "attachment":
                    att = row.get("attachment") or {}
                    if att.get("type") == "queued_command" and (att.get("origin") or {}).get("kind") == "human":
                        prompt = att.get("prompt")
                        raw = prompt if isinstance(prompt, str) else _content_text(prompt)
                        kind, sender, text = _classify_user_text(raw, False, False)
                        if kind == "turn":
                            queued.append(
                                ("qc", Event("user", _parse_ts(row["timestamp"]), sender=sender, text=text))
                            )
                    continue
                ts = _parse_ts(row["timestamp"]) if "timestamp" in row else None
                if ts is None:
                    continue
                if typ == "user":
                    _read_user(row, ts, events, tool_names)
                elif typ == "assistant":
                    _read_assistant(row, ts, events, seen_ids, tool_names)
                elif typ == "system":
                    _read_system(row, ts, events)
            except (ValueError, KeyError, TypeError, AttributeError):
                bad += 1

    # queued_command and queue-operation record the same message: pair equal texts one to one,
    # however far apart in time
    ops = [e for src, e in queued if src == "op"]
    qcs = [e for src, e in queued if src == "qc"]
    singles = list(ops)
    for q in qcs:
        match = [o for o in singles if o.text == q.text]
        if match:
            o = min(match, key=lambda o: abs((o.ts - q.ts).total_seconds()))
            singles.remove(o)
            singles.append(o if o.ts <= q.ts else q)
        else:
            singles.append(q)
    # Match them one to one with normal user rows within _DEDUP_SECONDS
    free = [e for e in events if e.kind == "user"]
    for q in sorted(singles, key=lambda e: e.ts):
        hit = [
            u for u in free if u.text == q.text and abs((u.ts - q.ts).total_seconds()) <= _DEDUP_SECONDS
        ]
        if hit:
            free.remove(min(hit, key=lambda u: abs((u.ts - q.ts).total_seconds())))
        else:
            events.append(q)

    events.sort(key=lambda e: e.ts)  # stable: equal times keep the order read
    return Session(session_id=path.stem, path=path, events=events, bad_lines=bad)


def _read_user(row: dict, ts: datetime, events: list, tool_names: dict) -> None:
    content = (row.get("message") or {}).get("content")
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") == "tool_result":
                err = bool(b.get("is_error"))
                text = ""
                if tool_names.get(b.get("tool_use_id")) == "AskUserQuestion" and not err:
                    text = _answers_text(row.get("toolUseResult"))
                events.append(Event("tool_result", ts, text=text, is_error=err))
                if err and _result_text(b.get("content")).lstrip().lower().startswith(_PERMISSION_PREFIXES):
                    events.append(Event("marker", ts, marker="permission"))
    raw = _content_text(content)
    if not raw:
        return
    kind, sender, text = _classify_user_text(
        raw,
        row.get("isMeta") is True,
        row.get("isCompactSummary") is True,
        row.get("turnOrigin") or "",
    )
    if kind == "turn":
        events.append(Event("user", ts, sender=sender, text=text, skills=_command_names(raw)))
    elif kind == "interrupt":
        events.append(Event("marker", ts, marker="interrupt"))


def _read_assistant(row: dict, ts: datetime, events: list, seen_ids: set, tool_names: dict) -> None:
    if row.get("isApiErrorMessage") is True:
        if row.get("error") == "rate_limit":
            events.append(Event("marker", ts, marker="rate_limit"))
        return
    msg = row.get("message") or {}
    mid = msg.get("id") or ""
    blocks = msg.get("content") if isinstance(msg.get("content"), list) else []
    text = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
    for b in blocks:
        if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id"):
            tool_names[b["id"]] = b.get("name", "")
    tools = [
        (b.get("name", ""), _brief(b))
        for b in blocks
        if isinstance(b, dict) and b.get("type") == "tool_use"
    ]
    ev = Event(
        "assistant",
        ts,
        text=text,
        tools=tools,
        message_id=mid,
        model=msg.get("model") or "",
        effort=row.get("effort") or "",
        skills=_skill_names(blocks),
    )
    first = not mid or mid not in seen_ids
    if mid:
        seen_ids.add(mid)
    usage = msg.get("usage")
    if first and isinstance(usage, dict):
        ev.tokens_in = sum(
            int(usage.get(k) or 0)
            for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        )
        ev.tokens_out = int(usage.get("output_tokens") or 0)
    events.append(ev)


def _read_system(row: dict, ts: datetime, events: list) -> None:
    sub = row.get("subtype")
    if sub == "compact_boundary":
        events.append(Event("marker", ts, marker="compact"))
    elif sub == "scheduled_task_fire":
        events.append(Event("marker", ts, marker="scheduled_fire"))
