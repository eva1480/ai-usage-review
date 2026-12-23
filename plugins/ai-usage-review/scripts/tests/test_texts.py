from __future__ import annotations

import json
import unittest
from datetime import date

from aiur import config, rules, schema, texts


def keys(value):
    """The nested keys of a table, with (key, label) pairs read as a dict."""
    if isinstance(value, tuple):
        value = dict(value)
    if isinstance(value, dict):
        return {k: keys(v) for k, v in value.items()}
    return type(value).__name__


class TextsTest(unittest.TestCase):
    def test_both_languages_have_the_same_keys(self):
        en, ja = texts.get("en"), texts.get("ja")
        self.assertEqual(set(en), {"labels", "tools", "rules", "page", "files"})
        self.assertEqual(keys(en), keys(ja))
        for key in en["labels"]:
            self.assertEqual([k for k, _ in en["labels"][key]], [k for k, _ in ja["labels"][key]])

    def test_labels_cover_every_choice(self):
        judgments = schema.ANSWER_SCHEMA["properties"]["requests"]["items"]["properties"][
            "judgments"]["properties"]
        choices = dict(schema.ENUMS, judgments=judgments)
        del choices["instructed_by"]  # shown as the two counts at the top, not as a label
        for lang in config.LANGS:
            labels = texts.get(lang)["labels"]
            self.assertEqual(set(labels), set(choices))
            for key, values in choices.items():
                self.assertEqual(sorted(k for k, _ in labels[key]), sorted(values))

    def test_rules_have_text_in_both_languages(self):
        for lang in config.LANGS:
            self.assertEqual(set(texts.get(lang)["rules"]), {r["id"] for r in rules.load_rules()})

    def test_rule_messages_match_the_english_headings(self):
        self.assertEqual({r["id"]: r["message"] for r in rules.load_rules()},
                         texts.get("en")["rules"])

    def test_english_has_no_japanese(self):
        self.assertTrue(json.dumps(texts.get("en"), ensure_ascii=False)
                        .translate({ord(c): None for c in "“”’–"}).isascii())

    def test_unknown_language_is_refused(self):
        with self.assertRaises(ValueError):
            texts.get("fr")

    def test_day_and_period(self):
        monday, sunday = date(2026, 12, 14), date(2026, 12, 20)
        self.assertEqual(texts.day(monday, "ja"), "12/14（月）")  # ja-sample
        self.assertEqual(texts.day(monday, "en"), "Mon, Dec 14")
        self.assertEqual(texts.period(monday, sunday, "ja"), "12/14（月）〜12/20（日）")  # ja-sample
        self.assertEqual(texts.period(monday, sunday, "en"), "Mon, Dec 14 – Sun, Dec 20")
        self.assertEqual(texts.period(monday, monday, "en"), "Mon, Dec 14")

    def test_period_over_new_year_shows_the_years(self):
        days = date(2026, 12, 28), date(2027, 1, 3)
        self.assertEqual(texts.period(*days, "ja"), "2026/12/28（月）〜2027/1/3（日）")  # ja-sample
        self.assertEqual(texts.period(*days, "en"), "Mon, Dec 28, 2026 – Sun, Jan 3, 2027")

    def test_records_note(self):
        first = date(2026, 12, 10)
        self.assertIn("12/10（木）", texts.records_note(first, True, "ja"))  # ja-sample
        self.assertIn("Thu, Dec 10", texts.records_note(first, False, "en"))
        self.assertIn("deleted", texts.records_note(None, True, "en"))
        self.assertEqual(texts.records_note(None, False, "en"), "")

    def test_tokens(self):
        for n, ja, en in ((950, "950", "950"), (86_000, "8 万", "86.0K"),  # ja-sample
                          (31_200_000, "3,120 万", "31.2M"), (120_000_000, "1.2 億", "120.0M"),  # ja-sample
                          (1_357_138_087, "13.6 億", "1.4B"), (999_949, "99 万", "999.9K"),  # ja-sample
                          (999_950, "99 万", "1.0M"), (0, "0", "0")):  # ja-sample
            self.assertEqual((texts.tokens(n, "ja"), texts.tokens(n, "en")), (ja, en))

    def test_times(self):
        for n, ja, en in ((0, "0 回", "0 times"), (1, "1 回", "once"), (2, "2 回", "twice"),  # ja-sample
                          (3, "3 回", "3 times"), (1200, "1,200 回", "1,200 times")):  # ja-sample
            self.assertEqual((texts.times(n, "ja"), texts.times(n, "en")), (ja, en))

    def test_duration(self):
        for n, ja, en in ((1338, "22 時間 18 分", "22 h 18 min"), (59, "59 分", "59 min")):  # ja-sample
            self.assertEqual((texts.duration(n, "ja"), texts.duration(n, "en")), (ja, en))

    def test_out_of(self):
        self.assertEqual(texts.out_of(1151, "ja"), "1,151 件のうち")  # ja-sample
        self.assertEqual(texts.out_of(1151, "en"), "of 1,151 requests")
        self.assertEqual(texts.out_of(1, "en"), "of 1 request")

    def test_scene_lines(self):
        self.assertEqual(texts.judgments([("accepted", 4), ("asked_evidence", 1)], "ja"),
                         "そのまま採用した 4 回、根拠を求めた 1 回")  # ja-sample
        self.assertEqual(texts.judgments([("accepted", 4), ("asked_evidence", 1)], "en"),
                         "Accepted as proposed 4 times, asked for evidence once")
        rows = [("defect", "claude", 2), ("unverified", "self", 1)]
        self.assertEqual(texts.deviations(rows, "ja"),
                         "成果物に誤りがあった（気づいた人：Claude） 2 回、確認を怠った（気づいた人：自分）")  # ja-sample
        self.assertEqual(texts.deviations(rows, "en"),
                         "Error in the result, twice (noticed by Claude); "
                         "skipped verification (noticed by you)")
        self.assertEqual(texts.deviations([("misread", "other", 1)], "en"),
                         "Misread instructions")
        self.assertEqual(texts.deviations([("misread", "other", 1)], "ja"),
                         "指示を取り違えた（気づいた人：その他）")  # ja-sample
        self.assertEqual(texts.deviations([], "ja"), "指示とのずれは無かった")  # ja-sample
        self.assertEqual(texts.deviations([], "en"), "No mismatches with your instructions")


if __name__ == "__main__":
    unittest.main()
