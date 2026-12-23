"""The days that a review covers, and how the user names them."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, tzinfo
from typing import Optional, Tuple

DEFAULT = "7d"
# Claude Code deletes transcripts that were not used for this many days, unless the user changed
# cleanupPeriodDays
KEPT_DAYS = 30
FORMS = ("a number of days such as 30d, dates such as 2026-12-01..2026-12-15 or 2026-12-01, "
         "last-week, or all")


def parse(text: str, today: date, oldest: Optional[date]) -> Tuple[date, date]:
    """(first day, last day) of a period, both included. ValueError says what is wrong with it.

    oldest is the first day with a transcript, where "all" starts. None if there is none.
    """
    yesterday = today - timedelta(days=1)
    if text == "all":
        return min(oldest or today, today), today
    if text == "last-week":
        monday = today - timedelta(days=today.weekday() + 7)
        return monday, monday + timedelta(days=6)
    days = re.fullmatch(r"([0-9]{1,5})d", text)
    if days:
        if int(days.group(1)) == 0:
            raise ValueError("The period needs at least 1 day")
        return today - timedelta(days=int(days.group(1))), yesterday
    dates = re.fullmatch(r"([0-9]{4}-[0-9]{2}-[0-9]{2})(?:\.\.([0-9]{4}-[0-9]{2}-[0-9]{2}))?", text)
    if not dates:
        raise ValueError("The period %r is not one of the forms: %s" % (text, FORMS))
    try:
        start = date.fromisoformat(dates.group(1))
        end = date.fromisoformat(dates.group(2) or dates.group(1))
    except ValueError:
        raise ValueError("The period %r has a date that does not exist" % text) from None
    if start > end:
        raise ValueError("The period %r ends before it starts" % text)
    if start > today:
        raise ValueError("The period %r has not started yet" % text)
    return start, min(end, today)


def local_date(ts: datetime, tz: tzinfo) -> date:
    return ts.astimezone(tz).date()


def in_period(ts: datetime, start: date, end: date, tz: tzinfo) -> bool:
    return start <= local_date(ts, tz) <= end
