"""Download the video first and save available captions as separate SRT files."""

import json
import subprocess
import sys
from pathlib import Path

from yt_dlp import YoutubeDL, parse_options
from yt_dlp.utils import DownloadError, ExtractorError

from .downloads import runtime_args, video_command
from .subtitles import SubtitleOptions, selected_tracks


def download_subtitles(url, video, preferences):
    remaining = tuple(code for code in preferences.languages if not valid_srt(preferences.path_for(video, code)))
    if not remaining:
        return
    output = str(video.with_suffix('')).replace('%', '%%') + '.%(ext)s'
    args = [
        '--ignore-config', '--no-playlist', '--skip-download', '--no-overwrites', '--ignore-errors',
        '--write-subs', '--sub-langs', ','.join(remaining), '--sub-format', 'srt/vtt/best',
        '--convert-subs', 'srt', '--socket-timeout', '15', '--retries', '1',
        '--extractor-retries', '1', '--output', output, *runtime_args(),
    ]
    if preferences.automatic:
        args.append('--write-auto-subs')
    with YoutubeDL(parse_options(args).ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False, process=False)
        if not info or info.get('_type') not in (None, 'video'):
            return
        tracks = selected_tracks(info, SubtitleOptions(remaining, preferences.automatic))
        if tracks:
            # The keys determine the filenames. Keep one track per chosen language.
            info['subtitles'] = tracks
            info['automatic_captions'] = {}
            ydl.process_ie_result(info, download=True)


def valid_srt(path):
    if not path.is_file():
        return False
    try:
        with path.open(encoding='utf-8-sig', errors='replace') as handle:
            return '-->' in handle.read(4096)
    except OSError:
        return False


def run(job):
    preferences = SubtitleOptions.from_job(job)
    output = None
    with subprocess.Popen(video_command(job), stdout=subprocess.PIPE, text=True, encoding='utf-8',
                          errors='replace') as video:
        for line in video.stdout:
            if line.startswith('GUI_FILE '):
                output = Path(json.loads(line.removeprefix('GUI_FILE ')))
            print(line, end='', flush=True)
        status = video.wait()
    if status or not output or not output.is_file():
        return status or 1

    print('GUI_SUBTITLE_STAGE', flush=True)
    try:
        download_subtitles(job['url'], output, preferences)
    except (OSError, ValueError, ExtractorError, DownloadError) as error:
        print(f'WARNING: Could not download subtitles: {error}', file=sys.stderr, flush=True)
    files = [
        str(path) for code in preferences.languages
        if valid_srt(path := preferences.path_for(output, code))
    ]
    print('GUI_SUBTITLE_FILES ' + json.dumps(files), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(run(json.loads(sys.argv[1])))
