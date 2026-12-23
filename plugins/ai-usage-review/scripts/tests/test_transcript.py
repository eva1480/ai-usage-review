from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from aiur import transcript

FIX = Path(__file__).parent / "fixtures"


QC_TEXTS = ("a queued message as a string", "a queued message as blocks", "a pair far apart",
            "one more pair", "short reply")


def users(s):
    return s.user_turns()


class TranscriptTest(unittest.TestCase):
    def setUp(self):
        self.basic = transcript.load(FIX / "basic.jsonl")
        self.coord = transcript.load(FIX / "coordinated.jsonl")

    def test_usage_counted_once_per_message_id(self):
        a = [e for e in self.basic.events if e.kind == "assistant"]
        self.assertEqual(sum(e.tokens_in for e in a if e.message_id == "m1"), 100)
        self.assertEqual(sum(e.tokens_in for e in a if e.message_id in ("m1", "m2")), 150)
        self.assertEqual(a[0].model, "claude-test-1")
        self.assertEqual(a[0].effort, "high")

    def test_truncated_last_line_is_skipped(self):
        self.assertEqual(self.basic.bad_lines, 1)

    def test_windows_line_ends_and_broken_bytes(self):
        row = json.dumps({"type": "user", "timestamp": "2026-12-14T00:00:00Z",
                          "message": {"role": "user", "content": "caf\u00e9 TAIL"}},
                         ensure_ascii=False).encode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.jsonl"
            path.write_bytes(row + b"\r\n\r\n" + row.replace(b"TAIL", b"\xff") + b"\r\n")
            session = transcript.load(path)
        self.assertEqual([e.text for e in users(session)], ["caf\u00e9 TAIL", "caf\u00e9 \ufffd"])
        self.assertEqual(session.bad_lines, 0)

    def test_system_reminder_stripped(self):
        first = users(self.basic)[0]
        self.assertNotIn("system-reminder", first.text)
        self.assertEqual(first.text, "Build the sample feature")
        self.assertEqual(first.sender, "self")

    def test_sender_claude_for_background_and_cross_session(self):
        u = users(self.coord)
        self.assertEqual(u[0].sender, "claude")
        self.assertEqual(u[1].sender, "claude")

    def test_absorbed_mid_turn_becomes_self_turn(self):
        texts = [(e.sender, e.text) for e in users(self.coord)]
        self.assertIn(("self", "one more thing while you work"), texts)
        self.assertNotIn("text that does not count", [t for _, t in texts])
        # A message on both a normal row and a queue-operation row counts once
        self.assertEqual([t for _, t in texts].count("a message on a normal row"), 1)
        # Notifications and skill instructions are not messages; queued_command has its own test
        self.assertEqual(len([t for t in texts if t[1] not in QC_TEXTS]), 4)

    def test_interrupt_is_marker_not_turn(self):
        self.assertFalse(any("interrupted" in e.text for e in users(self.basic)))
        self.assertEqual([e.marker for e in self.basic.events if e.marker == "interrupt"], ["interrupt"])

    def test_compact_marker(self):
        self.assertEqual(len([e for e in self.basic.events if e.marker == "compact"]), 1)

    def test_compact_summary_is_not_a_turn(self):
        self.assertFalse(any("sample summary" in e.text for e in users(self.basic)))

    def test_slash_command_kept_as_turn(self):
        t = [e.text for e in users(self.basic)]
        self.assertIn("/demo first-arg", t)
        self.assertFalse(any("sample output" in x for x in t))

    def test_skill_names_from_commands_and_skill_tool(self):
        turn = next(e for e in users(self.basic) if e.text == "/demo first-arg")
        self.assertEqual(turn.skills, ["demo"])
        self.assertEqual(users(self.basic)[0].skills, [])
        events: list = []
        block = {"type": "tool_use", "id": "t", "name": "Skill", "input": {"skill": "sample:demo"}}
        transcript._read_assistant({"message": {"content": [block]}}, turn.ts, events, set(), {})
        self.assertEqual(events[0].skills, ["sample:demo"])

    def test_meta_hook_feedback_kept_as_hook(self):
        hooks = [e for e in users(self.basic) if e.sender == "hook"]
        self.assertEqual(len(hooks), 1)
        self.assertFalse(any("meta row" in e.text for e in users(self.basic)))
        self.assertFalse(any("side chain" in e.text for e in users(self.basic)))

    def test_tools_and_permission_marker(self):
        tools = [t for e in self.basic.events if e.kind == "assistant" for t in e.tools]
        self.assertEqual(tools[0], ("Edit", "/tmp/x/app.py"))
        self.assertEqual(tools[1][0], "Bash")
        self.assertGreater(len(tools[1][1]), 200)
        self.assertLessEqual(len(tools[1][1]), 4000)
        errs = [e for e in self.basic.events if e.kind == "tool_result" and e.is_error]
        self.assertEqual(len(errs), 4)
        # Three refusals in Claude Code's words; the OS's Permission denied is not one
        self.assertEqual(len([e for e in self.basic.events if e.marker == "permission"]), 3)

    def test_events_time_ordered_and_utc(self):
        ts = [e.ts for e in self.basic.events]
        self.assertEqual(ts, sorted(ts))
        self.assertIsNotNone(ts[0].tzinfo)

    def test_machine_texts_dropped(self):
        t = [e.text for e in users(self.basic)]
        for bad in ("side-sessions", "agent-message", "artifact-view", "bash-", "SYSTEM NOTIFICATION"):
            self.assertFalse(any(bad in x for x in t), bad)

    def test_ide_and_authored_by_others_tags_stripped_text_kept(self):
        t = [e.text for e in users(self.basic)]
        self.assertIn("A message with a tag", t)
        self.assertIn("Another message", t)

    def test_pasted_content_kept(self):
        t = [e.text for e in users(self.basic)]
        self.assertTrue(any("A message with a paste" in x and "pasted_content" in x for x in t))

    def test_scheduled_slash_command_is_not_a_human_turn(self):
        t = [e.text for e in users(self.basic)]
        self.assertNotIn(("self", "/auto"), [(e.sender, e.text) for e in users(self.basic)])
        self.assertIn("/hand x", t)

    def test_queued_command_human_counted_once(self):
        t = [e.text for e in users(self.coord)]
        self.assertEqual(t.count("a queued message as a string"), 1)
        self.assertEqual(t.count("a queued message as blocks"), 1)
        self.assertEqual(t.count("a message on a normal row"), 1)
        self.assertNotIn("sample sent by a peer", t)
        self.assertFalse(any("task-notification" in x for x in t))

    def test_rate_limit_from_api_error_message(self):
        self.assertEqual(len([e for e in self.basic.events if e.marker == "rate_limit"]), 1)
        a = [e for e in self.basic.events if e.kind == "assistant"]
        self.assertEqual(len([e for e in a if e.message_id in ("m1", "m2")]), 3)  # two rows of m1, and m2
        self.assertFalse(any(e.message_id in ("e1", "e2") for e in a))


    def test_turn_origin_on_text_rows(self):
        got = {e.text: e.sender for e in users(self.basic)}
        self.assertEqual(got["sample scheduled text"], "scheduled")
        self.assertEqual(got["/auto"], "scheduled")
        self.assertEqual(got["sample text typed by a person"], "self")
        self.assertNotIn("sample text sent by the SDK", got)
        self.assertNotIn("sample text from a notification", got)
        # Text from Claude is kept whatever its turnOrigin is
        self.assertEqual(got["Background (from the session that started this one): sample"], "claude")


    def test_qc_and_queue_op_paired_beyond_120_seconds(self):
        t = [e.text for e in users(self.coord)]
        self.assertEqual(t.count("a pair far apart"), 1)
        self.assertEqual(t.count("one more pair"), 1)

    def test_same_short_text_typed_twice_counts_twice(self):
        t = [e.text for e in users(self.coord)]
        self.assertEqual(t.count("short reply"), 2)

    def test_command_tag_only_at_start(self):
        t = [e.text for e in users(self.basic)]
        self.assertIn("A message that mentions <command-name>/x</command-name> in the middle", t)

    def test_local_command_stdout_only_at_start(self):
        t = [e.text for e in users(self.basic)]
        self.assertIn("A message with <local-command-stdout> in the middle", t)
        self.assertFalse(any("sample output" in x for x in t))

    def test_meta_scheduled_kept(self):
        got = {e.text: e.sender for e in users(self.basic)}
        self.assertEqual(got["sample scheduled text marked as meta"], "scheduled")
        self.assertNotIn("sample text of a meta row", got)


    def _results(self):
        return [e for e in self.basic.events if e.kind == "tool_result"]

    def test_ask_user_question_answers_in_tool_result_text(self):
        texts = [e.text for e in self._results() if e.text]
        self.assertEqual(texts[0], "Sample question one? → sample answer one / Sample question two? → red, blue")
        self.assertEqual(len(texts[1]), 500)
        self.assertEqual(len(texts), 2)  # refused ones and results of other tools are empty
        self.assertFalse(any("sample result body" in x for x in texts))

    def test_long_question_keeps_the_answer(self):
        q = "架" * 700  # ja-sample
        text = transcript._answers_text({"questions": [{"question": q}], "answers": {q: "sample answer"}})
        self.assertEqual(text, "架" * 80 + " → sample answer")  # ja-sample

    def test_ask_user_question_not_a_user_turn(self):
        self.assertFalse(any("answer one" in e.text for e in users(self.basic)))

    def test_powershell_brief(self):
        tools = [t for e in self.basic.events if e.kind == "assistant" for t in e.tools]
        self.assertIn(("PowerShell", "Get-Item sample"), tools)

    def test_os_permission_denied_has_no_marker(self):
        n = len([e for e in self.basic.events if e.kind == "tool_result" and e.is_error])
        self.assertEqual(n, 4)
        marks = [e.ts.strftime("%H:%M:%S") for e in self.basic.events if e.marker == "permission"]
        self.assertNotIn("06:00:08", marks)  # the OS's Permission denied
        self.assertIn("06:00:05", marks)  # the user refused
        self.assertEqual(len(marks), 3)


if __name__ == "__main__":
    unittest.main()
