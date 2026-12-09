"""Inspect download collections without downloading media."""

import json
import subprocess
import sys

from .downloads import runtime_args
from .queue import collection_entry, playlist_details


def inspection_args(url, *, subtitles=False):
    return [
        '-m', 'yt_dlp', '--ignore-config', '--flat-playlist', '--lazy-playlist',
        '--dump-json', '--simulate', '--yes-playlist', '--ignore-errors', '--socket-timeout', '20',
        '--extractor-retries', '2', *(['--write-subs', '--write-auto-subs'] if subtitles else []),
        *runtime_args(), '--', url,
    ]


def inspect_inbox_playlist(url):
    result = subprocess.run([sys.executable, *inspection_args(url)], capture_output=True,
                            encoding='utf-8', errors='replace', timeout=150)
    entries = {}
    playlist = None
    partial = result.returncode != 0 or 'ERROR:' in result.stderr
    for line in result.stdout.splitlines():
        try:
            info = json.loads(line)
        except ValueError:
            partial = True
            continue
        entry = collection_entry(info)
        if not entry:
            continue
        if info.get('availability') in ('private', 'premium_only', 'subscriber_only', 'needs_auth'):
            partial = True
            continue
        playlist = playlist or playlist_details(info, url)
        entries.setdefault(entry['url'], entry)
    if not entries or not playlist:
        raise ValueError('No playable entries returned for the playlist')
    return list(entries.values()), playlist, partial
