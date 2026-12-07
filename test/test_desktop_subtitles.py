import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from yt_dlp_gui.downloads import download_command
from yt_dlp_gui.queue import QueueStore
from yt_dlp_gui.subtitle_worker import run
from yt_dlp_gui.subtitles import SubtitleOptions, selected_tracks, subtitle_catalog


class TestSubtitleSelection(unittest.TestCase):
    def test_ready_regional_caption_beats_exact_automatic_caption(self):
        ready = [{'ext': 'vtt', 'name': 'English'}]
        automatic = [{'ext': 'vtt', 'name': 'English (automatic)'}]
        info = {'subtitles': {'en-US': ready}, 'automatic_captions': {'en': automatic, 'fa': automatic}}
        self.assertEqual(selected_tracks(info, SubtitleOptions(('en', 'fa'), True)),
                         {'en': ready, 'fa': automatic})
        self.assertEqual(selected_tracks(info, SubtitleOptions(('en', 'fa'))), {'en': ready})

    def test_catalogue_ignores_chat_and_prefers_ready_for_exact_language(self):
        info = {'subtitles': {'en': [{'ext': 'vtt', 'name': 'English'}], 'live_chat': [{'ext': 'json'}]},
                'automatic_captions': {'en': [{'ext': 'vtt'}], 'en-orig': [{'ext': 'vtt'}]}}
        self.assertEqual(subtitle_catalog(info), {'en': ('English', False)})

    def test_youtube_translation_variants_show_as_one_destination_language(self):
        french = [{'ext': 'srt', 'url': 'https://example.com/captions?lang=fr&tlang=fa-fr'}]
        english = [{'ext': 'srt', 'url': 'https://example.com/captions?lang=en&tlang=fa-en'}]
        info = {'automatic_captions': {'fa-fr': french, 'fa-en': english}}
        self.assertEqual(subtitle_catalog(info), {'fa': ('', True)})
        self.assertEqual(selected_tracks(info, SubtitleOptions(('fa',), True)), {'fa': english})

    def test_subtitle_filename_does_not_accept_paths_or_regular_expressions(self):
        for code in ('../en', 'en.*', 'en,fa', 'live_chat'):
            with self.subTest(code=code), self.assertRaises(ValueError):
                SubtitleOptions((code,))


class TestSubtitleQueue(unittest.TestCase):
    def test_migrates_old_queue_and_keeps_subtitle_preferences_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            filename = Path(directory) / 'queue.sqlite3'
            with sqlite3.connect(filename) as db:
                db.execute('''CREATE TABLE jobs (
                    id INTEGER PRIMARY KEY, job_key TEXT UNIQUE, url TEXT, title TEXT, source TEXT,
                    destination TEXT, height INTEGER, status TEXT DEFAULT 'pending', output_file TEXT, error TEXT DEFAULT ''
                )''')
                db.execute("INSERT INTO jobs (job_key, url) VALUES ('legacy', 'https://example.com/legacy')")
            queue = QueueStore(filename)
            entry = {'url': 'https://example.com/video'}
            options = SubtitleOptions(('FA', 'en'), True)
            self.assertEqual(queue.add([entry], directory, 360), 1)
            self.assertEqual(queue.add([entry], directory, 360, options), 1)
            self.assertEqual(queue.add([entry], directory, 360, SubtitleOptions(('en', 'fa'), True)), 0)
            queue.close()
            queue = QueueStore(filename)
            self.addCleanup(queue.close)
            legacy, no_subs, with_subs = queue.jobs()
            self.assertEqual(SubtitleOptions.from_job(legacy), SubtitleOptions())
            self.assertNotIn('yt_dlp_gui.subtitle_worker', download_command(no_subs))
            self.assertEqual(SubtitleOptions.from_job(with_subs), options)
            self.assertIn('yt_dlp_gui.subtitle_worker', download_command(with_subs))

    def test_subtitle_failure_does_not_turn_a_saved_video_into_a_failed_job(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'Video.mp4'
            output.write_bytes(b'video')
            command = [sys.executable, '-c', f'print({("GUI_FILE " + json.dumps(str(output)))!r})']
            job = {'url': 'https://example.com/video', 'subtitle_options': SubtitleOptions(('fa',)).serialize()}
            stdout = StringIO()
            with (patch('yt_dlp_gui.subtitle_worker.video_command', return_value=command),
                  patch('yt_dlp_gui.subtitle_worker.download_subtitles', side_effect=OSError('offline')),
                  redirect_stdout(stdout), redirect_stderr(StringIO())):
                self.assertEqual(run(job), 0)
            self.assertIn('GUI_SUBTITLE_FILES []', stdout.getvalue())
            self.assertEqual(output.read_bytes(), b'video')


if __name__ == '__main__':
    unittest.main()
