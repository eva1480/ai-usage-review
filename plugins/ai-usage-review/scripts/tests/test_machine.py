from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from aiur import machine
from aiur.transcript import Event, Session

JST = timezone(timedelta(hours=9))
START = date(2026, 12, 14)
END = date(2026, 12, 20)
# 2026-12-15 10:00 JST
BASE = datetime(2026, 12, 15, 1, 0, tzinfo=timezone.utc)


def at(minutes, kind="assistant", **kwargs):
    return Event(kind, BASE + timedelta(minutes=minutes), **kwargs)


def said(minutes, sender="self"):
    return at(minutes, "user", sender=sender, text="x")


def used(minutes, *names):
    return at(minutes, tools=[(n, "") for n in names])


def busy(first, last, sender="self"):
    """Events from first to last with gaps of 5 minutes or less, starting with a message."""
    minutes = list(range(first + 5, last, 5)) + [last]
    return [said(first, sender)] + [used(m) for m in minutes]


def parallel(*sessions):
    return totals(*sessions)["sessions_using"]["parallel"]


def session(events, bad_lines=0, session_id="s"):
    return Session(session_id, Path(session_id + ".jsonl"), events, bad_lines)


def totals(*sessions):
    return machine.totals(list(sessions), START, END, JST)


class TotalsTest(unittest.TestCase):
    def test_work_minutes_ignores_gaps_over_5_min(self):
        a = session([said(0), used(3), used(20), used(22)])
        self.assertEqual(totals(a)["work_minutes"], 5)

    def test_work_minutes_counts_5_min_gap_and_floors_the_sum(self):
        a = session([said(0), used(5)])
        b = session([said(10), used(10.75)])
        c = session([said(20), used(20.75)])
        self.assertEqual(totals(a, b, c)["work_minutes"], 6)

    def test_work_minutes_counts_overlap_once(self):
        a, b, c = session(busy(0, 30)), session(busy(10, 20)), session(busy(25, 40))
        self.assertEqual(totals(a, b, c)["work_minutes"], 40)

    def test_skills_are_counted_by_caller(self):
        a = session([
            at(0, "user", sender="self", text="/x", skills=["架空-review"]),  # ja-sample
            at(1, "user", sender="scheduled", text="/x", skills=["架空-review"]),  # ja-sample
            at(2, "user", sender="self", text="/compact", skills=["compact"]),
            at(3, skills=["架空-review", "p:s"]), at(4, skills=["not a name/at all"]),  # ja-sample
        ])
        self.assertEqual(totals(a)["skills"], [
            {"name": "架空-review", "self": 1, "claude": 1, "scheduled": 1},  # ja-sample
            {"name": "other", "self": 0, "claude": 1, "scheduled": 0},
            {"name": "p:s", "self": 0, "claude": 1, "scheduled": 0}])

    def test_models_count_each_reply_once(self):
        a = session([
            at(0, model="claude-opus-5-5", effort="high", message_id="m1"),
            at(1, model="claude-opus-5-5", effort="high", message_id="m1"),
            at(2, model="claude-opus-5-5", effort="high", message_id="m2"),
            at(3, model="<synthetic>"), at(4, model="arn:sample/1234", effort=""),
        ])
        self.assertEqual(totals(a)["models"], [
            {"model": "claude-opus-5-5", "effort": "high", "replies": 2},
            {"model": "other", "effort": "", "replies": 1}])

    def test_tool_categories(self):
        a = session([
            used(0, "Read", "Grep", "Glob", "Edit", "Write", "NotebookEdit"),
            used(1, "Bash", "PowerShell", "WebSearch", "WebFetch", "mcp__x__y"),
            used(2, "Agent", "Task", "Workflow", "SendMessage", "Skill"),
        ])
        self.assertEqual(
            totals(a)["tool_calls"],
            {"read": 1, "search": 2, "edit": 3, "bash": 2, "web": 2,
             "mcp": 1, "agent": 4, "other": 1},
        )

    def test_sessions_using(self):
        a = session([said(0), used(0, "Task", "CronCreate", "ExitPlanMode", "Skill", "WebFetch",
                          "mcp__claude-in-chrome__navigate")])
        b = session([said(100), used(100, "Workflow", "ScheduleWakeup", "EnterPlanMode",
                          "mcp__computer-use__screenshot")])
        c = session([said(200), at(200, "marker", marker="scheduled_fire")])
        # As in sessions, a conversation without a message from the user does not count
        d = session([used(300, "Task", "Skill")])
        self.assertEqual(
            totals(a, b, c, d)["sessions_using"],
            {"subagent": 1, "parallel": 0, "scheduled": 3, "plan": 2, "skill": 1,
             "mcp": 2, "web": 1, "browser": 2},
        )

    def test_parallel_when_active_segments_overlap(self):
        a = session(busy(0, 10))
        b = session(busy(5, 30))
        c = session(busy(60, 70))
        self.assertEqual(parallel(a, b, c), 2)

    def test_parallel_when_one_segment_contains_others(self):
        a = session(busy(0, 60))
        b = session(busy(10, 20))
        c = session(busy(30, 40))
        self.assertEqual(parallel(a, b, c), 3)

    def test_parallel_when_segments_are_identical(self):
        self.assertEqual(parallel(session(busy(0, 10)), session(busy(0, 10))), 2)

    def test_idle_time_of_long_open_session_is_not_parallel(self):
        a = session(busy(0, 3) + busy(200, 203))
        b = session(busy(100, 103))
        self.assertEqual(parallel(a, b), 0)

    def test_gap_of_5_min_keeps_one_segment(self):
        a = session([said(0), used(5), used(10)])
        b = session([said(6), used(8)])
        self.assertEqual(parallel(a, b), 2)

    def test_touching_segments_are_not_parallel(self):
        self.assertEqual(parallel(session(busy(0, 10)), session(busy(10, 20))), 0)

    def test_zero_length_segment_is_not_parallel(self):
        a = session(busy(0, 20))
        b = session([said(7)])
        c = session([said(12), used(12)])
        self.assertEqual(parallel(a, b, c), 0)

    def test_session_without_self_is_compared_but_not_counted(self):
        a = session(busy(0, 10))
        b = session(busy(5, 15, "claude"))
        self.assertEqual(parallel(a, b), 1)
        c = session(busy(0, 10, "claude"))
        self.assertEqual(parallel(b, c), 0)

    def test_sessions_and_active_days_count_only_self(self):
        day = 24 * 60
        a = session([said(0), said(1), said(day)])
        others = session([said(2 * day, "claude"), said(3 * day, "hook"),
                          said(4 * day, "scheduled")])
        result = totals(a, others)
        self.assertEqual((result["sessions"], result["active_days"]), (1, 2))

    def test_tokens_markers_errors_and_bad_lines(self):
        a = session([
            at(0, tokens_in=10, tokens_out=1),
            at(1, tokens_in=20, tokens_out=2),
            at(2, "tool_result", is_error=True),
            at(2, "tool_result"),
            at(3, "marker", marker="compact"),
            at(3, "marker", marker="rate_limit"),
            at(3, "marker", marker="permission"),
            at(3, "marker", marker="permission"),
            at(3, "marker", marker="interrupt"),
        ], bad_lines=2)
        result = totals(a, session([], bad_lines=1))
        self.assertEqual(result["tokens"], {"input": 30, "output": 3})
        self.assertEqual(result["compactions"], 1)
        self.assertEqual(result["limit_hits"], 1)
        self.assertEqual(result["permission_waits"], 2)
        self.assertEqual(result["tool_errors"], 1)
        self.assertEqual(result["bad_lines"], 3)

    def test_only_events_in_period_count(self):
        # In JST, 12/13 23:30 is the week before, 12/20 23:30 this week, 12/21 0:30 the next
        def jst(d, h, m, kind="assistant", **kwargs):
            return Event(kind, datetime(2026, 12, d, h, m, tzinfo=JST).astimezone(timezone.utc),
                         **kwargs)

        a = session([
            jst(13, 23, 30, "user", sender="self"),
            jst(13, 23, 31, tools=[("Skill", "")], tokens_in=100),
            jst(20, 23, 30, tools=[("Read", "")], tokens_in=7),
            jst(21, 0, 30, "user", sender="self"),
        ])
        result = totals(a)
        self.assertEqual((result["sessions"], result["active_days"]), (0, 0))
        self.assertEqual(result["work_minutes"], 0)
        self.assertEqual(result["tokens"]["input"], 7)
        self.assertEqual(result["tool_calls"]["read"], 1)
        self.assertEqual(result["sessions_using"]["skill"], 0)


class DaysTest(unittest.TestCase):
    def days(self, *sessions, start=START, end=END):
        return {d["date"]: d["totals"] for d in machine.days(list(sessions), start, end, JST)}

    def test_days_add_up_to_the_period(self):
        # 10:00 on 12/15, then 0:10 on 12/16 (JST)
        next_day = 14 * 60 + 10
        a = session([said(0), at(1, tokens_in=10, tokens_out=1, model="claude-a-1", message_id="m1"),
                     used(2, "Read", "Skill"), said(next_day), used(next_day + 3, "Read"),
                     at(next_day + 4, tokens_in=5, model="claude-a-1", message_id="m2"),
                     at(next_day + 5, "marker", marker="rate_limit")], bad_lines=2)
        b = session([said(30), used(33, "Bash")], session_id="b")
        whole, days = totals(a, b), self.days(a, b)
        self.assertEqual(list(days), ["2026-12-15", "2026-12-16"])
        for key in ("active_days", "work_minutes", "compactions", "limit_hits", "tool_errors"):
            self.assertEqual(sum(d[key] for d in days.values()), whole[key], key)
        for group in ("tokens", "tool_calls"):
            for key, count in whole[group].items():
                self.assertEqual(sum(d[group][key] for d in days.values()), count, key)
        self.assertEqual(sum(d["models"][0]["replies"] for d in days.values()), 2)
        # The conversation that goes on past midnight counts on both days
        self.assertEqual(([d["sessions"] for d in days.values()], whole["sessions"]), ([2, 1], 2))
        # Unreadable lines have no day
        self.assertEqual(([d["bad_lines"] for d in days.values()], whole["bad_lines"]), ([0, 0], 2))

    def test_days_outside_the_period_and_without_records_are_left_out(self):
        a = session([said(-3 * 24 * 60), said(0), said(2 * 24 * 60)])
        self.assertEqual(list(self.days(a)), ["2026-12-15", "2026-12-17"])
        self.assertEqual(self.days(a, end=date(2026, 12, 14)), {})


if __name__ == "__main__":
    unittest.main()
