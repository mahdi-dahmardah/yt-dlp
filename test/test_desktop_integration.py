"""GUI queue tests using a local HTTP server; no external websites are contacted."""

import json
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from functools import partial
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from yt_dlp_gui.downloads import QueueLease
from yt_dlp_gui.schedule import Schedule

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from yt_dlp_gui.app import DownloadWindow
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, 'Install the desktop extra')
class TestQueueInterface(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / 'queue.sqlite3'
        self.window = self.make_window()

    def make_window(self):
        window = DownloadWindow(queue_path=self.path)
        window.folder.setText(str(self.directory / 'downloads'))
        self.addCleanup(window.close)
        return window

    def wait_for(self, condition, timeout=20000):
        deadline = time.monotonic() + timeout / 1000
        while time.monotonic() < deadline:
            QApplication.processEvents()
            if condition():
                return
            # Release the GIL so the local HTTP server can stream concurrently.
            time.sleep(0.02)
        self.fail(f'Timed out: {self.window.status.text()}')

    def test_selection_settings_and_pending_queue_survive_window_restart(self):
        window = self.window
        window.url.setText('https://www.youtube.com/playlist?list=test')
        window.quality.setCurrentIndex(window.quality.findData(720))
        for index in range(3):
            window.parse_collection_line(json.dumps({
                'url': f'https://youtu.be/test{index}', 'title': f'Video {index}',
                'playlist_title': 'My playlist', 'duration': 5,
            }))
        window.check_entries(False)
        self.assertFalse(window.add_to_queue())
        window.preview.item(1, 0).setCheckState(Qt.CheckState.Checked)
        self.assertTrue(window.add_to_queue())
        self.assertFalse(window.add_to_queue())
        window.close()
        self.window = self.make_window()
        jobs = self.window.store.jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]['title'], 'Video 1')
        self.assertEqual(jobs[0]['height'], 720)
        self.assertEqual(jobs[0]['source'], 'My playlist')
        self.assertEqual(jobs[0]['status'], 'pending')
        destination = Path(jobs[0]['destination'])
        self.assertEqual(destination.parent, self.directory / 'downloads')
        self.assertTrue(destination.name.startswith('My playlist ['))
        self.assertFalse(self.window.busy)

        window = self.window
        window.url.setText('https://m.youtube.com/watch?v=test1&list=test')
        window.quality.setCurrentIndex(window.quality.findData(720))
        window.parse_collection_line(json.dumps({
            'url': 'https://youtu.be/test1', 'playlist_title': 'Renamed playlist', 'playlist_id': 'test',
        }))
        self.assertFalse(window.add_to_queue())
        self.assertEqual([job['destination'] for job in window.store.jobs()], [str(destination)])

    def test_playlist_downloads_share_a_folder_distinct_from_other_downloads(self):
        subprocess.run([
            'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=blue:s=64x64',
            '-t', '1', '-c:v', 'libx264', str(self.directory / 'first.mp4'),
        ], check=True, capture_output=True)
        shutil.copyfile(self.directory / 'first.mp4', self.directory / 'second.mp4')

        class Handler(SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=self.directory))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_port}'
        for name, videos in (('first.xml', ('first', 'second')), ('second.xml', ('first',))):
            items = ''.join(f'<item><title>{video}</title><enclosure url="{base}/{video}.mp4" '
                            f'type="video/mp4"/></item>' for video in videos)
            (self.directory / name).write_text(
                f'<rss version="2.0"><channel><title>آموزش / نمونه</title>{items}</channel></rss>',
                encoding='utf-8')

        window = self.window
        for path, count in (('first.xml', 2), ('second.xml', 1), ('first.mp4', 1)):
            window.url.setText(f'{base}/{path}')
            window.fetch_collection()
            self.wait_for(lambda: not window.loading and len(window.entries) == count)
            self.assertTrue(window.add_to_queue())

        window.run_queue()
        self.wait_for(lambda: not window.queue_running and not window.busy)
        jobs = window.store.jobs()
        self.assertEqual([job['status'] for job in jobs], ['completed'] * 4)
        first, second, other_playlist, single = [Path(job['output_file']) for job in jobs]
        self.assertTrue(all(path.is_file() for path in (first, second, other_playlist, single)))
        root = self.directory / 'downloads'
        self.assertEqual(first.parent, second.parent)
        self.assertEqual(first.parent.parent, root)
        self.assertTrue(first.parent.name.startswith('آموزش'))
        self.assertEqual(other_playlist.parent.parent, root)
        self.assertNotEqual(other_playlist.parent, first.parent)
        self.assertEqual(single.parent, root)

    def test_schedule_fields_save_and_restore_without_starting_downloads(self):
        window = self.window
        window.schedule_enabled.setChecked(True)
        self.assertTrue(window.schedule_daily.isChecked())
        self.assertTrue(window.save_schedule())
        self.assertTrue(window.store.schedule().enabled)
        self.assertFalse(window.busy)
        window.close()
        self.window = self.make_window()
        self.assertTrue(self.window.schedule_enabled.isChecked())
        self.assertEqual(self.window.schedule_start.time().toString('HH:mm'), '23:00')
        self.assertEqual(self.window.schedule_end.time().toString('HH:mm'), '06:00')

    def test_channel_page_saves_defaults_and_can_pause_saved_channel(self):
        window = self.window
        window.channels_nav.click()
        self.assertIs(window.pages.currentWidget(), window.channel_view)
        view = window.channel_view
        view.add_channel.click()
        self.assertTrue(view.future.isChecked())
        view.link.setText('https://www.youtube.com/@sample')
        view.folder.setText(str(self.directory))
        view.save_channel.click()
        channel, = view.store.all()
        self.assertFalse(channel['include_existing'])
        self.assertFalse(window.store.jobs())
        view.toggle(channel)
        window.close()
        self.window = self.make_window()
        self.assertFalse(self.window.channel_view.store.get(channel['id'])['active'])

    def test_editing_inspected_link_discards_the_previous_playlist(self):
        window = self.window
        window.url.setText('https://www.youtube.com/playlist?list=first')
        window.parse_collection_line(json.dumps({'url': 'https://youtu.be/first', 'title': 'First'}))
        window.finish_inspection()
        self.assertTrue(window.add_button.isEnabled())
        window.url.setText('https://www.youtube.com/playlist?list=second')
        self.assertFalse(window.add_button.isEnabled())
        self.assertFalse(window.add_to_queue())
        self.assertFalse(window.store.jobs())

    def test_failed_filter_and_row_retry_only_change_selected_item(self):
        window = self.window
        window.store.add([{'url': f'https://youtu.be/{i}'} for i in range(3)], self.directory, 720)
        first, second, pending = window.store.jobs()
        for job in (first, second):
            window.store.update(job['id'], 'failed', error='Offline')
        window.refresh_queue()
        next(control for control in window.queue_view.filters.buttons() if control.text() == 'ناموفق').click()
        self.assertEqual(window.queue_view.rows_layout.count(), 3)  # Two rows and the stretch
        window.queue_view.retry.emit(first['id'])
        self.assertEqual(window.queue_view.rows_layout.count(), 2)
        self.assertEqual([job['status'] for job in window.store.jobs()], ['pending', 'failed', 'pending'])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Requires FFmpeg')
    def test_row_start_downloads_only_that_item_and_exposes_link_actions(self):
        from PySide6.QtWidgets import QPushButton

        window = self.window
        urls = ['https://example.com/first.mp4', 'https://example.com/second.mp4']
        window.store.add([{'url': url} for url in urls], self.directory, 360)
        window.refresh_queue()
        second = window.queue_view.rows_layout.itemAt(1).widget()
        controls = {control.text(): control for control in second.findChildren(QPushButton)}
        self.assertNotIn('جزئیات', controls)
        controls['کپی لینک'].click()
        self.assertEqual(QApplication.clipboard().text(), urls[1])

        sample = self.directory / 'second.mp4'
        code = (f'from pathlib import Path; Path({str(sample)!r}).write_bytes(b"video"); '
                f'print({("GUI_FILE " + json.dumps(str(sample)))!r})')
        with patch('yt_dlp_gui.app.download_command', return_value=[sys.executable, '-c', code]) as command:
            controls['دانلود'].click()
            self.wait_for(lambda: not window.queue_running and not window.busy)
        command.assert_called_once()
        self.assertEqual(command.call_args.args[0]['url'], urls[1])
        self.assertEqual([job['status'] for job in window.store.jobs()], ['pending', 'completed'])

        window.queue_view.filter_buttons['completed'].click()
        completed = window.queue_view.rows_layout.itemAt(0).widget()
        next(control for control in completed.findChildren(QPushButton) if control.text() == 'حذف').click()
        self.assertTrue(sample.is_file())
        self.assertEqual([job['url'] for job in window.store.jobs()], [urls[0]])

    def test_queue_order_and_completed_history_use_their_own_sorting(self):
        from PySide6.QtWidgets import QLabel

        window = self.window
        titles = ['ناموفق', 'بعدی', 'در حال اجرا', 'تکمیل تازه', 'تکمیل قبلی', 'تکمیل قدیمی', 'در انتظار دوم']
        window.store.add([{'url': f'https://youtu.be/queue{i}', 'title': title} for i, title in enumerate(titles)],
                         self.directory, 720)
        failed, pending, active, newest, earlier, legacy, last = window.store.jobs()
        sample = self.directory / 'sample.mp4'
        sample.write_bytes(b'test')
        window.store.update(failed['id'], 'failed', error='Offline')
        window.store.update(active['id'], 'downloading')
        for job in (newest, earlier, legacy):
            window.store.update(job['id'], 'completed', output_file=sample)
            self.assertTrue(next(item['completed_at'] for item in window.store.jobs() if item['id'] == job['id']))
        with window.store.db:
            window.store.db.executemany('UPDATE jobs SET created_at=?, completed_at=? WHERE id=?', [
                ('2026-12-07 08:00:00', '2026-12-07 22:00:00', newest['id']),
                ('2026-12-07 10:00:00', '2026-12-07 21:00:00', earlier['id']),
                ('2026-12-07 09:00:00', None, legacy['id']),
            ])

        def visible_titles():
            layout = window.queue_view.rows_layout
            rows = [layout.itemAt(index).widget() for index in range(layout.count() - 1)]
            return [item.text() for row in rows for item in row.findChildren(QLabel) if item.property('role') == 'title']

        window.refresh_queue()
        self.assertEqual(visible_titles(), [active['title'], pending['title'], last['title'], failed['title']])
        window.queue_view.filter_buttons['completed'].click()
        self.assertEqual(visible_titles(), [newest['title'], earlier['title'], legacy['title']])
        self.assertTrue(sample.is_file())

        window.queue_view.filter_buttons[None].click()
        window.store.update(active['id'], 'completed', output_file=sample)
        window.refresh_queue()
        self.assertNotIn(active['title'], visible_titles())
        window.queue_view.filter_buttons['completed'].click()
        self.assertIn(active['title'], visible_titles())

    def test_clear_completed_history_preserves_other_jobs_and_files(self):
        from PySide6.QtWidgets import QMessageBox

        window = self.window
        window.store.add([{'url': f'https://youtu.be/clear{i}'} for i in range(4)], self.directory, 720)
        completed, completed2, pending, failed = window.store.jobs()
        sample = self.directory / 'download.mp4'
        sample.write_bytes(b'video')
        for job in (completed, completed2):
            window.store.update(job['id'], 'completed', output_file=sample)
        window.store.update(failed['id'], 'failed', error='Offline')
        window.refresh_queue()
        window.queue_view.filter_buttons['completed'].click()
        control = window.queue_view.clear_completed_button
        self.assertTrue(control.isEnabled())
        with patch('yt_dlp_gui.app.QMessageBox.question', return_value=QMessageBox.StandardButton.No):
            control.click()
        self.assertEqual(len(window.store.jobs()), 4)
        with patch('yt_dlp_gui.app.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            control.click()
        self.assertEqual([job['id'] for job in window.store.jobs()], [pending['id'], failed['id']])
        self.assertTrue(sample.is_file())
        self.assertFalse(control.isEnabled())

    def test_stop_pauses_only_this_night(self):
        window = self.window
        window.clock = lambda: datetime(2026, 12, 8, 1, 0, tzinfo=ZoneInfo('Asia/Kabul'))
        window.store.save_schedule(Schedule(enabled=True))
        window.stop_queue()
        schedule = window.store.schedule()
        self.assertTrue(schedule.enabled)
        self.assertIsNone(schedule.active_window(window.clock()))
        self.assertEqual(schedule.next_window(window.clock())[0].day, 8)

    def test_opening_gui_does_not_reset_an_active_background_job(self):
        self.window.store.add([{'url': 'https://example.com/video.mp4'}], self.directory, 360)
        self.window.store.claim_next()
        lease = QueueLease(self.path)
        self.assertTrue(lease.acquire())
        self.addCleanup(lease.release)
        self.window.close()
        self.window = self.make_window()
        self.assertEqual(self.window.store.jobs()[0]['status'], 'downloading')
        self.window.poll_background()
        self.assertTrue(self.window.external_active)
        self.assertFalse(self.window.run_button.isEnabled())
        self.assertTrue(self.window.stop_button.isEnabled())

    def test_equal_schedule_times_are_rejected_without_overwriting_saved_settings(self):
        window = self.window
        original = window.store.schedule()
        window.schedule_start.setTime(window.schedule_end.time())
        self.assertFalse(window.save_schedule())
        self.assertEqual(window.store.schedule(), original)

    def test_service_failure_does_not_claim_schedule_was_enabled(self):
        window = self.window
        def fail_service(path):
            raise RuntimeError('User service manager is unavailable')
        window.service_installer = fail_service
        window.schedule_enabled.setChecked(True)
        self.assertFalse(window.save_schedule())
        self.assertFalse(window.store.schedule().enabled)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Requires FFmpeg')
    def test_interrupted_file_resumes_after_restart_and_queue_continues_after_error(self):
        source = self.directory / 'source.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=blue:s=320x180:r=10',
            '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100',
            '-t', '3', '-c:v', 'libx264', '-c:a', 'aac', '-shortest', str(source),
        ], check=True, capture_output=True)
        # A valid MP4 padding box keeps the transfer long enough to interrupt
        # after network/file buffering, without needing a large encoded video.
        content = source.read_bytes() + struct.pack('>I4s', 1024 * 1024 + 8, b'free') + bytes(1024 * 1024)
        ranges = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == '/bad':
                    self.send_response(404)
                    self.end_headers()
                    return
                header = self.headers.get('Range')
                offset = int(header.split('=')[1].split('-')[0]) if header else 0
                if offset:
                    ranges.append(offset)
                self.send_response(206 if offset else 200)
                self.send_header('Content-Type', 'video/mp4')
                self.send_header('Content-Length', str(len(content) - offset))
                self.send_header('Accept-Ranges', 'bytes')
                if offset:
                    self.send_header('Content-Range', f'bytes {offset}-{len(content) - 1}/{len(content)}')
                self.end_headers()
                try:
                    for start in range(offset, len(content), 16384):
                        self.wfile.write(content[start:start + 16384])
                        self.wfile.flush()
                        time.sleep(0.03)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_port}'
        self.window.store.add([{'url': f'{base}/first.mp4'}], self.window.folder.text(), None)
        self.window.run_queue()
        self.wait_for(lambda: any(p.stat().st_size > 0 for p in self.directory.rglob('*.part')))
        self.window.close()
        self.window = self.make_window()
        self.assertEqual(self.window.store.jobs()[0]['status'], 'pending')
        self.window.store.add([{'url': f'{base}/bad'}, {'url': f'{base}/second.mp4'}], self.window.folder.text(), None)
        self.window.run_queue()
        self.wait_for(lambda: not self.window.queue_running and not self.window.busy)
        jobs = self.window.store.jobs()
        self.assertEqual([job['status'] for job in jobs], ['completed', 'failed', 'completed'])
        self.assertTrue(ranges, 'The interrupted file was restarted instead of resumed')
        for job in (jobs[0], jobs[2]):
            self.assertEqual(Path(job['output_file']).read_bytes(), content)
        self.window.close()
        self.window = self.make_window()
        self.assertEqual([job['status'] for job in self.window.store.jobs()], ['completed', 'failed', 'completed'])


if __name__ == '__main__':
    unittest.main()
