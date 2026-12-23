"""Build, check and write the data file, the details and the summary."""
from __future__ import annotations

import json
import os
import random
import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import List, Optional, Tuple

from aiur import config, machine, schema, texts

SCHEMA_VERSION = 2
SUMMARY_LIMIT = 6000
_MAX_EXAMPLES = 5
_EXCERPT_CHARS = 300

_TIMESTAMP = re.compile(r"T\d\d:")
# A skill of a plugin is "plugin:skill", which can look like a time. It has its own pattern
_SKILL_NAME_PATH = re.compile(r"doc(?:\.days\[\d+\])?\.totals\.skills\[\d+\]\.name")
_DATE = re.compile(r"\d{4}-\d\d-\d\d")
_COMMAND_ONLY = re.compile(r"/\S+(?:\s+(?:/\S+|\d+[smhd]))*")  # e.g. /loop 15m /demo
_MEMBER = re.compile(r"[A-Za-z0-9_-]+")

_JUDGMENT_KEYS = ("asked_reason", "asked_evidence", "added_own", "accepted")
_TOTAL_COUNTS = ("sessions", "active_days", "work_minutes", "compactions",
                 "limit_hits", "tool_errors", "permission_waits", "bad_lines")
_TOTAL_GROUPS = {
    "tokens": ("input", "output"),
    "tool_calls": ("read", "search", "edit", "bash", "web", "mcp", "agent", "other"),
    "sessions_using": ("subagent", "parallel", "scheduled", "plan", "skill",
                       "mcp", "web", "browser"),
}
# Lists of counts by name: the name keys with their allowed form, and the count keys
_TOTAL_LISTS = {
    "skills": ({"name": machine.SKILL_NAME}, ("self", "claude", "scheduled")),
    "models": ({"model": machine.MODEL_NAME, "effort": machine.EFFORT_NAME}, ("replies",)),
}
_RECORD_COUNTS = ("course_changes", "stops", "wording_fixes", "tokens", "steps")
_RECORD_KEYS = ("date", "work", "instructed_by", "condition", "condition_via", "deviations",
                "judgments", "outcome", "mismatches") + _RECORD_COUNTS
_DOC_KEYS = ("schema_version", "member", "project", "period", "analysis",
             "totals", "days", "requests")

# How much a request counts toward each rule (0: not at all). All look at requests by the user only
_RELATED = {
    "accepted_ratio_high": lambda r: r["judgments"]["accepted"],
    "no_condition_ratio_high": lambda r: 1 + len(r["deviations"]) if r["condition"] == "none" else 0,
    "unverified_ratio_high":
        lambda r: sum(d["what"] == "unverified" for d in r["deviations"]),
    "self_noticed_ratio_low":
        lambda r: sum(d["noticed_by"] != "self" for d in r["deviations"]),
}


def build_file(member: str, project: str, start: date, end: date, analysis: dict,
               totals: dict, days: List[dict], requests: List[dict], rng: random.Random) -> dict:
    mixed = list(requests)
    rng.shuffle(mixed)
    return {
        "schema_version": SCHEMA_VERSION,
        "member": member,
        "project": project,
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "analysis": analysis,
        "totals": totals,
        "days": days,
        "requests": mixed,
    }


def summary(doc: dict, details: List[dict], hits: List[dict], spent_tokens: int,
            lang: str, records: dict) -> dict:
    """What Claude reads to write the notes, and the report later. records: see cli.run."""
    result = {
        "lang": lang,  # the report follows this, even if the setting changes later
        "period": doc["period"],
        "records": records,
        "counts": _counts(doc["requests"]),
        "hits": hits,
        "examples": _examples(details, hits),
        "spent_tokens": spent_tokens,
    }
    while result["examples"] and len(_dumps(result)) > SUMMARY_LIMIT:
        result["examples"].pop()
    return result


def _counts(requests: List[dict]) -> dict:
    """Like the charts of the report, counts only the requests the user made."""
    counts = {"requests_by_claude": sum(1 for r in requests if r["instructed_by"] == "claude")}
    requests = [r for r in requests if r["instructed_by"] == "self"]
    counts["requests"] = len(requests)
    deviations = [d for r in requests for d in r["deviations"]]
    for key in ("work", "condition", "outcome"):
        counts[key] = dict(Counter(r[key] for r in requests if r[key] is not None))
    counts["condition_via"] = dict(Counter(v for r in requests for v in r["condition_via"]))
    for key in ("what", "noticed_by"):
        counts[key] = dict(Counter(d[key] for d in deviations))
    counts["judgments"] = {
        k: sum(r["judgments"][k] for r in requests if r["judgments"]) for k in _JUDGMENT_KEYS}
    for key in ("course_changes", "stops", "wording_fixes"):
        counts[key] = sum(r[key] for r in requests)
    return counts


def _examples(details: List[dict], hits: List[dict]) -> List[dict]:
    """Takes one request for each rule that hit, in turn, most counts first. No text twice."""
    own = [d for d in details if d["instructed_by"] == "self"]
    queues = [(h["id"], iter(_ranked(own, _RELATED[h["id"]])))
              for h in hits if h["id"] in _RELATED]
    examples, used = [], set()
    while queues and len(examples) < _MAX_EXAMPLES:
        for queue in list(queues):
            rule_id, candidates = queue
            found = next((d for d in candidates if d["excerpt"] not in used), None)
            if found is None:
                queues.remove(queue)
                continue
            used.add(found["excerpt"])
            examples.append({
                "rule_id": rule_id,
                "excerpt": found["excerpt"][:_EXCERPT_CHARS],
                "deviations": found["deviations"],
                "judgments": found["judgments"],
            })
            if len(examples) == _MAX_EXAMPLES:
                break
    return examples


def _ranked(details: List[dict], weight) -> List[dict]:
    """The requests that count, most counts first.

    A request that is only a command goes last: it does not remind the user which work it was.
    """
    return sorted((d for d in details if weight(d)),
                  key=lambda d: (bool(_COMMAND_ONLY.fullmatch(d["excerpt"].strip())), -weight(d)))


def member_problem(member) -> Optional[str]:
    """What is wrong with member, or None. Settings are checked with this too."""
    if isinstance(member, str) and _MEMBER.fullmatch(member):
        return None
    return "member can use only letters, digits, - and _"


def project_problem(project) -> Optional[str]:
    """What is wrong with project, or None. Settings are checked with this too."""
    if not isinstance(project, str):
        return "project must be text"
    if _TIMESTAMP.search(project):
        return "project must not contain text that looks like a time (T, two digits and a colon)"
    return None


def validate(doc: dict) -> List[str]:
    """The problems of a data file, empty if none. Keeps raw text and times out of it."""
    problems: List[str] = []
    _find_timestamps(doc, "doc", problems)
    if not _check_keys(doc, _DOC_KEYS, "doc", problems):
        return problems

    if not _is_count(doc["schema_version"]) or doc["schema_version"] != SCHEMA_VERSION:
        problems.append("schema_version is not %d" % SCHEMA_VERSION)
    for problem in (member_problem(doc["member"]), project_problem(doc["project"])):
        if problem:
            problems.append(problem)

    start = end = None
    if _check_keys(doc["period"], ("start", "end"), "period", problems):
        start = _check_date(doc["period"]["start"], "period.start", problems)
        end = _check_date(doc["period"]["end"], "period.end", problems)
        if start is not None and end is not None and start > end:
            problems.append("period.end is before period.start")

    analysis_keys = ("skill_version", "model", "effort")
    if _check_keys(doc["analysis"], analysis_keys, "analysis", problems):
        for key in analysis_keys:
            _check_string(doc["analysis"][key], "analysis." + key, problems)

    _check_totals(doc["totals"], "totals", problems)
    _check_days(doc["days"], start, end, problems)

    if not isinstance(doc["requests"], list):
        problems.append("requests is not a list")
    else:
        for i, record in enumerate(doc["requests"]):
            path = "requests[%d]" % i
            _check_record(record, path, problems)
            if isinstance(record, dict) and "date" in record:
                _check_day(record["date"], path + ".date", start, end, problems)
    return problems


def _check_day(value, path: str, start: Optional[date], end: Optional[date],
               problems: list) -> Optional[date]:
    day = _check_date(value, path, problems)
    if day and start and end and not start <= day <= end:
        problems.append("%s is outside the period" % path)
    return day


def _check_days(days, start: Optional[date], end: Optional[date], problems: list) -> None:
    before = None
    for i, entry in enumerate(_check_list(days, "days", problems)):
        path = "days[%d]" % i
        if not _check_keys(entry, ("date", "totals"), path, problems):
            continue
        day = _check_day(entry["date"], path + ".date", start, end, problems)
        if day and before and day <= before:
            problems.append("%s.date is not after the day before it" % path)
        before = day or before
        _check_totals(entry["totals"], path + ".totals", problems)


def _check_totals(totals, where: str, problems: list) -> None:
    if _check_keys(totals, _TOTAL_COUNTS + tuple(_TOTAL_GROUPS) + tuple(_TOTAL_LISTS),
                   where, problems):
        _check_counts(totals, _TOTAL_COUNTS, where, problems)
        for group, keys in _TOTAL_GROUPS.items():
            path = "%s.%s" % (where, group)
            if _check_keys(totals[group], keys, path, problems):
                _check_counts(totals[group], keys, path, problems)
        for key, (names, counts) in _TOTAL_LISTS.items():
            path = "%s.%s" % (where, key)
            for row in _check_list(totals[key], path, problems):
                if _check_keys(row, tuple(names) + counts, path, problems):
                    _check_counts(row, counts, path, problems)
                    for name, pattern in names.items():
                        if not isinstance(row[name], str) or not pattern.fullmatch(row[name]):
                            problems.append("%s.%s does not have the expected form" % (path, name))


def _check_record(record, path: str, problems: list) -> None:
    if not _check_keys(record, _RECORD_KEYS, path, problems):
        return
    for key in ("work", "instructed_by", "outcome"):
        _check_enum(record[key], schema.ENUMS[key], "%s.%s" % (path, key), problems)
    _check_counts(record, _RECORD_COUNTS, path, problems)

    if record["instructed_by"] == "claude":
        for key in ("condition", "judgments"):
            if record[key] is not None:
                problems.append("%s.%s must be null for a request made by Claude" % (path, key))
    else:
        _check_enum(record["condition"], schema.ENUMS["condition"],
                    path + ".condition", problems)
        judgments = record["judgments"]
        if _check_keys(judgments, _JUDGMENT_KEYS, path + ".judgments", problems):
            _check_counts(judgments, _JUDGMENT_KEYS, path + ".judgments", problems)

    for key, allowed in (("condition_via", schema.ENUMS["condition_via"]),
                         ("mismatches", schema.MISMATCH_KEYS)):
        for value in _check_list(record[key], "%s.%s" % (path, key), problems):
            _check_enum(value, allowed, "%s.%s" % (path, key), problems)

    for deviation in _check_list(record["deviations"], path + ".deviations", problems):
        if _check_keys(deviation, ("what", "noticed_by"), path + ".deviations", problems):
            for key in ("what", "noticed_by"):
                _check_enum(deviation[key], schema.ENUMS[key],
                            "%s.deviations.%s" % (path, key), problems)


def _find_timestamps(value, path: str, problems: list) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            _find_timestamps(key, path, problems)
            _find_timestamps(child, "%s.%s" % (path, key), problems)
    elif isinstance(value, list):
        for i, child in enumerate(value):
            _find_timestamps(child, "%s[%d]" % (path, i), problems)
    elif (isinstance(value, str) and _TIMESTAMP.search(value)
          and not _SKILL_NAME_PATH.fullmatch(path)):
        problems.append("%s has text that looks like a time" % path)


def _check_keys(value, keys: tuple, path: str, problems: list) -> bool:
    """True if no key is missing."""
    if not isinstance(value, dict):
        problems.append("%s is not an object" % path)
        return False
    for key in value:
        if key not in keys:
            problems.append("%s has an unknown key: %s" % (path, key))
    missing = [k for k in keys if k not in value]
    for key in missing:
        problems.append("%s has no %s" % (path, key))
    # Extra keys do not stop the check of the known ones
    return not missing


def _check_list(value, path: str, problems: list) -> list:
    if isinstance(value, list):
        return value
    problems.append("%s is not a list" % path)
    return []


def _is_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _check_counts(obj: dict, keys: tuple, path: str, problems: list) -> None:
    for key in keys:
        if not _is_count(obj[key]):
            problems.append("%s.%s is not a whole number of 0 or more" % (path, key))


def _check_enum(value, allowed: tuple, path: str, problems: list) -> None:
    if value not in allowed:
        problems.append("%s is not one of the choices" % path)


def _check_string(value, path: str, problems: list) -> None:
    if not isinstance(value, str):
        problems.append("%s is not text" % path)


def _check_date(value, path: str, problems: list):
    if isinstance(value, str) and _DATE.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    problems.append("%s is not a date" % path)
    return None


def _file_days(doc: dict) -> str:
    """The period in the names of the files."""
    return "%s_%s" % (doc["period"]["start"], doc["period"]["end"])


def write(doc: dict, details: List[dict], summary: dict,
          out_dir: Path) -> Tuple[Path, Path, Path]:
    """Make one folder for the period in out_dir and write there, with names in summary["lang"]."""
    days = _file_days(doc)
    names = texts.get(summary["lang"])["files"]
    folder = Path(out_dir) / names["folder"].format(days=days)
    internal = folder / names["internal"]
    # These hold parts of conversations, so only the user may read them. A folder of this name is
    # this plugin's own, so an existing one is tightened too
    for path in (folder, internal):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path, 0o700)
    paths = (folder / names["data"].format(days=days, member=doc["member"]),
             internal / "details.json", internal / "summary.json")
    # Claude reads the summary, so write it compact, as its length was measured
    contents = (_dumps(doc, indent=2), _dumps(details, indent=2), _dumps(summary))
    for path, text in zip(paths, contents):
        _write_private(path, text)
    return paths


def read_for_report(data_path: Path) -> Tuple[dict, dict]:
    """(data file, summary). The summary always has "lang".

    The name of the data file tells its language, so the summary is never taken from a run in
    the other language, even if both are in one folder.
    """
    lang = _lang_of(data_path.name)
    summary_path = data_path.parent / texts.get(lang)["files"]["internal"] / "summary.json"
    doc = json.loads(data_path.read_text(encoding="utf-8"))
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    # Version 0.1 wrote only Japanese and did not record it
    if summary.setdefault("lang", "ja") != lang:
        raise ValueError("%s was not written by the same run" % summary_path)
    return doc, summary


def _lang_of(name: str) -> str:
    """The language of a file from run, by the title that all its names start with."""
    for lang in config.LANGS:
        if name.startswith(texts.get(lang)["files"]["folder"].split("{")[0]):
            return lang
    raise ValueError("%s does not have the name that run gives" % name)


def write_report(data_path: Path, doc: dict, html: str, lang: str) -> Path:
    name = texts.get(lang)["files"]["report"].format(days=_file_days(doc))
    path = data_path.with_name(name)
    _write_private(path, html)
    return path


def _write_private(path: Path, text: str) -> None:
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as f:
        # An existing file keeps its loose permissions, so tighten them before writing
        if hasattr(os, "fchmod"):
            os.fchmod(f.fileno(), 0o600)
        f.write(text)


def _dumps(value, indent=None) -> str:
    return json.dumps(value, ensure_ascii=False, indent=indent)
