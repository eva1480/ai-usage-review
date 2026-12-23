"""The conversation digest given to the classifier, and signals counted from the transcript."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import tzinfo

from aiur.transcript import Session

_EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
_DOC_SUFFIXES = (".md", ".txt", ".html")
_SHELLS = ("Bash", "PowerShell")
_MEMORY = re.compile(r"/\.claude/projects/[^/]+/memory(?:/|$)")
# "test" counts only as a word of its own (test_x.py and latest are not check commands)
_CHECK = re.compile(
    r"(?<![\w./-])test(?![\w./-])|\b(?:pytest|unittest)\b|git status|git log|"
    r"gh pr view|gh pr checks|\bmake (?:check|tests)\b|"
    r"(?<![\w.-])(?:vitest|jest|mocha|rspec|phpunit)(?![\w.-])|"
    r"(?<![^\s;&|(])(?:\./|(?:bash|sh)[ \t]+)/?(?:[\w.-]+/)*(?:run[_-]?)?tests?\.sh\b")
# The shell's `test -f x` only looks whether a file exists, so it is not a check
_SHELL_TEST = re.compile(
    r"((?:^|[;&|({\n!]|\bif\b|\bwhile\b|\bthen\b)[ \t]*)test"
    r"(?=[ \t]+(?:-[bcdefghkLnprsStuwxzOGN]\b|!|[\"'$]))")
# A heredoc body is not a command, so drop it before judging (even when it is cut off midway)
_HEREDOC = re.compile(
    r"(?<![<\d])<<(?!<)-?[ \t]*([\"']?)([A-Za-z_]\w*)\1([^\n]*)(?:\n.*?)??(?:\n[ \t]*\2(?!\w)|\Z)",
    re.S)
_QUOTED_OR_COMMENT = re.compile(r"(?<![^\s;&|(])#[^\n]*|'[^']*'|\"(?:\\.|[^\"\\])*\"")
# What runs its quoted argument as a command (bash -c "…", ssh host "…")
_RUNS_QUOTED = re.compile(r"(?:\s-[a-z]*c|\beval|\bssh\s[^\n;|&]*)\s*$")
_SEPARATOR = re.compile(r"\|\||&&|;|\n|(?<![>|])\||(?<![>&])&(?![>&\d])")
_PREFIX = re.compile(
    r"(?:\s|[({]|(?:then|do|else|sudo)\s|\w+=(?:\$\([^)]*\)|\S*)\s|"
    r"xargs(?:\s+-\S+(?:\s+\d+)?)*\s)*")
_WORD = re.compile(r"\"[^\"]*\"|'[^']*'|[^\s;|&<>()]+")
_REDIRECT = re.compile(r"(?<![0-9&<>=-])1?>>?\|?[ \t]*(?![&>=(])(\"[^\"]*\"|'[^']*'|[^\s;|&<>()]+)")
_ASSIGN = re.compile(r"(?<![\w-])([A-Za-z_]\w*)=(\$\([^)]*\)|\"[^\"]*\"|'[^']*'|[^\s;|&]+)")
_VARIABLE = re.compile(r"\$\{?([A-Za-z_]\w*)\}?")
_TEMP = re.compile(
    r"^(?:/dev/|/tmp(?:/|$)|/var/tmp(?:/|$)|\$\{?(?:env:)?(?:tmpdir|temp|tmp)\b)|"
    r"scratchpad|mktemp|appdata/local/temp", re.I)
_IN_PLACE = {"sed": re.compile(r"-[A-Za-z]*i|--in-place"), "perl": re.compile(r"-[A-Za-z]*i")}
_PS_WRITERS = ("set-content", "add-content", "out-file")
# Commands built into Claude Code (those without instructions of their own) are not skill calls
BUILTIN_COMMANDS = frozenset("""
    add-dir agents bashes branch bug chrome clear color compact config context copy cost
    desktop diff doctor effort exit export extra-usage fast feedback fork help hooks ide
    install-github-app login logout mcp memory mobile model output-style permissions plan
    plugin privacy-settings release-notes reload-plugins remote-control rename resume rewind
    sandbox skills stats status statusline tasks terminal-setup theme todos upgrade usage vim
""".split())

_GH = re.compile(r"(?<![\w.-])gh\s+(?:pr|issue|api|repo|run|release|label|workflow|"
                 r"search|auth|project|gist)\b")
_COMMIT = re.compile(r"\bgit(?:\s+-[cC]\s+\S+)*\s+commit(?![\w-])")
_PR_CREATE = re.compile(r"\bgh\s+pr\s+create\b")
_PR_MERGE = re.compile(r"\bgh\s+pr\s+merge\b")

_SLASH = re.compile(r"/[A-Za-z][\w:.-]*(?=\s|$)", re.A)
_URL = re.compile(r"https?://[\x21-\x7e]+")
_ISSUE_URL = re.compile(r"github\.com/[\w.-]+/[\w.-]+/issues/(\d+)", re.A)
_ISSUE_NUMBER = re.compile(r"(?<![A-Za-z0-9_&#/])#(\d+)(?![A-Za-z0-9_])")
_PATH_LIKE = re.compile(r"[\w.~/-]+", re.A)
_EXTENSION = re.compile(r"[\w-]\.[A-Za-z]\w{0,7}$", re.A)
_KNOWN_FILE = re.compile(
    r"[\w-]\.(?:md|py|json|jsonl|ts|tsx|js|jsx|txt|html|css|yml|yaml|toml|sh|sql|csv|"
    r"xml|java|go|rs)$", re.A)

_TEXT_LIMIT = 1500
# Caps to try in turn while the whole exceeds the limit:
# (user's text, Claude's reply, show tool counts, user's answers to questions). 0 leaves it out
_LEVELS = (
    (_TEXT_LIMIT, 300, True, 500),
    (_TEXT_LIMIT, 150, True, 300),
    (_TEXT_LIMIT, 80, True, 300),
    (_TEXT_LIMIT, 80, False, 300),
    (_TEXT_LIMIT, 0, False, 300),
    (1000, 0, False, 300),
    (600, 0, False, 200),
    (400, 0, False, 150),
    (200, 0, False, 100),
    (100, 0, False, 60),
    (50, 0, False, 40),
    (20, 0, False, 0),
    (0, 0, False, 0),
)


@dataclass
class TurnFacts:
    turn: int  # index into user_turns()
    sender: str
    changed_kinds: list  # "code" | "claude_config" | "doc"
    gh_ops: bool
    published_artifact: bool
    refs: dict  # {"paths": int, "issues": int, "slash": bool}
    checked_after_last_edit: object  # None if nothing was edited
    committed: bool
    pr_created: bool
    merged: bool
    wrote_by_command: bool = False  # changed files with a shell command
    checked_previous_edit: bool = False  # checked, in this turn, unchecked edits of earlier turns
    interrupted: bool = False


def _turn_ranges(session: Session) -> list:
    """List of (turn, the events after it up to the next turn)."""
    ranges: list = []
    for event in session.events:
        if event.kind == "user":
            ranges.append((event, []))
        elif ranges:
            ranges[-1][1].append(event)
    return ranges


def _changed_kind(path: str) -> str:
    path = "/" + path.replace("\\", "/")
    if "/.claude/" in path:
        return "claude_config"
    return "doc" if path.lower().endswith(_DOC_SUFFIXES) else "code"


def _mask(match) -> str:
    """Mask quoted text and comments, keeping the length (a > or ; in them is not shell syntax)."""
    text = match.group()
    if text.startswith("#"):
        return "_" * len(text)
    if not re.search(r"[\s;|&<>()]", text):
        return text
    return text[0] + "_" * (len(text) - 2) + text[-1]


def _is_temp(target: str, variables: dict, in_temp_dir: bool) -> bool:
    """Whether writing here does not count as changing a file (/dev, temp folders, logs, memory)."""
    path = target.strip("\"'").replace("\\", "/")
    path = _VARIABLE.sub(lambda m: variables.get(m.group(1), m.group()), path).strip("\"'")
    if _TEMP.search(path) or _MEMORY.search(path) or path.endswith(".log"):
        return True
    return in_temp_dir and not re.match(r"[/~$]|[A-Za-z]:", path)


def _last_write(command: str) -> int:
    """Position of the last write to a project file, or -1. Only clear-cut forms are detected."""
    masked = _QUOTED_OR_COMMENT.sub(_mask, command.replace("\\\n", "  "))
    variables = {name: value.strip("\"'") for name, value in _ASSIGN.findall(command)}
    cuts = [(m.start(), m.end()) for m in _SEPARATOR.finditer(masked)]
    starts = [0] + [end for _, end in cuts]
    ends = [start for start, _ in cuts] + [len(masked)]
    last, in_temp_dir = -1, False
    for start, end in zip(starts, ends):
        segment = masked[start:end]
        exec_at = segment.find("-exec ")
        head = exec_at + len("-exec ") if exec_at >= 0 else 0
        head = _PREFIX.match(segment, head).end()
        words = [command[start + m.start():start + m.end()]
                 for m in _WORD.finditer(_REDIRECT.sub(lambda m: " " * len(m.group()), segment), head)]
        redirects = [command[start + m.start(1):start + m.end(1)]
                     for m in _REDIRECT.finditer(segment)]
        name = words[0].lower() if words else ""
        args = words[1:]
        targets: list = []
        if name == "cd" and args:
            in_temp_dir = _is_temp(args[0], variables, in_temp_dir)
        elif name in _IN_PLACE and any(_IN_PLACE[name].match(a) for a in args):
            targets = [a for a in args if a not in ("{}", "+", "\\")][-1:]
        elif name == "tee":
            targets = [a for a in args if not a.startswith("-")]
        elif name in _PS_WRITERS:
            if not any(_is_temp(a, variables, False) for a in args):
                targets = args[:1]
        if name in ("cat", "echo", "printf") or "<<" in segment:
            targets = targets + redirects
        if any(not _is_temp(t, variables, in_temp_dir) for t in targets):
            last = start
    return last


def _scan_command(command: str) -> tuple:
    """(command without heredoc bodies, position of the last write, position of the last check)."""
    command = _HEREDOC.sub(r"<<\2\3", command)
    # Do not read "test" in a commit message and the like as a check command
    masked = _QUOTED_OR_COMMENT.sub(
        lambda m: m.group() if _RUNS_QUOTED.search(command[max(0, m.start() - 200):m.start()])
        else _mask(m), command)
    checks = [m.start() for m in _CHECK.finditer(_SHELL_TEST.sub(r"\1____", masked))]
    return command, _last_write(command), checks[-1] if checks else -1


def _refs(text: str) -> dict:
    slash = _SLASH.match(text)
    rest = text[slash.end():] if slash else text
    issues = set(_ISSUE_URL.findall(rest))
    rest = _URL.sub(" ", rest)
    issues.update(_ISSUE_NUMBER.findall(rest))
    paths = set()
    for token in _PATH_LIKE.findall(rest.replace("\\", "/")):
        token = token.rstrip(".")
        if "/" not in token:
            if _KNOWN_FILE.search(token):
                paths.add(token)
        elif _EXTENSION.search(token) or (
                token.startswith(("/", "~/", "./", "../")) and token.count("/") >= 2):
            paths.add(token)
    skill = bool(slash) and slash.group()[1:] not in BUILTIN_COMMANDS
    return {"paths": len(paths), "issues": len(issues), "slash": skill}


def turn_facts(session: Session) -> list:
    result = []
    pending = False  # edits of earlier turns are still unchecked
    own = True
    for index, (user, events) in enumerate(_turn_ranges(session)):
        kinds: list = []
        gh_ops = published = committed = pr_created = merged = wrote = previous = False
        checked = None
        # A scheduled run is separate work, so it takes no part in carrying over. A hook continues
        # the turn before it
        if user.sender != "hook":
            own = user.sender != "scheduled"
        carried = own and pending
        for name, brief in (tool for e in events for tool in e.tools):
            steps: list = []  # edits and checks within this tool call, in order
            if name in _EDIT_TOOLS:
                # Notes written to memory are not edits that need a check
                steps = [] if _MEMORY.search(brief.replace("\\", "/")) else ["edit"]
                if brief and _changed_kind(brief) not in kinds:
                    kinds.append(_changed_kind(brief))
            elif name in _SHELLS:
                command, write_at, check_at = _scan_command(brief)
                gh_ops = gh_ops or bool(_GH.search(command))
                committed = committed or bool(_COMMIT.search(command))
                pr_created = pr_created or bool(_PR_CREATE.search(command))
                merged = merged or bool(_PR_MERGE.search(command))
                wrote = wrote or write_at >= 0
                steps = [step for at, step in sorted(((write_at, "edit"), (check_at, "check")))
                         if at >= 0]
            elif name == "Artifact" or name.startswith("mcp__claude-artifacts__publish_"):
                published = True
            for step in steps:
                if step == "edit":
                    checked = False
                    pending = pending or own
                    continue
                if checked is False:
                    checked = True
                if own:
                    previous = previous or carried
                    carried = pending = False
        interrupted = any(e.marker == "interrupt" for e in events)
        result.append(TurnFacts(
            index, user.sender, kinds, gh_ops, published, _refs(user.text),
            checked, committed, pr_created, merged, wrote, previous, interrupted))
    return result


def _clip(text: str, limit: int) -> str:
    """Collapse line breaks and runs of spaces, and fit the text in limit characters."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit - 1] + "…" if limit > 0 else ""


def _facts_line(f: TurnFacts) -> str:
    parts = []
    if f.changed_kinds:
        parts.append("changed=" + ",".join(f.changed_kinds))
    if f.checked_after_last_edit is not None:
        parts.append("checked_after_edit=" + ("yes" if f.checked_after_last_edit else "no"))
    for flag, label in ((f.wrote_by_command, "wrote_by_command"),
                        (f.checked_previous_edit, "checked_previous_edit=yes"),
                        (f.committed, "commit"), (f.pr_created, "pr_created"),
                        (f.merged, "merged"), (f.gh_ops, "gh"),
                        (f.published_artifact, "artifact_published"),
                        (f.interrupted, "interrupted")):
        if flag:
            parts.append(label)
    if f.refs["paths"]:
        parts.append("paths=%d" % f.refs["paths"])
    if f.refs["issues"]:
        parts.append("issues=%d" % f.refs["issues"])
    if f.refs["slash"]:
        parts.append("skill_called")
    return "signals: " + (" ".join(parts) or "none")


def _block(heading: str, user, events: list, facts: TurnFacts, level: tuple) -> str:
    text_limit, reply_limit, show_tools, choice_limit = level
    if user.sender == "scheduled":
        return heading
    lines = [heading]
    body = _clip(user.text, text_limit)
    if body:
        lines.append(body)
    tools: Counter = Counter()
    for event in events:
        if event.kind == "tool_result":
            # Only the user's answers to questions have text
            choice = _clip(event.text, choice_limit)
            if choice:
                lines.append("choice: " + choice)
        if event.kind != "assistant":
            continue
        reply = _clip(event.text, reply_limit)
        if reply:
            lines.append("reply: " + reply)
        tools.update(name for name, _ in event.tools)
    # The signals line tells what was done, so give only tool names and counts (saves tokens)
    if show_tools and tools:
        lines.append("tools: " + " ".join("%s×%d" % item for item in tools.items()))
    lines.append(_facts_line(facts))
    return "\n".join(lines)


def _omit_middle(blocks: list, limit: int) -> str:
    """Keep turns from both ends alternately; one line stands for the middle that does not fit."""
    last = len(blocks) - 1
    room = limit - len("[…U%d–U%d omitted…]" % (last, last))
    head: list = []
    tail: list = []
    low, high = 0, last
    while low <= high:
        from_head = len(head) <= len(tail)
        block = blocks[low if from_head else high]
        if len(block) + 1 > room:
            break
        room -= len(block) + 1
        if from_head:
            head.append(block)
            low += 1
        else:
            tail.append(block)
            high -= 1
    middle = ["[…U%d–U%d omitted…]" % (low, high)]
    return "\n".join(head + middle + tail[::-1])[:limit]


def digest(session: Session, facts: list, tz: tzinfo,
           limit: int = 40_000) -> str:
    turns = []
    for index, (user, events) in enumerate(_turn_ranges(session)):
        ts = user.ts.astimezone(tz)
        heading = "[U%d %s %d/%d %02d:%02d]" % (
            index, user.sender, ts.month, ts.day, ts.hour, ts.minute)
        turns.append((heading, user, events, facts[index]))

    blocks: list = []
    for level in _LEVELS:
        blocks = [_block(*turn, level=level) for turn in turns]
        text = "\n".join(blocks)
        if len(text) <= limit:
            return text
    return _omit_middle(blocks, limit)
