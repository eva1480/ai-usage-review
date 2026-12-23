"""A fake claude for the tests. test_cli copies it to bin/claude on PATH, with a shebang.

It reads stdin, returns a fixed structured_output and writes a fake transcript with model and
effort under CLAUDE_CONFIG_DIR/projects. Each call adds its stdin as one line to FAKE_CLAUDE_LOG.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path


def main() -> int:
    args = sys.argv[1:]
    digest = sys.stdin.buffer.read().decode("utf-8")
    log = Path(os.environ["FAKE_CLAUDE_LOG"])
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(digest) + "\n")
    calls = len(log.read_text(encoding="utf-8").splitlines())
    usage = {"input_tokens": 100, "cache_creation_input_tokens": 0,
             "cache_read_input_tokens": 0, "output_tokens": 20}

    if calls > int(os.environ.get("FAKE_CLAUDE_FAIL_AFTER") or 1000):
        print(json.dumps({"result": "fake limit reached", "usage": usage}))
        return 1

    session_id = "fake-%d" % calls
    record = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / "-x-aiur-classify"
    record.mkdir(parents=True, exist_ok=True)
    (record / (session_id + ".jsonl")).write_text(json.dumps({
        "type": "assistant",
        "effort": os.environ.get("FAKE_CLAUDE_EFFORT") or args[args.index("--effort") + 1],
        "message": {"model": args[args.index("--model") + 1]},
    }) + "\n", encoding="utf-8")

    last = os.environ.get("FAKE_CLAUDE_LAST_TURN")
    if last is None:
        last = max([0] + [int(n) for n in re.findall(r"^\[U(\d+) ", digest, re.M)])
    request = {
        "first_turn": 0, "last_turn": int(last), "work": os.environ.get("FAKE_CLAUDE_WORK") or "implement",
        "condition": "none",
        "condition_via": [], "deviations": [],
        "course_changes": int(os.environ.get("FAKE_CLAUDE_COURSE_CHANGES") or 0),
        "wording_fixes": 0,
        "judgments": {"asked_reason": 0, "asked_evidence": 0, "added_own": 0, "accepted": 2},
        "outcome": "done", "mismatches": [], "mismatch_reasons": [],
    }
    print(json.dumps({"session_id": session_id, "usage": usage,
                      "structured_output": {"requests": [request]}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
