from __future__ import annotations

import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiur import classify, config, materials, schema

MODEL = config.DEFAULT_MODEL
USAGE = {"input_tokens": 10, "cache_creation_input_tokens": 20,
         "cache_read_input_tokens": 30, "output_tokens": 40}
REQUESTS = [{"first_turn": 0, "last_turn": 1, "work": "implement", "course_changes": 0, "wording_fixes": 1,
             "judgments": {"asked_reason": 0, "asked_evidence": 0, "added_own": 0, "accepted": 1}}]


def write_transcript(projects_root, session_id, model=MODEL, effort="medium",
                     folder="-home-x--cache-ai-usage-review-" + config.WORK_DIR_NAME):
    path = projects_root / folder / (session_id + ".jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        {"type": "user", "message": {"role": "user", "content": "x"}},
        {"type": "assistant", "effort": "low", "message": {"model": "claude-old"}},
        {"type": "assistant", "effort": effort, "message": {"model": model}},
    ]
    path.write_text("".join(json.dumps(d) + "\n" for d in lines), encoding="utf-8")


class FakeRunner:
    """Stands in for claude -p: returns the outputs in order and writes transcripts."""

    def __init__(self, projects_root, outputs=None, effort="medium"):
        self.projects_root = projects_root
        self.outputs = outputs
        self.effort = effort
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        session_id = "s%d" % len(self.calls)
        write_transcript(self.projects_root, session_id, effort=self.effort)
        out = {"session_id": session_id, "usage": USAGE,
               "structured_output": {"requests": REQUESTS}}
        if self.outputs is not None:
            out = self.outputs[len(self.calls) - 1]
        if isinstance(out, BaseException):
            raise out
        if isinstance(out, subprocess.CompletedProcess):
            return out
        if out is None:
            return subprocess.CompletedProcess(cmd, 1, "", "boom " * 200)
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")


class ClassifyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.projects = self.tmp / "projects"
        self.cache = self.tmp / "answers"
        self.work = self.tmp / "work" / config.WORK_DIR_NAME
        patcher = mock.patch.object(config, "work_dir", return_value=self.work)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Passes on a PC without claude too
        self.claude = str(self.tmp / "bin" / "claude")
        which = mock.patch.object(classify.shutil, "which", return_value=self.claude)
        self.which = which.start()
        self.addCleanup(which.stop)

    def classify(self, runner, text="[U0 self 12/15 10:00] test"):
        return classify.classify_session(text, 2, self.projects, MODEL, "medium",
                                         runner=runner, cache_dir=self.cache)

    def test_command_pins_model_and_effort(self):
        cmd = classify.build_command("x", "claude-fake-1", "low")
        self.assertEqual(cmd[cmd.index("--model") + 1], "claude-fake-1")
        self.assertEqual(cmd[cmd.index("--effort") + 1], "low")

    def test_command_strips_tools_and_mcp(self):
        cmd = classify.build_command("x", MODEL, "medium")
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", cmd)
        # No CLAUDE.md, hooks or plugins, which saves fixed input tokens
        self.assertIn("--safe-mode", cmd)
        self.assertEqual(cmd[cmd.index("--system-prompt") + 1], "x")
        self.assertNotIn("--bare", cmd)

    def test_digest_goes_to_stdin_only(self):
        runner = FakeRunner(self.projects)
        self.classify(runner, "目印-7f3a")  # ja-sample
        cmd, kwargs = runner.calls[0]
        self.assertEqual(kwargs["input"], "目印-7f3a")  # ja-sample
        self.assertEqual(kwargs["encoding"], "utf-8")
        self.assertEqual(kwargs["cwd"], str(self.work))
        self.assertTrue(self.work.is_dir())
        self.assertNotIn("CLAUDE_CODE_EFFORT_LEVEL", kwargs["env"])
        self.assertFalse(any("目印-7f3a" in a for a in cmd))  # ja-sample

    def test_returns_structured_requests(self):
        result = self.classify(FakeRunner(self.projects))
        self.assertEqual(result.requests, REQUESTS)
        self.assertEqual(result.spent_tokens, 100)
        self.assertEqual((result.model, result.effort), (MODEL, "medium"))

    def test_cached_answer_skips_runner(self):
        runner = FakeRunner(self.projects)
        first = self.classify(runner)
        second = self.classify(runner)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(second.spent_tokens, 0)
        self.assertEqual(second.requests, first.requests)
        self.assertEqual((second.model, second.effort), (first.model, first.effort))

    def test_saved_answer_survives_a_release_that_classifies_the_same_way(self):
        runner = FakeRunner(self.projects)
        self.classify(runner)
        with mock.patch.object(config, "SKILL_VERSION", "99.0.0"):
            self.classify(runner)
        self.assertEqual(len(runner.calls), 1)
        with mock.patch.object(config, "ANSWER_VERSION", "99.0.0"):
            self.classify(runner)
        self.assertEqual(len(runner.calls), 2)

    def test_mismatched_answer_is_not_cached(self):
        runner = FakeRunner(self.projects, effort="high")
        for _ in range(2):
            with self.assertRaises(classify.ConfigMismatch):
                self.classify(runner)
        self.assertEqual(len(runner.calls), 2)

    def test_retry_once_then_raise(self):
        runner = FakeRunner(self.projects, outputs=[None, None])
        with self.assertRaises(classify.ClassifyError) as ctx:
            self.classify(runner)
        self.assertEqual(len(runner.calls), 2)
        self.assertIn(("boom " * 200)[:500], str(ctx.exception))
        self.assertNotIn(("boom " * 200)[:501], str(ctx.exception))

    def test_retry_when_structured_output_is_missing(self):
        write_transcript(self.projects, "ok")
        runner = FakeRunner(self.projects, outputs=[
            {"session_id": "ng", "usage": USAGE, "result": "text"},
            {"session_id": "ok", "usage": USAGE, "structured_output": {"requests": REQUESTS}},
        ])
        result = self.classify(runner)
        self.assertEqual(result.requests, REQUESTS)
        self.assertEqual(result.spent_tokens, 200)

    def failing(self, outputs):
        runner = FakeRunner(self.projects, outputs=outputs)
        with self.assertRaises(classify.ClassifyError) as ctx:
            self.classify(runner)
        return runner, ctx.exception

    def test_error_shows_both_stderr_and_result(self):
        done = subprocess.CompletedProcess(
            [], 1, json.dumps({"result": "Not logged in " + "r" * 600, "usage": USAGE}),
            "[claude-code:unrecognized_model] " + "e" * 600)
        _, error = self.failing([done, done])
        message = str(error)
        self.assertIn(done.stderr[:500], message)
        self.assertNotIn(done.stderr[:501], message)
        self.assertIn(("Not logged in " + "r" * 600)[:500], message)
        self.assertNotIn(("Not logged in " + "r" * 600)[:501], message)
        for hint in ("and are logged in", "usage limit", "--safe-mode",
                     "init --model <full ID>"):
            self.assertIn(hint, message)
        self.assertEqual(error.spent_tokens, 200)

    def test_non_object_stdout_is_retried_then_raises(self):
        done = subprocess.CompletedProcess([], 0, "[1, 2]", "")
        runner, _ = self.failing([done, done])
        self.assertEqual(len(runner.calls), 2)

    def test_answer_without_requests_is_retried_then_raises(self):
        negative = {"requests": [dict(REQUESTS[0], course_changes=-1)]}
        for answer in ({"other": 1}, ["requests"], {"requests": "x"}, negative):
            out = {"session_id": "s", "usage": USAGE, "structured_output": answer}
            runner, error = self.failing([out, out])
            self.assertEqual(len(runner.calls), 2)
            self.assertEqual(error.spent_tokens, 200)

    def test_timeout_is_retried_then_raises(self):
        expired = subprocess.TimeoutExpired("claude", 600)
        runner, error = self.failing([expired, expired])
        self.assertEqual([kw["timeout"] for _, kw in runner.calls], [600, 600])
        self.assertIn("Timed out", str(error))
        self.assertIn("init --model <full ID>", str(error))

    def test_error_shows_subtype_and_errors(self):
        done = subprocess.CompletedProcess([], 1, json.dumps(
            {"subtype": "error_during_execution", "errors": ["sample error"], "usage": USAGE}), "")
        _, error = self.failing([done, done])
        self.assertIn("error_during_execution", str(error))
        self.assertIn("sample error", str(error))
        self.assertIn("logged in", str(error))

    def test_unusable_answer_is_reported_as_such(self):
        negative = {"requests": [dict(REQUESTS[0], course_changes=-1)]}
        bad = {"session_id": "s", "usage": USAGE, "structured_output": negative}
        retries = subprocess.CompletedProcess([], 1, json.dumps(
            {"subtype": "error_max_structured_output_retries", "usage": USAGE}), "")
        for out in (bad, retries):
            _, error = self.failing([out, out])
            self.assertIn("wrong shape", str(error))
            self.assertNotIn("logged in", str(error))

    def test_unusable_answer_does_not_show_result(self):
        bad = {"session_id": "s", "usage": USAGE, "result": "sample conversation text",
               "structured_output": {}}
        _, error = self.failing([bad, bad])
        self.assertNotIn("sample conversation text", str(error))

    def test_unusable_turn_ranges_are_retried_and_not_cached(self):
        def answer(*ranges):
            return {"session_id": "s", "usage": USAGE, "structured_output": {"requests": [
                dict(REQUESTS[0], first_turn=first, last_turn=last) for first, last in ranges]}}
        for ranges, reason in (
            (((-1, 0),), "outside"), (((0, 2),), "outside"), (((1, 0),), "is after"),
            ((("0", 1),), "not integers"),
        ):
            out = answer(*ranges)
            runner, error = self.failing([out, out])
            self.assertEqual(len(runner.calls), 2, ranges)
            self.assertEqual(error.spent_tokens, 200)
            self.assertIn(reason, str(error), ranges)
            self.assertFalse(self.cache.exists(), ranges)

    def test_overlap_is_retried_then_later_one_is_dropped(self):
        write_transcript(self.projects, "ok")
        requests = [dict(REQUESTS[0], first_turn=a, last_turn=b) for a, b in ((1, 1), (0, 1))]
        out = {"session_id": "ok", "usage": USAGE, "structured_output": {"requests": requests}}
        runner = FakeRunner(self.projects, outputs=[out, out])
        self.assertEqual(self.classify(runner).requests, [requests[1]])
        self.assertEqual(len(runner.calls), 2)

    def test_adjacent_turn_ranges_in_any_order_are_accepted(self):
        write_transcript(self.projects, "ok")
        requests = [dict(REQUESTS[0], first_turn=n, last_turn=n) for n in (1, 0)]
        out = {"session_id": "ok", "usage": USAGE, "structured_output": {"requests": requests}}
        self.assertEqual(self.classify(FakeRunner(self.projects, outputs=[out])).requests, requests)

    def test_timeout_marks_spent_tokens_as_partial(self):
        expired = subprocess.TimeoutExpired("claude", 600)
        _, error = self.failing([expired, expired])
        self.assertTrue(error.spent_is_partial)

        write_transcript(self.projects, "ok")
        good = {"session_id": "ok", "usage": USAGE, "structured_output": {"requests": REQUESTS}}
        self.assertTrue(self.classify(FakeRunner(self.projects, outputs=[expired, good])).partial)
        self.assertFalse(self.classify(FakeRunner(self.projects), "another conversation").partial)

    def test_cache_write_failure_keeps_answer_and_warns(self):
        self.cache.write_text("not a folder", encoding="utf-8")
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            result = self.classify(FakeRunner(self.projects))
        self.assertEqual(result.requests, REQUESTS)
        self.assertEqual(result.spent_tokens, 100)
        self.assertIn("Cannot save", err.getvalue())

    def test_any_error_after_the_call_carries_spent_tokens(self):
        with mock.patch.object(classify, "actual_model_effort",
                               side_effect=PermissionError("sample refusal")):
            with self.assertRaises(PermissionError) as ctx:
                self.classify(FakeRunner(self.projects))
        self.assertEqual(ctx.exception.spent_tokens, 100)

    def test_launch_error_has_hint(self):
        _, error = self.failing([FileNotFoundError("no such file")])
        self.assertIn("installed", str(error))

    def test_missing_transcript_message_says_where_records_go(self):
        out = {"session_id": "none", "usage": USAGE,
               "structured_output": {"requests": REQUESTS}}
        _, error = self.failing([out])
        self.assertIn(str(self.projects), str(error))
        self.assertIn("CLAUDE_CONFIG_DIR", str(error))
        self.assertEqual(error.spent_tokens, 100)

    def test_mismatch_carries_spent_tokens(self):
        with self.assertRaises(classify.ConfigMismatch) as ctx:
            self.classify(FakeRunner(self.projects, effort="high"))
        self.assertEqual(ctx.exception.spent_tokens, 100)

    def test_runs_the_absolute_path_found_on_path(self):
        runner = FakeRunner(self.projects)
        self.classify(runner)
        self.assertEqual(runner.calls[0][0][0], self.claude)

    def test_refuses_unsafe_claude(self):
        for found in (None, "claude", "node_modules/.bin/claude", str(Path.cwd() / "claude")):
            self.which.return_value = found
            runner, error = self.failing(None)
            self.assertEqual(runner.calls, [], found)
            self.assertIn("PATH", str(error))

    def test_accepts_claude_on_path_below_cwd(self):
        # ~/.local/bin/claude when run from the home folder
        self.which.return_value = str(Path.cwd() / ".local" / "bin" / "claude")
        runner = FakeRunner(self.projects)
        self.classify(runner)
        self.assertEqual(runner.calls[0][0][0], self.which.return_value)

    def test_changed_schema_does_not_reuse_answer(self):
        runner = FakeRunner(self.projects)
        self.classify(runner)
        with mock.patch.object(schema, "ANSWER_SCHEMA", {"type": "object"}):
            self.classify(runner)
        self.assertEqual(len(runner.calls), 2)

    def test_estimate_differs_by_script(self):
        fixed = config.CALL_OVERHEAD_TOKENS + config.CALL_OUTPUT_TOKENS
        self.assertEqual(classify.estimate_tokens(["あ" * 4000]),  # ja-sample
                         3200 + fixed)
        self.assertEqual(classify.estimate_tokens(["b" * 4000]),
                         1200 + fixed)
        self.assertEqual(classify.estimate_tokens(["あb" * 1000, "b" * 1000]),  # ja-sample
                         1400 + 2 * fixed)

    def test_estimate_counts_the_output_once_per_call(self):
        with mock.patch.object(config, "CALL_OVERHEAD_TOKENS", 1000), \
                mock.patch.object(config, "CALL_OUTPUT_TOKENS", 10):
            self.assertEqual(classify.estimate_tokens([]), 0)
            self.assertEqual(classify.estimate_tokens(["", "", ""]), 3030)

    def test_prompt_mentions_every_signal_and_choice(self):
        prompt = classify._system_prompt()
        facts = dict(
            turn=0, sender="self", changed_kinds=["code", "claude_config", "doc"], gh_ops=True,
            published_artifact=True, refs={"paths": 1, "issues": 1, "slash": True},
            committed=True, pr_created=True, merged=True, wrote_by_command=True,
            checked_previous_edit=True, interrupted=True)
        lines = [materials._facts_line(materials.TurnFacts(checked_after_last_edit=checked, **facts))
                 for checked in (True, False)]
        lines.append(materials._facts_line(materials.TurnFacts(
            0, "self", [], False, False, {"paths": 0, "issues": 0, "slash": False},
            None, False, False, False)))
        marks = {"reply:", "choice:", "tools:", "signals:", "omitted",
                 "self", "claude", "hook", "scheduled"}
        for line in lines:
            for part in line.split()[1:]:
                name, equals, value = part.partition("=")
                marks.add(name + equals)
                marks.update(v for v in value.split(",") if v and not v.isdigit())
        marks.update(symbol for symbols in schema.ENUMS.values() for symbol in symbols)
        marks.update(schema.MISMATCH_KEYS)
        missing = [m for m in sorted(marks)
                   if not re.search(r"(?<![\w-])%s%s" % (re.escape(m), r"(?!\w)" if m[-1].isalnum()
                                                         else ""), prompt)]
        self.assertEqual(missing, [])
        self.assertNotRegex(prompt, "[\u3040-\u30ff\u4e00-\u9fff]")

    def test_is_cached_and_cache_is_private(self):
        text = "[U0 self 12/15 10:00] test"
        self.assertFalse(classify.is_cached(text, MODEL, "medium", self.cache))
        self.classify(FakeRunner(self.projects))
        self.assertTrue(classify.is_cached(text, MODEL, "medium", self.cache))
        self.assertFalse(classify.is_cached(text, "claude-other", "medium", self.cache))
        self.assertFalse(classify.is_cached(text, MODEL, "high", self.cache))
        if os.name == "posix":
            modes = [p.stat().st_mode & 0o777 for p in (self.cache, *self.cache.iterdir())]
            self.assertEqual(modes, [0o700, 0o600])

    def test_child_env_drops_effort_override(self):
        env = {"CLAUDE_CODE_EFFORT_LEVEL": "max", "PATH": "/bin"}
        self.assertEqual(classify.child_env(env), {"PATH": "/bin"})
        self.assertIn("CLAUDE_CODE_EFFORT_LEVEL", env)

    def test_verify_raises_on_effort_mismatch(self):
        classify.verify("claude-a", "low", "claude-a", "low")
        with self.assertRaises(classify.ConfigMismatch) as ctx:
            classify.verify("claude-a", "high", "claude-a", "low")
        self.assertIn("CLAUDE_CODE_EFFORT_LEVEL", ctx.exception.hint)
        self.assertIn("init --effort", ctx.exception.hint)
        self.assertEqual(ctx.exception.actual_effort, "high")

    def test_verify_raises_on_model_mismatch(self):
        with self.assertRaises(classify.ConfigMismatch) as ctx:
            classify.verify("claude-other", "medium", "claude-a", "medium")
        self.assertIn("claude-a", str(ctx.exception))
        self.assertEqual(ctx.exception.actual_model, "claude-other")

    def test_mismatch_tells_how_to_change_the_model(self):
        with self.assertRaises(classify.ConfigMismatch) as ctx:
            classify.verify("claude-other", "medium", "claude-a", "medium")
        self.assertIn("init --model", str(ctx.exception))

    def test_transcript_without_effort_is_accepted(self):
        classify.verify("claude-a", None, "claude-a", "low")
        path = self.projects / ("x-" + config.WORK_DIR_NAME) / "ok.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"type": "assistant", "message": {"model": MODEL}}) + "\n",
                        encoding="utf-8")
        out = {"session_id": "ok", "usage": USAGE, "structured_output": {"requests": REQUESTS}}

        def runner(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")

        self.assertEqual(self.classify(runner).requests, REQUESTS)
        self.assertTrue(classify.is_cached("[U0 self 12/15 10:00] test", MODEL, "medium",
                                           self.cache))

    def test_transcript_without_model_is_an_error(self):
        for effort in (None, "low"):
            with self.assertRaises(classify.ConfigMismatch):
                classify.verify(None, effort, "claude-a", "low")

    def test_dated_id_of_the_requested_model_is_accepted(self):
        classify.verify("claude-a-1-20260101", "low", "claude-a-1", "low")
        for actual in ("claude-a-1-2026010", "claude-a-1-202601011", "claude-a-1-mini",
                       "claude-a-10", "claude-a-1-20260101-x"):
            with self.assertRaises(classify.ConfigMismatch, msg=actual):
                classify.verify(actual, "low", "claude-a-1", "low")

    def test_actual_model_effort_reads_transcript_of_session_id(self):
        write_transcript(self.projects, "abc", model="m1", effort="high")
        write_transcript(self.projects, "zzz", model="m2", effort="low")
        write_transcript(self.projects, "abc", model="m3", effort="low",
                         folder="-home-x-other")
        self.assertEqual(classify.actual_model_effort(self.projects, "abc"),
                         ("m1", "high"))

    def test_missing_transcript_is_an_error(self):
        with self.assertRaises(classify.ClassifyError):
            classify.actual_model_effort(self.projects, "nothing")

    def test_answer_schema_enums_match_design(self):
        self.assertEqual(schema.ENUMS, {
            "work": ("implement", "investigate", "design", "review", "document",
                     "coordinate", "tooling", "other"),
            "instructed_by": ("self", "claude"),
            "condition": ("explicit", "partial", "none"),
            "condition_via": ("prompt", "file", "issue", "skill"),
            "what": ("misread", "approach", "defect", "unverified"),
            "noticed_by": ("self", "claude", "reviewer", "system", "other"),
            "outcome": ("done", "partial", "not_done", "carried_over"),
        })
        item = schema.ANSWER_SCHEMA["properties"]["requests"]["items"]
        props = item["properties"]
        self.assertEqual(set(props), {
            "first_turn", "last_turn", "work", "condition", "condition_via",
            "deviations", "course_changes", "wording_fixes", "judgments",
            "outcome", "mismatches", "mismatch_reasons"})
        self.assertEqual(set(item["required"]), set(props))
        self.assertFalse(item["additionalProperties"])
        self.assertEqual(props["work"]["enum"], list(schema.ENUMS["work"]))
        self.assertEqual(props["condition_via"]["items"]["enum"],
                         list(schema.ENUMS["condition_via"]))
        # These go into the data file, so free text is not possible
        self.assertTrue(set(props["mismatches"]["items"]["enum"]) <= set(props))


if __name__ == "__main__":
    unittest.main()
