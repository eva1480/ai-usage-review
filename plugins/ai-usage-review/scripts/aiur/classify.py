"""Classify one conversation with claude -p, and check in its transcript which model and effort
were actually used."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from aiur import config, schema

PROMPT_PATH = Path(__file__).with_name("prompts") / "classify.md"
_USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens",
               "cache_read_input_tokens", "output_tokens")
TIMEOUT_SECONDS = 600
_CALL_HINT = ("Check that you can start `claude` and are logged in, that you have not reached "
              "your usage limit, and that your version supports --safe-mode (`claude update`). "
              "If your plan has no access to the model, choose another one with "
              "`python3 -m aiur init --model <full ID>`")
_SHAPE_HINT = "Run it again, and if it happens again, send this message to the maintainer of the plugin"
_PATH_HINT = "Install Claude Code and add its folder to PATH as an absolute path"


class ClassifyError(Exception):
    # Used before the failure
    spent_tokens = 0
    # A call timed out, so more than spent_tokens may have been used
    spent_is_partial = False


class ConfigMismatch(ClassifyError):
    def __init__(self, actual_model: str, actual_effort: str, model: str, effort: str,
                 hint: str):
        super().__init__(
            "Classification did not use the requested model and effort "
            "(actual: %s / %s, requested: %s / %s). %s"
            % (actual_model, actual_effort, model, effort, hint))
        self.actual_model = actual_model
        self.actual_effort = actual_effort
        self.hint = hint


@dataclass
class ClassifyResult:
    requests: list
    spent_tokens: int
    model: str
    effort: str
    # A call timed out, so more than spent_tokens may have been used
    partial: bool = False


def build_command(system_prompt: str, model: str, effort: str) -> list:
    return ["claude", "-p",
            "--model", model,
            "--effort", effort,
            "--output-format", "json",
            "--json-schema", json.dumps(schema.ANSWER_SCHEMA),
            "--system-prompt", system_prompt,
            "--tools", "",
            "--strict-mcp-config",
            # Keeps out the user's CLAUDE.md, hooks and plugins without losing the sign-in
            "--safe-mode"]


def child_env(env: Mapping[str, str]) -> dict:
    return {k: v for k, v in env.items() if k != "CLAUDE_CODE_EFFORT_LEVEL"}


def estimate_tokens(digests: list) -> int:
    # Measured: Japanese text takes about 0.8 tokens a character, ASCII text about 0.3
    ascii_chars = sum(len(re.findall(r"[\x00-\x7f]", d)) for d in digests)
    other_chars = sum(map(len, digests)) - ascii_chars
    per_call = config.CALL_OVERHEAD_TOKENS + config.CALL_OUTPUT_TOKENS
    return (other_chars * 8 + ascii_chars * 3) // 10 + len(digests) * per_call


def verify(actual_model: str, actual_effort: str, model: str, effort: str) -> None:
    # claude may record the dated ID of the requested model
    if not re.fullmatch(re.escape(model) + r"(-\d{8})?", actual_model or ""):
        hint = ("Check that your plan can use this model, or choose another one by its full ID "
                "with `python3 -m aiur init --model <ID>`")
    # Some models record no effort, so there is nothing to check
    elif actual_effort is not None and actual_effort != effort:
        hint = ("Check the CLAUDE_CODE_EFFORT_LEVEL environment variable and the effortLevel "
                "setting, or choose another level with `python3 -m aiur init --effort <level>`")
    else:
        return
    raise ConfigMismatch(actual_model, actual_effort, model, effort, hint)


def actual_model_effort(projects_root: Path, session_id: str) -> tuple:
    for path in Path(projects_root).glob("*/%s.jsonl" % session_id):
        if config.WORK_DIR_NAME not in path.parent.name:
            continue
        last = None
        with path.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("type") == "assistant":
                    last = row
        if last is not None:
            return last.get("message", {}).get("model"), last.get("effort")
    raise ClassifyError(
        "The model and effort cannot be checked, because the transcript of the classification "
        "call was not found (session_id: %s). Transcripts are written under %s. If you moved them "
        "with CLAUDE_CONFIG_DIR, check that it points to the right folder"
        % (session_id, projects_root))


def _cache_path(cache_dir: Path, digest_text: str, system_prompt: str,
                model: str, effort: str) -> Path:
    key = "\0".join((digest_text, config.ANSWER_VERSION, model, effort, system_prompt,
                     json.dumps(schema.ANSWER_SCHEMA, sort_keys=True)))
    return cache_dir / (hashlib.sha256(key.encode("utf-8", "replace")).hexdigest() + ".json")


def _read_cache(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return ClassifyResult(data["requests"], 0, data["model"], data["effort"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _find_claude() -> str:
    """The absolute path of claude on PATH. One placed in the working folder is not run."""
    found = shutil.which("claude")
    if found is None:
        raise ClassifyError("claude was not found on PATH. " + _PATH_HINT)
    # The user chose the folders on PATH. Run from home, ~/.local/bin is below the working folder
    # too, so only a claude directly in the working folder is refused
    in_cwd = (os.path.normcase(os.path.realpath(os.path.dirname(os.path.abspath(found))))
              == os.path.normcase(os.path.realpath(os.getcwd())))
    if not os.path.isabs(found) or in_cwd:
        raise ClassifyError(
            "The claude found on PATH (%s) has a relative path or is in the working folder, so it "
            "is not run. %s" % (found, _PATH_HINT))
    return found


def _parse_output(stdout: str) -> dict:
    try:
        output = json.loads(stdout)
    except (ValueError, TypeError):
        return {}
    return output if isinstance(output, dict) else {}


def _failure_reason(done, output: dict) -> str:
    # result too, or unrelated warnings on stderr could hide the reason
    parts = ["exit code %s" % done.returncode]
    if done.stderr:
        parts.append("stderr: " + done.stderr[:500])
    for key in ("subtype", "errors", "result"):
        if output.get(key):
            parts.append("%s: %s" % (key, str(output[key])[:500]))
    return "\n".join(parts)


_OVERLAP = "the message ranges of requests overlap"


def _drop_overlaps(requests: list) -> list:
    """Drop the later of overlapping requests, so that one of them does not stop the whole run."""
    kept: list = []
    for r in sorted(requests, key=lambda r: r["first_turn"]):
        if not kept or r["first_turn"] > kept[-1]["last_turn"]:
            kept.append(r)
    return kept


def _is_bad_answer(done, output: dict) -> bool:
    """Whether the call worked but the shape or values of its answer cannot be used."""
    if output.get("subtype") == "error_max_structured_output_retries":
        return True
    return done.returncode == 0 and not output.get("is_error")


def _save_cache(path: Path, result: ClassifyResult) -> None:
    """An answer that cannot be saved is still used. The next run only has to ask again."""
    try:
        # It holds short texts about the conversation, so only the user may read it
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"requests": result.requests, "model": result.model,
                       "effort": result.effort}, f, ensure_ascii=False)
    except OSError as e:
        print("Cannot save the classification answer, so the next run will classify this "
              "conversation again. Check the permissions of the folder: %s" % e, file=sys.stderr)


def _default_cache_dir() -> Path:
    return Path.home() / ".cache" / "ai-usage-review" / "answers"


def _system_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


def is_cached(digest_text: str, model: str, effort: str, cache_dir: Path = None) -> bool:
    """Whether the answer is saved, so that no call is needed."""
    path = _cache_path(Path(cache_dir or _default_cache_dir()), digest_text, _system_prompt(),
                       model, effort)
    return _read_cache(path) is not None


def _answer_problem(answer, turn_count: int):
    """Why the answer cannot be used, or None.

    Also checks what the schema cannot, because a bad answer once saved would stay on later runs.
    """
    if not isinstance(answer, dict) or not isinstance(answer.get("requests"), list):
        return "there is no list of requests"
    try:
        requests = answer["requests"]
        if any(count < 0 for r in requests
               for count in [r["course_changes"], r["wording_fixes"], *r["judgments"].values()]):
            return "a count is negative"
        ranges = [(r["first_turn"], r["last_turn"]) for r in requests]
    except (KeyError, TypeError, AttributeError):
        return "a request lacks a field or has the wrong type"
    if not all(type(n) is int for pair in ranges for n in pair):
        return "first_turn and last_turn are not integers"
    if not all(0 <= n < turn_count for pair in ranges for n in pair):
        return "a request is outside the message numbers 0 to %d" % (turn_count - 1)
    if any(first > last for first, last in ranges):
        return "first_turn is after last_turn"
    ranges.sort()
    if any(after[0] <= before[1] for before, after in zip(ranges, ranges[1:])):
        return _OVERLAP
    return None


def classify_session(digest_text: str, turn_count: int, projects_root: Path,
                     model: str, effort: str,
                     runner=subprocess.run, cache_dir: Path = None) -> ClassifyResult:
    """turn_count is the number of messages. The numbers in a request are below it."""
    if cache_dir is None:
        cache_dir = _default_cache_dir()
    system_prompt = _system_prompt()
    cache_path = _cache_path(Path(cache_dir), digest_text, system_prompt, model, effort)
    cached = _read_cache(cache_path)
    if cached is not None:
        return cached

    command = build_command(system_prompt, model, effort)
    command[0] = _find_claude()
    work_dir = config.work_dir()
    work_dir.mkdir(parents=True, exist_ok=True)

    spent = 0
    timed_out = False
    try:
        for attempt in range(2):
            try:
                done = runner(command, input=digest_text, capture_output=True,
                              encoding="utf-8", errors="replace", timeout=TIMEOUT_SECONDS,
                              cwd=str(work_dir), env=child_env(os.environ))
            except subprocess.TimeoutExpired:
                timed_out = True
                failure = "%s.\nTimed out after %d seconds" % (_CALL_HINT, TIMEOUT_SECONDS)
                continue
            except OSError as e:
                raise ClassifyError("Cannot run claude: %s. Check that it is installed and that "
                                    "you have permission to run it" % e)
            output = _parse_output(done.stdout)
            usage = output.get("usage")
            if isinstance(usage, dict):
                spent += sum(usage.get(k) or 0 for k in _USAGE_KEYS)
            answer = output.get("structured_output")
            problem = _answer_problem(answer, turn_count)
            if attempt == 1 and problem == _OVERLAP:
                answer = {"requests": _drop_overlaps(answer["requests"])}
                problem = None
            if done.returncode == 0 and problem is None:
                break
            if _is_bad_answer(done, output):
                # The user is asked to pass this on, so no result: it may quote the conversation
                failure = ("The answer has the wrong shape (%s). %s.\nExit code %s, subtype: %s"
                           % (problem, _SHAPE_HINT, done.returncode, output.get("subtype")))
            else:
                failure = "%s.\n%s" % (_CALL_HINT, _failure_reason(done, output))
        else:
            raise ClassifyError("The classification call failed. " + failure)

        actual = actual_model_effort(projects_root, output.get("session_id"))
        verify(*actual, model, effort)
    except BaseException as e:
        # Whatever stopped it, the caller can still report the tokens used
        e.spent_tokens = spent
        e.spent_is_partial = timed_out
        raise

    result = ClassifyResult(answer["requests"], spent, model, effort, timed_out)
    _save_cache(cache_path, result)
    return result
