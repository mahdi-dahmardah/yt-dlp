"""GUI queue tests using a local HTTP server; no external websites are contacted."""

import json
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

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
        window.source_type.setCurrentIndex(window.source_type.findData('playlist'))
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
        self.assertFalse(self.window.busy)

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
