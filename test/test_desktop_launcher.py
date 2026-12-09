import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_dlp_gui.install_launcher import desktop_quote, install


class TestDesktopLauncher(unittest.TestCase):
    def test_install_launcher_for_current_user(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'XDG_DATA_HOME': directory}):
            launcher = install()
            self.assertEqual(launcher, Path(directory) / 'applications/yt-dlp-desktop.desktop')
            contents = launcher.read_text(encoding='utf-8')
            self.assertIn('-m yt_dlp_gui', contents)
            self.assertIn('Icon=', contents)
            icon = next(line[5:] for line in contents.splitlines() if line.startswith('Icon='))
            self.assertTrue(Path(icon).is_file())

    def test_exec_quoting_handles_special_characters(self):
        self.assertEqual(desktop_quote('a b$%'), '"a b\\$%%"')
