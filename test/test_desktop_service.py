import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_dlp_gui.service import SERVICE_NAME, install_user_service, service_text


class TestSchedulerService(unittest.TestCase):
    def test_unit_runs_without_display_and_cleans_up_all_child_processes(self):
        text = service_text('/tmp/a queue/queue.sqlite3')
        self.assertIn('-m yt_dlp_gui.scheduler --queue "/tmp/a queue/queue.sqlite3"', text)
        self.assertIn('KillMode=control-group', text)
        self.assertIn('WantedBy=default.target', text)
        self.assertNotIn('DISPLAY=', text)
        self.assertNotIn('WorkingDirectory="', text)

    def test_installs_only_a_user_service_and_does_not_restart_unchanged_unit(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'XDG_CONFIG_HOME': directory}):
            with patch('yt_dlp_gui.service.subprocess.run') as run:
                path = install_user_service('/tmp/queue.sqlite3')
                self.assertEqual(path, Path(directory) / 'systemd/user' / SERVICE_NAME)
                self.assertTrue(path.is_file())
                self.assertEqual(run.call_count, 3)
                self.assertTrue(all('--user' in call.args[0] for call in run.call_args_list))
                run.reset_mock()
                install_user_service('/tmp/queue.sqlite3')
                self.assertEqual(run.call_count, 2)


if __name__ == '__main__':
    unittest.main()
