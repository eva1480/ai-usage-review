from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from aiur import assemble
from aiur.transcript import Event, Session

JST = timezone(timedelta(hours=9))
START = date(2026, 12, 14)
END = date(2026, 12, 20)


def at(day, hour=12, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=JST).astimezone(timezone.utc)


def user(ts, text="sample request", sender="self"):
    return Event("user", ts, sender=sender, text=text)


def session(events):
    return Session(session_id="s-1", path=Path("s-1.jsonl"), events=events)


def answer(first=0, last=0, **over):
    a = {
        "first_turn": first,
        "last_turn": last,
        "work": "implement",
        "condition": "explicit",
        "condition_via": ["issue"],
        "deviations": [{"what": "unverified", "noticed_by": "self"}],
        "course_changes": 1,
        "wording_fixes": 2,
        "judgments": {"asked_reason": 1, "asked_evidence": 0, "added_own": 1, "accepted": 2},
        "outcome": "done",
        "mismatches": ["deviations"],
        "mismatch_reasons": ["sample reason"],
    }
    a.update(over)
    return a


def build(events, answers):
    return assemble.build_requests(session(events), answers, [], START, END, JST)


class AssembleTest(unittest.TestCase):
    def test_request_starting_monday_0030_jst_is_excluded_from_previous_week(self):
        # 0:30 on 12/21 in JST is 12/20 in UTC
        records, details = build([user(at(21, 0, 30))], [answer()])
        self.assertEqual((records, details), ([], []))
        records, _ = build([user(at(14, 0, 30))], [answer()])
        self.assertEqual(len(records), 1)

    def test_date_is_the_local_day_of_the_first_message(self):
        # 0:30 on 12/16 in JST is 12/15 in UTC. The work goes on into the next day
        records, _ = build([user(at(16, 0, 30)), user(at(17, 9))], [answer(0, 1)])
        self.assertEqual([r["date"] for r in records], ["2026-12-16"])

    def test_claude_instructed_request_has_null_condition_and_judgments(self):
        records, details = build([user(at(15), sender="claude")], [answer()])
        for r in (records[0], details[0]):
            self.assertEqual(r["instructed_by"], "claude")
            self.assertIsNone(r["condition"])
            self.assertIsNone(r["judgments"])

    def test_aggregate_record_has_no_turn_numbers_or_reasons(self):
        text = "架" * 300  # ja-sample
        records, details = build([user(at(15), text)], [answer()])
        self.assertEqual(set(records[0]), {
            "date", "work", "instructed_by", "condition", "condition_via", "deviations",
            "course_changes", "stops", "wording_fixes", "judgments", "outcome",
            "tokens", "steps", "mismatches"})
        self.assertEqual(records[0]["instructed_by"], "self")
        self.assertEqual(set(details[0]) - set(records[0]), {
            "session_id", "first_turn", "last_turn", "mismatch_reasons", "excerpt"})
        self.assertEqual(details[0]["session_id"], "s-1")
        self.assertEqual(details[0]["mismatch_reasons"], ["sample reason"])
        self.assertEqual(details[0]["excerpt"], "架" * 200)  # ja-sample

    def test_extra_keys_in_answer_do_not_reach_record(self):
        records, _ = build([user(at(15))], [answer(
            note="sample text",
            deviations=[{"what": "defect", "noticed_by": "claude", "note": "sample text"}],
            judgments={"asked_reason": 0, "asked_evidence": 0, "added_own": 0,
                       "accepted": 0, "note": "sample text"})])
        self.assertNotIn("sample text", repr(records))

    def test_out_of_range_turns_are_dropped(self):
        events = [user(at(15)), user(at(15, 13))]
        records, details = build(events, [
            answer(0, 2), answer(-1, 0), answer(1, 0), answer(2, 2), answer(1, 1)])
        self.assertEqual([d["first_turn"] for d in details], [1])
        self.assertEqual(len(records), 1)

    def test_requests_from_scheduled_or_hook_turns_are_dropped(self):
        events = [user(at(15), sender="scheduled"), user(at(15, 13), sender="hook")]
        self.assertEqual(build(events, [answer(0, 0), answer(1, 1)]), ([], []))

    def test_stops_tokens_steps_count_only_the_request_range(self):
        def work(ts, n):
            return [
                Event("assistant", ts, tools=[("Read", ""), ("Bash", "ls")],
                      tokens_in=100 * n, tokens_out=n),
                Event("marker", ts, marker="rate_limit"),
                Event("marker", ts, marker="permission"),
                Event("marker", ts, marker="compact"),
            ]
        events = ([user(at(15, 9))] + work(at(15, 9, 1), 1)
                  + [user(at(15, 10))] + work(at(15, 10, 1), 2)
                  + [user(at(15, 11))] + work(at(15, 11, 1), 4))
        records, _ = build(events, [answer(0, 1), answer(2, 2)])
        self.assertEqual([(r["stops"], r["tokens"], r["steps"]) for r in records],
                         [(4, 303, 4), (2, 404, 2)])

    def test_scheduled_turn_work_is_not_counted_in_the_request(self):
        def work(ts, n):
            return [
                Event("assistant", ts, tools=[("Read", "")] * n, tokens_in=n),
                Event("marker", ts, marker="rate_limit"),
            ]
        events = []
        for i, sender in enumerate(["self", "scheduled", "hook", "claude", "scheduled"]):
            events += [user(at(15, 9 + i), sender=sender)] + work(at(15, 9 + i, 1), 10 ** i)
        records, _ = build(events, [answer(0, 4)])
        # Not counted: 10 and 10000 of the scheduled runs, and 100 of the hook right after one
        self.assertEqual((records[0]["tokens"], records[0]["steps"], records[0]["stops"]),
                         (1001, 1001, 2))

    def test_overlapping_answers_are_dropped_in_first_turn_order(self):
        events = [user(at(15, 9 + i)) for i in range(6)]
        records, details = build(events, [
            answer(3, 4), answer(0, 1), answer(1, 2), answer(2, 3), answer(5, 5),
            answer(0, 1)])
        self.assertEqual([(d["first_turn"], d["last_turn"]) for d in details],
                         [(0, 1), (2, 3), (5, 5)])
        self.assertEqual(len(records), 3)

    def test_dropped_answer_does_not_block_overlapping_one(self):
        events = [user(at(15, 9), sender="hook"), user(at(15, 10))]
        _, details = build(events, [answer(0, 1), answer(1, 1)])
        self.assertEqual([d["first_turn"] for d in details], [1])

if __name__ == "__main__":
    unittest.main()
