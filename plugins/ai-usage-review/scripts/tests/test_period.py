from __future__ import annotations

import json
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from aiur import config
from aiur.period import in_period, local_date, parse

TODAY = date(2026, 12, 23)
JST = timezone(timedelta(hours=9))
PLUGIN_JSON = Path(__file__).resolve().parents[2] / ".claude-plugin" / "plugin.json"


class PeriodTest(unittest.TestCase):
    def test_last_week_is_monday_to_sunday(self):
        for today in (date(2026, 12, 21), date(2026, 12, 26), date(2026, 12, 27)):
            self.assertEqual(parse("last-week", today, None),
                             (date(2026, 12, 14), date(2026, 12, 20)))

    def test_days_end_yesterday(self):
        self.assertEqual(parse("7d", TODAY, None), (date(2026, 12, 16), date(2026, 12, 22)))
        self.assertEqual(parse("1d", TODAY, None), (date(2026, 12, 22), date(2026, 12, 22)))

    def test_dates_include_both_ends_and_stop_today(self):
        for text, start, end in (("2026-12-01..2026-12-15", (12, 1), (12, 15)),
                                 ("2026-12-05", (12, 5), (12, 5)),
                                 ("2026-12-20..2026-12-31", (12, 20), (12, 23)),
                                 ("2026-12-23", (12, 23), (12, 23))):
            self.assertEqual(parse(text, TODAY, None), (date(2026, *start), date(2026, *end)))

    def test_all_runs_from_the_oldest_day_to_today(self):
        self.assertEqual(parse("all", TODAY, date(2026, 10, 28)), (date(2026, 10, 28), TODAY))
        self.assertEqual(parse("all", TODAY, None), (TODAY, TODAY))

    def test_wrong_periods_are_refused(self):
        for text in ("", "0d", "-3d", "7", "7D", "week", "2026-12-15..2026-12-01", "2026-02-30",
                     "2026-12-24", "2026-12-01..", "2026/12/01", "999999d", "99999999d"):
            with self.assertRaises(ValueError, msg=text):
                parse(text, TODAY, None)

    def test_local_date_converts_timezone(self):
        ts = datetime(2026, 12, 20, 15, 30, tzinfo=timezone.utc)
        self.assertEqual(local_date(ts, JST), date(2026, 12, 21))

    def test_sunday_late_night_jst_belongs_to_that_week(self):
        ts = datetime(2026, 12, 20, 14, 30, tzinfo=timezone.utc)  # Sunday 23:30 JST
        self.assertTrue(in_period(ts, date(2026, 12, 14), date(2026, 12, 20), JST))

    def test_monday_after_midnight_jst_is_next_week(self):
        ts = datetime(2026, 12, 20, 15, 30, tzinfo=timezone.utc)  # Monday 0:30 JST
        self.assertFalse(in_period(ts, date(2026, 12, 14), date(2026, 12, 20), JST))

    def test_plugin_version_matches_config(self):
        data = json.loads(PLUGIN_JSON.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], config.SKILL_VERSION)


class ConfigTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(config.SKILL_VERSION, "0.3.0")
        self.assertEqual(config.DEFAULT_MODEL, "claude-sonnet-5-6")
        self.assertEqual(config.DEFAULT_EFFORT, "medium")
        self.assertEqual(config.LANGS, ("en", "ja"))
        self.assertEqual(config.WORK_DIR_NAME, "aiur-classify")
        self.assertEqual(config.TOKEN_BUDGET, 400_000)

    def test_paths(self):
        home = Path.home()
        self.assertEqual(config.output_dir(), home / "ai-usage-review")
        self.assertEqual(config.work_dir(), home / ".cache" / "ai-usage-review" / "aiur-classify")
        self.assertEqual(config.settings_path().name, "settings.json")

    def test_settings_path_on_windows(self):
        with mock.patch.object(config.sys, "platform", "win32"), \
                mock.patch.dict(os.environ, {"APPDATA": "/fake/Roaming"}):
            self.assertEqual(config.settings_path(),
                             Path("/fake/Roaming/ai-usage-review/settings.json"))
        with mock.patch.object(config.sys, "platform", "win32"), \
                mock.patch.dict(os.environ):
            os.environ.pop("APPDATA", None)
            self.assertEqual(config.settings_path(), Path.home() / "AppData" / "Roaming"
                             / "ai-usage-review" / "settings.json")


if __name__ == "__main__":
    unittest.main()
