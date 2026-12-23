"""Make one record per request from the classification answers and the transcript."""
from __future__ import annotations

from datetime import date, tzinfo
from typing import TYPE_CHECKING, List, Tuple

from aiur import period
from aiur.transcript import Session

if TYPE_CHECKING:
    from aiur.materials import TurnFacts

_EXCERPT_CHARS = 200
_STOP_MARKERS = ("rate_limit", "permission")


def build_requests(session: Session, answers: List[dict], facts: List[TurnFacts],
                   start: date, end: date, tz: tzinfo) -> Tuple[List[dict], List[dict]]:
    """(records for the data file, records for details). Turn numbers index user_turns()."""
    turns = session.user_turns()
    positions = [i for i, e in enumerate(session.events) if e.kind == "user"]
    records, details = [], []
    taken = -1  # the last turn taken: an overlapping answer would count the same work twice
    for answer in sorted(answers, key=lambda a: a["first_turn"]):
        first, last = answer["first_turn"], answer["last_turn"]
        if not 0 <= first <= last < len(turns) or first <= taken:
            continue
        head = turns[first]
        if head.sender in ("scheduled", "hook") or not period.in_period(head.ts, start, end, tz):
            continue
        stop = positions[last + 1] if last + 1 < len(turns) else len(session.events)
        events = _without_scheduled(session.events[positions[first]:stop])
        record = _record(answer, head.sender, period.local_date(head.ts, tz), events)
        taken = last
        records.append(record)
        details.append(dict(record,
                            session_id=session.session_id,
                            first_turn=first,
                            last_turn=last,
                            mismatch_reasons=list(answer["mismatch_reasons"]),
                            excerpt=head.text[:_EXCERPT_CHARS]))
    return records, details


def _without_scheduled(events: list) -> list:
    """Drop each scheduled message and what follows it, up to the next message: nobody asked for
    that work."""
    kept, scheduled = [], False
    for e in events:
        if e.kind == "user" and e.sender != "hook":  # a hook continues the message before it
            scheduled = e.sender == "scheduled"
        if not scheduled:
            kept.append(e)
    return kept


def _record(answer: dict, sender: str, day: date, events: list) -> dict:
    """Copies key by key, so that extra keys in an answer never reach the data file."""
    by_claude = sender == "claude"
    judgments = None
    if not by_claude:
        judgments = {k: answer["judgments"][k]
                     for k in ("asked_reason", "asked_evidence", "added_own", "accepted")}
    return {
        "date": day.isoformat(),  # the day only: the data file holds no times
        "work": answer["work"],
        "instructed_by": "claude" if by_claude else "self",
        "condition": None if by_claude else answer["condition"],
        "condition_via": list(answer["condition_via"]),
        "deviations": [{"what": d["what"], "noticed_by": d["noticed_by"]}
                       for d in answer["deviations"]],
        "course_changes": answer["course_changes"],
        "stops": sum(1 for e in events if e.kind == "marker" and e.marker in _STOP_MARKERS),
        "wording_fixes": answer["wording_fixes"],
        "judgments": judgments,
        "outcome": answer["outcome"],
        "tokens": sum(e.tokens_in + e.tokens_out for e in events),
        "steps": sum(len(e.tools) for e in events),
        "mismatches": list(answer["mismatches"]),
    }
