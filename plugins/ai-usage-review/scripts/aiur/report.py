"""The HTML report that only the user reads: puts the numbers and texts into templates/report.html.

In the template, [[name]] is a text from texts.py and {{name}} a value. The part between
<!-- repeat: name --> and <!-- end: name --> is written once per item, and the part after
<!-- show: name --> only when it applies.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date
from html import escape
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from aiur import texts

_TOP = 3
_TOP_SKILLS = 5
_EXCERPT_FULL = 200  # the limit of excerpts in details: one this long was cut
_TEMPLATE = Path(__file__).with_name("templates") / "report.html"
_MARK = re.compile(r"[ \t]*<!-- (repeat|show|end): (\w+) -->[ \t]*\n?|\[\[(\w+)\]\]|\{\{(\w+)\}\}")


def notes_problem(notes) -> Optional[str]:
    """What is wrong with the shape of the notes from Claude, or None."""
    if not isinstance(notes, dict) or set(notes) - {"findings"}:
        return 'Use only the key "findings"'
    findings = notes.get("findings", [])
    if not isinstance(findings, list):
        return '"findings" must be a list'
    for f in findings:
        if not isinstance(f, dict) or set(f) - {"rule_id", "text", "tips"}:
            return 'Each item of "findings" can have only the keys "rule_id", "text" and "tips"'
        if not isinstance(f.get("rule_id"), str) or not isinstance(f.get("text", ""), str):
            return '"rule_id" and "text" must be strings'
        tips = f.get("tips", [])
        if not isinstance(tips, list) or not all(isinstance(t, str) for t in tips):
            return '"tips" must be a list of strings'
    return None


def missing_notes(summary: dict, notes: dict) -> Optional[str]:
    """Text whose absence would leave a gap in a card, or None."""
    for hit in summary["hits"]:
        note = _note(notes, hit)
        tips = [t for t in note.get("tips", []) if t.strip()]
        if not note.get("text", "").strip() or not 2 <= len(tips) <= 3:
            return 'In "findings", give %s a "text" and 2 or 3 "tips"' % hit["id"]
    return None


def render(doc: dict, summary: dict, notes: dict, lang: str) -> str:
    text = texts.get(lang)
    own = [r for r in doc["requests"] if r["instructed_by"] == "self"]
    totals = doc["totals"]
    hits = summary["hits"] if own else []
    start, end = (date.fromisoformat(doc["period"][key]) for key in ("start", "end"))
    records = summary.get("records") or {}
    first = records.get("from")
    records_note = texts.records_note(date.fromisoformat(first) if first else None,
                                      bool(records.get("may_be_deleted")), lang)
    values = {
        "lang": lang,
        "period": texts.period(start, end, lang),
        "member": doc["member"],
        "records": {"records_note": records_note} if records_note else None,
        "own_requests": len(own),
        "claude_requests": len(doc["requests"]) - len(own),
        "sessions": totals["sessions"],
        "active_days": totals["active_days"],
        "cards": {"findings": [_card(hit, summary, notes, text, lang) for hit in hits]}
        if hits else None,
        "no_cards": None if hits else {"nothing_found": {} if own else None,
                                       "no_requests": None if own else {}},
        "numbers": _numbers(own, totals, text, lang) if own else None,
        "number_notes": {} if own else None,
    }
    return fill(_TEMPLATE.read_text(encoding="utf-8"), text["page"], values)


def _card(hit: dict, summary: dict, notes: dict, text: dict, lang: str) -> dict:
    value = 100 * hit["value"]
    note = _note(notes, hit)
    scenes = [{"excerpt": _excerpt(e["excerpt"]), "result": _scene_result(e, lang)}
              for e in summary["examples"] if e["rule_id"] == hit["id"]]
    return {
        "title": text["rules"][hit["id"]],
        "v": _v(value),
        "percent": "%.0f%%" % value,
        "text": note.get("text", ""),
        "scenes": {"scenes": scenes} if scenes else None,
        "no_scenes": None if scenes else {},
        "tips": [{"tip": t} for t in note.get("tips", []) if t.strip()],
    }


def _numbers(own: List[dict], totals: dict, text: dict, lang: str) -> dict:
    labels = text["labels"]
    deviations = [d for r in own for d in r["deviations"]]
    judgments: Counter = Counter()
    for r in own:
        judgments.update(r["judgments"] or {})
    condition = Counter(r["condition"] for r in own)
    outcome = Counter(r["outcome"] for r in own)

    share_rows = []
    for key, _ in labels["condition"]:
        if condition[key]:
            share = _percent(sum(1 for r in own if r["condition"] == key and r["deviations"]),
                             condition[key])
            share_rows.append(_row(share, texts.condition_group(key, condition[key], lang),
                                   "%.0f%%" % share))
    values = {
        "work_rows": _count_rows(labels["work"], Counter(r["work"] for r in own)),
        "condition_band": _band(labels["condition"], condition),
        "condition_key": [{"label": label, "number": condition[key]}
                          for key, label in labels["condition"]],
        "condition_via_rows": _count_rows(
            labels["condition_via"], Counter(v for r in own for v in r["condition_via"])),
        "judgment_band": _band(labels["judgments"], judgments),
        "deviation_rows": _count_rows(labels["what"], Counter(d["what"] for d in deviations)),
        "noticed_by_rows": _count_rows(labels["noticed_by"],
                                       Counter(d["noticed_by"] for d in deviations)),
        "share_rows": share_rows,
        "done": outcome["done"],
        "done_v": _v(_percent(outcome["done"], len(own))),
        "done_label": dict(labels["outcome"])["done"],
        "out_of": texts.out_of(len(own), lang),
        "outcome_rows": _count_rows(labels["outcome"], outcome),
        "work_time": texts.duration(totals["work_minutes"], lang),
        "tokens_in": texts.tokens(totals["tokens"]["input"], lang),
        "tokens_out": texts.tokens(totals["tokens"]["output"], lang),
        "compactions": texts.times(totals["compactions"], lang),
    }
    for key, label in labels["judgments"]:
        values.update({key: judgments[key], key + "_label": label})
    for key in ("course_changes", "stops", "wording_fixes"):
        values[key] = sum(r[key] for r in own)
    values.update(_usage(totals, text, lang))
    return values


def _usage(totals: dict, text: dict, lang: str) -> dict:
    """The most used skills, tools and models. A table with no rows is left out."""
    # Scheduled runs are left out: the user did not choose the skill each time
    skills = Counter({s["name"]: s["self"] + s["claude"] for s in totals["skills"]})
    tools = Counter({label: totals["tool_calls"][k] for k, label in text["tools"].items()})
    replies = sum(m["replies"] for m in totals["models"])
    # Rounded down, so it never says 100% when anything else was used
    models = [(100 * m["replies"] // replies, model_name(m, lang))
              for m in totals["models"][:_TOP]]
    rows = {"skill": _top_rows(skills, _TOP_SKILLS), "tool": _top_rows(tools, _TOP),
            "model": [_row(v, label, "%d%%" % v) for v, label in models if v]}
    return {key + "s": {key + "_rows": r} if r else None for key, r in rows.items()}


def _top_rows(counts: Counter, limit: int) -> List[dict]:
    rows = sorted(((n, label) for label, n in counts.items() if n), key=lambda x: (-x[0], x[1]))
    return [_row(_percent(n, rows[0][0]), label, n) for n, label in rows[:limit]]


def model_name(row: dict, lang: str) -> str:
    """The name to show for one row of totals.models, with the effort if there is one."""
    m = re.match(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?!\d)", row["model"])
    name = row["model"]
    if m:
        name = m.group(1).capitalize() + " " + ".".join(g for g in m.groups()[1:] if g)
    return texts.model(name, row["effort"], lang)


def _scene_result(example: dict, lang: str) -> str:
    """Shows only what belongs to the card."""
    rule_id = example["rule_id"]
    if rule_id == "accepted_ratio_high":
        judgments = example["judgments"] or {}
        order = ("accepted", "added_own", "asked_evidence", "asked_reason")
        return texts.judgments([(k, judgments[k]) for k in order if judgments.get(k)], lang)
    counts = Counter((d["what"], d["noticed_by"]) for d in example["deviations"]
                     if (rule_id != "self_noticed_ratio_low" or d["noticed_by"] != "self")
                     and (rule_id != "unverified_ratio_high" or d["what"] == "unverified"))
    return texts.deviations([key + (n,) for key, n in counts.items()], lang)


def _excerpt(text: str) -> str:
    return text.strip() + ("…" if len(text) >= _EXCERPT_FULL else "")


def _note(notes: dict, hit: dict) -> dict:
    return next((f for f in notes.get("findings", []) if f["rule_id"] == hit["id"]), {})


def _percent(n: float, whole: float) -> float:
    return 100 * n / whole if whole else 0.0


def _v(value: float) -> str:
    return ("%.1f" % value).replace(".0", "") if value % 1 else "%d" % value


def _row(v: float, label: str, number) -> dict:
    return {"v": _v(v), "label": label, "number": number}


def _count_rows(labels: tuple, counts: Dict[str, int]) -> List[dict]:
    top = max(counts.values(), default=0)
    return [_row(_percent(counts.get(k, 0), top), label, counts.get(k, 0)) for k, label in labels]


def _band(labels: tuple, counts: Dict[str, int]) -> List[dict]:
    whole = sum(counts.values())
    return [{"v": _v(_percent(counts.get(k, 0), whole))} for k, _ in labels]


def fill(template: str, page: Dict[str, str], values: dict) -> str:
    """Fill a template once; what is filled in is escaped and never read as template again.

    A value is a str or a number, a list of values for "repeat", and values or None (leave the
    part out) for "show". Stops on a name that is unknown or left over, in page as well as values.
    """
    nodes, asked = _parse(template)
    if asked != set(page):
        raise RuntimeError("The template and the texts do not match: %s" % sorted(asked ^ set(page)))
    return _write(nodes, page, values)


def _parse(template: str) -> Tuple[list, Set[str]]:
    """(nodes, names of the texts). A node is (kind, name or plain text, nodes inside)."""
    nodes: list = []
    asked = set()
    blocks = [(None, nodes)]  # the open blocks, innermost last
    position = 0
    for m in _MARK.finditer(template):
        nodes.append(("plain", template[position:m.start()], None))
        position = m.end()
        kind, name, text, value = m.groups()
        if kind == "end":
            if name != blocks.pop()[0]:
                raise RuntimeError("The template ends %s in the wrong place" % name)
            nodes = blocks[-1][1]
        elif kind:
            inside: list = []
            nodes.append((kind, name, inside))
            blocks.append((name, inside))
            nodes = inside
        elif text:
            asked.add(text)
            nodes.append(("text", text, None))
        else:
            nodes.append(("value", value, None))
    nodes.append(("plain", template[position:], None))
    if len(blocks) != 1:
        raise RuntimeError("The template does not end %s" % blocks[-1][0])
    if any(mark in _MARK.sub("", template) for mark in ("[[", "{{", "<!--")):
        raise RuntimeError("The template has a mark that cannot be read")
    return nodes, asked


def _write(nodes: list, page: Dict[str, str], values: dict) -> str:
    names = {name for kind, name, _ in nodes if kind in ("value", "repeat", "show")}
    if names != set(values):
        raise RuntimeError("The template and the values do not match: %s"
                           % sorted(names ^ set(values)))
    out = []
    for kind, name, inside in nodes:
        if kind == "plain":
            out.append(name)
        elif kind == "text":
            out.append(escape(page[name], quote=False))
        elif kind == "value":
            value = values[name]
            out.append(escape(value if isinstance(value, str) else format(value, ",")))
        elif kind == "repeat":
            out += [_write(inside, page, item) for item in values[name]]
        elif values[name] is not None:
            out.append(_write(inside, page, values[name]))
    return "".join(out)
