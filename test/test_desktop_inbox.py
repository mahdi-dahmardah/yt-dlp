import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from yt_dlp_gui.inbox import InboxSettings, load_settings, save_settings, settings_path, sync_inbox
from yt_dlp_gui.queue import QueueStore
from yt_dlp_gui.scheduler import SchedulerWorker


class TestDesktopInbox(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.store = QueueStore(self.directory / 'queue.sqlite3')
        self.addCleanup(self.store.close)
        self.settings = InboxSettings('https://sample.vercel.app', 'test-token', str(self.directory), 360)
        save_settings(self.store.path, self.settings)
        self.item = {'id': str(uuid4()), 'url': 'https://youtu.be/el3E4MbxRqQ'}

    def test_settings_are_saved_for_the_local_user(self):
        self.assertEqual(load_settings(self.store.path), self.settings)
        self.assertEqual(settings_path(self.store.path).stat().st_mode & 0o777, 0o600)

    def test_forwarded_title_fills_missing_title_without_changing_job_or_acknowledgement(self):
        item = {**self.item, 'title': '  عنوان ویدئوی آزمایشی  '}
        self.store.add([{'url': item['url']}], self.directory, 360)
        original, = self.store.jobs()
        with patch('yt_dlp_gui.inbox.request_inbox', side_effect=[{'items': [item]}, {}]) as request:
            sync_inbox(self.store, self.settings)
        job, = self.store.jobs()
        self.assertEqual(job['id'], original['id'])
        self.assertEqual(job['title'], 'عنوان ویدئوی آزمایشی')
        request.assert_called_with(self.settings, 'DELETE', {**self.item, 'active': True})

    def test_retry_after_failed_acknowledgement_does_not_recreate_deleted_job(self):
        with patch('yt_dlp_gui.inbox.request_inbox', side_effect=[{'items': [self.item]}, TimeoutError]):
            with self.assertRaises(TimeoutError):
                sync_inbox(self.store, self.settings)
        jobs = self.store.jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]['url'], 'https://www.youtube.com/watch?v=el3E4MbxRqQ')
        self.assertEqual(jobs[0]['height'], 360)
        self.store.remove([jobs[0]['id']])

        reopened = QueueStore(self.store.path)
        self.addCleanup(reopened.close)
        with patch('yt_dlp_gui.inbox.request_inbox', side_effect=[{'items': [self.item]}, {}]) as request:
            sync_inbox(reopened, self.settings)
        self.assertEqual(reopened.jobs(), [])
        request.assert_called_with(self.settings, 'DELETE', {**self.item, 'active': False})

    def test_local_failure_does_not_acknowledge_or_consume_receipt(self):
        bad = {**self.item, 'url': 'file:///etc/passwd'}
        with patch('yt_dlp_gui.inbox.request_inbox', return_value={'items': [bad]}) as request:
            with self.assertRaises(ValueError):
                sync_inbox(self.store, self.settings)
        request.assert_called_once_with(self.settings, 'PUT', {'active': []})
        with patch('yt_dlp_gui.inbox.request_inbox', side_effect=[{'items': [self.item]}, {}]):
            sync_inbox(self.store, self.settings)
        self.assertEqual(len(self.store.jobs()), 1)

    def test_sync_reports_existing_videos_once_and_releases_removed_records(self):
        self.store.add([{'url': self.item['url']}], self.directory, 360)
        self.store.add([{'url': self.item['url']}], self.directory, 720)
        first, second = self.store.jobs()
        self.store.update(first['id'], 'completed', output_file=self.directory / 'video.mp4')
        self.store.update(second['id'], 'failed', error='offline')
        expected = hashlib.sha256(first['url'].encode()).hexdigest()
        with patch('yt_dlp_gui.inbox.request_inbox', return_value={'items': []}) as request:
            sync_inbox(self.store, self.settings)
            request.assert_called_once_with(self.settings, 'PUT', {'active': [expected]})
        self.store.remove([first['id'], second['id']])
        with patch('yt_dlp_gui.inbox.request_inbox', return_value={'items': []}) as request:
            sync_inbox(self.store, self.settings)
            request.assert_called_once_with(self.settings, 'PUT', {'active': []})

    def test_scheduler_receives_links_even_when_download_schedule_is_disabled(self):
        worker = SchedulerWorker(self.store.path)
        self.addCleanup(worker.close)
        with patch('yt_dlp_gui.scheduler.subprocess.Popen') as start:
            start.return_value.poll.return_value = None
            worker.tick()
            worker.tick()
            start.return_value.poll.return_value = 0
        self.assertIsNone(worker.process)
        start.assert_called_once()
        self.assertEqual(start.call_args.args[0][2:], ['yt_dlp_gui.inbox', '--queue', str(self.store.path)])

    def test_playlist_retries_after_restart_and_failed_ack_does_not_expand_again(self):
        item = {**self.item, 'url': 'https://www.youtube.com/playlist?list=PLtest'}
        entry = {'url': 'https://www.youtube.com/watch?v=el3E4MbxRqQ', 'title': 'Video'}
        with (
            patch('yt_dlp_gui.inbox.time.time', return_value=100),
            patch('yt_dlp_gui.inbox.request_inbox', return_value={'items': [item, self.item]}) as request,
            patch('yt_dlp_gui.inbox.inspect_inbox_playlist', side_effect=OSError),
        ):
            sync_inbox(self.store, self.settings)
        request.assert_called_with(self.settings, 'DELETE', {**self.item, 'active': True})
        self.assertIsNone(self.store.next_inbox_playlist(self.settings.endpoint, 159))

        reopened = QueueStore(self.store.path)
        self.addCleanup(reopened.close)
        with (
            patch('yt_dlp_gui.inbox.time.time', return_value=160),
            patch('yt_dlp_gui.inbox.request_inbox', side_effect=[{'items': [item]}, TimeoutError]),
            patch('yt_dlp_gui.inbox.inspect_inbox_playlist',
                  return_value=([entry], ('youtube:PLtest', 'Playlist'), False)),
        ):
            with self.assertRaises(TimeoutError):
                sync_inbox(reopened, self.settings)
        self.assertEqual(len(reopened.jobs()), 2)
        video, playlist_video = reopened.jobs()
        self.assertEqual(Path(video['destination']), self.directory)
        self.assertEqual(Path(playlist_video['destination']).parent, self.directory)
        self.assertTrue(Path(playlist_video['destination']).name.startswith('Playlist ['))
        completed, = reopened.recent_inbox_playlists(self.settings.endpoint)
        self.assertEqual((completed['state'], completed['added']), ('completed', 1))

        with (
            patch('yt_dlp_gui.inbox.request_inbox', side_effect=[{'items': [item]}, {}]) as request,
            patch('yt_dlp_gui.inbox.inspect_inbox_playlist') as inspect,
        ):
            sync_inbox(reopened, self.settings)
        inspect.assert_not_called()
        request.assert_called_with(self.settings, 'DELETE', {**item, 'active': False})
