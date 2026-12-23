"""The commands check, init, run and report. Claude reads what run prints, so stdout gets only the
final JSON."""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import sys
import tempfile
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from aiur import (assemble, classify, config, machine, materials, output, period,
                  report, rules, sources, transcript)

EXIT_ERROR = 1
EXIT_SETUP = 2
EXIT_STOPPED = 3
EXIT_CONFIRM = 4
_PROGRESS_EVERY = 10


def local_timezone():
    """The time zone that turns times into dates. Tests replace this.

    None makes astimezone() use the local time of this PC as of each timestamp, so daylight saving
    time does not shift dates. A tzinfo fixed to today's offset would.
    """
    return None


def _error(message: str) -> None:
    print(message, file=sys.stderr)


def _print_json(value: dict) -> None:
    print(json.dumps(value, ensure_ascii=False))


# Every key of the settings file, with the init option that supplies it
_OPTIONS = {"lang": "--lang <%s>" % "|".join(config.LANGS),
            "member": "--member <GitHub account name>",
            "project": "--project <label>",
            "out": "--out <folder>",
            "model": "--model <ID>",
            "effort": "--effort <%s>" % "|".join(config.EFFORTS)}
_REQUIRED = ("lang", "member")
# Keys that init removes when given an empty value, so that the default is used again
_CLEARABLE = ("project", "out", "model", "effort")
_BROKEN = ("The settings file cannot be read (init replaces the file, so set project, out, model "
           "and effort again if you used them)")


def _read_settings():
    """The settings file as it is, or None if there is none. ValueError if it is broken."""
    try:
        data = json.loads(config.settings_path().read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    except OSError as e:
        raise ValueError(e)
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


def _value_problem(key: str, value):
    """What is wrong with a setting's value, or None."""
    if key == "lang":
        return None if value in config.LANGS else "lang must be one of: %s" % ", ".join(config.LANGS)
    if key == "member":
        return output.member_problem(value)
    if key == "project":
        return output.project_problem(value)
    if key == "out":
        return _out_problem(value)
    if key == "effort":
        return (None if value in config.EFFORTS
                else "effort must be one of: %s" % ", ".join(config.EFFORTS))
    # claude itself decides which models exist. An alias such as "sonnet" or a suffix such as
    # "[1m]" never equals the ID in the transcript, so the call would be wasted
    if not (isinstance(value, str) and value.split() == [value] and "claude-" in value):
        return 'model must be a full model ID containing "claude-", such as %s' % config.DEFAULT_MODEL
    if "[" in value:
        return "model must not have a [...] suffix; use the ID without it: %s" % value.split("[")[0]
    return None


def _settings_problems(data: dict) -> tuple:
    """(problems, keys to set again with init)."""
    missing = [key for key in _REQUIRED if key not in data]
    problems = ["Missing settings: %s" % ", ".join(missing)] if missing else []
    keys = list(missing)
    for key in _OPTIONS:
        if key not in data or (data[key] is None and key in ("out", "model", "effort")):
            continue
        problem = _value_problem(key, data[key])
        if problem:
            problems.append(problem)
            keys.append(key)
    return problems, keys


# Suggested commands are pasted into a POSIX shell, cmd or PowerShell
_NEEDS_NO_QUOTES = re.compile(r"[A-Za-z0-9_./:-]+")
# Double quotes cannot protect these in all three (cmd expands %NAME%, and PowerShell also reads
# curly quotes as quotes)
_CANNOT_QUOTE = frozenset('"$`%\u201c\u201d\u201e')


def _quoted(value: str) -> str:
    if _NEEDS_NO_QUOTES.fullmatch(value):
        return value
    # Backslashes before the closing quote are doubled, or the last one would escape it
    trailing = len(value) - len(value.rstrip("\\"))
    return '"%s%s"' % (value, "\\" * trailing)


def _settings_message(problems: list, keys: list, given: dict = None) -> str:
    """keys still need a value; the given ones are repeated so the command works as suggested."""
    given = given or {}
    options = " ".join(
        # --key=value, so that a value starting with "-" is not read as an option
        _OPTIONS[key] if key in keys or _CANNOT_QUOTE & set(given[key])
        else "--%s=%s" % (key, _quoted(given[key]))
        for key in _OPTIONS if key in keys or key in given)
    return "%s (fix with `python3 -m aiur init %s`; settings file: %s)" % (
        "; ".join(problems), options, config.settings_path())


def _broken_message() -> str:
    return _settings_message([_BROKEN], list(_REQUIRED))


def _load_settings() -> dict:
    """Settings with defaults filled in. ValueError, saying how to fix it, if unusable."""
    try:
        data = _read_settings()
    except ValueError:
        raise ValueError(_broken_message())
    problems, keys = _settings_problems(data or {})
    if data is None:
        problems.insert(0, "No settings file")
    if problems:
        raise ValueError(_settings_message(problems, keys))
    settings = {"project": "", "model": config.DEFAULT_MODEL, "effort": config.DEFAULT_EFFORT}
    settings.update((key, value) for key, value in data.items() if value is not None)
    return settings


def _out_problem(out):
    """What is wrong with the output folder, or None."""
    if isinstance(out, str) and Path(out).is_absolute():
        return None
    return ("out must be an absolute path (a Windows folder seen from WSL looks like "
            "/mnt/c/Users/...), got: %s" % (out,))


def _prepare_out_dir(args: argparse.Namespace, settings: dict) -> Path:
    """Choose the output folder and check it can be written, before any tokens are spent.

    OSError if it cannot.
    """
    chosen = args.out or settings.get("out")
    out_dir = Path(chosen) if chosen else config.output_dir()
    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if out_dir == config.output_dir():
        # The report goes here, so an existing folder is tightened too. A folder the user chose
        # may have other uses, so its permissions are left alone
        os.chmod(out_dir, 0o700)
    with tempfile.TemporaryFile(dir=str(out_dir)):
        pass
    return out_dir


def _config_dir_problem():
    """What to say if CLAUDE_CONFIG_DIR is set and its transcript folder is missing, or None."""
    if not os.environ.get("CLAUDE_CONFIG_DIR"):
        return None
    root = sources.local_projects_root(Path.home(), os.environ)
    if os.path.isdir(root):
        return None
    return ("No folder with conversation transcripts was found. CLAUDE_CONFIG_DIR is set, so only "
            "%s is read, and it is not there. Point CLAUDE_CONFIG_DIR to the folder where you use "
            "Claude Code, or unset it" % root)


def check(args: argparse.Namespace) -> int:
    missing = []
    if sys.version_info < (3, 9):
        missing.append("Python 3.9 or later is needed, but this is %d.%d. Install a newer Python"
                       % sys.version_info[:2])
    claude = shutil.which("claude")
    if claude is None:
        missing.append("claude is not on PATH. Install Claude Code")
    elif sys.platform == "win32" and claude.lower().endswith((".cmd", ".bat")):
        missing.append("claude is %s (the npm version), which can break text with line breaks. "
                       "Install the native version of Claude Code" % claude)
    try:
        _load_settings()
    except ValueError as e:
        missing.append(str(e))
    problem = _config_dir_problem()
    if problem:
        missing.append(problem)
    days = None
    if args.period:
        today = args.today or date.today()
        try:
            start, end = period.parse(args.period, today, None)
            # Finding where "all" starts would mean reading every transcript here too
            days = ("Period: all transcripts up to %s" % end if args.period == "all"
                    else "Period: %s to %s" % (start, end))
        except ValueError as e:
            missing.append("%s. Correct --period and run this again" % e)
    for line in missing or ([days] if days else []):
        print(line)
    return EXIT_SETUP if missing else 0


def init(args: argparse.Namespace) -> int:
    """Save the given values over the current settings."""
    given = {key: getattr(args, key) for key in _OPTIONS if getattr(args, key) is not None}
    if given.get("out"):
        given["out"] = os.path.expanduser(given["out"])
    if "effort" in given:
        given["effort"] = given["effort"].lower()
    broken = False
    try:
        current = _read_settings() or {}
    except ValueError:
        current, broken = {}, True
    settings = {**current, **given}
    for key in _CLEARABLE:
        if given.get(key) == "":
            del settings[key]
    problems, keys = _settings_problems(settings)
    if problems:
        if broken:
            problems.insert(0, _BROKEN)
        _error("Nothing was saved. " + _settings_message(problems, keys, given))
        return EXIT_SETUP
    path = config.settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        _error("Cannot write the settings file: %s. Check the permissions of its folder" % e)
        return EXIT_SETUP
    if broken:
        _error("The old settings file could not be read, so it was replaced. If you had set "
               "project, out, model or effort and did not give them now, set them again with "
               "`python3 -m aiur init`")
    print(path)
    return 0


def _load_sessions(roots: list, warnings: list) -> list:
    sessions, skipped = [], []
    for _, path in sorted(sources.find_transcripts(roots, warnings).items()):
        try:
            sessions.append(transcript.load(path))
        except OSError as e:
            skipped.append(e)
    if skipped:
        warnings.append("Skipped %d transcripts that cannot be read (for example: %s). Check their "
                        "permissions" % (len(skipped), skipped[0]))
    return sessions


def _targets(sessions: list, start: date, end: date, tz) -> list:
    """(session, facts, digest) of each conversation where the user or Claude spoke in the period.

    Each conversation is cut to the period, so continuing it later does not change the result.
    """
    targets = []
    for session in sessions:
        session = replace(session, events=[e for e in session.events
                                           if period.in_period(e.ts, start, end, tz)])
        if not any(e.sender in ("self", "claude") for e in session.user_turns()):
            continue
        facts = materials.turn_facts(session)
        targets.append((session, facts, materials.digest(session, facts, tz)))
    return targets


def _oldest_day(sessions: list, tz) -> Optional[date]:
    """The first day that the transcripts still on this PC have, or None without any."""
    return min((period.local_date(e.ts, tz) for s in sessions for e in s.events), default=None)


def _count_left_out(session, requests: list) -> int:
    """How many messages from the user or Claude are outside every request."""
    turns = session.user_turns()
    # build_requests drops requests that start with a scheduled or hook message
    covered = {n for r in requests if turns[r["first_turn"]].sender in ("self", "claude")
               for n in range(r["first_turn"], r["last_turn"] + 1)}
    return sum(1 for i, e in enumerate(turns)
               if i not in covered and e.sender in ("self", "claude"))


def run(args: argparse.Namespace) -> int:
    try:
        settings = _load_settings()
    except ValueError as e:
        _error(str(e))
        return EXIT_SETUP

    try:
        args.out = _prepare_out_dir(args, settings)
    except OSError as e:
        _error("Cannot write to the output folder: %s. Check its path and permissions, or choose "
               "another one with `python3 -m aiur init --out <folder>`" % e)
        return EXIT_SETUP

    tz = local_timezone()
    today = args.today or date.today()
    try:
        period.parse(args.period, today, None)  # before the transcripts, which take a while to read
    except ValueError as e:
        _error("%s. Correct --period and run this again" % e)
        return EXIT_SETUP
    warnings: list = []
    roots = sources.candidate_roots(Path.home(), sources.current_platform(), os.environ,
                                    warnings)
    if not roots:
        for line in warnings:
            _error(line)
        _error(_config_dir_problem() or
               "No folder with conversation transcripts was found (looked for %s). Run this where "
               "you use Claude Code. If you keep transcripts elsewhere, set CLAUDE_CONFIG_DIR to "
               "their folder" % sources.local_projects_root(Path.home(), os.environ))
        return EXIT_SETUP
    sessions = _load_sessions(roots, warnings)
    oldest = _oldest_day(sessions, tz)
    start, end = period.parse(args.period, today, oldest)
    # What the report says about days whose transcripts are gone or may be
    records = {"from": oldest.isoformat() if oldest and oldest > start else None,
               "may_be_deleted": start < today - timedelta(days=period.KEPT_DAYS)}
    totals = machine.totals(sessions, start, end, tz)
    by_day = machine.days(sessions, start, end, tz)
    targets = _targets(sessions, start, end, tz)

    # Conversations with a saved answer cost nothing, so they are not in the estimate
    waiting = [digest for _, _, digest in targets
               if not classify.is_cached(digest, settings["model"], settings["effort"])]
    estimate = classify.estimate_tokens(waiting)
    if estimate > config.TOKEN_BUDGET and not args.yes:
        _print_json({"period": {"start": start.isoformat(), "end": end.isoformat()},
                     "estimate": estimate, "sessions": len(waiting), "warnings": warnings})
        return EXIT_CONFIRM

    spent = _Spent()
    try:
        return _classify_and_write(args, settings, (start, end, tz), records, totals,
                                   by_day, targets, warnings, spent)
    except classify.ClassifyError as e:
        _error(str(e))
        code = EXIT_STOPPED
        spent.add_failure(e)
    except OSError as e:
        _error("Cannot read or write a file: %s. Check the permissions and free space there" % e)
        code = EXIT_STOPPED
        spent.add_failure(e)
    except Exception as e:
        _unexpected(e)
        code = EXIT_ERROR
        spent.add_failure(e)
    if spent.session_id:
        _error("Conversation that failed: %s" % spent.session_id)
    _report_spent(spent)
    return code


class _Spent:
    """Tokens used for classification, and the conversation being classified."""

    def __init__(self):
        self.tokens = 0
        self.partial = False
        self.session_id = None

    def add_failure(self, e: Exception) -> None:
        """The exception carries what the failed call used."""
        self.tokens += getattr(e, "spent_tokens", 0)
        self.partial = self.partial or getattr(e, "spent_is_partial", False)

    def text(self) -> str:
        return ("at least %d" if self.partial else "%d") % self.tokens


def _classify_and_write(args: argparse.Namespace, settings: dict, days: tuple, records: dict,
                        totals: dict, by_day: list, targets: list, warnings: list,
                        spent: _Spent) -> int:
    start, end, tz = days
    requests, details = [], []
    left_out = 0
    projects_root = sources.local_projects_root(Path.home(), os.environ)
    for number, (session, facts, digest) in enumerate(targets, 1):
        spent.session_id = session.session_id
        result = classify.classify_session(digest, len(session.user_turns()), projects_root,
                                           settings["model"], settings["effort"])
        spent.tokens += result.spent_tokens
        spent.partial = spent.partial or result.partial
        left_out += _count_left_out(session, result.requests)
        built = assemble.build_requests(session, result.requests, facts, start, end, tz)
        requests += built[0]
        details += built[1]
        if number % _PROGRESS_EVERY == 0 or number == len(targets):
            _error("Classifying %d/%d" % (number, len(targets)))
    spent.session_id = None
    if left_out:
        warnings.append("Messages of this period that are in no request: %d. The request counts "
                        "do not include them" % left_out)

    # classify_session has checked that these are the model and effort actually used
    analysis = {"skill_version": config.SKILL_VERSION, "model": settings["model"],
                "effort": settings["effort"]}
    doc = output.build_file(settings["member"], settings["project"], start, end,
                            analysis, totals, by_day, requests, random.Random())
    problems = output.validate(doc)
    if problems:
        _error("Nothing was written, because the data file failed its check:\n"
               + "\n".join(problems[:20])
               + "\nThis is a bug in the plugin. Send this message to its maintainer")
        _report_spent(spent)
        return EXIT_STOPPED
    hits = rules.evaluate(doc, rules.load_rules())
    summary = output.summary(doc, details, hits, spent.tokens, settings["lang"], records)
    paths = output.write(doc, details, summary, args.out)

    if spent.partial:
        warnings.append("Some calls timed out, so the tokens used are %s" % spent.text())
    _print_json({"files": dict(zip(("data", "details", "summary"), map(str, paths))),
                 "period": doc["period"],
                 "hits": hits, "spent_tokens": spent.tokens, "warnings": warnings,
                 "lang": settings["lang"], "project": settings["project"]})
    return 0


def write_report(args: argparse.Namespace) -> int:
    """Make the HTML report from the data of run and the notes Claude wrote, given as JSON on stdin."""
    try:
        # Not the encoding of the terminal, which garbles the text on Windows
        notes = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        problem = report.notes_problem(notes)
    except ValueError as e:
        problem = "It is not valid JSON: %s" % e
    if problem:
        _error("The text on stdin cannot be used. %s. Correct it and run report again" % problem)
        return EXIT_SETUP
    try:
        doc, summary = output.read_for_report(args.data)
        problem = report.missing_notes(summary, notes)
        if problem:
            _error("The text on stdin is incomplete. %s. Then run report again" % problem)
            return EXIT_SETUP
        lang = summary["lang"]
        path = output.write_report(args.data, doc, report.render(doc, summary, notes, lang), lang)
    except ValueError as e:
        _error("--data must be the data file that run wrote (files.data), with the files next to it "
               "left as they are: %s" % e)
        return EXIT_SETUP
    except OSError as e:
        _error("Cannot read or write a file: %s. Check that the files of run are still there and "
               "that their folder can be written" % e)
        return EXIT_SETUP
    print(path)
    return 0


def _report_spent(spent: _Spent) -> None:
    _error("Tokens used for classification so far: %s. Answers that passed the checks are saved, "
           "so running again does not spend tokens on those conversations. A conversation that "
           "failed is classified again, which uses tokens" % spent.text())


def _unexpected(e: Exception) -> None:
    _error("Stopped on an unexpected error: %s: %s. Run it again, and if it happens again, send "
           "this message to the maintainer of the plugin" % (type(e).__name__, e))


def main(argv: list = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m aiur")
    commands = parser.add_subparsers(dest="command", required=True)
    check_parser = commands.add_parser("check")
    check_parser.add_argument("--period", help=period.FORMS)
    check_parser.add_argument("--today", type=date.fromisoformat)
    check_parser.set_defaults(func=check)

    init_parser = commands.add_parser("init")
    for key in _OPTIONS:
        init_parser.add_argument("--" + key)
    init_parser.set_defaults(func=init)

    run_parser = commands.add_parser("run")
    run_parser.add_argument("--period", default=period.DEFAULT, help=period.FORMS)
    run_parser.add_argument("--today", type=date.fromisoformat)
    run_parser.add_argument("--out", type=Path)
    run_parser.add_argument("--yes", action="store_true")
    run_parser.set_defaults(func=run)

    report_parser = commands.add_parser("report")
    report_parser.add_argument("--data", type=Path, required=True)
    report_parser.set_defaults(func=write_report)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as e:
        # A failure before classification. run reports its own failures with the tokens used
        _unexpected(e)
        if args.func is run:
            _error("Tokens used for classification so far: 0")
        return EXIT_ERROR
