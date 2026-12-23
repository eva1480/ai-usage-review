from __future__ import annotations

import json
import unittest
from pathlib import Path

from aiur import rules

RULES_PATH = Path(rules.__file__).with_name("rules.json")


def req(instructed_by="self", condition="explicit", deviations=None, judgments=None):
    if instructed_by == "claude":
        condition = None
        judgments = None
    elif judgments is None:
        judgments = {"asked_reason": 0, "asked_evidence": 0, "added_own": 0, "accepted": 0}
    return {
        "work": "implement",
        "instructed_by": instructed_by,
        "condition": condition,
        "deviations": deviations or [],
        "judgments": judgments,
    }


def doc(*requests):
    return {"schema_version": 1, "requests": list(requests)}


def accepted_rule(min_count=5):
    return {"id": "accepted_high", "metric": "accepted_ratio", "op": ">=",
            "threshold": 0.6, "min_count": min_count, "message": "m"}


class RulesTest(unittest.TestCase):
    def test_accepted_ratio_rule_fires_at_threshold(self):
        d = doc(req(judgments={"asked_reason": 1, "asked_evidence": 1,
                               "added_own": 0, "accepted": 3}))
        self.assertEqual(rules.metrics(d)["accepted_ratio"], (0.6, 5))
        hits = rules.evaluate(d, [accepted_rule()])
        self.assertEqual(hits, [{"id": "accepted_high", "message": "m", "value": 0.6}])

    def test_rule_skipped_below_min_count(self):
        d = doc(req(judgments={"asked_reason": 0, "asked_evidence": 0,
                               "added_own": 0, "accepted": 4}))
        self.assertEqual(rules.metrics(d)["accepted_ratio"], (1.0, 4))
        self.assertEqual(rules.evaluate(d, [accepted_rule(5)]), [])

    def test_claude_instructed_requests_excluded_from_denominator(self):
        d = doc(req(condition="none"),
                req("claude"), req("claude"), req("claude"),
                req("claude", deviations=[{"what": "unverified", "noticed_by": "self"}]))
        m = rules.metrics(d)
        self.assertEqual(m["no_condition_ratio"], (1.0, 1))
        self.assertEqual(m["unverified_ratio"], (0.0, 1))
        self.assertEqual(m["self_noticed_ratio"], (0.0, 0))
        self.assertEqual(m["accepted_ratio"], (0.0, 0))

    def test_other_metrics(self):
        dev = lambda w, n: {"what": w, "noticed_by": n}
        d = doc(req(condition="none", deviations=[dev("unverified", "self"), dev("misread", "reviewer")]),
                req(condition="partial", deviations=[dev("unverified", "claude")]),
                req(condition="none"), req(condition="explicit"))
        m = rules.metrics(d)
        self.assertEqual(m["no_condition_ratio"], (0.5, 4))
        self.assertEqual(m["unverified_ratio"], (0.5, 4))
        self.assertAlmostEqual(m["self_noticed_ratio"][0], 1 / 3)
        self.assertEqual(m["self_noticed_ratio"][1], 3)

    def test_le_rule_and_zero_denominator_not_fired(self):
        rule = {"id": "r", "metric": "self_noticed_ratio", "op": "<=",
                "threshold": 0.3, "min_count": 0, "message": "m"}
        self.assertEqual(rules.evaluate(doc(req()), [rule]), [])
        d = doc(req(deviations=[{"what": "misread", "noticed_by": "reviewer"}] * 4))
        self.assertEqual(rules.evaluate(d, [rule]), [{"id": "r", "message": "m", "value": 0.0}])

    def test_rules_json_shape(self):
        data = json.loads(RULES_PATH.read_text(encoding="utf-8"))
        self.assertEqual([r["id"] for r in data], [
            # The order of the cards: the closest to "did you question the answers" first
            "accepted_ratio_high", "self_noticed_ratio_low",
            "unverified_ratio_high", "no_condition_ratio_high"])
        for r in data:
            self.assertEqual(set(r), {"id", "metric", "op", "threshold", "min_count", "message"})
            self.assertIn(r["op"], (">=", "<="))

    def test_unknown_metric_raises(self):
        rule = {"id": "r", "metric": "no_such", "op": ">=",
                "threshold": 0.3, "min_count": 0, "message": "m"}
        with self.assertRaises(ValueError):
            rules.evaluate(doc(req()), [rule])


if __name__ == "__main__":
    unittest.main()
