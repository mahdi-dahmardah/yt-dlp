"""Fetch and record one followed YouTube channel outside the UI process."""

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .channel_store import CHANNEL_ID, VIDEO_ID, ChannelStore
from .downloads import QueueLease, runtime_args
from .queue import QueueStore, collection_entry


def channel_snapshot(data):
    key = data.get('channel_id') or data.get('id') or ''
    if data.get('_type') != 'playlist' or not CHANNEL_ID.fullmatch(key):
        raise ValueError('لینک به یک کانال یوتیوب قابل بررسی اشاره نمی‌کند.')
    videos = {}

    def walk(node):
        if not isinstance(node, dict):
            return
        entries = node.get('entries')
        if isinstance(entries, list):
            for child in entries:
                walk(child)
        elif node.get('ie_key') == 'Youtube' and VIDEO_ID.fullmatch(node.get('id') or ''):
            if node.get('availability') not in ('private', 'premium_only', 'subscriber_only', 'needs_auth'):
                entry = collection_entry(node)
                if entry:
                    video_id = node['id']
                    videos[video_id] = {**entry, 'id': video_id}

    walk(data)
    return key, data.get('channel') or data.get('uploader') or data.get('title') or key, list(videos.values())


def fetch_channel(link):
    command = [
        sys.executable, '-m', 'yt_dlp', '--ignore-config', '--no-plugin-dirs',
        '--flat-playlist', '--dump-single-json', '--skip-download', '--socket-timeout', '15',
        '--extractor-retries', '1', *runtime_args(), '--', link,
    ]
    result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=150)
    if result.returncode:
        detail = next((line for line in reversed(result.stderr.splitlines()) if line.startswith('ERROR:')), '')
        raise ValueError(detail.removeprefix('ERROR:').strip()[:400] or 'دریافت فهرست کانال موفق نشد.')
    return channel_snapshot(json.loads(result.stdout))


def check_channel(queue, subscription_id, fetch=fetch_channel, *, scheduled=False):
    channels = ChannelStore(queue)
    lease = QueueLease(queue.path, suffix=f'.channel-{subscription_id}.lock')
    if not lease.acquire():
        return False
    try:
        channel = channels.get(subscription_id)
        if not channel or not channel['active']:
            return False
        try:
            snapshot = fetch(channel['url'])
        except subprocess.TimeoutExpired:
            channels.fail(channel, datetime.now(timezone.utc), 'زمان دریافت فهرست کانال پایان یافت.')
            return False
        except (OSError, ValueError) as error:
            channels.fail(channel, datetime.now(timezone.utc), str(error))
            return False
        now = datetime.now(timezone.utc)
        if scheduled and not queue.schedule().active_window(now):
            return False
        return channels.record(channel, snapshot, now) is not None
    finally:
        lease.release()


def check_command(queue_path, subscription_id, *, scheduled=False):
    command = [sys.executable, '-m', 'yt_dlp_gui.channels', str(queue_path), str(subscription_id)]
    if scheduled:
        command.append('--scheduled')
    return command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('queue', type=Path)
    parser.add_argument('subscription', type=int)
    parser.add_argument('--scheduled', action='store_true')
    args = parser.parse_args()
    queue = QueueStore(args.queue)
    try:
        checked = check_channel(queue, args.subscription, scheduled=args.scheduled)
        return 0 if checked else 1
    finally:
        queue.close()


if __name__ == '__main__':
    raise SystemExit(main())
