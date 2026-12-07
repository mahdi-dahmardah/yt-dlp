import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from yt_dlp_gui.channel_store import ChannelStore, channel_url, next_channel_check
from yt_dlp_gui.channels import channel_snapshot, check_channel
from yt_dlp_gui.queue import QueueStore
from yt_dlp_gui.schedule import Schedule


CHANNEL_ID = 'UCiu-3thuViMebBjw_5nWYrA'
VIDEO_A = 'gHKT4uU8Zng'
VIDEO_B = 'f6HNySwZV4c'
NOW = datetime(2026, 12, 7, 18, 30, tzinfo=timezone.utc)


def snapshot(*ids):
    return CHANNEL_ID, 'Channel', [
        {'id': video_id, 'url': f'https://www.youtube.com/watch?v={video_id}', 'title': video_id}
        for video_id in ids
    ]


class TestChannelFollowing(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.queue = QueueStore(Path(directory.name) / 'queue.sqlite3')
        self.addCleanup(self.queue.close)
        self.channels = ChannelStore(self.queue)
        self.folder = directory.name

    def add(self, *, backlog=False):
        return self.channels.add('https://www.youtube.com/@sample', self.folder, 720, backlog)

    def test_baseline_and_seen_ids_survive_restart_and_queue_removal(self):
        channel_id = self.add()
        self.assertEqual(self.channels.record(self.channels.get(channel_id), snapshot(VIDEO_A), NOW), 0)
        self.assertFalse(self.queue.jobs())
        reopened = QueueStore(self.queue.path)
        self.addCleanup(reopened.close)
        channels = ChannelStore(reopened)
        self.assertEqual(channels.record(channels.get(channel_id), snapshot(VIDEO_A, VIDEO_B), NOW), 1)
        job, = reopened.jobs()
        self.assertTrue(job['url'].endswith(VIDEO_B))
        self.assertEqual((job['source'], job['height'], job['destination']), ('Channel', 720, self.folder))
        reopened.remove([job['id']])
        channels.record(channels.get(channel_id), snapshot(VIDEO_A, VIDEO_B), NOW)
        self.assertFalse(reopened.jobs())

    def test_backlog_and_existing_manual_job_deduplicate(self):
        channel_id = self.add(backlog=True)
        self.queue.add(snapshot(VIDEO_A)[2], self.folder, 720)
        self.assertEqual(self.channels.record(self.channels.get(channel_id), snapshot(VIDEO_A, VIDEO_B), NOW), 1)
        self.assertEqual(len(self.queue.jobs()), 2)

    def test_failed_fetch_leaves_baseline_uninitialized(self):
        channel_id = self.add()

        def offline(url):
            raise OSError('offline')

        self.assertFalse(check_channel(self.queue, channel_id, offline))
        channel = self.channels.get(channel_id)
        self.assertEqual(channel['last_error'], 'offline')
        self.assertFalse(channel['initialized'])
        self.assertTrue(check_channel(self.queue, channel_id, lambda url: snapshot(VIDEO_A)))
        self.assertFalse(self.queue.jobs())

    def test_edit_or_pause_discards_in_flight_result(self):
        channel_id = self.add(backlog=True)
        previous = self.channels.get(channel_id)
        self.channels.edit(channel_id, self.folder, 360)
        self.assertIsNone(self.channels.record(previous, snapshot(VIDEO_A), NOW))
        edited = self.channels.get(channel_id)
        self.channels.set_active(channel_id, False)
        self.assertIsNone(self.channels.record(edited, snapshot(VIDEO_A), NOW))
        self.assertFalse(self.queue.jobs())

    def test_alternate_links_resolving_to_same_channel_are_stopped(self):
        first = self.add()
        second = self.channels.add(f'https://youtube.com/channel/{CHANNEL_ID}/videos', self.folder, 720, True)
        self.channels.record(self.channels.get(first), snapshot(VIDEO_A), NOW)
        self.assertIsNone(self.channels.record(self.channels.get(second), snapshot(VIDEO_A, VIDEO_B), NOW))
        self.assertFalse(self.channels.get(second)['active'])
        self.assertFalse(self.queue.jobs())

    def test_check_at_window_start_hourly_and_when_next_window_opens(self):
        channel_id = self.add()
        schedule = Schedule(enabled=True)
        channel = self.channels.get(channel_id)
        self.assertEqual(next_channel_check(channel, schedule, NOW - timedelta(minutes=5)), NOW)
        self.channels.record(channel, snapshot(), NOW + timedelta(minutes=3))
        self.assertEqual(next_channel_check(self.channels.get(channel_id), schedule, NOW + timedelta(minutes=4)),
                         NOW + timedelta(hours=1))
        self.channels.record(channel, snapshot(), NOW + timedelta(hours=6, minutes=3))
        self.assertEqual(next_channel_check(self.channels.get(channel_id), schedule, NOW + timedelta(hours=6, minutes=4)),
                         NOW + timedelta(days=1))

    def test_failure_retries_and_paused_channels_have_no_next_check(self):
        channel_id = self.add()
        self.channels.fail(self.channels.get(channel_id), NOW, 'offline')
        schedule = Schedule(enabled=True)
        self.assertEqual(next_channel_check(self.channels.get(channel_id), schedule, NOW), NOW + timedelta(minutes=15))
        self.channels.set_active(channel_id, False)
        self.assertIsNone(next_channel_check(self.channels.get(channel_id), schedule, NOW))


class TestChannelSnapshot(unittest.TestCase):
    def test_channel_tabs_are_flattened_and_live_videos_are_skipped(self):
        def video(video_id, **values):
            return {'ie_key':'Youtube', 'id':video_id, 'url':f'https://youtu.be/{video_id}', **values}

        result = channel_snapshot({
            '_type':'playlist', 'channel_id':CHANNEL_ID, 'title':'Test',
            'entries':[{'entries':[video(VIDEO_A), video(VIDEO_B, live_status='is_live')]},
                       {'entries':[video(VIDEO_A)]}],
        })
        self.assertEqual([entry['id'] for entry in result[2]], [VIDEO_A])

    def test_video_playlist_and_spoofed_links_cannot_be_followed(self):
        for link in ('https://youtube.com/watch?v=x', 'https://youtube.com/playlist?list=x',
                     'https://youtube.com.example.org/@sample', 'file:///tmp/@sample'):
            with self.subTest(link=link), self.assertRaises(ValueError):
                channel_url(link)
        self.assertEqual(channel_url('https://youtube.com/@sample/videos?x=1'), 'https://www.youtube.com/@sample')


if __name__ == '__main__':
    unittest.main()
