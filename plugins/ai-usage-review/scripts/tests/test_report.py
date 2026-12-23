from __future__ import annotations

import contextlib
import io
import json
import os
import re
import tempfile
import unittest
from html import unescape
from pathlib import Path
from unittest import mock

from aiur import cli, config, output, report, texts


CARDS = ("accepted_ratio_high", "self_noticed_ratio_low", "unverified_ratio_high",
         "no_condition_ratio_high")


def req(**over):
    r = {"work": "implement", "instructed_by": "self", "condition": "explicit",
         "condition_via": ["issue"], "deviations": [{"what": "defect", "noticed_by": "claude"}],
         "course_changes": 1, "stops": 0, "wording_fixes": 0,
         "judgments": {"asked_reason": 0, "asked_evidence": 1, "added_own": 0, "accepted": 4},
         "outcome": "done"}
    return dict(r, **over)


def totals(**over):
    t = {"sessions": 3, "active_days": 2, "work_minutes": 1338,
         "tokens": {"input": 1357138087, "output": 4753416},
         "tool_calls": {"read": 65, "search": 0, "edit": 139, "bash": 5149, "web": 16,
                        "mcp": 1477, "agent": 455, "other": 9999},
         "skills": [{"name": "nightly", "self": 0, "claude": 0, "scheduled": 99},
                    {"name": "sample-review", "self": 1, "claude": 2, "scheduled": 0}],
         "models": [{"model": "claude-opus-5-5", "effort": "medium", "replies": 3},
                    {"model": "claude-haiku-4-5-20251001", "effort": "", "replies": 1}],
         "compactions": 39}
    return dict(t, **over)


def example(rule_id="accepted_ratio_high", **over):
    e = {"rule_id": rule_id, "excerpt": "<b>sample request</b> & \"quoted\"",
         "deviations": [{"what": "defect", "noticed_by": "claude"},
                        {"what": "unverified", "noticed_by": "self"}],
         "judgments": {"asked_reason": 0, "asked_evidence": 1, "added_own": 0, "accepted": 4}}
    return dict(e, **over)


def summary(n=1, examples=None, value=0.8):
    return {"hits": [{"id": i, "message": "not shown", "value": value} for i in CARDS[:n]],
            "examples": [example()] if examples is None else examples}


def notes(n=1, **over):
    return dict({"findings": [
        {"rule_id": i, "text": "<script>x</script>", "tips": ["根拠を見せて", "What else did you consider?"]}  # ja-sample
        for i in CARDS[:n]]}, **over)


DOC = {"member": "alice", "period": {"start": "2026-12-14", "end": "2026-12-20"},
       "totals": totals(),
       "requests": [req(), req(instructed_by="claude", condition=None, judgments=None,
                               work="tooling")]}
SUMMARY = summary()
NOTES = notes()
CARD = '<article class="finding">'
JAPANESE = re.compile("[\u3000-\u30ff\u3400-\u9fff\uff00-\uffef]")


def text_of(html):
    """The text of a page, one piece per line, without tags and styles."""
    html = re.sub(r"<style>.*?</style>", "", html, flags=re.S)
    lines = unescape(re.sub(r"<[^>]*>", "\n", html)).split("\n")
    return [line.strip() for line in lines if line.strip()]


class ReportTest(unittest.TestCase):
    def html(self, doc=DOC, summary=SUMMARY, notes=NOTES, lang="ja"):
        return report.render(doc, summary, notes, lang)

    def pages(self, *args, **kwargs):
        """(texts, page) for each language."""
        for lang in config.LANGS:
            yield texts.get(lang), self.html(*args, lang=lang, **kwargs)

    def row(self, label, v, n):
        return ('<li style="--v:%s"><span>%s</span><span class="track" aria-hidden="true"><i></i>'
                '</span><span class="num">%s</span></li>' % (v, label, n))

    def test_japanese_page_is_unchanged(self):
        # Saved before the texts moved out of the template. The last line is a new one on purpose
        pages = json.loads((Path(__file__).parent / "fixtures" / "report_ja.json").read_text(
            encoding="utf-8"))
        for page in pages:
            text = text_of(self.html(page["doc"], page["summary"], page["notes"]))
            self.assertEqual(text[:-1], page["text"][:-1])
            self.assertEqual(text[-1], texts.get("ja")["page"]["sharing_note"])

    def test_english_page_has_no_japanese(self):
        doc = dict(DOC, totals=totals(skills=[{"name": "sample-review", "self": 1, "claude": 0,
                                               "scheduled": 0}]))
        scenes = [example(i, excerpt="Fix the wording on the login screen") for i in CARDS]
        for n in range(5):
            words = notes(n)
            for f in words["findings"]:
                f["tips"] = ["Show me the evidence", "What else did you consider?"]
            html = self.html(doc, summary(n, scenes), words, "en")
            self.assertIsNone(JAPANESE.search(html))
            self.assertIn('<html lang="en">', html)
        html = self.html(dict(doc, requests=[]), summary(0), notes(0), "en")
        self.assertIsNone(JAPANESE.search(html))
        self.assertIn('<html lang="ja">', self.html())

    def test_no_placeholder_or_mark_is_left(self):
        for doc in (DOC, dict(DOC, requests=[])):
            for n in range(5):
                for _, html in self.pages(doc, summary(n), notes(n)):
                    for mark in ("[[", "]]", "{{", "}}", "<!--"):
                        self.assertNotIn(mark, html)

    def test_excerpt_keeps_its_language(self):
        html = self.html(summary=summary(examples=[example(excerpt="架空の画面を直して")]), lang="en")  # ja-sample
        self.assertIn("<p>“架空の画面を直して”</p>", html)  # ja-sample
        html = self.html(summary=summary(examples=[example(excerpt="Fix the sample page")]))
        self.assertIn("<p>「Fix the sample page」</p>", html)  # ja-sample

    def test_text_is_escaped_and_nothing_external_is_loaded(self):
        for t, html in self.pages():
            self.assertIn("%s&lt;b&gt;sample request&lt;/b&gt; &amp; &quot;quoted&quot;%s" % (
                t["page"]["open_quote"], t["page"]["close_quote"]), html)
            for text in ("<script", "http://", "https://", "<!--", "url("):
                self.assertNotIn(text, html)

    def test_text_that_looks_like_the_template_is_not_replaced(self):
        words = "[[title]] {{member}} <!-- end: cards --> <b>41</b> \\1 %s {week}"
        escaped = "[[title]] {{member}} &lt;!-- end: cards --&gt; &lt;b&gt;41&lt;/b&gt; \\1 %s {week}"
        for _, html in self.pages(notes=notes(findings=[
                {"rule_id": CARDS[0], "text": words, "tips": [words, "b"]}]),
                summary=summary(examples=[example(excerpt=words)])):
            self.assertEqual(html.count(escaped), 3)

    def test_header(self):
        for lang, title, period in (
                ("ja", "Claude振り返り 12/14（月）〜12/20（日）", "12/14（月）〜12/20（日）"),  # ja-sample
                ("en", "Your Claude review: Mon, Dec 14 – Sun, Dec 20",
                 "Mon, Dec 14 – Sun, Dec 20")):
            html = self.html(lang=lang)
            for text in ("<title>%s</title>" % title, "<p>%s</p>" % period, "alice", "<b>3</b>",
                         "<b>2</b>"):
                self.assertIn(text, html)

    def test_cards(self):
        for n in range(1, 5):
            for t, html in self.pages(summary=summary(n), notes=notes(n)):
                self.assertEqual(html.count(CARD), n)
                self.assertEqual(html.count(t["page"]["no_scenes"]), n - 1)
                self.assertNotIn('<div class="none">', html)
                self.assertEqual(html.count('<div class="meter" style="--v:80">'), n)
                self.assertNotIn("not shown", html)
                for i, rule_id in enumerate(CARDS):
                    self.assertEqual("<h3>%s</h3>" % t["rules"][rule_id] in html, i < n)
        for t, html in self.pages(summary=summary(0), notes=notes(0)):
            self.assertIn(t["page"]["nothing_found"], html)
            self.assertNotIn(t["page"]["no_requests"], html)
            self.assertNotIn("<article", html)

    def test_ratio_edges(self):
        for value, v, shown in ((0.0, "0", "0%"), (1.0, "100", "100%"), (0.584, "58.4", "58%")):
            for _, html in self.pages(summary=summary(value=value)):
                self.assertIn('<div class="meter" style="--v:%s">' % v, html)
                self.assertIn("<b>%s</b>" % shown, html)

    def test_scene_shows_only_what_the_card_is_about(self):
        for lang, results, none in (
                ("ja", ("そのまま採用した 4 回、根拠を求めた 1 回",  # ja-sample
                        "成果物に誤りがあった（気づいた人：Claude）",  # ja-sample
                        "確認を怠った（気づいた人：自分）"), "指示とのずれは無かった"),  # ja-sample
                ("en", ("Accepted as proposed 4 times, asked for evidence once",
                        "Error in the result (noticed by Claude)",
                        "Skipped verification (noticed by you)"),
                 "No mismatches with your instructions")):
            html = self.html(summary=summary(4, [example(i) for i in CARDS]), notes=notes(4),
                             lang=lang)
            for text in results:
                self.assertIn('<p class="res">%s</p>' % text, html)
            self.assertIn(none, self.html(summary=summary(4, [example(CARDS[3], deviations=[])]),
                                          notes=notes(4), lang=lang))

    def test_cut_excerpt_ends_with_ellipsis(self):
        for t, html in self.pages(summary=summary(examples=[example(excerpt="あ" * 200)])):  # ja-sample
            self.assertIn("あ" * 200 + "…" + t["page"]["close_quote"], html)  # ja-sample

    def test_charts_count_own_requests_only(self):
        for t, html in self.pages():
            work = dict(t["labels"]["work"])
            self.assertIn(self.row(work["implement"], "100", "1"), html)
            self.assertIn(self.row(work["tooling"], "0", "0"), html)

    def test_charts_scale_and_large_numbers(self):
        requests = [req(work="review"), req(work="design", condition="none", outcome="partial",
                                            deviations=[])]
        requests += [req(judgments=dict(req()["judgments"], accepted=10))] * 1149
        doc = dict(DOC, requests=requests)
        for t, html in self.pages(doc):
            work = dict(t["labels"]["work"])
            for text in (self.row(work["implement"], "100", "1,149"),
                         self.row(work["review"], "0.1", "1"), "<b>1,150</b>",
                         'class="ring" style="--v:99.9"',
                         '<i style="--v:99.9"></i><i style="--v:0"></i><i style="--v:0.1"></i>'):
                self.assertIn(text, html)
        for lang, rows, absent, done in (
                ("ja", ("明記（1,150 件）", "無かった（1 件）"), "一部（",  # ja-sample
                 "<b>1,150</b><span>1,151 件のうち</span>"),  # ja-sample
                ("en", ("Clearly stated (1,150)", "Not stated (1)"), "Partly stated (",
                 "<b>1,150</b><span>of 1,151 requests</span>")):
            html = self.html(doc, lang=lang)
            self.assertIn(self.row(rows[0], "100", "100%"), html)
            self.assertIn(self.row(rows[1], "0", "0%"), html)
            self.assertIn(done, html)
            self.assertNotIn(absent, html)

    def test_zero_denominators(self):
        for t, html in self.pages(dict(DOC, requests=[req(
                deviations=[], judgments=dict.fromkeys(req()["judgments"], 0))])):
            self.assertIn(self.row(dict(t["labels"]["what"])["unverified"], "0", "0"), html)
            self.assertIn('<i style="--v:0"></i>' * 4, html)

    def test_week_numbers(self):
        for lang, numbers in (("ja", ("22 時間 18 分", "13.6 億トークン", "475 万", "39 回")),  # ja-sample
                              ("en", ("22 h 18 min", "1.4B tokens", "4.8M", "39 times"))):
            html = self.html(lang=lang)
            for text in numbers:
                self.assertIn("<dd>%s</dd>" % text, html)

    def test_usage_tables(self):
        for t, html in self.pages():
            for row in (self.row("sample-review", "100", "3"),
                        self.row(t["tools"]["bash"], "100", "5,149"),
                        self.row("MCP", "28.7", "1,477"), self.row("Haiku 4.5", "25", "25%")):
                self.assertIn(row, html)
            for text in ("<span>nightly</span>", "9,999"):
                self.assertNotIn(text, html)

    def test_model_name(self):
        for model, effort, ja, en in (
                ("claude-opus-5-5", "medium", "Opus 5.5・medium", "Opus 5.5, medium"),  # ja-sample
                ("claude-haiku-4-5-20251001", "", "Haiku 4.5", "Haiku 4.5"),
                ("other", "", "その他", "Other")):  # ja-sample
            row = {"model": model, "effort": effort, "replies": 1}
            self.assertEqual((report.model_name(row, "ja"), report.model_name(row, "en")), (ja, en))

    def test_usage_limits(self):
        skills = [{"name": "s%d" % i, "self": 9 - i, "claude": 0, "scheduled": 0}
                  for i in range(7)]
        mostly = [{"model": "claude-opus-5-5", "effort": e, "replies": n}
                  for e, n in (("medium", 999), ("high", 1))]
        for _, html in self.pages(dict(DOC, totals=totals(skills=skills, models=mostly))):
            self.assertIn("<span>s4</span>", html)
            self.assertNotIn("<span>s5</span>", html)
            self.assertIn('<span class="num">99%</span>', html)
            self.assertNotIn("high</span>", html)

    def test_empty_usage_tables_are_removed(self):
        for t, html in self.pages(dict(DOC, totals=totals(
                skills=[], models=[], tool_calls=dict.fromkeys(totals()["tool_calls"], 0)))):
            self.assertIn(t["page"]["overall"], html)
            for key in ("skills", "tools", "models"):
                self.assertNotIn(t["page"][key], html)

    def test_says_when_records_are_gone(self):
        for records, shown in (({"from": "2026-12-16", "may_be_deleted": False}, "Wed, Dec 16"),
                               ({"from": None, "may_be_deleted": True}, "already be deleted")):
            self.assertIn(shown, self.html(summary=dict(SUMMARY, records=records), lang="en"))
        self.assertNotIn("this PC", self.html(lang="en"))

    def test_period_without_requests(self):
        for t, html in self.pages(dict(DOC, requests=[]), summary(0), notes(0)):
            page = t["page"]
            for key in ("starting", "overall", "overall_note", "nothing_found"):
                self.assertNotIn(page[key], html)
            for text in (page["no_requests"], page["sharing_note"], "<b>0</b>"):
                self.assertIn(text, html)

    def test_colors_are_named_once(self):
        html = self.html()
        root = re.search(r":root\{.*?\n\}", html, re.S).group(0)
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", html.replace(root, "")))
        defined = re.findall(r"(--[\w-]+):", root)
        self.assertEqual(len(defined), len(set(defined)))
        used = set(re.findall(r"var\((--[\w-]+)\)", html))
        self.assertEqual(used - {"--v", "--c"}, set(defined))

    def test_notes_problem(self):
        self.assertIsNone(report.notes_problem(NOTES))
        self.assertIsNone(report.notes_problem({}))
        for bad in ([], {"x": 1}, {"findings": {}}, {"findings": [{}]},
                    {"findings": [{"rule_id": "a", "tips": "b"}]}, {"overview": "x"}):
            self.assertIsNotNone(report.notes_problem(bad), bad)

    def test_missing_notes(self):
        self.assertIsNone(report.missing_notes(SUMMARY, NOTES))
        self.assertIsNone(report.missing_notes(summary(0), notes(0)))
        for bad in ({}, notes(0), notes(findings=[
                {"rule_id": CARDS[0], "text": "x", "tips": ["only one", " "]}])):
            self.assertIsNotNone(report.missing_notes(SUMMARY, bad), bad)


class FillTest(unittest.TestCase):
    PAGE = {"greeting": "Hello"}

    def fill(self, template, values, page=PAGE):
        return report.fill(template, page, values)

    def test_values_lists_and_choices(self):
        template = ("<p>[[greeting]] {{name}}</p>\n<ul>\n  <!-- repeat: items -->\n"
                    "  <li>{{n}}</li>\n  <!-- end: items -->\n</ul>"
                    "<!-- show: extra --><i>{{x}}</i><!-- end: extra -->"
                    "<!-- show: hidden --><i>{{y}}</i><!-- end: hidden -->")
        self.assertEqual(
            self.fill(template, {"name": "<a>", "items": [{"n": 1}, {"n": 1200}],
                                 "extra": {"x": "[[greeting]]"}, "hidden": None}),
            "<p>Hello &lt;a&gt;</p>\n<ul>\n  <li>1</li>\n  <li>1,200</li>\n</ul>"
            "<i>[[greeting]]</i>")

    def test_unknown_unused_and_broken_names_stop(self):
        for template, values in (
                ("[[greeting]] {{name}}", {}), ("[[greeting]]", {"name": "x"}),
                ("[[greeting]] [[other]]", {}), ("no text", {}),
                ("[[greeting]] {{Bad Name}}", {}), ("[[greeting]] <!-- note -->", {}),
                ("[[greeting]] <!-- repeat: a -->", {"a": []}),
                ("[[greeting]] <!-- end: a -->", {}),
                ("[[greeting]] <!-- repeat: a --><!-- show: b --><!-- end: a --><!-- end: b -->",
                 {"a": []})):
            with self.assertRaises(RuntimeError, msg=template):
                self.fill(template, values)


class ReportCommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.data = self.write("en")

    def write(self, lang):
        return output.write(DOC, [], dict(SUMMARY, lang=lang), self.out)[0]

    def run_report(self, data: bytes):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdin", io.TextIOWrapper(io.BytesIO(data), encoding="ascii")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["report", "--data", str(self.data)])
        return code, out.getvalue().strip(), err.getvalue()

    def test_writes_private_html(self):
        for lang, name in (("en", "claude-review_report_2026-12-14_2026-12-20.html"),
                           ("ja", "Claude振り返り_レポート_2026-12-14_2026-12-20.html")):  # ja-sample
            self.data = self.write(lang)
            code, out, err = self.run_report(json.dumps(NOTES, ensure_ascii=False).encode("utf-8"))
            self.assertEqual(code, 0, err)
            path = self.data.parent / name
            self.assertEqual(out, str(path))
            html = path.read_text(encoding="utf-8")
            self.assertIn("根拠を見せて", html)  # ja-sample
            self.assertIn('<html lang="%s">' % lang, html)
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_wrong_data_file_has_hint(self):
        self.data = self.data.parent / "internal-data" / "details.json"
        code, _, err = self.run_report(json.dumps(NOTES).encode())
        self.assertEqual(code, 2)
        self.assertIn("files.data", err)

    def test_bad_notes_stop_without_writing(self):
        for data in (b"{", b'{"x": 1}', b"{}"):
            self.assertEqual(self.run_report(data)[0], 2)
        self.assertEqual(list(self.out.rglob("*.html")), [])


if __name__ == "__main__":
    unittest.main()
