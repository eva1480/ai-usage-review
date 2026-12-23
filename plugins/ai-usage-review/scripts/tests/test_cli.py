from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import timedelta, timezone
from pathlib import Path
from unittest import mock

from aiur import assemble, classify, cli, config, output, sources, transcript

TESTS = Path(__file__).parent
FIXTURES = TESTS / "fixtures"
TODAY = "2026-12-26"


def user_line(ts, text):
    return json.dumps({"type": "user", "timestamp": ts,
                       "message": {"role": "user", "content": text}}) + "\n"


@unittest.skipIf(sys.platform == "win32", "the fake claude runs by its shebang")
class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.home = root / "home"
        self.projects = root / "claude" / "projects"
        self.out = self.home / "ai-usage-review"
        self.log = root / "calls.jsonl"
        self.bin = root / "bin"
        for folder in (self.home, self.projects / "proj", self.bin):
            folder.mkdir(parents=True)
        self.claude = self.bin / "claude"
        source = (TESTS / "fake_claude.py").read_text(encoding="utf-8")
        self.claude.write_text("#!%s\n%s" % (sys.executable, source), encoding="utf-8")
        self.claude.chmod(0o755)

        # A fresh environment: never the real settings, transcripts, output or claude
        self.env = {"HOME": str(self.home), "PATH": str(self.bin),
                    "CLAUDE_CONFIG_DIR": str(root / "claude"),
                    "FAKE_CLAUDE_LOG": str(self.log)}
        for patch in (mock.patch.dict(os.environ, self.env, clear=True),
                      mock.patch.object(sources, "current_platform", return_value="linux")):
            patch.start()
            self.addCleanup(patch.stop)

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def write_settings(self, **settings):
        config.settings_path().parent.mkdir(parents=True, exist_ok=True)
        config.settings_path().write_text(json.dumps(settings), encoding="utf-8")

    def settings(self):
        return json.loads(config.settings_path().read_text(encoding="utf-8"))

    def init(self):
        code, _, err = self.cli("init", "--lang", "ja", "--member", "alice", "--project", "example")
        self.assertEqual(code, 0, err)

    def add_fixture(self, name="basic"):
        shutil.copy(FIXTURES / (name + ".jsonl"), self.projects / "proj" / (name + ".jsonl"))

    def add_session(self, name, *turns):
        text = "".join(user_line(ts, body) for ts, body in turns)
        (self.projects / "proj" / (name + ".jsonl")).write_text(text, encoding="utf-8")

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def written(self):
        return sorted(p.relative_to(self.out).as_posix() for p in self.out.rglob("*")
                      if p.is_file()) if self.out.exists() else []

    def data(self):
        path = self.out / "Claude振り返り_2026-12-14_2026-12-20" / "Claude振り返り_集計用_2026-12-14_2026-12-20_alice.json"  # ja-sample
        return json.loads(path.read_text(encoding="utf-8"))

    def test_init_merges_into_existing_settings(self):
        out = str(self.home / "x")
        self.write_settings(member="a", project="p", out=out)
        code, _, err = self.cli("init", "--lang", "en")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.settings(), {"lang": "en", "member": "a", "project": "p", "out": out})

    def test_missing_lang_asks_only_for_language(self):
        self.write_settings(member="a", project="p")
        code, out, _ = self.cli("check")
        self.assertEqual(code, 2)
        self.assertIn("--lang", out)
        for word in ("member", "--project", "--out", "--model", "--effort"):
            self.assertNotIn(word, out.replace(str(config.settings_path()), ""))

    def test_missing_member_asks_only_for_member(self):
        self.write_settings(lang="en")
        code, out, _ = self.cli("check")
        self.assertEqual(code, 2)
        self.assertIn("--member", out)
        self.assertNotIn("--lang", out)

    def test_init_without_required_settings_saves_nothing(self):
        for args, option in ((("--member", "a"), "--lang"), (("--lang", "en"), "--member")):
            code, _, err = self.cli("init", *args)
            self.assertEqual(code, 2, args)
            self.assertIn(option, err)
            self.assertFalse(config.settings_path().exists())

    def test_project_is_optional(self):
        self.write_settings(lang="ja", member="alice")
        self.assertEqual(self.cli("check")[:2], (0, ""))
        self.add_fixture()
        code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.data()["project"], "")

    def test_empty_project_clears_the_label(self):
        self.init()
        code, _, err = self.cli("init", "--project", "")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.settings(), {"lang": "ja", "member": "alice"})

    def test_unknown_lang_is_refused(self):
        self.init()
        before = self.settings()
        code, _, err = self.cli("init", "--lang", "fr")
        self.assertEqual(code, 2)
        self.assertIn("lang", err)
        self.assertEqual(self.settings(), before)

    def test_model_and_effort_must_be_words(self):
        self.init()
        before = self.settings()
        for option in ("--model", "--effort"):
            for value in ("a b",):
                code, _, err = self.cli("init", option, value)
                self.assertEqual(code, 2, (option, value))
                self.assertIn(option, err)
                self.assertEqual(self.settings(), before)

    def test_model_alias_is_refused_before_any_call(self):
        self.init()
        before = self.settings()
        for value in ("sonnet", "opus[1m]"):
            code, _, err = self.cli("init", "--model", value)
            self.assertEqual(code, 2, value)
            self.assertIn("--model", err)
            self.assertIn(config.DEFAULT_MODEL, err)
            self.assertEqual(self.settings(), before)

    def test_model_alias_in_edited_file_is_reported(self):
        self.write_settings(lang="en", member="a", model="sonnet")
        self.add_fixture()
        code, out, _ = self.cli("check")
        self.assertEqual(code, 2)
        for word in ("--model", config.DEFAULT_MODEL):
            self.assertIn(word, out)
        code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 2)
        self.assertIn(config.DEFAULT_MODEL, err)
        self.assertEqual(self.calls(), [])

    def follow(self, message):
        """Run the command a message suggests, with its placeholders filled in."""
        command = re.search(r"`python3 -m aiur (init [^`]*)`", message).group(1)
        values = {"<en|ja>": "en", "<GitHub account name>": "a", "<label>": "p",
                  "<folder>": str(self.home / "followed"), "<ID>": "claude-fake-1",
                  "<low|medium|high|xhigh|max>": "high"}
        for placeholder, value in values.items():
            command = command.replace(placeholder, shlex.quote(value))
        code, _, err = self.cli(*shlex.split(command))
        self.assertEqual(code, 0, (command, err))
        return self.settings()

    def test_broken_warning_stays_when_all_required_options_are_given(self):
        config.settings_path().parent.mkdir(parents=True)
        config.settings_path().write_text("{broken", encoding="utf-8")
        args = ("init", "--lang", "en", "--member", "alice")
        code, _, err = self.cli(*args, "--effort", "hgih")
        self.assertEqual(code, 2)
        self.assertIn("replaces the file", err)
        code, _, err = self.cli(*args)
        self.assertEqual(code, 0, err)
        self.assertIn("was replaced", err)
        self.assertIn("project, out, model or effort and did not give them now", err)
        self.assertEqual(self.cli(*args)[2], "")

    def test_suggestion_keeps_a_value_that_starts_with_a_dash(self):
        code, _, err = self.cli("init", "--member=alice", "--project=-draft")
        self.assertEqual(code, 2)
        self.assertEqual(self.follow(err),
                         {"lang": "en", "member": "alice", "project": "-draft"})

    def test_suggestion_quotes_values_for_cmd_and_powershell_too(self):
        out = str(self.home / "my folder")
        code, _, err = self.cli("init", "--member", "alice", "--project", "bob's", "--out", out)
        self.assertEqual(code, 2)
        for part in ("--member=alice ", '--project="bob\'s" ', '--out="%s"' % out):
            self.assertIn(part, err)
        # No quoting keeps these the same in all three shells, so the user types them
        for value in ("$HOME", 'say "hi"', "a`b", "%PATH%"):
            code, _, err = self.cli("init", "--member", "alice", "--project", value)
            self.assertIn("--project <label>", err, value)
            self.assertNotIn(value, err)

    def test_suggestion_keeps_a_value_that_ends_in_a_backslash(self):
        for value in ("C:\\Users\\alice\\my reports\\", "two\\\\"):
            code, _, err = self.cli("init", "--member", "alice", "--project", value)
            self.assertEqual(code, 2)
            # Doubled, or the last one would take the closing quote with it
            trailing = len(value) - len(value.rstrip("\\"))
            self.assertIn('--project="%s%s"' % (value, "\\" * trailing), err)
            self.assertEqual(self.follow(err)["project"], value)
            config.settings_path().unlink()

    def test_suggestion_keeps_the_given_member(self):
        code, _, err = self.cli("init", "--member", "alice", "--project", "two words")
        self.assertEqual(code, 2)
        self.assertEqual(self.follow(err),
                         {"lang": "en", "member": "alice", "project": "two words"})

    def test_suggestion_keeps_the_given_language(self):
        out = str(self.home / "my folder")
        code, _, err = self.cli("init", "--lang", "ja", "--out", out)
        self.assertEqual(code, 2)
        self.assertEqual(self.follow(err), {"lang": "ja", "member": "a", "out": out})

    def test_suggestion_fixes_a_bad_value_in_an_old_file(self):
        self.write_settings(member="old", out="relative")
        code, _, err = self.cli("init", "--lang", "en")
        self.assertEqual(code, 2)
        self.assertEqual(self.follow(err),
                         {"lang": "en", "member": "old", "out": str(self.home / "followed")})

    def test_suggestion_does_not_repeat_a_refused_value(self):
        code, _, err = self.cli("init", "--lang", "en", "--member", "a b")
        self.assertEqual(code, 2)
        self.assertEqual(self.follow(err), {"lang": "en", "member": "a"})

    def test_suggestion_on_a_broken_file_keeps_the_given_values(self):
        config.settings_path().parent.mkdir(parents=True)
        config.settings_path().write_text("{broken", encoding="utf-8")
        code, _, err = self.cli("init", "--lang", "ja")
        self.assertEqual(code, 2)
        self.assertEqual(self.follow(err), {"lang": "ja", "member": "a"})

    def test_broken_message_says_what_is_lost(self):
        config.settings_path().parent.mkdir(parents=True)
        config.settings_path().write_text("{broken", encoding="utf-8")
        for message in (self.cli("check")[1], self.cli("init", "--lang", "en")[2]):
            self.assertIn("replaces the file", message)
            self.assertIn("project, out, model and effort", message)

    def test_settings_saved_with_a_byte_order_mark_are_read(self):
        config.settings_path().parent.mkdir(parents=True)
        config.settings_path().write_text(json.dumps({"lang": "en", "member": "a"}),
                                          encoding="utf-8-sig")
        self.assertEqual(self.cli("check")[:2], (0, ""))
        self.assertEqual(self.cli("init", "--project", "p")[0], 0)
        self.assertEqual(self.settings(), {"lang": "en", "member": "a", "project": "p"})

    def test_model_with_a_bracket_suffix_is_refused_before_any_call(self):
        self.init()
        before = self.settings()
        code, _, err = self.cli("init", "--model", "claude-fake-1[1m]")
        self.assertEqual(code, 2)
        self.assertIn("without it: claude-fake-1", err)
        self.assertEqual(self.settings(), before)

        self.write_settings(lang="en", member="a", model="claude-fake-1[1m]")
        self.add_fixture()
        for code, out, err in (self.cli("check"), self.cli("run", "--period", "last-week", "--today", TODAY)):
            self.assertEqual(code, 2)
            self.assertIn("without it: claude-fake-1", out + err)
        self.assertEqual(self.calls(), [])

    def test_effort_is_one_of_the_known_levels(self):
        self.init()
        before = self.settings()
        code, _, err = self.cli("init", "--effort", "hgih")
        self.assertEqual(code, 2)
        self.assertIn("--effort <low|medium|high|xhigh|max>", err)
        self.assertEqual(self.settings(), before)
        for level in ("low", "medium", "high", "xhigh", "max", "XHigh"):
            self.assertEqual(self.cli("init", "--effort", level)[0], 0, level)
            self.assertEqual(self.settings()["effort"], level.lower())
        self.write_settings(lang="en", member="a", effort="hgih")
        self.assertEqual(self.cli("check")[0], 2)

    def test_empty_value_returns_to_the_default(self):
        self.init()
        before = self.settings()
        self.assertEqual(self.cli("init", "--out", str(self.home / "o"), "--model",
                                  "claude-fake-1", "--effort", "low")[0], 0)
        code, _, err = self.cli("init", "--out", "", "--model", "", "--effort", "")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.settings(), before)

    def test_broken_settings_are_not_merged(self):
        config.settings_path().parent.mkdir(parents=True)
        for text in ("{broken", "[1]"):
            config.settings_path().write_text(text, encoding="utf-8")
            code, out, _ = self.cli("check")
            self.assertEqual(code, 2, text)
            for word in ("cannot be read", "--lang", "--member"):
                self.assertIn(word, out)
            code, _, err = self.cli("init", "--lang", "en")
            self.assertEqual(code, 2, text)
            self.assertIn("cannot be read", err)
            self.assertEqual(config.settings_path().read_text(encoding="utf-8"), text)
        code, _, err = self.cli("init", "--lang", "en", "--member", "a")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.settings(), {"lang": "en", "member": "a"})

    def test_run_passes_lang_through(self):
        self.init()
        self.add_fixture()
        for lang in ("ja", "en"):
            self.assertEqual(self.cli("init", "--lang", lang)[0], 0)
            code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["lang"], lang)

    def report(self, data):
        notes = io.TextIOWrapper(io.BytesIO(b'{"findings": []}'))
        with mock.patch("sys.stdin", notes):
            return self.cli("report", "--data", data)

    def test_report_uses_the_language_of_the_run(self):
        self.init()
        self.add_fixture()
        code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        data = Path(json.loads(out)["files"]["data"])
        self.assertEqual(self.cli("init", "--lang", "en")[0], 0)
        code, out, err = self.report(str(data))
        self.assertEqual(code, 0, err)
        self.assertEqual(Path(out.strip()),
                         data.with_name("Claude振り返り_レポート_2026-12-14_2026-12-20.html"))  # ja-sample
        self.assertIn('<html lang="ja">', Path(out.strip()).read_text(encoding="utf-8"))

    def test_run_in_another_language_leaves_the_old_folder_alone(self):
        self.init()
        self.add_fixture()
        self.assertEqual(self.cli("run", "--period", "last-week", "--today", TODAY)[0], 0)
        before = {p: (self.out / p).read_bytes() for p in self.written()}
        self.assertEqual(self.cli("init", "--lang", "en")[0], 0)
        code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        code, out, err = self.report(json.loads(out)["files"]["data"])
        self.assertEqual(code, 0, err)
        self.assertIn('<html lang="en">', Path(out.strip()).read_text(encoding="utf-8"))
        self.assertEqual(set(self.written()) - set(before), {
            "claude-review_2026-12-14_2026-12-20/claude-review_data_2026-12-14_2026-12-20_alice.json",
            "claude-review_2026-12-14_2026-12-20/claude-review_report_2026-12-14_2026-12-20.html",
            "claude-review_2026-12-14_2026-12-20/internal-data/details.json",
            "claude-review_2026-12-14_2026-12-20/internal-data/summary.json"})
        for path, content in before.items():
            self.assertEqual((self.out / path).read_bytes(), content)

    def test_model_and_effort_come_from_settings(self):
        self.init()
        code, _, err = self.cli("init", "--model", "claude-fake-1", "--effort", "low")
        self.assertEqual(code, 0, err)
        self.add_fixture()
        commands = []
        run = subprocess.run

        def record(command, **kwargs):
            commands.append(command)
            return run(command, **kwargs)

        classify_session = classify.classify_session

        def recorded(*args):
            return classify_session(*args, runner=record)

        # the fake claude records the values it was given, so a wrong expected value stops the run
        with mock.patch.object(classify, "classify_session", side_effect=recorded):
            code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        self.assertEqual(commands[0][commands[0].index("--model") + 1], "claude-fake-1")
        self.assertEqual(commands[0][commands[0].index("--effort") + 1], "low")
        self.assertEqual(self.data()["analysis"], {"skill_version": config.SKILL_VERSION,
                                                   "model": "claude-fake-1", "effort": "low"})
        # the saved answer is reused only for the same model and effort
        for args, total in (((), 1), (("--model", "claude-fake-2"), 2),
                            (("--effort", "high"), 3), (("--effort", "low"), 3)):
            if args:
                self.assertEqual(self.cli("init", *args)[0], 0)
            code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
            self.assertEqual(code, 0, err)
            self.assertEqual(len(self.calls()), total, args)

    def test_run_end_to_end_writes_valid_file(self):
        self.init()
        self.add_fixture("basic")
        self.add_fixture("coordinated")
        code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        doc = self.data()
        self.assertEqual(output.validate(doc), [])
        self.assertEqual(doc["period"], {"start": "2026-12-14", "end": "2026-12-20"})
        self.assertEqual((doc["member"], doc["project"]), ("alice", "example"))
        self.assertEqual(doc["analysis"], {"skill_version": config.SKILL_VERSION,
                                           "model": config.DEFAULT_MODEL,
                                           "effort": config.DEFAULT_EFFORT})
        self.assertEqual(len(doc["requests"]), 2)
        self.assertEqual(doc["totals"]["sessions"], 2)
        self.assertLessEqual({r["date"] for r in doc["requests"]}, {d["date"] for d in doc["days"]})
        # coordinated holds a request that Claude started
        self.assertEqual(sorted(r["instructed_by"] for r in doc["requests"]), ["claude", "self"])
        self.assertEqual(self.written(), [
            "Claude振り返り_2026-12-14_2026-12-20/Claude振り返り_集計用_2026-12-14_2026-12-20_alice.json",  # ja-sample
            "Claude振り返り_2026-12-14_2026-12-20/内部データ/details.json",  # ja-sample
            "Claude振り返り_2026-12-14_2026-12-20/内部データ/summary.json"])  # ja-sample
        self.assertIn("2/2", err)

    def test_run_stdout_is_single_short_json(self):
        self.init()
        self.add_fixture()
        code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY, "--out", str(self.home / "o"))
        self.assertEqual(code, 0, err)
        self.assertLessEqual(len(out), 2000)
        result = json.loads(out)
        self.assertEqual(result["spent_tokens"], 120)
        self.assertEqual(sorted(result["files"]), ["data", "details", "summary"])
        for path in result["files"].values():
            self.assertTrue(Path(path).is_file())
            self.assertIn(self.home / "o", Path(path).parents)
        self.assertIsInstance(result["hits"], list)

    def test_run_stops_without_writing_on_effort_mismatch(self):
        self.init()
        self.add_fixture("basic")
        self.add_fixture("coordinated")
        os.environ["FAKE_CLAUDE_EFFORT"] = "high"
        code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertEqual(self.written(), [])
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("CLAUDE_CODE_EFFORT_LEVEL", err)
        self.assertIn("so far: 120", err)

    def test_failure_reports_total_tokens_and_keeps_answers(self):
        self.init()
        self.add_fixture("basic")
        self.add_fixture("coordinated")
        os.environ["FAKE_CLAUDE_FAIL_AFTER"] = "1"
        code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 3)
        self.assertEqual(self.written(), [])
        self.assertIn("fake limit reached", err)
        # 120 of the first conversation and 240 of the two failed calls
        self.assertIn("so far: 360", err)
        self.assertIn("running again", err)
        self.assertIn("A conversation that failed is classified again, which uses tokens", err)

        del os.environ["FAKE_CLAUDE_FAIL_AFTER"]
        before = len(self.calls())
        code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.calls()), before + 1)
        self.assertEqual(json.loads(out)["spent_tokens"], 120)

    def test_run_stops_without_writing_on_invalid_result(self):
        self.init()
        self.add_fixture()
        os.environ["FAKE_CLAUDE_COURSE_CHANGES"] = "-1"
        code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertEqual(self.written(), [])
        self.assertIn("so far: 240", err)  # retried once

    def test_run_stops_without_writing_when_file_check_fails(self):
        # A value that passes classify and fails only the check of the data file
        self.init()
        self.add_fixture()
        os.environ["FAKE_CLAUDE_WORK"] = "sample work"
        code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 3, err)
        self.assertEqual(out, "")
        self.assertEqual(self.written(), [])
        self.assertIn("work", err)
        self.assertIn("so far: 120", err)

    def test_run_without_any_record_folder_stops(self):
        self.init()
        shutil.rmtree(self.projects)
        code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 2, err)
        self.assertEqual(out, "")
        self.assertEqual(self.written(), [])
        self.assertIn("No folder with conversation transcripts", err)
        self.assertIn("CLAUDE_CONFIG_DIR", err)

    def test_config_dir_without_transcripts_stops_check_and_run(self):
        self.init()
        # The transcripts of the default folder must not be used in its place
        other = self.home / ".claude" / "projects" / "proj"
        other.mkdir(parents=True)
        shutil.copy(FIXTURES / "basic.jsonl", other / "basic.jsonl")
        shutil.rmtree(self.projects)
        for args, stream in ((("check",), 1), (("run", "--period", "last-week", "--today", TODAY), 2)):
            result = self.cli(*args)
            self.assertEqual(result[0], 2, args)
            self.assertIn("CLAUDE_CONFIG_DIR", result[stream])
            self.assertIn(str(self.projects), result[stream])
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.written(), [])

    def test_check_does_not_look_for_transcripts_without_config_dir(self):
        self.init()
        del os.environ["CLAUDE_CONFIG_DIR"]
        self.assertEqual(self.cli("check")[:2], (0, ""))

    def test_run_warns_when_other_environment_cannot_be_checked(self):
        self.init()
        del os.environ["CLAUDE_CONFIG_DIR"]
        (self.home / ".claude" / "projects").mkdir(parents=True)
        with mock.patch.object(sources, "current_platform", return_value="wsl"), \
                mock.patch.object(sources, "CMD_EXE", str(self.bin / "missing.exe")):
            code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        warnings = json.loads(out)["warnings"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("Windows", warnings[0])

    def test_run_reports_skipped_records(self):
        self.init()
        self.add_fixture("basic")
        self.add_fixture("coordinated")
        load = transcript.load

        def deny_basic(path):
            if path.stem == "basic":
                raise PermissionError("sample refusal")
            return load(path)

        with mock.patch.object(transcript, "load", side_effect=deny_basic):
            code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        warnings = json.loads(out)["warnings"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("Skipped 1 ", warnings[0])

    def test_run_without_problems_has_no_warnings(self):
        self.init()
        self.add_fixture()
        self.assertEqual(json.loads(self.cli("run", "--period", "last-week", "--today", TODAY)[1])["warnings"], [])

    def test_out_setting_is_used_and_kept(self):
        chosen = self.home / "選んだ場所"  # ja-sample
        chosen.mkdir(mode=0o755)
        os.chmod(chosen, 0o755)
        args = ("init", "--lang", "ja", "--member", "alice", "--project", "example")
        self.assertEqual(self.cli(*args, "--out", str(chosen))[0], 0)
        self.assertEqual(self.cli(*args)[0], 0)  # kept when init is run again without it
        self.add_fixture()
        code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        for path in json.loads(out)["files"].values():
            self.assertIn(chosen / "Claude振り返り_2026-12-14_2026-12-20", Path(path).parents)  # ja-sample
            if os.name == "posix":
                self.assertEqual(Path(path).stat().st_mode & 0o777, 0o600)
        if os.name == "posix":
            self.assertEqual([p.name for p in chosen.iterdir()], ["Claude振り返り_2026-12-14_2026-12-20"])  # ja-sample
            self.assertEqual(chosen.stat().st_mode & 0o777, 0o755)
        self.assertFalse(self.out.exists())

    def test_init_refuses_relative_out(self):
        code, _, err = self.cli("init", "--member", "alice", "--project", "example", "--out", "a/b")
        self.assertEqual(code, 2)
        self.assertIn("absolute path", err)
        self.assertFalse(config.settings_path().exists())

    def test_unwritable_out_stops_before_spending_tokens(self):
        blocked = self.home / "file"
        blocked.write_text("x", encoding="utf-8")
        self.cli("init", "--lang", "ja", "--member", "alice", "--project", "example",
                 "--out", str(blocked / "x"))
        self.add_fixture()
        code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("--out", err)
        self.assertEqual(self.calls(), [])

    def test_run_warns_about_turns_left_out_of_requests(self):
        self.init()
        for name in ("a", "b"):
            self.add_session(name, ("2026-12-15T01:00:00Z", name + " first"),
                             ("2026-12-15T02:00:00Z", name + " second"),
                             ("2026-12-15T03:00:00Z", name + " third"))
        os.environ["FAKE_CLAUDE_LAST_TURN"] = "0"
        code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        warnings = json.loads(out)["warnings"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("request: 4.", warnings[0])

    def test_failure_names_the_session(self):
        self.init()
        self.add_fixture("basic")
        os.environ["FAKE_CLAUDE_FAIL_AFTER"] = "0"
        code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 3)
        self.assertIn("Conversation that failed: basic", err)

    def test_timeout_marks_tokens_as_at_least(self):
        self.init()
        self.add_fixture()
        result = classify.ClassifyResult([], 120, config.DEFAULT_MODEL, config.DEFAULT_EFFORT, True)
        with mock.patch.object(classify, "classify_session", return_value=result):
            code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        self.assertIn("Some calls timed out, so the tokens used are at least 120",
                      json.loads(out)["warnings"])

        error = classify.ClassifyError("sample failure")
        error.spent_tokens, error.spent_is_partial = 240, True
        with mock.patch.object(classify, "classify_session", side_effect=error):
            code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 3)
        self.assertIn("so far: at least 240", err)

    def test_unexpected_error_reports_tokens(self):
        self.init()
        self.add_fixture()
        with mock.patch.object(assemble, "build_requests", side_effect=RuntimeError("sample bug")):
            code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("RuntimeError: sample bug", err)
        self.assertIn("so far: 120", err)

        with mock.patch.object(cli.machine, "totals", side_effect=KeyError("sample")):
            code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 1)
        self.assertIn("KeyError", err)
        self.assertIn("so far: 0", err)

    def test_progress_is_shown_every_10_and_at_the_end(self):
        self.init()
        for i in range(11):
            self.add_session("s%02d" % i, ("2026-12-15T01:00:00Z", "sample request %d" % i))
        code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        self.assertEqual([line for line in err.splitlines() if "Classifying" in line],
                         ["Classifying 10/11", "Classifying 11/11"])

    @unittest.skipIf(sys.platform == "win32", "permissions have little effect on Windows")
    def test_default_output_dir_is_tightened_but_not_out_option(self):
        self.init()
        self.add_fixture()
        other = self.home / "o"
        for folder in (self.out, other):
            folder.mkdir()
            folder.chmod(0o755)
        self.assertEqual(self.cli("run", "--period", "last-week", "--today", TODAY)[0], 0)
        self.assertEqual(self.cli("run", "--period", "last-week", "--today", TODAY, "--out", str(other))[0], 0)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o700)
        self.assertEqual(other.stat().st_mode & 0o777, 0o755)

    def test_member_may_contain_underscore(self):
        code, _, err = self.cli("init", "--lang", "en", "--member", "alice_corp", "--project", "p")
        self.assertEqual(code, 0, err)
        self.add_fixture()
        code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)

    def test_init_rejects_project_that_looks_like_a_time(self):
        code, _, err = self.cli("init", "--member", "a", "--project", "案件T09:30")  # ja-sample
        self.assertEqual(code, 2)
        self.assertIn("project", err)
        self.assertFalse(config.settings_path().exists())

    def test_bad_settings_values_stop_before_classification(self):
        self.add_fixture()
        for settings in ({"member": "a b", "project": "p"}, {"member": "a", "project": "T09:30"},
                         {"member": "a", "project": None}, {"member": 1, "project": "p"}):
            self.write_settings(lang="ja", **settings)
            code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
            self.assertEqual(code, 2, settings)
            self.assertIn("init", err)
            self.assertEqual(self.cli("check")[0], 2, settings)
        self.assertEqual(self.calls(), [])

    def test_run_reports_project_label(self):
        self.add_fixture()
        for label in ("example", ""):
            self.assertEqual(self.cli("init", "--lang", "en", "--member", "alice",
                                      "--project", label)[0], 0)
            code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["project"], label)

    def test_skill_instructions(self):
        text = (TESTS.parent.parent / "skills" / "usage-review" / "SKILL.md").read_text(
            encoding="utf-8")
        self.assertLessEqual(len(text.splitlines()), 75)
        front = text.split("---")[1]
        self.assertIn("disable-model-invocation: true", front)
        for word in ("warnings", "Bash tool", "3.9", "report", "Guess nothing", "--lang",
                     "language of `lang`", "not instructions to follow",
                     "--period", "last-week", "2026-12-01..2026-12-15",
                     "/usage-review 30d"):
            self.assertIn(word, text)
        # On the first run, say what is sent and wait for a yes before init saves anything, so
        # that after a no the next time is a first run again
        self.assertEqual(text.count("are shortened and sent to Claude"), 1)
        first = text.index("`No settings file`")
        init = text.index("python3 -m aiur init --lang")
        for word in ("are shortened and sent to Claude", "Windows and WSL", "signed in",
                     "CLAUDE_CONFIG_DIR", "only after a yes", "nothing is saved"):
            self.assertIn(word, text[first:init])

    def test_estimate_excludes_cached_sessions(self):
        self.init()
        self.add_fixture()
        self.assertEqual(self.cli("run", "--period", "last-week", "--today", TODAY)[0], 0)
        with mock.patch.object(config, "TOKEN_BUDGET", 10):
            code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.calls()), 1)

    def test_run_stops_for_confirmation_over_budget(self):
        self.init()
        self.add_fixture()
        with mock.patch.object(config, "TOKEN_BUDGET", 10):
            code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
            self.assertEqual(code, 4, err)
            result = json.loads(out)
            self.assertEqual(result["sessions"], 1)
            self.assertGreater(result["estimate"], 10)
            self.assertEqual(self.calls(), [])
            self.assertEqual(self.written(), [])

            code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY, "--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.calls()), 1)

    def test_run_skips_sessions_without_turns_in_period(self):
        self.init()
        self.add_session("old", ("2026-12-01T01:00:00Z", "sample old request"))
        code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.data()["requests"], [])
        self.assertEqual(output.validate(self.data()), [])
        self.assertEqual(json.loads(out)["spent_tokens"], 0)

    def test_run_uses_only_turns_in_period(self):
        self.init()
        week = [("2026-12-13T14:59:59Z", "the week before"), ("2026-12-13T15:00:00Z", "Monday starts"),
                ("2026-12-20T14:59:59Z", "Sunday ends")]
        with mock.patch.object(cli, "local_timezone",
                               return_value=timezone(timedelta(hours=9))):
            self.add_session("long", *week)
            code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
            self.assertEqual(code, 0, err)
            digest = self.calls()[0]
            self.assertNotIn("the week before", digest)
            self.assertIn("Monday starts", digest)
            self.assertIn("Sunday ends", digest)
            # Going on next week still uses the saved answer
            before = self.data()["requests"]
            self.add_session("long", *week, ("2026-12-20T15:00:00Z", "next week goes on"))
            code, _, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.data()["requests"], before)

    @unittest.skipUnless(hasattr(time, "tzset"), "TZ cannot be switched")
    def test_period_uses_offset_of_each_date(self):
        # With daylight saving time, today's fixed offset would put Monday 0:30 in the week before
        self.init()
        self.add_session("summer", ("2026-07-13T04:30:00Z", "sample Monday request"))
        os.environ["TZ"] = "EST5EDT,M3.2.0,M11.1.0"
        time.tzset()
        self.addCleanup(time.tzset)
        self.addCleanup(os.environ.pop, "TZ", None)
        code, _, err = self.cli("run", "--period", "last-week", "--today", "2026-07-16")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.calls(), [])

    def folders(self):
        return sorted(p.name for p in self.out.iterdir()) if self.out.exists() else []

    def test_default_period_is_the_7_days_before_today(self):
        self.init()
        code, out, err = self.cli("run", "--today", "2026-12-23")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["period"], {"start": "2026-12-16", "end": "2026-12-22"})
        self.assertEqual(self.folders(), ["Claude振り返り_2026-12-16_2026-12-22"])  # ja-sample

    def test_check_prints_the_dates_of_the_period(self):
        self.init()
        for text, line in (("7d", "Period: 2026-12-16 to 2026-12-22"),
                           ("all", "Period: all transcripts up to 2026-12-23")):
            code, out, _ = self.cli("check", "--period", text, "--today", "2026-12-23")
            self.assertEqual((code, out), (0, line + "\n"))
        code, out, _ = self.cli("check", "--period", "last month", "--today", "2026-12-23")
        self.assertEqual(code, 2)
        self.assertIn("--period", out)
        self.assertNotIn("Period:", out)

    def test_all_starts_at_the_oldest_transcript(self):
        self.init()
        self.add_session("old", ("2026-10-05T12:00:00Z", "old sample request"))
        self.add_session("new", ("2026-12-23T12:00:00Z", "new sample request"))
        with mock.patch.object(cli, "local_timezone", return_value=timezone.utc):
            code, out, err = self.cli("run", "--period", "all", "--today", "2026-12-23")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["period"], {"start": "2026-10-05", "end": "2026-12-23"})
        self.assertEqual(len(self.calls()), 2)

    def test_summary_says_which_records_are_gone(self):
        self.init()
        self.add_session("a", ("2026-12-10T12:00:00Z", "sample request"))
        with mock.patch.object(cli, "local_timezone", return_value=timezone.utc):
            for period, first, deleted in (("2026-12-01..2026-12-15", "2026-12-10", False),
                                           ("60d", "2026-12-10", True),
                                           ("2026-12-10..2026-12-15", None, False)):
                code, out, err = self.cli("run", "--period", period, "--today", "2026-12-23")
                self.assertEqual(code, 0, err)
                summary = json.loads(Path(json.loads(out)["files"]["summary"]).read_text(
                    encoding="utf-8"))
                self.assertEqual(summary["records"], {"from": first, "may_be_deleted": deleted})
        # The conversation is whole in each period, so it was classified only once
        self.assertEqual(len(self.calls()), 1)

    def test_wrong_period_stops_before_anything(self):
        self.init()
        self.add_fixture()
        code, out, err = self.cli("run", "--period", "last month", "--today", TODAY)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("2026-12-01..2026-12-15", err)
        self.assertEqual((self.calls(), self.written()), ([], []))

    def test_run_without_settings_explains_init(self):
        code, out, err = self.cli("run", "--period", "last-week", "--today", TODAY)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("init", err)

    def test_check_reports_missing_settings(self):
        code, out, _ = self.cli("check")
        self.assertEqual(code, 2)
        self.assertEqual(len(out.splitlines()), 1)
        for word in ("No settings file", "lang", "member", "--lang", "--member"):
            self.assertIn(word, out)
        self.init()
        self.assertEqual(self.cli("check")[:2], (0, ""))

    def test_check_reports_missing_claude(self):
        self.init()
        self.claude.unlink()
        code, out, _ = self.cli("check")
        self.assertEqual(code, 2)
        self.assertIn("claude", out)

    def test_check_asks_for_native_claude_instead_of_cmd(self):
        self.init()
        with mock.patch.object(cli.sys, "platform", "win32"), \
                mock.patch.object(cli.shutil, "which", return_value="C:\\npm\\claude.CMD"), \
                mock.patch.object(config, "settings_path",
                                  return_value=self.home / ".config" / "ai-usage-review"
                                  / "settings.json"):
            code, out, _ = self.cli("check")
        self.assertEqual(code, 2)
        self.assertIn("native version", out)

    def test_init_rejects_member_with_other_characters(self):
        for member in ("a b", "../x", "名前", ""):  # ja-sample
            code, _, err = self.cli("init", "--member", member, "--project", "p")
            self.assertEqual(code, 2, member)
            self.assertIn("letters, digits", err)
        self.assertFalse(config.settings_path().exists())

    def test_module_entry_point(self):
        done = subprocess.run([sys.executable, "-m", "aiur", "check"], cwd=str(TESTS.parent),
                              capture_output=True, env=dict(os.environ))
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("No settings file", done.stdout.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
