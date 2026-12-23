from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiur import materials, transcript
from aiur.transcript import Event, Session

JST = timezone(timedelta(hours=9))
T0 = datetime(2026, 12, 15, 1, 0, tzinfo=timezone.utc)


def user(text, sender="self", minute=0):
    return Event("user", T0 + timedelta(minutes=minute), sender=sender, text=text)


def said(text="", *tools):
    return Event("assistant", T0, text=text, tools=list(tools))


def session(*events):
    return Session(session_id="s", path=Path("s.jsonl"), events=list(events))


def facts_of(*events):
    return materials.turn_facts(session(*events))


def digest_of(events, **kwargs):
    s = session(*events)
    return materials.digest(s, materials.turn_facts(s), JST, **kwargs)


def edit(path):
    return ("Edit", path)


def bash(command):
    return ("Bash", command)


class TurnFactsTest(unittest.TestCase):
    def test_checked_after_last_edit_false_when_no_test_after_edit(self):
        f = facts_of(user("Fix it"), said("", bash("pytest"), edit("a.py")))
        self.assertIs(f[0].checked_after_last_edit, False)

    def test_checked_after_last_edit_true_with_git_status(self):
        f = facts_of(user("Fix it"), said("", edit("a.py")), said("", bash("git status")))
        self.assertIs(f[0].checked_after_last_edit, True)

    def test_check_command_is_matched_as_a_word(self):
        for command, expected in (("npm test", True), ("npm run test:unit", True),
                                  ("go test ./...", True), ("python3 -m unittest", True),
                                  ("cat test_x.py", False), ("ls tests", False),
                                  ("docker pull a:latest", False)):
            f = facts_of(user("Fix it"), said("", edit("a.py")), said("", bash(command)))
            self.assertIs(f[0].checked_after_last_edit, expected, command)

    def test_checked_after_last_edit_none_without_edit(self):
        f = facts_of(user("Look"), said("", bash("pytest")))
        self.assertIsNone(f[0].checked_after_last_edit)

    def test_range_ends_at_next_user_turn(self):
        f = facts_of(user("Fix it"), said("", edit("a.py")),
                     user("Try it"), said("", bash("pytest")))
        self.assertEqual([(x.turn, x.checked_after_last_edit) for x in f], [(0, False), (1, None)])

    def test_check_in_a_later_turn_is_carried(self):
        f = facts_of(user("Fix it"), said("", edit("a.py")),
                     user("Well?"), said("", bash("ls")),
                     user("scheduled", sender="scheduled"), said("", bash("pytest")),
                     user("Try it"), said("", bash("pytest")),
                     user("Again"), said("", bash("pytest")))
        self.assertEqual([x.checked_previous_edit for x in f], [False, False, False, True, False])
        self.assertIs(f[0].checked_after_last_edit, False)

    def test_writes_by_command_count_as_edits(self):
        for command in (
                "sed -i 's/a/b/' src/a.py", "cd x && sed -Ei.bak s/a/b/ a.py",
                "grep -l a . | xargs perl -pi -e 's/a/b/'", "cat > a.py <<'EOF'\nx\nEOF",
                "cat <<EOF >> notes.md\nx\nEOF", "echo x > a.txt", "printf '%s' x | tee -a a.conf",
                "python3 - <<'EOF' > out.json\nprint(1)\nEOF"):
            f = facts_of(user("Fix it"), said("", bash(command)))
            self.assertIs(f[0].wrote_by_command, True, command)
            self.assertIs(f[0].checked_after_last_edit, False, command)

    def test_commands_that_do_not_write_project_files(self):
        for command in (
                "sed -n 1p a.py", "grep 'sed -i' a.py", "cat a.py 2>/dev/null", "echo x >&2",
                "echo x > /dev/null", "cat > /tmp/a.py <<'EOF'\nx\nEOF",
                'S=/tmp/c/scratchpad; cat > $S/a.py <<EOF\nx\nEOF', "cd /tmp/w && echo 1 > a",
                'f=$(mktemp); echo 1 > "$f"', "pytest | tee /tmp/log", "echo 'a > b'",
                "git commit -F - <<'EOF'\nfixed sed -i\ncat > x\nEOF", "ls # sed -i a"):
            f = facts_of(user("Look"), said("", bash(command)))
            self.assertIs(f[0].wrote_by_command, False, command)

    def test_order_of_write_and_check_in_one_command(self):
        for command, expected in (
                ("sed -i s/a/b/ a.py && pytest", True), ("pytest; sed -i s/a/b/ a.py", False),
                ("cat > a.py <<'EOF'\ndef test(): pass\nEOF", False),
                ("cat > a.py <<'EOF'\nx\nEOF\npytest", True)):
            f = facts_of(user("Fix it"), said("", bash(command)))
            self.assertIs(f[0].checked_after_last_edit, expected, command)

    def test_powershell_is_treated_like_bash(self):
        f = facts_of(user("Fix it"), said(
            "", ("PowerShell", "'x' | Set-Content a.ps1"), ("PowerShell", "git commit -m a")),
            user("Try it"), said("", ("PowerShell", "npm test")),
            user("Temporary"), said("", ("PowerShell", "'x' | Out-File $env:TEMP\\a.txt")))
        self.assertEqual((f[0].wrote_by_command, f[0].committed), (True, True))
        self.assertIs(f[1].checked_previous_edit, True)
        self.assertIs(f[2].wrote_by_command, False)

    def test_more_check_commands(self):
        for command, expected in (
                ("npx vitest run", True), ("node_modules/.bin/jest", True), ("make tests", True),
                ("./test.sh", True), ("bash scripts/run-tests.sh", True), ("go test -v ./...", True),
                ("test -f a.py", False), ("cd x && test -d y || mkdir y", False),
                ('if test "$a" = b; then :; fi', False), ("cat jest.config.js", False)):
            f = facts_of(user("Fix it"), said("", edit("a.py")), said("", bash(command)))
            self.assertIs(f[0].checked_after_last_edit, expected, command)

    def test_builtin_commands_are_not_skill_calls(self):
        for text in ("/compact", "/clear", "/model opus", "/effort high"):
            self.assertIs(facts_of(user(text))[0].refs["slash"], False, text)
        self.assertIs(facts_of(user("/code-review high"))[0].refs["slash"], True)

    def test_interrupted(self):
        f = facts_of(user("Fix it"), Event("marker", T0, marker="interrupt"), user("Next"))
        self.assertEqual([x.interrupted for x in f], [True, False])

    def test_changed_kinds(self):
        f = facts_of(user("Fix it"), said(
            "", edit("/r/src/a.py"), ("Write", "/r/.claude/skills/x/SKILL.md"),
            ("Write", "/r/docs/a.md"), ("MultiEdit", "C:\\r\\.claude\\settings.json"),
            ("Write", "note.TXT"), ("Read", "/r/b.py")))
        self.assertEqual(f[0].changed_kinds, ["code", "claude_config", "doc"])

    def test_gh_artifact_commit_pr_merge(self):
        f = facts_of(
            user("Ship it"),
            said("", bash("cd x && git commit -m a"), bash("gh pr create --fill"),
                 bash("gh pr merge 3 --squash"), ("mcp__claude-artifacts__publish_files", "")),
            user("Look"), said("", bash("git merge-base HEAD main; echo high"), ("Artifact", "")),
            user("Next"), said("", bash("git log --grep commit")))
        self.assertEqual(
            [(x.gh_ops, x.committed, x.pr_created, x.merged, x.published_artifact) for x in f],
            [(True, True, True, True, True), (False, False, False, False, True),
             (False, False, False, False, False)])

    def test_refs_counts_issue_and_slash(self):
        f = facts_of(user("/review #12 と https://github.com/o/r/issues/34 、docs/a.mdと"  # ja-sample
                          "src/b.py を見て。12/15 と and/or は数えない"))  # ja-sample
        self.assertEqual(f[0].refs, {"paths": 2, "issues": 2, "slash": True})

    def test_refs_leading_path_is_not_slash(self):
        f = facts_of(user("/home/alice/b.py needs a fix"))
        self.assertEqual(f[0].refs, {"paths": 1, "issues": 0, "slash": False})


class DigestTest(unittest.TestCase):
    def test_every_signal(self):
        f = materials.TurnFacts(
            turn=0, sender="self", changed_kinds=["code", "claude_config", "doc"], gh_ops=True,
            published_artifact=True, refs={"paths": 2, "issues": 3, "slash": True},
            checked_after_last_edit=True, committed=True, pr_created=True, merged=True,
            wrote_by_command=True, checked_previous_edit=True, interrupted=True)
        self.assertEqual(
            materials._facts_line(f),
            "signals: changed=code,claude_config,doc checked_after_edit=yes wrote_by_command "
            "checked_previous_edit=yes commit pr_created merged gh artifact_published "
            "interrupted paths=2 issues=3 skill_called")

    def test_no_signals(self):
        self.assertTrue(digest_of([user("look")]).endswith("\nsignals: none"))

    def test_digest_headings_and_body(self):
        d = digest_of([
            user("Fix it"), said("Fixed it", edit("a.py"), bash("git status")),
            user("Do this", sender="claude", minute=1), user("Stop", sender="hook", minute=2),
            user("scheduled text", sender="scheduled", minute=3), said("scheduled reply", bash("ls")),
        ])
        for heading in ("[U0 self 12/15 10:00]", "[U1 claude 12/15 10:01]",
                        "[U2 hook 12/15 10:02]", "[U3 scheduled 12/15 10:03]"):
            self.assertIn(heading, d)
        self.assertIn("Fix it", d)
        self.assertIn("reply: Fixed it", d)
        self.assertIn("tools: Edit×1 Bash×1", d)
        self.assertNotIn("git status", d)
        self.assertIn("signals: changed=code checked_after_edit=yes", d)
        self.assertTrue(d.endswith("[U3 scheduled 12/15 10:03]"))

    def test_digest_caps_each_item(self):
        d = digest_of([user("q" * 3000), said("z" * 3000, bash("j" * 200))])
        self.assertEqual(d.count("q"), 1499)
        self.assertEqual(d.count("z"), 299)
        self.assertEqual(d.count("j"), 0)

    def test_digest_respects_limit_and_keeps_headings(self):
        events = []
        for i in range(100):
            events += [user("q" * 1000), said("z" * 1000, bash("pytest " + "x" * 150))]
        d = digest_of(events)
        self.assertLessEqual(len(d), 40_000)
        for i in range(100):
            self.assertIn("[U%d self " % i, d)
        self.assertEqual(d.count("signals: "), 100)
        self.assertNotIn("omitted", d)

    def test_digest_shrinks_replies_before_user_text(self):
        d = digest_of([user("q" * 1500), said("z" * 600)] * 3, limit=5000)
        self.assertEqual(d.count("q"), 1500 * 3)
        self.assertGreater(d.count("z"), 0)
        self.assertLess(d.count("z"), 299 * 3)

    def test_digest_omits_tool_result_bodies(self):
        rows = [
            {"type": "user", "timestamp": "2026-12-15T01:00:00Z", "message": {"content": "Look"}},
            {"type": "assistant", "timestamp": "2026-12-15T01:00:01Z", "message": {"content": [
                {"type": "tool_use", "name": "Bash", "input": {"command": "cat f"}}]}},
            {"type": "user", "timestamp": "2026-12-15T01:00:02Z", "message": {"content": [
                {"type": "tool_result", "content": "SECRET-BODY"}]}},
        ]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "s.jsonl"
            path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            s = transcript.load(path)
        out = materials.digest(s, materials.turn_facts(s), JST)
        self.assertIn("Bash×1", out)
        self.assertNotIn("SECRET-BODY", out)

    def test_digest_shows_choices_in_order_and_keeps_them_longer(self):
        def answer(text):
            return Event("tool_result", T0, text=text)

        events = [user("Fix it"), said("b" * 300, ("AskUserQuestion", "")),
                  answer("Which one → " + "p" * 600), answer(""), said("a" * 300)]
        d = digest_of(events)
        lines = d.split("\n")
        self.assertEqual([x.split(":")[0] for x in lines[2:5]], ["reply", "choice", "reply"])
        self.assertEqual(len(lines[3]), len("choice: ") + 500)
        self.assertEqual(d.count("choice: "), 1)
        small = digest_of(events, limit=450)
        self.assertIn("choice: ", small)
        self.assertNotIn("reply: ", small)

    def test_digest_new_facts_labels(self):
        d = digest_of([
            user("Fix it"), said("", bash("sed -i s/a/b/ a.py")),
            Event("marker", T0, marker="interrupt"),
            user("Try it"), said("", bash("pytest"))])
        self.assertIn("signals: checked_after_edit=no wrote_by_command interrupted", d)
        self.assertIn("checked_previous_edit=yes", d)

    def test_digest_within_limit_with_5000_turns(self):
        d = digest_of([user("q" * 100)] * 5000)
        self.assertLessEqual(len(d), 40_000)
        self.assertGreater(len(d), 38_000)
        self.assertIn("[U0 ", d)
        self.assertIn("[U4999 ", d)
        self.assertRegex(d, r"\n\[…U\d+–U\d+ omitted…\]\n")


class MemoryEditTest(unittest.TestCase):
    def test_memory_edit_needs_no_check(self):
        f = facts_of(user("x"), said("", edit("/home/alice/.claude/projects/-p/memory/a.md")))[0]
        self.assertIsNone(f.checked_after_last_edit)
        self.assertEqual(f.changed_kinds, ["claude_config"])

    def test_memory_written_by_command_is_not_an_edit(self):
        base = "/home/alice/.claude/projects/-p/memory"
        for command in ("cat > %s/a.md <<EOF\nx\nEOF" % base,
                        "M=%s; echo x >> $M/a.md" % base,
                        "cd %s && echo x > a.md" % base):
            f = facts_of(user("x"), said("", ("Bash", command)))[0]
            self.assertFalse(f.wrote_by_command, command)
            self.assertIsNone(f.checked_after_last_edit, command)

    def test_check_word_in_quotes_is_not_a_check(self):
        for command, expected in (('git commit -m "test: sample text"', False),
                                  ('gh pr create --body "pytest passed"', False),
                                  ('bash -c "cd a && pytest"', True),
                                  ("python3 -m pytest", True)):
            f = facts_of(user("x"), said("", edit("a.py"), ("Bash", command)))[0]
            self.assertEqual(f.checked_after_last_edit, expected, command)

    def test_hook_after_scheduled_does_not_touch_own_edits(self):
        facts = facts_of(user("x"), said("", edit("a.py")), user("scheduled", "scheduled"),
                         user("hook", "hook"), said("", ("Bash", "pytest")),
                         user("y"), said("", ("Bash", "pytest")))
        self.assertEqual([f.checked_previous_edit for f in facts], [False, False, False, True])


if __name__ == "__main__":
    unittest.main()
