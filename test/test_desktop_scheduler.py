import json
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from yt_dlp_gui.downloads import QueueLease
from yt_dlp_gui.schedule import Schedule
from yt_dlp_gui.scheduler import SchedulerWorker


class TestBackgroundScheduler(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.now = datetime(2026, 12, 7, 23, 0, tzinfo=ZoneInfo('Asia/Kabul'))
        self.worker = SchedulerWorker(self.directory / 'queue.sqlite3', clock=lambda: self.now)
        self.addCleanup(self.worker.close)
        self.worker.store.save_schedule(Schedule(enabled=True))
        self.worker.store.add([{'url': 'https://example.com/test.mp4'}], self.directory, 360)

    def command(self, code):
        return patch('yt_dlp_gui.scheduler.download_command', return_value=[sys.executable, '-c', code])

    def wait_for(self, condition):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            self.worker.tick()
            if condition():
                return
            time.sleep(0.02)
        self.fail('Scheduler did not reach the expected state')

    def test_no_start_before_window(self):
        self.now = self.now.replace(hour=22)
        self.worker.tick()
        self.assertIsNone(self.worker.process)
        self.assertEqual(self.worker.store.jobs()[0]['status'], 'pending')

    def test_scans_channels_before_starting_queue_and_stops_scan_at_cutoff(self):
        self.worker.channels.add('https://www.youtube.com/@sample', self.directory, 360)
        scanner = [sys.executable, '-c', 'import time; time.sleep(30)']
        with patch('yt_dlp_gui.scheduler.check_command', return_value=scanner) as check:
            self.now = self.now.replace(hour=22)
            self.worker.tick()
            self.assertIsNone(self.worker.channel_check)
            self.now = self.now.replace(hour=23)
            self.worker.tick()
            check.assert_called_once_with(self.worker.store.path, 1, scheduled=True)
            self.assertIsNotNone(self.worker.channel_check)
            self.assertIsNone(self.worker.process)
            self.assertEqual(self.worker.store.jobs()[0]['status'], 'pending')
            self.now = self.now.replace(day=8, hour=6)
            self.worker.tick()
        self.assertIsNone(self.worker.channel_check)
        self.assertIsNone(self.worker.channels.get(1)['checked_at'])

    def test_completes_in_background_and_saves_history(self):
        output = self.directory / 'finished.mp4'
        subtitles = [str(output.with_suffix('.en.srt'))]
        code = (f'from pathlib import Path; import json; p=Path({str(output)!r}); '
                'p.write_bytes(b"downloaded"); print("GUI_FILE " + json.dumps(str(p)), flush=True); '
                f'print({("GUI_SUBTITLE_FILES " + json.dumps(subtitles))!r}, flush=True)')
        with self.command(code):
            self.wait_for(lambda: self.worker.store.jobs()[0]['status'] == 'completed')
        self.assertEqual(output.read_bytes(), b'downloaded')
        self.assertEqual(json.loads(self.worker.store.jobs()[0]['subtitle_files']), subtitles)

    def test_end_time_stops_process_preserves_partial_and_releases_queue(self):
        partial = self.directory / 'video.part'
        code = f'from pathlib import Path; import time; Path({str(partial)!r}).write_bytes(b"partial"); time.sleep(30)'
        with self.command(code):
            self.wait_for(partial.exists)
            self.now = self.now.replace(day=8, hour=6)
            self.worker.tick()
        self.assertIsNone(self.worker.process)
        self.assertEqual(self.worker.store.jobs()[0]['status'], 'pending')
        self.assertEqual(partial.read_bytes(), b'partial')
        lease = QueueLease(self.worker.store.path)
        self.assertTrue(lease.acquire())
        lease.release()

    def test_disabling_schedule_stops_active_download(self):
        with self.command('import time; time.sleep(30)'):
            self.worker.tick()
            self.worker.store.save_schedule(Schedule(enabled=False))
            self.worker.tick()
        self.assertIsNone(self.worker.process)
        self.assertEqual(self.worker.store.jobs()[0]['status'], 'pending')

    def test_pause_for_current_night_stops_and_does_not_restart(self):
        with self.command('import time; time.sleep(30)'):
            self.worker.tick()
            self.worker.store.save_schedule(replace(Schedule(enabled=True), paused_until='2026-12-08T06:00:00+04:30'))
            self.worker.tick()
            self.worker.tick()
        self.assertIsNone(self.worker.process)

    def test_manual_worker_lock_prevents_duplicate_start_or_recovery(self):
        lease = QueueLease(self.worker.store.path)
        self.assertTrue(lease.acquire())
        try:
            job = self.worker.store.claim_next()
            self.worker.tick()
            self.assertIsNone(self.worker.process)
            self.assertEqual(self.worker.store.jobs()[0]['status'], 'downloading')
            self.worker.store.update(job['id'], 'pending')
        finally:
            lease.release()

    def test_one_off_disables_itself_at_end(self):
        self.worker.store.save_schedule(Schedule(enabled=True, daily=False, one_date='2026-12-07'))
        self.now = self.now.replace(day=8, hour=6)
        self.worker.tick()
        self.assertFalse(self.worker.store.schedule().enabled)

    def test_failed_item_does_not_block_next(self):
        self.worker.store.add([{'url': 'https://example.com/second.mp4'}], self.directory, 360)
        output = self.directory / 'second.mp4'
        good = f'from pathlib import Path; Path({str(output)!r}).write_bytes(b"ok"); print({("GUI_FILE " + json.dumps(str(output)))!r})'
        with patch('yt_dlp_gui.scheduler.download_command', side_effect=[
            [sys.executable, '-c', 'raise SystemExit(1)'], [sys.executable, '-c', good],
        ]):
            self.wait_for(lambda: [j['status'] for j in self.worker.store.jobs()] == ['failed', 'completed'])

    def test_retries_wait_persist_and_stop_after_three(self):
        with self.command('raise SystemExit(1)') as command:
            for index, delay in enumerate((60, 180, 600)):
                self.wait_for(lambda: self.worker.store.jobs()[0]['status'] == 'failed')
                job, = self.worker.store.jobs()
                self.assertEqual(job['retry_count'], index + 1)
                self.assertEqual(job['retry_at'], self.now.timestamp() + delay)
                self.worker.close()
                self.worker = SchedulerWorker(self.directory / 'queue.sqlite3', clock=lambda: self.now)
                self.addCleanup(self.worker.close)
                self.now += timedelta(seconds=delay - 1)
                self.worker.tick()
                self.assertIsNone(self.worker.process)
                self.now += timedelta(seconds=1)
                self.worker.tick()
                self.assertIsNotNone(self.worker.process)
            self.wait_for(lambda: self.worker.store.jobs()[0]['status'] == 'failed')
            self.assertIsNone(self.worker.store.jobs()[0]['retry_at'])
            self.now += timedelta(minutes=30)
            self.worker.tick()
            self.assertIsNone(self.worker.process)
            self.assertEqual(command.call_count, 4)
        self.worker.store.retry_failed()
        job, = self.worker.store.jobs()
        self.assertEqual(job['retry_count'], 0)
        self.assertIsNone(job['retry_at'])

    def test_due_retry_waits_until_next_window_and_recovers(self):
        self.now = self.now.replace(day=8, hour=5, minute=59, second=45)
        with self.command('raise SystemExit(1)'):
            self.wait_for(lambda: self.worker.store.jobs()[0]['status'] == 'failed')
        self.now = self.now.replace(hour=6, minute=1)
        self.worker.tick()
        self.assertIsNone(self.worker.process)
        self.assertIsNotNone(self.worker.store.jobs()[0]['retry_at'])
        self.now = self.now.replace(hour=23)
        output = self.directory / 'recovered.mp4'
        code = (f'from pathlib import Path; Path({str(output)!r}).write_bytes(b"ok"); '
                f'print({("GUI_FILE " + json.dumps(str(output)))!r})')
        with self.command(code):
            self.wait_for(lambda: self.worker.store.jobs()[0]['status'] == 'completed')
        self.assertIsNone(self.worker.store.jobs()[0]['retry_at'])

    def test_outage_pauses_queue_across_restart_without_consuming_retries(self):
        self.worker.store.add([{'url': 'https://example.com/second.mp4'}], self.directory, 360)
        self.worker.check_internet = lambda: False
        with self.command('print("ERROR: Network is unreachable"); raise SystemExit(1)') as command:
            self.wait_for(self.worker.store.waiting_for_internet)
            self.now += timedelta(minutes=2)
            self.worker.tick()
            self.assertEqual(command.call_count, 1)
        failed, pending = self.worker.store.jobs()
        self.assertEqual(failed['retry_count'], 0)
        self.assertEqual(pending['status'], 'pending')
        self.worker.close()
        self.worker = SchedulerWorker(self.directory / 'queue.sqlite3', clock=lambda: self.now,
                                      check_internet=lambda: True)
        self.addCleanup(self.worker.close)
        self.assertTrue(self.worker.store.waiting_for_internet())
        self.now = self.now.replace(day=8, hour=6)
        self.worker.tick()
        self.assertTrue(self.worker.store.waiting_for_internet())
        self.assertIsNone(self.worker.process)
        self.now = self.now.replace(hour=23)
        output = self.directory / 'restored.mp4'
        script = f'open({str(output)!r}, "wb").close(); print({("GUI_FILE " + json.dumps(str(output)))!r})'
        with self.command(script) as command:
            self.wait_for(lambda: all(job['status'] == 'completed' for job in self.worker.store.jobs()))
            self.assertEqual(command.call_count, 2)
        self.assertFalse(self.worker.store.waiting_for_internet())

    def test_private_video_needs_action_but_reachable_host_timeout_retries(self):
        self.worker.check_internet = lambda: True
        self.worker.store.add([{'url': 'https://example.com/timeout.mp4'}], self.directory, 360)
        with patch('yt_dlp_gui.scheduler.download_command', side_effect=[
            [sys.executable, '-c', 'print("ERROR: Private video"); raise SystemExit(1)'],
            [sys.executable, '-c', 'print("ERROR: Connection timed out"); raise SystemExit(1)'],
        ]):
            self.wait_for(lambda: all(job['status'] == 'failed' for job in self.worker.store.jobs()))
        private, timeout = self.worker.store.jobs()
        self.assertIsNone(private['retry_at'])
        self.assertIn('دسترسی به ویدئو', private['error'])
        self.assertEqual(timeout['retry_at'], self.now.timestamp() + 60)
        self.assertFalse(self.worker.store.waiting_for_internet())


if __name__ == '__main__':
    unittest.main()
