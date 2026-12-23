from __future__ import annotations

import json
import os
import random
import stat
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from aiur import output

START = date(2026, 12, 14)
END = date(2026, 12, 20)
ANALYSIS = {"skill_version": "0.1.0", "model": "claude-sonnet-5-6", "effort": "medium"}


def totals():
    return {
        "sessions": 2, "active_days": 1, "work_minutes": 30,
        "tokens": {"input": 100, "output": 10},
        "tool_calls": {"read": 1, "search": 0, "edit": 0, "bash": 0,
                       "web": 0, "mcp": 0, "agent": 0, "other": 0},
        "sessions_using": {"subagent": 0, "parallel": 0, "scheduled": 0, "plan": 0,
                           "skill": 0, "mcp": 0, "web": 0, "browser": 0},
        "skills": [{"name": "sample-skill", "self": 1, "claude": 2, "scheduled": 0}],
        "models": [{"model": "claude-opus-5-5", "effort": "medium", "replies": 3}],
        "compactions": 0, "limit_hits": 0, "tool_errors": 0, "permission_waits": 0,
        "bad_lines": 0,
    }


def record(**over):
    r = {
        "date": "2026-12-15", "work": "implement", "instructed_by": "self", "condition": "explicit",
        "condition_via": ["issue"],
        "deviations": [{"what": "unverified", "noticed_by": "self"}],
        "course_changes": 1, "stops": 0, "wording_fixes": 2,
        "judgments": {"asked_reason": 1, "asked_evidence": 0, "added_own": 1, "accepted": 2},
        "outcome": "done", "tokens": 182000, "steps": 64, "mismatches": ["deviations"],
    }
    r.update(over)
    return r


def claude_record():
    return record(instructed_by="claude", condition=None, judgments=None)


def make(requests=None, member="test-member", project="架空の案件"):  # ja-sample
    return output.build_file(member, project, START, END, dict(ANALYSIS), totals(),
                             [{"date": "2026-12-15", "totals": totals()},
                              {"date": "2026-12-17", "totals": totals()}],
                             [record(), claude_record()] if requests is None else requests,
                             random.Random(1))


def detail(i=0, **over):
    d = record()
    d.update({"session_id": "s-1", "first_turn": i, "last_turn": i,
              "mismatch_reasons": ["sample reason"], "excerpt": "sample request %d" % i})
    d.update(over)
    return d


def hit(rule_id):
    return {"id": rule_id, "message": "sample rule", "value": 0.7}


NO_JUDGMENT = {"asked_reason": 0, "asked_evidence": 0, "added_own": 0, "accepted": 0}


RECORDS = {"from": None, "may_be_deleted": False}


class BuildFileTest(unittest.TestCase):
    def test_build_file_shape(self):
        doc = make()
        self.assertEqual(doc["schema_version"], 2)
        self.assertEqual(doc["period"], {"start": "2026-12-14", "end": "2026-12-20"})
        self.assertEqual(set(doc), {"schema_version", "member", "project", "period",
                                    "analysis", "totals", "days", "requests"})

    def test_requests_are_shuffled_with_seeded_rng(self):
        requests = [record(steps=i) for i in range(10)]
        doc = make(requests)
        order = [r["steps"] for r in doc["requests"]]
        self.assertNotEqual(order, list(range(10)))
        self.assertEqual(sorted(order), list(range(10)))
        self.assertEqual([r["steps"] for r in requests], list(range(10)))


class ValidateTest(unittest.TestCase):
    def test_valid_file_passes(self):
        self.assertEqual(output.validate(make()), [])

    def assertRejected(self, change):
        doc = make([record()])
        change(doc)
        self.assertNotEqual(output.validate(doc), [])

    def test_validate_rejects_unknown_enum_and_timestamp(self):
        def put(key, value):
            return lambda d: d["requests"][0].__setitem__(key, value)
        for change in (
            put("work", "made-up"), put("instructed_by", "hook"), put("condition", "made-up"),
            put("condition", None), put("judgments", None), put("outcome", ["done"]),
            put("condition_via", ["made-up"]), put("mismatches", ["sample text"]),
            put("deviations", [{"what": "made-up", "noticed_by": "self"}]),
            put("deviations", [{"what": "defect", "noticed_by": "made-up"}]),
            lambda d: d.__setitem__("project", "2026-12-15T09:30"),
            lambda d: d.__setitem__("member", "2026-12-15T09:30"),
            lambda d: d["analysis"].__setitem__("model", "2026-12-15T09:30"),
        ):
            self.assertRejected(change)
        doc = make(project="2026-12-15T09:30")
        self.assertTrue(any("like a time" in p for p in output.validate(doc)))

    def test_skill_name_may_look_like_a_time(self):
        doc = make()
        doc["totals"]["skills"][0]["name"] = "PROJECT26:deploy"
        self.assertEqual(output.validate(doc), [])

    def test_skill_name_still_needs_its_form(self):
        self.assertRejected(lambda d: d["totals"]["skills"][0].__setitem__(
            "name", "2026-12-15T09:30:00"))

    def test_timestamp_is_caught_outside_skill_names(self):
        for change in (
            lambda d: d.__setitem__("project", "PROJECT26:deploy"),
            lambda d: d["totals"]["models"][0].__setitem__("model", "PROJECT26:deploy"),
            lambda d: d["totals"]["skills"][0].__setitem__("self", "PROJECT26:deploy"),
            lambda d: d["totals"]["skills"][0].__setitem__("PROJECT26:deploy", 1),
        ):
            doc = make()
            change(doc)
            self.assertTrue(any("like a time" in p for p in output.validate(doc)))

    def test_validate_rejects_unknown_key(self):
        for target in (
            lambda d: d, lambda d: d["period"], lambda d: d["analysis"],
            lambda d: d["totals"], lambda d: d["totals"]["tokens"],
            lambda d: d["totals"]["tool_calls"], lambda d: d["totals"]["sessions_using"],
            lambda d: d["requests"][0], lambda d: d["requests"][0]["judgments"],
            lambda d: d["requests"][0]["deviations"][0],
        ):
            self.assertRejected(lambda d: target(d).__setitem__("excerpt", "sample text"))

    def test_validate_rejects_bad_counts(self):
        for value in (-1, 1.5, "1", True, None):
            self.assertRejected(lambda d: d["totals"].__setitem__("sessions", value))
            self.assertRejected(lambda d: d["totals"]["tokens"].__setitem__("input", value))
            self.assertRejected(lambda d: d["requests"][0].__setitem__("steps", value))
            self.assertRejected(
                lambda d: d["requests"][0]["judgments"].__setitem__("accepted", value))

    def test_validate_rejects_bad_dates(self):
        for key, value in (("start", "2026-12-21"), ("start", "made-up"), ("end", "sample text")):
            self.assertRejected(lambda d: d["period"].__setitem__(key, value))

    def test_dates_must_be_in_the_period(self):
        for value in ("2026-12-13", "2026-12-21", "2026-12-15T10:00", "12/15", None):
            self.assertRejected(lambda d: d["requests"][0].__setitem__("date", value))
            self.assertRejected(lambda d: d["days"][0].__setitem__("date", value))

    def test_days_are_in_order_without_repeats_and_hold_whole_totals(self):
        self.assertRejected(lambda d: d["days"].reverse())
        self.assertRejected(lambda d: d["days"][1].__setitem__("date", "2026-12-15"))
        self.assertRejected(lambda d: d["days"][0]["totals"].pop("skills"))
        self.assertRejected(lambda d: d["days"][0]["totals"].__setitem__("sessions", -1))
        self.assertRejected(lambda d: d.__setitem__("days", None))
        doc = make()
        doc["days"] = []
        self.assertEqual(output.validate(doc), [])

    def test_validate_accepts_any_first_day(self):
        doc = make()
        doc["period"] = {"start": "2026-12-15", "end": "2026-12-15"}
        doc["days"] = doc["requests"] = []
        self.assertEqual(output.validate(doc), [])

    def test_validate_rejects_missing_key_and_wrong_shape(self):
        self.assertRejected(lambda d: d.pop("totals"))
        self.assertRejected(lambda d: d["requests"][0].pop("work"))
        self.assertRejected(lambda d: d.__setitem__("requests", "sample text"))
        self.assertRejected(lambda d: d["requests"].append("sample text"))
        self.assertRejected(lambda d: d.__setitem__("schema_version", 1))
        self.assertRejected(lambda d: d.__setitem__("project", None))

    def test_validate_rejects_member_unsafe_for_file_name(self):
        for member in ("../x", "a b", "名前", "a.b", "", "a\n"):  # ja-sample
            self.assertNotEqual(output.validate(make(member=member)), [], repr(member))


    def test_validate_accepts_underscore_in_member(self):
        self.assertEqual(output.validate(make(member="alice_corp")), [])


class SummaryTest(unittest.TestCase):
    def test_counts_and_fields(self):
        doc = make([record(), claude_record()])
        s = output.summary(doc, [detail()], [], 1234, "en", RECORDS)
        self.assertEqual(set(s), {"lang", "period", "records", "counts", "hits",
                                  "examples", "spent_tokens"})
        self.assertEqual(s["lang"], "en")
        self.assertEqual(s["spent_tokens"], 1234)
        c = s["counts"]
        self.assertEqual(c["requests"], 1)
        self.assertEqual(c["work"], {"implement": 1})
        self.assertEqual(c["requests_by_claude"], 1)
        self.assertEqual(c["condition"], {"explicit": 1})
        self.assertEqual(c["condition_via"], {"issue": 1})
        self.assertEqual(c["what"], {"unverified": 1})
        self.assertEqual(c["noticed_by"], {"self": 1})
        self.assertEqual(c["outcome"], {"done": 1})
        self.assertEqual(c["judgments"], record()["judgments"])
        self.assertEqual((c["course_changes"], c["stops"], c["wording_fixes"]), (1, 0, 2))
        self.assertEqual(s["examples"], [])

    def test_examples_match_each_rule_and_only_own_requests(self):
        plain = {"deviations": [], "judgments": NO_JUDGMENT}
        details = [
            detail(0, **plain),
            detail(1, **dict(plain, judgments=dict(NO_JUDGMENT, accepted=1))),
            detail(2, **dict(plain, condition="none")),
            detail(3, **dict(plain, deviations=[{"what": "unverified", "noticed_by": "self"}])),
            detail(4, **dict(plain, deviations=[{"what": "defect", "noticed_by": "system"}])),
            detail(5, instructed_by="claude", condition=None, judgments=None),
        ]
        for rule_id, expected in (
            ("accepted_ratio_high", "sample request 1"),
            ("no_condition_ratio_high", "sample request 2"),
            ("unverified_ratio_high", "sample request 3"),
            ("self_noticed_ratio_low", "sample request 4"),
        ):
            examples = output.summary(make(), details, [hit(rule_id)], 0, "ja", RECORDS)["examples"]
            self.assertEqual([(e["rule_id"], e["excerpt"]) for e in examples],
                             [(rule_id, expected)])
            self.assertEqual(set(examples[0]),
                             {"rule_id", "excerpt", "deviations", "judgments"})

    def test_examples_prefer_many_counts_and_written_requests(self):
        def d(text, n):
            return detail(excerpt=text, judgments=dict(NO_JUDGMENT, accepted=n))

        details = [d("only once", 1), d("/demo", 9), d("/loop 15m /demo", 8), d("/demo 12 and fix it", 3),
                   d("many", 5), d("many", 4)]
        examples = output.summary(make(), details, [hit("accepted_ratio_high")], 0, "ja", RECORDS)["examples"]
        self.assertEqual([e["excerpt"] for e in examples],
                         ["many", "/demo 12 and fix it", "only once", "/demo", "/loop 15m /demo"])

    def test_examples_alternate_between_rules_without_repeats(self):
        details = [detail(i) for i in range(3)] + [detail(i, condition="none")
                                                   for i in range(3, 6)]
        hits = [hit("accepted_ratio_high"), hit("no_condition_ratio_high")]
        examples = output.summary(make(), details, hits, 0, "ja", RECORDS)["examples"]
        self.assertEqual([e["rule_id"] for e in examples],
                         ["accepted_ratio_high", "no_condition_ratio_high"] * 2
                         + ["accepted_ratio_high"])
        self.assertEqual(len({e["excerpt"] for e in examples}), 5)

    def test_summary_stays_under_6000_chars(self):
        hits = [hit("accepted_ratio_high")]
        details = [detail(i, excerpt="%02d" % i + "架" * 500) for i in range(50)]  # ja-sample
        s = output.summary(make(), details, hits, 0, "ja", RECORDS)
        self.assertEqual(len(s["examples"]), 5)
        self.assertEqual(len(s["examples"][0]["excerpt"]), 300)
        self.assertLessEqual(len(json.dumps(s, ensure_ascii=False)), 6000)

        many = [{"what": "unverified", "noticed_by": "self"}] * 30
        details = [detail(i, excerpt="%02d" % i + "架" * 300, deviations=many) for i in range(50)]  # ja-sample
        s = output.summary(make(), details, hits, 0, "ja", RECORDS)
        self.assertLess(len(s["examples"]), 5)
        self.assertGreater(len(s["examples"]), 0)
        self.assertLessEqual(len(json.dumps(s, ensure_ascii=False)), 6000)


EMPTY = {"lang": "ja"}


class WriteTest(unittest.TestCase):
    def test_names_follow_the_language(self):
        doc = make()
        with tempfile.TemporaryDirectory() as tmp:
            for lang, folder, report, data, internal in (
                    ("ja", "Claude振り返り_2026-12-14_2026-12-20", "Claude振り返り_レポート_2026-12-14_2026-12-20.html",  # ja-sample
                     "Claude振り返り_集計用_2026-12-14_2026-12-20_test-member.json", "内部データ"),  # ja-sample
                    ("en", "claude-review_2026-12-14_2026-12-20", "claude-review_report_2026-12-14_2026-12-20.html",
                     "claude-review_data_2026-12-14_2026-12-20_test-member.json", "internal-data")):
                paths = output.write(doc, [], {"lang": lang}, Path(tmp))
                week = Path(tmp) / folder
                self.assertEqual(paths, (week / data, week / internal / "details.json",
                                         week / internal / "summary.json"))
                self.assertEqual(output.write_report(paths[0], doc, "x", lang), week / report)

    def test_read_for_report_finds_the_summary_of_the_same_language(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = {}
            for lang in ("ja", "en"):
                data[lang] = output.write(make(), [], {"lang": lang}, Path(tmp))[0]
            # both internal folders in one place: the name of the data file decides
            mixed = data["en"].with_name(data["ja"].name)
            mixed.write_bytes(data["ja"].read_bytes())
            for lang in ("ja", "en"):
                self.assertEqual(output.read_for_report(data[lang])[1]["lang"], lang)
            with self.assertRaises(FileNotFoundError):
                output.read_for_report(mixed)
            (data["ja"].parent / "内部データ").rename(mixed.parent / "内部データ")  # ja-sample
            self.assertEqual(output.read_for_report(mixed)[1]["lang"], "ja")
            self.assertEqual(output.read_for_report(data["en"])[1]["lang"], "en")

    def test_read_for_report_accepts_files_of_the_previous_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _, summary = output.write(make(), [], {"lang": "ja"}, Path(tmp))
            summary.write_text("{}", encoding="utf-8")
            old = path.rename(path.with_name(path.name.replace("集計用", "提出用")))  # ja-sample
            self.assertEqual(output.read_for_report(old), (make(), {"lang": "ja"}))

    def test_read_for_report_refuses_other_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, details, summary = output.write(make(), [], {"lang": "en"}, Path(tmp))
            with self.assertRaises(ValueError):
                output.read_for_report(details)
            for lang in ("ja", "fr"):
                summary.write_text(json.dumps({"lang": lang}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    output.read_for_report(path)

    def test_write_creates_three_files(self):
        doc = make()
        # A broken surrogate in the text does not stop the writing
        details = [detail(excerpt="架空\ud800")]  # ja-sample
        small = output.summary(doc, [detail()], [hit("accepted_ratio_high")], 5, "ja", RECORDS)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "new" / "dir"
            paths = output.write(doc, details, small, out)
            self.assertEqual([p.name for p in paths], [
                "Claude振り返り_集計用_2026-12-14_2026-12-20_test-member.json", "details.json", "summary.json"])  # ja-sample
            texts = [p.read_text(encoding="utf-8") for p in paths]
        self.assertEqual(json.loads(texts[0]), doc)
        self.assertEqual(json.loads(texts[1])[0]["session_id"], "s-1")
        self.assertEqual(json.loads(texts[2]), small)
        self.assertIn("架空の案件", texts[0])  # ja-sample
        # The written summary has the length that was checked against the limit
        self.assertEqual(texts[2], json.dumps(small, ensure_ascii=False))

    @unittest.skipIf(sys.platform == "win32", "permissions have little effect on Windows")
    def test_write_creates_owner_only_files_and_new_dir(self):
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "new"
            paths = output.write(make(), [detail()], EMPTY, out)
            self.assertEqual([mode(p) for p in paths], [0o600] * 3)
            self.assertEqual(mode(paths[0].parent), 0o700)
            self.assertEqual(mode(paths[1].parent), 0o700)

    @unittest.skipIf(sys.platform == "win32", "permissions have little effect on Windows")
    def test_write_tightens_existing_files_and_keeps_existing_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kept"
            out.mkdir()
            out.chmod(0o755)
            paths = output.write(make(), [detail()], EMPTY, out)
            for p in paths:
                p.write_text("x" * 10000, encoding="utf-8")
                p.chmod(0o644)
            output.write(make(), [detail()], EMPTY, out)
            self.assertEqual([mode(p) for p in paths], [0o600] * 3)
            self.assertEqual(mode(out), 0o755)
            # Nothing of the longer old content is left
            self.assertEqual(json.loads(paths[2].read_text(encoding="utf-8")), EMPTY)


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


if __name__ == "__main__":
    unittest.main()
