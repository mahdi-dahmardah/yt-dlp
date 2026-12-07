import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from yt_dlp_gui.queue import QueueStore
from yt_dlp_gui.schedule import Schedule


class TestNightSchedule(unittest.TestCase):
    def setUp(self):
        self.schedule = Schedule(enabled=True)

    def now(self, text):
        return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo('Asia/Kabul'))

    def test_nightly_is_the_default_but_requires_activation(self):
        self.assertTrue(Schedule().daily)
        self.assertFalse(Schedule().enabled)

    def test_night_window_crosses_midnight(self):
        for stamp in ('2026-12-07T23:00', '2026-12-08T00:01', '2026-12-08T05:59'):
            self.assertIsNotNone(self.schedule.active_window(self.now(stamp)))
        for stamp in ('2026-12-07T22:59', '2026-12-08T06:00', '2026-12-08T12:00'):
            self.assertIsNone(self.schedule.active_window(self.now(stamp)))

    def test_daytime_window_and_exact_end(self):
        schedule = replace(self.schedule, start='01:00', end='05:00')
        self.assertIsNotNone(schedule.active_window(self.now('2026-12-08T01:00')))
        self.assertIsNone(schedule.active_window(self.now('2026-12-08T05:00')))

    def test_utc_is_converted_to_kabul(self):
        self.assertIsNotNone(self.schedule.active_window(datetime(2026, 12, 7, 19, 0, tzinfo=timezone.utc)))

    def test_next_run_and_next_night(self):
        start, end = self.schedule.next_window(self.now('2026-12-08T06:00'))
        self.assertEqual(start.isoformat(), '2026-12-08T23:00:00+04:30')
        self.assertEqual(end.day, 9)

    def test_stop_for_this_night_does_not_restart_until_tomorrow(self):
        schedule = replace(self.schedule, paused_until='2026-12-08T06:00:00+04:30')
        self.assertIsNone(schedule.active_window(self.now('2026-12-08T02:00')))
        self.assertEqual(schedule.next_window(self.now('2026-12-08T02:00'))[0].day, 8)
        self.assertIsNotNone(schedule.active_window(self.now('2026-12-08T23:00')))

    def test_one_off_runs_on_only_the_selected_night(self):
        schedule = replace(self.schedule, daily=False, one_date='2026-12-07')
        self.assertIsNotNone(schedule.active_window(self.now('2026-12-08T01:00')))
        self.assertIsNone(schedule.active_window(self.now('2026-12-08T23:00')))
        self.assertTrue(schedule.expired(self.now('2026-12-08T06:00')))
        self.assertIsNone(schedule.next_window(self.now('2026-12-08T06:00')))

    def test_settings_survive_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'queue.sqlite3'
            store = QueueStore(path)
            store.save_schedule(self.schedule)
            store.close()
            store = QueueStore(path)
            self.assertEqual(store.schedule(), self.schedule)
            store.close()

    def test_invalid_times_and_ambiguous_naive_clock_are_rejected(self):
        for values in ({'start': '06:00'}, {'start': '25:00'}, {'start': '01:00:10'}, {'daily': False}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                Schedule(**values)
        with self.assertRaises(ValueError):
            self.schedule.active_window(datetime(2026, 12, 7))


if __name__ == '__main__':
    unittest.main()
