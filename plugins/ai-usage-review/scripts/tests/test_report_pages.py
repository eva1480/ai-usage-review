"""Whole pages, compared with texts that were read and approved."""
from __future__ import annotations

import json
import re
import unittest
from html import unescape
from pathlib import Path

from aiur import report, texts

FIXTURES = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def text_of(html):
    """The text of a page, one piece per line, without tags and styles."""
    html = re.sub(r"<style>.*?</style>", "", html, flags=re.S)
    lines = unescape(re.sub(r"<[^>]*>", "\n", html)).split("\n")
    return [line.strip() for line in lines if line.strip()]


class ReportPagesTest(unittest.TestCase):
    def test_english_page_is_as_reviewed(self):
        # The same weeks as the Japanese pages: four cards, no cards, no requests
        weeks, expected = load("report_ja.json"), load("report_en.json")
        self.assertEqual(len(weeks), len(expected))
        for week, text in zip(weeks, expected):
            html = report.render(week["doc"], week["summary"], week["notes"], "en")
            self.assertEqual(text_of(html), text)

    def test_chart_note_only_with_charts(self):
        week = load("report_ja.json")[0]
        for lang in ("en", "ja"):
            note = texts.get(lang)["page"]["charts_note"]
            for requests, shown in ((week["doc"]["requests"], True), ([], False)):
                html = report.render(dict(week["doc"], requests=requests), week["summary"],
                                     week["notes"], lang)
                self.assertEqual(note in html, shown)

    def test_english_uses_curly_apostrophes(self):
        self.assertNotIn("'", json.dumps(texts.get("en"), ensure_ascii=False))

    def test_print_keeps_the_footer_with_the_page_before(self):
        html = report.render(*(load("report_ja.json")[0][k] for k in ("doc", "summary", "notes")),
                             "en")
        footer = re.search(r"@media print\{.*?\n  footer\{(.*?)\}", html, re.S)
        self.assertIsNotNone(footer)
        for rule in ("break-before:avoid", "break-inside:avoid"):
            self.assertIn(rule, footer.group(1))
        # Without this, Chrome ignores the rule above when main started on an earlier page
        self.assertIn("\n  main,section.wide{display:contents}", html[html.index("@media print"):])


if __name__ == "__main__":
    unittest.main()
