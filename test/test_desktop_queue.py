import tempfile
import unittest
from pathlib import Path

from yt_dlp_gui.queue import QueueStore, collection_entry


class TestPersistentQueue(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'queue.sqlite3'
        self.store = QueueStore(self.path)
        self.addCleanup(lambda: self.store.close())
        self.entries = [{'url': f'https://www.youtube.com/watch?v=test{i}', 'title': f'Video {i}'} for i in range(3)]

    def add_entries(self, height=720):
        return self.store.add(self.entries, self.directory.name, height)

    def test_queue_and_settings_survive_restart(self):
        self.add_entries()
        self.store.close()
        self.store = QueueStore(self.path)
        self.assertEqual(len(self.store.jobs()), 3)
        self.assertEqual(self.store.jobs()[0]['height'], 720)
        self.assertEqual(self.store.jobs()[0]['destination'], self.directory.name)

    def test_duplicates_across_channel_playlist_and_short_links_are_skipped(self):
        self.add_entries()
        duplicate = [{'url': 'https://youtu.be/test0'}, {'url': 'https://www.youtube.com/watch?v=test1&list=abc'}]
        self.assertEqual(self.store.add(duplicate, self.directory.name, 720), 0)
        self.assertEqual(self.add_entries(), 0)
        self.assertEqual(self.add_entries(360), 3)

    def test_interrupted_job_returns_to_pending_but_completed_stays_completed(self):
        self.add_entries()
        first = self.store.claim_next()
        self.store.update(first['id'], 'completed', output_file='/video.mp4')
        self.store.claim_next()
        self.store.recover_interrupted()
        self.assertEqual([j['status'] for j in self.store.jobs()], ['completed', 'pending', 'pending'])

    def test_claim_is_ordered_and_cannot_claim_same_job_twice(self):
        self.add_entries()
        self.assertNotEqual(self.store.claim_next()['id'], self.store.claim_next()['id'])

    def test_failed_jobs_require_explicit_retry(self):
        self.add_entries()
        job = self.store.claim_next()
        self.store.update(job['id'], 'failed', error='offline')
        self.assertNotEqual(self.store.claim_next()['id'], job['id'])
        self.assertEqual(self.store.retry_failed(), 1)
        self.assertEqual(self.store.claim_next()['id'], job['id'])

    def test_active_job_cannot_be_removed(self):
        self.add_entries()
        job = self.store.claim_next()
        self.store.remove([j['id'] for j in self.store.jobs()])
        self.assertEqual([j['id'] for j in self.store.jobs()], [job['id']])

    def test_batch_is_atomic_if_an_entry_is_invalid(self):
        with self.assertRaises(ValueError):
            self.store.add([self.entries[0], {'url': 'file:///etc/passwd'}], self.directory.name, 720)
        self.assertEqual(self.store.jobs(), [])

    def test_collection_filters_nested_lists_and_unfinished_streams(self):
        for entry in (None, {'_type': 'playlist'}, {'live_status': 'is_live'}, {'url': 'invalid'}):
            self.assertIsNone(collection_entry(entry))
        self.assertEqual(collection_entry({'url': 'https://youtu.be/video', 'title': 'ویدئو'})['title'], 'ویدئو')

    def test_existing_job_can_gain_a_thumbnail_without_being_duplicated(self):
        entry = {'url': 'https://example.com/video.mp4'}
        self.assertEqual(self.store.add([entry], self.directory.name, None), 1)
        thumbnail = 'https://example.com/preview.jpg'
        enriched = collection_entry({**entry, 'thumbnails': [{'url': thumbnail}, {'url': 'file:///tmp/private'}]})
        self.assertEqual(self.store.add([enriched], self.directory.name, None), 0)
        self.store.close()
        self.store = QueueStore(self.path)
        job, = self.store.jobs()
        self.assertEqual(job['thumbnail'], thumbnail)
        self.assertEqual(job['status'], 'pending')


if __name__ == '__main__':
    unittest.main()
