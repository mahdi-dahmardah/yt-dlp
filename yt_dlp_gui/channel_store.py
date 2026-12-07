"""Persist followed channels and update their history together with queue entries."""

import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit


YOUTUBE_HOSTS = {'youtube.com', 'www.youtube.com', 'm.youtube.com'}
CHANNEL_ID = re.compile(r'UC[\w-]{22}', re.ASCII)
VIDEO_ID = re.compile(r'[\w-]{11}', re.ASCII)
CHANNEL_TAB = r'(?:/(?:videos|shorts|streams|featured|playlists|community|about|live))?/?'
HOUR = timedelta(hours=1)
RETRY_INTERVAL = timedelta(minutes=15)


def channel_url(link):
    parts = urlsplit(link.strip())
    path = unquote(parts.path)
    match = re.fullmatch(r'(/@[\w.\-·]+|/(?:channel|user|c)/[\w.\-·]+)' + CHANNEL_TAB, path)
    if (parts.scheme not in ('http', 'https') or parts.hostname not in YOUTUBE_HOSTS
            or parts.username or parts.password or not match):
        raise ValueError('لینک یک کانال یوتیوب را وارد کنید.')
    root = match[1]
    if root.startswith('/channel/') and not CHANNEL_ID.fullmatch(root.rsplit('/', 1)[1]):
        raise ValueError('شناسهٔ کانال یوتیوب معتبر نیست.')
    return 'https://www.youtube.com' + quote(root, safe='/@')


def next_channel_check(channel, schedule, now):
    if not channel['active'] or not schedule.enabled:
        return None
    window = schedule.next_window(now)
    if not window:
        return None
    start, end = window
    last = datetime.fromtimestamp(channel['checked_at'], timezone.utc) if channel['checked_at'] is not None else None
    if start > now or last is None or last < start:
        return start
    if channel['last_error']:
        candidate = last + RETRY_INTERVAL
    else:
        candidate = start + ((last - start) // HOUR + 1) * HOUR
    if candidate < end:
        return candidate
    following = schedule.next_window(end)
    return following[0] if following else None


class ChannelStore:
    def __init__(self, queue):
        self.queue = queue
        self.db = queue.db
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT NOT NULL COLLATE NOCASE UNIQUE,
                channel_key TEXT UNIQUE, title TEXT NOT NULL,
                destination TEXT NOT NULL, height INTEGER,
                include_existing INTEGER NOT NULL,
                active INTEGER NOT NULL DEFAULT 1, initialized INTEGER NOT NULL DEFAULT 0,
                checked_at REAL, last_added INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS subscription_videos (
                subscription_id INTEGER NOT NULL, video_id TEXT NOT NULL,
                PRIMARY KEY(subscription_id, video_id)
            );
        ''')

    def all(self):
        return [dict(row) for row in self.db.execute('SELECT * FROM subscriptions ORDER BY id')]

    def get(self, subscription_id):
        row = self.db.execute('SELECT * FROM subscriptions WHERE id=?', (subscription_id,)).fetchone()
        return dict(row) if row else None

    def add(self, link, destination, height, include_existing=False):
        url = channel_url(link)
        try:
            with self.db:
                return self.db.execute('''INSERT INTO subscriptions (url, title, destination, height, include_existing)
                    VALUES (?, ?, ?, ?, ?)''',
                    (url, unquote(url.split('/')[3]), str(Path(destination).expanduser().resolve()), height,
                     int(include_existing))).lastrowid
        except sqlite3.IntegrityError as error:
            raise ValueError('این کانال از قبل در فهرست است.') from error

    def edit(self, subscription_id, destination, height):
        with self.db:
            self.db.execute('''UPDATE subscriptions SET destination=?, height=?, revision=revision+1 WHERE id=?''',
                            (str(Path(destination).expanduser().resolve()), height, subscription_id))

    def set_active(self, subscription_id, active):
        with self.db:
            self.db.execute('UPDATE subscriptions SET active=?, revision=revision+1 WHERE id=?',
                            (int(active), subscription_id))

    def remove(self, subscription_id):
        with self.db:
            self.db.execute('DELETE FROM subscription_videos WHERE subscription_id=?', (subscription_id,))
            self.db.execute('DELETE FROM subscriptions WHERE id=?', (subscription_id,))

    def fail(self, channel, now, error):
        with self.db:
            self.db.execute('''UPDATE subscriptions SET checked_at=?, last_added=0, last_error=?
                WHERE id=? AND revision=? AND active=1''',
                (now.timestamp(), error, channel['id'], channel['revision']))

    def record(self, channel, snapshot, now):
        """Discard stale results and commit the seen IDs and new queue entries together."""
        channel_key, title, videos = snapshot
        subscription_id = channel['id']
        self.db.execute('BEGIN IMMEDIATE')
        with self.db:
            current = self.get(subscription_id)
            if not current or not current['active'] or current['revision'] != channel['revision']:
                return None
            owner = self.db.execute('SELECT id FROM subscriptions WHERE channel_key=? AND id!=?',
                                    (channel_key, subscription_id)).fetchone()
            if owner:
                self.db.execute('''UPDATE subscriptions SET active=0, checked_at=?, last_added=0, last_error=? WHERE id=?''',
                                (now.timestamp(), 'این کانال با لینک دیگری در فهرست است.', subscription_id))
                return None
            self.db.execute('''UPDATE subscriptions SET channel_key=?, title=?, initialized=1,
                checked_at=?, last_error='' WHERE id=?''', (channel_key, title, now.timestamp(), subscription_id))
            unseen = []
            for video in videos:
                cursor = self.db.execute('INSERT OR IGNORE INTO subscription_videos VALUES (?, ?)',
                                         (subscription_id, video['id']))
                if cursor.rowcount:
                    unseen.append({**video, 'source': title})
            added = (self.queue._add(unseen, channel['destination'], channel['height'])
                     if current['initialized'] or current['include_existing'] else 0)
            self.db.execute('UPDATE subscriptions SET last_added=? WHERE id=?', (added, subscription_id))
            return added
