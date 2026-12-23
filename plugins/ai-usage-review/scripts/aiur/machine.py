"""The numbers for the whole period (totals), counted from the transcripts."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import replace
from datetime import date, timedelta, tzinfo

from aiur import period
from aiur.materials import BUILTIN_COMMANDS
from aiur.transcript import Session

_MAX_GAP = timedelta(minutes=5)

_TOOL_CATEGORIES = {
    "read": ("Read",),
    "search": ("Grep", "Glob"),
    "edit": ("Edit", "Write", "NotebookEdit"),
    "bash": ("Bash", "PowerShell"),
    "web": ("WebSearch", "WebFetch"),
    "agent": ("Agent", "Task", "Workflow", "SendMessage"),
}
_CATEGORY_OF = {name: category for category, names in _TOOL_CATEGORIES.items() for name in names}
_BROWSER_PREFIXES = ("mcp__claude-in-chrome__", "mcp__computer-use__")
# Names that go into the data file. One of another form is not shown, only counted as other
SKILL_NAME = re.compile(r"[\w-]{1,64}(?::[\w-]{1,64})?")
MODEL_NAME = re.compile(r"claude-[a-z0-9.-]{1,60}(?:\[1m\])?|other")
EFFORT_NAME = re.compile(r"[a-z]{0,16}")
_CALLERS = ("self", "claude", "scheduled")
_MARKER_KEYS = {"compact": "compactions", "rate_limit": "limit_hits", "permission": "permission_waits"}


def _category(name: str) -> str:
    if name.startswith("mcp__"):
        return "mcp"
    return _CATEGORY_OF.get(name, "other")


def _used(names: set, events: list) -> dict:
    """Which ways of use one conversation had. parallel compares conversations, so it is apart."""
    return {
        "subagent": bool(names & {"Agent", "Task"}),
        "scheduled": bool(names & {"CronCreate", "ScheduleWakeup"})
        or any(e.marker == "scheduled_fire" for e in events),
        "plan": bool(names & {"EnterPlanMode", "ExitPlanMode"}),
        "skill": "Skill" in names,
        "mcp": any(n.startswith("mcp__") for n in names),
        "web": bool(names & set(_TOOL_CATEGORIES["web"])),
        "browser": any(n.startswith(_BROWSER_PREFIXES) for n in names),
    }


def _active_segments(events: list) -> list:
    """(first, last) spans of time-ordered events, joining gaps of 5 minutes or less."""
    segments = [[events[0].ts, events[0].ts]]
    for e in events[1:]:
        if e.ts - segments[-1][1] <= _MAX_GAP:
            segments[-1][1] = e.ts
        else:
            segments.append([e.ts, e.ts])
    return segments


def _count_parallel(conversations: list) -> int:
    """How many conversations with a message from the user were active while another one was.

    conversations holds (spans, has a message from the user). Spans that only touch, and spans of
    no length, do not count.
    """
    # At the same time, ends (0) sort before starts (1), so spans that only touch do not overlap
    edges = sorted(
        edge
        for i, (segments, _) in enumerate(conversations)
        for first, last in segments
        if first < last
        for edge in ((first, 1, i), (last, 0, i))
    )
    active: set = set()
    overlapped: set = set()
    for _, starts, i in edges:
        if not starts:
            active.remove(i)
            continue
        if active:
            overlapped.add(i)
            # With two or more active, they are all recorded already
            if len(active) == 1:
                overlapped.update(active)
        active.add(i)
    return sum(conversations[i][1] for i in overlapped)


def _covered(segments: list) -> timedelta:
    """The total length, with overlaps counted once, so parallel work is not added twice."""
    covered, reached = timedelta(), None
    for first, last in sorted(segments):
        if reached is None or first > reached:
            covered += last - first
            reached = last
        elif last > reached:
            covered += last - reached
            reached = last
    return covered


def _skill_calls(e) -> list:
    """(name, who called it) pairs."""
    caller = "claude" if e.kind == "assistant" or e.sender not in _CALLERS else e.sender
    return [(n if SKILL_NAME.fullmatch(n) else "other", caller)
            for n in e.skills if n not in BUILTIN_COMMANDS]


def _skills(calls: Counter) -> list:
    rows = [dict({"name": name}, **{c: calls[name, c] for c in _CALLERS})
            for name in {name for name, _ in calls}]
    return sorted(rows, key=lambda r: (-sum(r[c] for c in _CALLERS), r["name"]))


def _models(replies: Counter) -> list:
    return [{"model": model, "effort": effort, "replies": n}
            for (model, effort), n in sorted(replies.items(), key=lambda x: (-x[1], x[0]))]


def days(sessions: list[Session], start: date, end: date, tz: tzinfo) -> list:
    """The totals of each day with a record, in order, so that a reader can add up any days.

    A conversation that goes on past midnight counts on both days. Unreadable lines have no day, so
    only the totals of the whole period count them.
    """
    by_day: dict = {}
    for number, session in enumerate(sessions):
        for e in session.events:
            day = period.local_date(e.ts, tz)
            if start <= day <= end:
                by_day.setdefault(day, {}).setdefault(number, []).append(e)
    return [{"date": day.isoformat(),
             "totals": totals([replace(sessions[number], events=events, bad_lines=0)
                               for number, events in by_day[day].items()], day, day, tz)}
            for day in sorted(by_day)]


def totals(sessions: list[Session], start: date, end: date, tz: tzinfo) -> dict:
    result = {
        "sessions": 0,
        "active_days": 0,
        "work_minutes": 0,
        "tokens": {"input": 0, "output": 0},
        "tool_calls": dict.fromkeys(
            ("read", "search", "edit", "bash", "web", "mcp", "agent", "other"), 0
        ),
        "sessions_using": dict.fromkeys(
            ("subagent", "parallel", "scheduled", "plan", "skill", "mcp", "web", "browser"), 0
        ),
        "skills": [],
        "models": [],
        "compactions": 0,
        "limit_hits": 0,
        "tool_errors": 0,
        "permission_waits": 0,
        "bad_lines": 0,
    }
    days: set = set()
    conversations: list = []
    worked: list = []
    skill_calls: Counter = Counter()
    replies: Counter = Counter()
    replied: set = set()

    for session in sessions:
        result["bad_lines"] += session.bad_lines
        events = sorted(
            (e for e in session.events if period.in_period(e.ts, start, end, tz)),
            key=lambda e: e.ts,
        )
        if not events:
            continue

        said = [e for e in events if e.kind == "user" and e.sender == "self"]
        if said:
            result["sessions"] += 1
            days.update(period.local_date(e.ts, tz) for e in said)

        segments = _active_segments(events)
        conversations.append((segments, bool(said)))
        worked += segments

        names: set = set()
        for e in events:
            result["tokens"]["input"] += e.tokens_in
            result["tokens"]["output"] += e.tokens_out
            skill_calls.update(_skill_calls(e))
            # One reply spans several lines: count its id once. <synthetic> is not a model reply
            if e.model and e.model != "<synthetic>" and (not e.message_id
                                                         or e.message_id not in replied):
                replied.add(e.message_id)
                replies[e.model if MODEL_NAME.fullmatch(e.model) else "other",
                        e.effort if EFFORT_NAME.fullmatch(e.effort) else "other"] += 1
            for name, _ in e.tools:
                names.add(name)
                result["tool_calls"][_category(name)] += 1
            if e.kind == "tool_result" and e.is_error:
                result["tool_errors"] += 1
            if e.marker in _MARKER_KEYS:
                result[_MARKER_KEYS[e.marker]] += 1
        # Only conversations with a message from the user, so these can be divided by sessions
        if said:
            for key, used in _used(names, events).items():
                result["sessions_using"][key] += used

    result["active_days"] = len(days)
    result["work_minutes"] = int(_covered(worked).total_seconds() // 60)
    result["skills"] = _skills(skill_calls)
    result["models"] = _models(replies)
    result["sessions_using"]["parallel"] = _count_parallel(conversations)
    return result
