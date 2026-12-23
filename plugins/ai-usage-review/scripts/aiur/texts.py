"""Every text of the report, in Japanese and English, and how each language writes numbers.

The two texts for the same thing sit side by side, so that one is not changed without the other.
"""
from __future__ import annotations

from datetime import date
from typing import List, NamedTuple, Optional, Tuple

from aiur import config


class _T(NamedTuple):
    ja: str
    en: str


_TEXTS = {
    "labels": {
        "work": (("implement", _T("実装・修正", "Building and fixing")),
                 ("investigate", _T("調査・質問", "Research and questions")),
                 ("design", _T("設計・計画", "Design and planning")),
                 ("review", _T("レビュー", "Reviews")),
                 ("document", _T("資料・文書", "Documents")),
                 ("coordinate", _T("進行管理", "Coordination")),
                 ("tooling", _T("道具づくり", "Tooling")),
                 ("other", _T("その他", "Other"))),
        "condition": (("explicit", _T("明記されていた", "Clearly stated")),
                      ("partial", _T("一部", "Partly stated")),
                      ("none", _T("無かった", "Not stated"))),
        "condition_via": (("prompt", _T("依頼の文に書いた", "Written in the request")),
                          ("file", _T("ファイルを指した", "Pointed to a file")),
                          ("issue", _T("issue を指した", "Pointed to an issue")),
                          ("skill", _T("スキルを呼んだ", "Called a skill"))),
        "what": (("misread", _T("指示を取り違えた", "Misread instructions")),
                 ("approach", _T("進め方がまずかった", "Approach didn’t fit")),
                 ("defect", _T("成果物に誤りがあった", "Error in the result")),
                 ("unverified", _T("確認を怠った", "Skipped verification"))),
        "noticed_by": (("self", _T("自分", "You")),
                       ("claude", _T("Claude", "Claude")),
                       ("reviewer", _T("レビュアー", "A reviewer")),
                       ("system", _T("仕組み", "Automation")),
                       ("other", _T("その他", "Other"))),
        "judgments": (("asked_reason", _T("理由を確かめた", "Asked why")),
                      ("asked_evidence", _T("根拠を求めた", "Asked for evidence")),
                      ("added_own", _T("自分の判断を足した", "Added your own judgment")),
                      ("accepted", _T("そのまま採用した", "Accepted as proposed"))),
        "outcome": (("done", _T("完了", "Done")),
                    ("partial", _T("一部", "Partly done")),
                    ("not_done", _T("未完", "Not finished")),
                    ("carried_over", _T("持ち越し", "Carried over"))),
    },
    "tools": {
        "read": _T("ファイルを読む", "Reading files"),
        "search": _T("検索", "Searching"),
        "edit": _T("ファイルの編集", "Editing files"),
        "bash": _T("コマンドの実行", "Running commands"),
        "web": _T("Web", "Web"),
        "mcp": _T("MCP", "MCP"),
        "agent": _T("サブエージェント", "Subagents"),
    },
    # Headings of the cards, by rule id. rules.json repeats the English ones for Claude to read
    "rules": {
        "accepted_ratio_high": _T("大事な判断の場面で、そのまま採用した割合",
                                  "Key decisions accepted as proposed"),
        "self_noticed_ratio_low": _T("指示とのずれに自分で気づいた割合",
                                     "Mismatches you caught yourself"),
        "unverified_ratio_high": _T("Claude が確認を怠った依頼の割合",
                                    "Requests where Claude skipped verification"),
        "no_condition_ratio_high": _T("完了の条件が無いまま始めた依頼の割合",
                                      "Requests started without a definition of done"),
    },
    # Each one is a [[name]] in templates/report.html
    "page": {
        "title": _T("Claude振り返り", "Your Claude review"),
        "tab_title": _T("Claude振り返り", "Your Claude review:"),
        "items_unit": _T("件", ""),
        "days_unit": _T("日", ""),
        "times_unit": _T("回", ""),
        "tokens_unit": _T("トークン", " tokens"),
        "open_quote": _T("「", "“"),
        "close_quote": _T("」", "”"),

        "own_requests": _T("自分が指示した依頼", "Requests you made"),
        "claude_requests": _T("Claude が指示した依頼", "Requests Claude made"),
        "claude_requests_note": _T("Claude のセッションが別のセッションに頼んだもの",
                                   "One Claude session asking another"),
        "sessions": _T("使った会話", "Conversations"),
        "active_days": _T("使った日", "Active days"),

        "findings": _T("気づき", "What stood out"),
        "this_period": _T("この期間", "This period"),
        "scenes": _T("場面の例", "Examples"),
        "no_scenes": _T("例はありません", "No examples to show"),
        "tips": _T("次の依頼で使える言い方", "Phrases to try next time"),
        "tips_hint": _T("文をクリックすると、全体を選べます。",
                        "Click a phrase to select all of it."),
        "nothing_found": _T("特に気になる項目はありませんでした",
                            "Nothing in particular stood out in this period"),
        "no_requests": _T("この期間に、自分が指示した依頼はありませんでした",
                          "No requests from you in this period"),

        "starting": _T("始めの頼み方", "How requests started"),
        "work": _T("作業の種類", "Kind of work"),
        "one_per_request": _T("依頼 1 件に 1 つ", "One per request"),
        "condition": _T("完了の条件", "Definition of done"),
        "condition_via": _T("完了の条件の伝え方", "How you shared the definition of done"),
        "condition_via_note": _T("1 件で複数あるため、合計は依頼の件数と合いません",
                                 "A request can use several, so the total may differ"),

        "along_the_way": _T("途中で起きたこと", "Along the way"),
        "judgments": _T("大事な判断への応じ方", "How you responded to key decisions"),
        "count_note": _T("回数", "Number of times"),
        "deviations": _T("指示とのずれ", "Mismatches with your instructions"),
        "noticed_by": _T("ずれに気づいた人", "Who noticed the mismatches"),
        "deviation_shares": _T("完了の条件と、ずれが起きた割合",
                               "Mismatches by definition of done"),
        "deviation_shares_note": _T(
            "それぞれの依頼のうち、指示とのずれがあったもの。件数が少ないときは目安程度に",
            "Share of the requests in each group that had a mismatch. With only a few requests, "
            "read it as a rough guide"),
        "other_events": _T("そのほかの動き", "Other things that happened"),
        "course_changes": _T("方針の変更", "Changes of direction"),
        "stops": _T("上限や許可などでの停止", "Pauses for limits or permissions"),
        "wording_fixes": _T("文言・見た目の手直し", "Touch-ups to wording or looks"),

        "outcome": _T("どこまで終わったか", "How far things got"),

        "overall": _T("期間全体の数字", "The whole period in numbers"),
        "work_time": _T("会話が動いていた時間", "Active conversation time"),
        "tokens_in": _T("入力（キャッシュ込み）", "Input (including cache)"),
        "tokens_out": _T("出力トークン", "Output tokens"),
        "compactions": _T("会話の圧縮", "Context compacted"),
        "skills": _T("よく使ったスキル", "Most used skills"),
        "skills_note": _T("回数の多い 5 つ。定期実行の分は除く",
                          "Top 5, not counting scheduled runs"),
        "tools": _T("よく使った道具", "Most used tools"),
        "tools_note": _T("回数の多い 3 つ", "Top 3"),
        "models": _T("よく使ったモデルとエフォート", "Most used models and effort levels"),
        "models_note": _T("Claude の返答のうちの割合", "Share of Claude’s replies"),

        "charts_note": _T("グラフは、自分が指示した依頼だけを数えています。",
                          "The charts count only the requests you made yourself."),
        # Follows the quoted heading of the section
        "overall_note": _T("は、Claude が指示した依頼の分も含みます。",
                        " also includes the requests Claude made."),
        "sharing_note": _T("会話の一部が入っています。共有するときは中身を確かめてください。",
                           "This report contains excerpts from your conversations. "
                           "Check it before sharing."),
    },
    # The names alone should say what these are, wherever the user chose to put them
    "files": {
        "folder": _T("Claude振り返り_{days}", "claude-review_{days}"),
        "report": _T("Claude振り返り_レポート_{days}.html", "claude-review_report_{days}.html"),
        "data": _T("Claude振り返り_集計用_{days}_{member}.json",
                   "claude-review_data_{days}_{member}.json"),
        "internal": _T("内部データ", "internal-data"),
    },
}

_RECORDS_FROM = _T("この PC に残っている会話は %sからです。それより前の分は入っていません。",
                   "The oldest conversation left on this PC is from %s. Earlier days are not "
                   "included.")
_RECORDS_DELETED = _T("古い会話は PC から消えていて、入っていないことがあります。",
                      "Some older conversations may already be deleted from this PC and not "
                      "included.")
_WEEKDAYS = _T("月火水木金土日", "Mon Tue Wed Thu Fri Sat Sun")
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def get(lang: str) -> dict:
    """The texts of one language: labels, tools, rules, page and files."""
    if lang not in config.LANGS:
        raise ValueError("unknown language: %r" % (lang,))
    return _pick(_TEXTS, lang)


def _pick(value, lang: str):
    if isinstance(value, _T):
        return getattr(value, lang)
    if isinstance(value, dict):
        return {k: _pick(v, lang) for k, v in value.items()}
    return tuple((k, _pick(v, lang)) for k, v in value)


def day(d: date, lang: str) -> str:
    if lang == "ja":
        return "%d/%d（%s）" % (d.month, d.day, _WEEKDAYS.ja[d.weekday()])
    return "%s, %s %d" % (_WEEKDAYS.en.split()[d.weekday()], _MONTHS[d.month - 1], d.day)


def period(start: date, end: date, lang: str) -> str:
    if start == end:
        return day(start, lang)
    days = [day(d, lang) for d in (start, end)]
    if start.year != end.year:
        days = ["%d/%s" % (d.year, text) if lang == "ja" else "%s, %d" % (text, d.year)
                for d, text in zip((start, end), days)]
    return ("%s〜%s" if lang == "ja" else "%s – %s") % tuple(days)


def records_note(first: Optional[date], may_be_deleted: bool, lang: str) -> str:
    """Says that conversations of the period are gone, or may be. "" if there is nothing to say."""
    if first:
        return getattr(_RECORDS_FROM, lang) % day(first, lang)
    return getattr(_RECORDS_DELETED, lang) if may_be_deleted else ""


def tokens(n: int, lang: str) -> str:
    if lang == "ja":
        if n >= 10 ** 8:
            return "%.1f 億" % (n / 10 ** 8)
        if n >= 10 ** 4:
            return "%s 万" % format(n // 10 ** 4, ",")
        return format(n, ",")
    for size, unit in ((10 ** 9, "B"), (10 ** 6, "M"), (10 ** 3, "K")):
        # From the point where the smaller unit would round up to 1000.0
        if n >= size - size // 20000:
            return "%.1f%s" % (n / size, unit)
    return str(n)


def times(n: int, lang: str) -> str:
    if lang == "ja":
        return "%s 回" % format(n, ",")
    return {1: "once", 2: "twice"}.get(n) or "%s times" % format(n, ",")


def duration(minutes: int, lang: str) -> str:
    hours, rest = divmod(minutes, 60)
    if lang == "ja":
        return "%d 時間 %d 分" % (hours, rest) if hours else "%d 分" % rest
    return "%d h %d min" % (hours, rest) if hours else "%d min" % rest


def out_of(requests: int, lang: str) -> str:
    """Goes under a number, as in "34 of 42 requests"."""
    if lang == "ja":
        return "%s 件のうち" % format(requests, ",")
    return "of %s request%s" % (format(requests, ","), "" if requests == 1 else "s")


def condition_group(key: str, requests: int, lang: str) -> str:
    """The name of a group of requests, with its size."""
    if lang == "ja":
        label = "明記" if key == "explicit" else _label("condition", key, lang)
        return "%s（%s 件）" % (label, format(requests, ","))
    return "%s (%s)" % (_label("condition", key, lang), format(requests, ","))


def model(name: str, effort: str, lang: str) -> str:
    if name == "other":
        name = getattr(_T("その他", "Other"), lang)
    return name + ("・" if lang == "ja" else ", ") + effort if effort else name


def judgments(rows: List[Tuple[str, int]], lang: str) -> str:
    """One line from (judgment, count) pairs."""
    if lang == "ja":
        return "、".join("%s %s" % (_label("judgments", k, lang), times(n, lang)) for k, n in rows)
    return _sentence(", ".join("%s %s" % (_lower(_label("judgments", k, lang)), times(n, lang))
                               for k, n in rows))


def deviations(rows: List[Tuple[str, str, int]], lang: str) -> str:
    """One line from (what, noticed_by, count) rows."""
    if not rows:
        return getattr(_T("指示とのずれは無かった", "No mismatches with your instructions"), lang)
    parts = []
    for what, noticed_by, n in rows:
        text, who = _label("what", what, lang), _label("noticed_by", noticed_by, lang)
        count = times(n, lang) if n > 1 else ""
        if lang == "ja":
            parts.append("%s（気づいた人：%s）%s" % (text, who, count and " " + count))
            continue
        text = _lower(text) + (count and ", " + count)
        # "other" also stands for "not clear", so there is nobody to name
        if noticed_by != "other":
            text += " (noticed by %s)" % (who if noticed_by == "claude" else _lower(who))
        parts.append(text)
    return "、".join(parts) if lang == "ja" else _sentence("; ".join(parts))


def _label(group: str, key: str, lang: str) -> str:
    return getattr(dict(_TEXTS["labels"][group])[key], lang)


def _lower(text: str) -> str:
    return text[:1].lower() + text[1:]


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]
