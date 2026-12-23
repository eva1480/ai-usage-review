"""Findings: metrics from the data file, checked against the rules in rules.json."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Tuple

RULES_PATH = Path(__file__).with_name("rules.json")


def load_rules(path: Path = RULES_PATH) -> List[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _ratio(num: int, den: int) -> Tuple[float, int]:
    return (num / den if den else 0.0, den)


def metrics(doc: dict) -> Dict[str, Tuple[float, int]]:
    """Metric name -> (ratio, denominator). Requests made by Claude are not counted."""
    own = [r for r in doc.get("requests", []) if r.get("instructed_by") == "self"]

    accepted = total = 0
    for r in own:
        j = r.get("judgments") or {}
        accepted += j.get("accepted", 0)
        total += sum(j.values())

    no_condition = sum(1 for r in own if r.get("condition") == "none")
    unverified = sum(
        1 for r in own
        if any(d.get("what") == "unverified" for d in r.get("deviations") or [])
    )
    deviations = [d for r in own for d in (r.get("deviations") or [])]
    self_noticed = sum(1 for d in deviations if d.get("noticed_by") == "self")

    return {
        "accepted_ratio": _ratio(accepted, total),
        "no_condition_ratio": _ratio(no_condition, len(own)),
        "unverified_ratio": _ratio(unverified, len(own)),
        "self_noticed_ratio": _ratio(self_noticed, len(deviations)),
    }


def evaluate(doc: dict, rules_list: List[dict]) -> List[dict]:
    """{"id", "message", "value"} of each rule that hits.

    A rule does not hit if its denominator is 0 or below min_count.
    """
    values = metrics(doc)
    hits = []
    for rule in rules_list:
        if rule["metric"] not in values:
            raise ValueError("unknown metric: %r" % rule["metric"])
        value, count = values[rule["metric"]]
        if count == 0 or count < rule["min_count"]:
            continue
        if rule["op"] == ">=":
            fired = value >= rule["threshold"]
        elif rule["op"] == "<=":
            fired = value <= rule["threshold"]
        else:
            raise ValueError("unknown op: %r" % rule["op"])
        if fired:
            hits.append({"id": rule["id"], "message": rule["message"], "value": value})
    return hits
