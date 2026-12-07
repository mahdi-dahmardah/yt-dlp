import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from PySide6.QtWidgets import QApplication
    from yt_dlp_gui.app import DownloadWindow
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, 'Install the desktop extra to test the GUI')
class TestDesktopValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.window = DownloadWindow(queue_path=Path(directory.name) / 'queue.sqlite3')
        self.addCleanup(self.window.close)

    def test_invalid_links_do_not_start_a_download(self):
        for url in ('', 'not a url', 'file:///etc/passwd', 'https://[broken'):
            with self.subTest(url=url):
                self.window.url.setText(url)
                self.window.submit_dialog(start=True)
                self.assertFalse(self.window.busy)
                self.assertIn('لینک معتبر', self.window.status.text())
                self.assertTrue(self.window.fetch_button.isEnabled())

    def test_missing_ffmpeg_has_actionable_message(self):
        self.window.url.setText('https://www.youtube.com/watch?v=example')
        with patch('yt_dlp_gui.app.shutil.which', return_value=None):
            self.window.submit_dialog(start=True)
        self.assertFalse(self.window.busy)
        self.assertIn('FFmpeg', self.window.status.text())

    def test_file_cannot_be_used_as_download_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'a-file'
            target.write_text('keep me', encoding='utf-8')
            self.window.url.setText('https://www.youtube.com/watch?v=example')
            self.window.folder.setText(os.fspath(target))
            with patch('yt_dlp_gui.app.shutil.which', return_value='/usr/bin/tool'):
                self.window.submit_dialog(start=True)
            self.assertFalse(self.window.busy)
            self.assertIn('قابل نوشتن نیست', self.window.status.text())
            self.assertEqual(target.read_text(), 'keep me')


if __name__ == '__main__':
    unittest.main()
