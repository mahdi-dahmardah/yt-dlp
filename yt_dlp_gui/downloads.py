"""Shared download command and an OS-released queue worker lock."""

import fcntl
import json
import shutil
import sys
from pathlib import Path

from .formats import video_format
from .subtitles import SubtitleOptions


def runtime_args():
    return ['--js-runtimes', 'node'] if shutil.which('node') else []


def download_command(job):
    subtitles = SubtitleOptions.from_job(job)
    if subtitles.languages:
        return [sys.executable, '-u', '-m', 'yt_dlp_gui.subtitle_worker', json.dumps(job)]
    return video_command(job)


def video_command(job):
    return [
        sys.executable, '-m', 'yt_dlp', '--ignore-config', '--no-playlist', '--newline', '--progress',
        '--no-simulate', '--socket-timeout', '20', '--retries', '2',
        '--format', video_format(job['height']), '--extractor-retries', '2',
        '--progress-delta', '0.2', '--progress-template', 'download:GUI_PROGRESS %(progress)j',
        '--print', 'before_dl:GUI_TITLE %(title)j', '--print', 'after_move:GUI_FILE %(filepath)j',
        '--paths', job['destination'], '--output', '%(title).150B [%(id)s] [%(height)sp].%(ext)s',
        *runtime_args(), '--', job['url'],
    ]


class QueueLease:
    def __init__(self, queue_path, suffix='.worker.lock'):
        self.path = Path(str(queue_path) + suffix)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = None

    def acquire(self):
        if self.stream:
            return True
        stream = self.path.open('a')
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            stream.close()
            return False
        self.stream = stream
        return True

    def release(self):
        if self.stream:
            fcntl.flock(self.stream, fcntl.LOCK_UN)
            self.stream.close()
            self.stream = None
