"""Transactional, persistent queue independent of the graphical interface."""

import json
import re
import sqlite3
from hashlib import sha256
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from yt_dlp.utils import sanitize_filename

from .subtitles import SubtitleOptions

RETRY_DELAYS = (60, 180, 600)
YOUTUBE_HOSTS = ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com')


def youtube_playlist_url(url):
    parts = urlsplit(url)
    if (parts.scheme not in ('http', 'https') or parts.netloc not in YOUTUBE_HOSTS
            or parts.path.rstrip('/') != '/playlist'):
        return None
    playlist_id, *_ = parse_qs(parts.query).get('list', [''])
    if re.fullmatch(r'[A-Za-z0-9_-]{2,128}', playlist_id):
        return f'https://www.youtube.com/playlist?list={playlist_id}'


def thumbnail_url(value):
    if isinstance(value, str):
        try:
            parts = urlsplit(value.strip())
            if parts.scheme in ('http', 'https') and parts.hostname and not (parts.username or parts.password):
                return value.strip()
        except ValueError:
            pass
    return ''


def canonical_url(url):
    parts = urlsplit(url.strip())
    host = (parts.hostname or '').lower()
    video_id = None
    if host in YOUTUBE_HOSTS:
        if parts.path == '/watch':
            video_id = parse_qs(parts.query).get('v', [None])[0]
        elif parts.path.startswith(('/shorts/', '/live/')):
            video_id = parts.path.split('/')[2]
    elif host == 'youtu.be':
        video_id = parts.path.strip('/')
    if video_id:
        return f'https://www.youtube.com/watch?v={video_id}'
    if parts.scheme not in ('http', 'https') or not host:
        raise ValueError('A valid HTTP or HTTPS video URL is required')
    return url.strip()


def collection_entry(info):
    """Return a downloadable video, excluding nested collections and live events."""
    if not isinstance(info, dict) or info.get('_type') in ('playlist', 'multi_video'):
        return None
    if info.get('live_status') in ('is_live', 'is_upcoming'):
        return None
    url = info.get('webpage_url') or info.get('url')
    if not url and info.get('ie_key') == 'Youtube' and info.get('id'):
        url = f'https://www.youtube.com/watch?v={info["id"]}'
    if not isinstance(url, str):
        return None
    try:
        url = canonical_url(url)
    except ValueError:
        return None
    thumbnails = info.get('thumbnails')
    if not isinstance(thumbnails, (list, tuple)):
        thumbnails = ()
    thumbnail = thumbnail_url(info.get('thumbnail')) or next((
        image for item in reversed(thumbnails) if isinstance(item, dict)
        if (image := thumbnail_url(item.get('url')))
    ), '')
    return {'url': url, 'title': info.get('title') or info.get('id') or url, 'thumbnail': thumbnail,
            'source': info.get('playlist_title') or info.get('channel') or '',
            'duration': info.get('duration')}


def playlist_details(info, inspected_url):
    """Identify a playlist from extractor metadata, even when only one entry is available."""
    playlist_url = info.get('playlist_webpage_url')
    playlist_id = info.get('playlist_id')
    title = info.get('playlist_title')
    if not (playlist_url or playlist_id or title or info.get('playlist_index')):
        return None

    if not isinstance(playlist_url, str) or not playlist_url:
        playlist_url = inspected_url
    try:
        parts = urlsplit(playlist_url)
    except ValueError:
        parts = urlsplit(inspected_url)
    url_id = parse_qs(parts.query).get('list', [None])[0]
    if parts.hostname in (*YOUTUBE_HOSTS, 'youtu.be') and (url_id or playlist_id):
        identity = f'youtube:{url_id or playlist_id}'
    else:
        identity = parts._replace(fragment='').geturl()
    name = title if isinstance(title, str) else ''
    return identity, name


class QueueStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('BEGIN IMMEDIATE')
        self.db.execute('''CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY, job_key TEXT NOT NULL UNIQUE,
            url TEXT NOT NULL, title TEXT NOT NULL, source TEXT NOT NULL,
            destination TEXT NOT NULL, height INTEGER,
            status TEXT NOT NULL DEFAULT 'pending',
            output_file TEXT, error TEXT NOT NULL DEFAULT '',
            subtitle_options TEXT NOT NULL DEFAULT '{}',
            subtitle_files TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at TEXT, thumbnail TEXT NOT NULL DEFAULT ''
        )''')
        columns = {column['name'] for column in self.db.execute('PRAGMA table_info(jobs)')}
        if 'subtitle_options' not in columns:
            self.db.execute("ALTER TABLE jobs ADD COLUMN subtitle_options TEXT NOT NULL DEFAULT '{}'")
        if 'subtitle_files' not in columns:
            self.db.execute("ALTER TABLE jobs ADD COLUMN subtitle_files TEXT NOT NULL DEFAULT '[]'")
        if 'completed_at' not in columns:
            self.db.execute('ALTER TABLE jobs ADD COLUMN completed_at TEXT')
        if 'thumbnail' not in columns:
            self.db.execute("ALTER TABLE jobs ADD COLUMN thumbnail TEXT NOT NULL DEFAULT ''")
        if 'retry_count' not in columns:
            self.db.execute('ALTER TABLE jobs ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0')
        if 'retry_at' not in columns:
            self.db.execute('ALTER TABLE jobs ADD COLUMN retry_at REAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        self.db.execute('''CREATE TABLE IF NOT EXISTS inbox_receipts (
            endpoint TEXT NOT NULL, id TEXT NOT NULL, PRIMARY KEY (endpoint, id)
        )''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS playlist_folders (
            destination TEXT NOT NULL, playlist_key TEXT NOT NULL, folder_name TEXT NOT NULL,
            PRIMARY KEY (destination, playlist_key)
        )''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS inbox_playlists (
            endpoint TEXT NOT NULL, id TEXT NOT NULL, url TEXT NOT NULL, destination TEXT NOT NULL,
            height INTEGER, state TEXT NOT NULL DEFAULT 'pending', retry_at REAL NOT NULL DEFAULT 0,
            attempts INTEGER NOT NULL DEFAULT 0, title TEXT NOT NULL DEFAULT '',
            added INTEGER NOT NULL DEFAULT 0, duplicates INTEGER NOT NULL DEFAULT 0,
            partial INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (endpoint, id)
        )''')
        self.db.commit()

    def add(self, entries, destination, height, subtitles=SubtitleOptions(), *, playlist=None):
        with self.db:
            if playlist:
                destination = self._playlist_destination(destination, *playlist)
            return self._add(entries, destination, height, subtitles)

    def _playlist_destination(self, destination, identity, title):
        base = Path(destination).expanduser().resolve()
        key = sha256(identity.encode()).hexdigest()
        # --paths expands environment variables, so use a literal full-width dollar sign.
        name = sanitize_filename(title.replace('$', '＄'))
        name = name.encode('utf-8', 'ignore')[:160].decode('utf-8', 'ignore').strip(' ._')
        name = name or 'پلی‌لیست'
        folder_name = f'{name} [{key[:16]}]'
        self.db.execute('INSERT OR IGNORE INTO playlist_folders VALUES (?, ?, ?)', (str(base), key, folder_name))
        row = self.db.execute('SELECT folder_name FROM playlist_folders WHERE destination=? AND playlist_key=?',
                              (str(base), key)).fetchone()
        folder = base / row['folder_name']
        if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
            raise OSError('Playlist destination must be a directory')
        return folder

    def add_inbox_item(self, endpoint, item, destination, height):
        with self.db:
            receipt = self.db.execute('INSERT OR IGNORE INTO inbox_receipts VALUES (?, ?)', (endpoint, item['id']))
            if receipt.rowcount:
                title = item.get('title')
                self._add([{'url': item['url'], 'source': 'صف آنلاین',
                            'title': title.strip()[:512] if isinstance(title, str) else ''}], destination, height)

    def inbox_status(self):
        row = self.db.execute("SELECT value FROM settings WHERE key='inbox_status'").fetchone()
        return row['value'] if row else ''

    def receive_inbox_playlist(self, endpoint, item, destination, height):
        with self.db:
            self.db.execute('''INSERT OR IGNORE INTO inbox_playlists (endpoint, id, url, destination, height)
                VALUES (?, ?, ?, ?, ?)''', (endpoint, item['id'], item['url'], destination, height))
        return self.db.execute('SELECT state FROM inbox_playlists WHERE endpoint=? AND id=?',
                               (endpoint, item['id'])).fetchone()['state']

    def next_inbox_playlist(self, endpoint, now):
        return self.db.execute('''SELECT * FROM inbox_playlists
            WHERE endpoint=? AND state='pending' AND retry_at<=? ORDER BY rowid LIMIT 1''',
                               (endpoint, now)).fetchone()

    def recent_inbox_playlists(self, endpoint):
        return self.db.execute('''SELECT * FROM inbox_playlists WHERE endpoint=?
            ORDER BY (state='pending') DESC, rowid DESC LIMIT 3''', (endpoint,)).fetchall()

    def finish_inbox_playlist(self, request, entries, playlist, partial):
        with self.db:
            destination = self._playlist_destination(request['destination'], *playlist)
            added = self._add(entries, destination, request['height'])
            self.db.execute('''UPDATE inbox_playlists SET state='completed', title=?, added=?, duplicates=?, partial=?
                WHERE endpoint=? AND id=?''', (playlist[1], added, len(entries) - added, partial,
                                               request['endpoint'], request['id']))

    def retry_inbox_playlist(self, request, now):
        attempts = request['attempts']
        retry = attempts < len(RETRY_DELAYS)
        with self.db:
            self.db.execute('''UPDATE inbox_playlists SET state=?, attempts=?, retry_at=?
                WHERE endpoint=? AND id=?''', ('pending' if retry else 'failed', attempts + 1,
                                               now + RETRY_DELAYS[attempts] if retry else 0,
                                               request['endpoint'], request['id']))
        return retry

    def save_inbox_status(self, status):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO settings VALUES ('inbox_status', ?)", (status,))

    def _add(self, entries, destination, height, subtitles=SubtitleOptions()):
        """Insert items within the caller's transaction."""
        destination = str(Path(destination).expanduser().resolve())
        added = 0
        for entry in entries:
            url = canonical_url(entry['url'])
            identity = [url, destination, height]
            if subtitles.languages:
                identity.append(subtitles.serialize())
            key = json.dumps(identity)
            thumbnail = thumbnail_url(entry.get('thumbnail'))
            cursor = self.db.execute('''INSERT OR IGNORE INTO jobs
                (job_key, url, title, source, destination, height, subtitle_options, thumbnail)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                (key, url, entry.get('title') or url, entry.get('source') or '', destination, height,
                 subtitles.serialize(), thumbnail))
            added += cursor.rowcount
            if not cursor.rowcount and (thumbnail or entry.get('title')):
                self.db.execute('''UPDATE jobs SET thumbnail=COALESCE(NULLIF(thumbnail,''), ?),
                    title=CASE WHEN title=url THEN ? ELSE title END WHERE job_key=?''',
                                (thumbnail, entry.get('title') or url, key))
        return added

    def jobs(self):
        return [dict(row) for row in self.db.execute('SELECT * FROM jobs ORDER BY id')]

    def recover_interrupted(self):
        with self.db:
            self.db.execute("UPDATE jobs SET status='pending', error='' WHERE status='downloading'")

    def claim_next(self, job_id=None, *, retry_now=None):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            query = "SELECT * FROM jobs WHERE status='pending'"
            if job_id is None:
                job = self.db.execute(query + ' ORDER BY id LIMIT 1').fetchone()
                if job is None and retry_now is not None:
                    job = self.db.execute('''SELECT * FROM jobs WHERE status='failed' AND retry_at<=?
                        ORDER BY retry_at, id LIMIT 1''', (retry_now,)).fetchone()
            else:
                job = self.db.execute(query + ' AND id=?', (job_id,)).fetchone()
            if job:
                self.db.execute("UPDATE jobs SET status='downloading', error='', retry_at=NULL WHERE id=?", (job['id'],))
            self.db.commit()
            return dict(job) if job else None
        except Exception:
            self.db.rollback()
            raise

    def update(self, job_id, status, *, output_file=None, error='', subtitle_files=(), reset_retry=False):
        if status not in ('pending', 'downloading', 'completed', 'failed'):
            raise ValueError('Invalid queue status')
        with self.db:
            self.db.execute('''UPDATE jobs SET status=?, output_file=?, error=?, subtitle_files=?, retry_at=NULL,
                retry_count=CASE WHEN ? THEN 0 ELSE retry_count END,
                completed_at=CASE WHEN ?='completed' THEN STRFTIME('%Y-%m-%d %H:%M:%f', 'now') END WHERE id=?''',
                            (status, str(output_file) if output_file else None, error,
                             json.dumps(list(subtitle_files)), reset_retry or status == 'completed', status, job_id))

    def retry_failed(self, job_id=None):
        query = "UPDATE jobs SET status='pending', error='', retry_count=0, retry_at=NULL WHERE status='failed'"
        with self.db:
            if job_id is not None:
                return self.db.execute(query + ' AND id=?', (job_id,)).rowcount
            return self.db.execute(query).rowcount

    def fail_scheduled(self, job_id, error, now):
        with self.db:
            self.db.execute('''UPDATE jobs SET status='failed', error=?, output_file=NULL,
                retry_at=CASE retry_count WHEN 0 THEN ? WHEN 1 THEN ? WHEN 2 THEN ? END,
                retry_count=MIN(retry_count+1, ?) WHERE id=? AND status='downloading' ''',
                            (error, *(now.timestamp() + delay for delay in RETRY_DELAYS), len(RETRY_DELAYS), job_id))

    def wait_for_internet(self, job_id, error, now):
        with self.db:
            self.db.execute("UPDATE jobs SET status='failed', error=?, retry_at=? WHERE id=? AND status='downloading'",
                            (error, now.timestamp(), job_id))
            self.db.execute("INSERT OR REPLACE INTO settings VALUES ('waiting_for_internet', '1')")

    def waiting_for_internet(self):
        return self.db.execute("SELECT 1 FROM settings WHERE key='waiting_for_internet'").fetchone() is not None

    def internet_restored(self):
        with self.db:
            self.db.execute("DELETE FROM settings WHERE key='waiting_for_internet'")

    def remove(self, ids):
        with self.db:
            self.db.executemany("DELETE FROM jobs WHERE id=? AND status!='downloading'", ((i,) for i in ids))

    def clear_completed(self):
        with self.db:
            return self.db.execute("DELETE FROM jobs WHERE status='completed'").rowcount

    def close(self):
        self.db.close()

    def schedule(self):
        from .schedule import Schedule
        row = self.db.execute("SELECT value FROM settings WHERE key='schedule'").fetchone()
        return Schedule(**json.loads(row['value'])) if row else Schedule()

    def save_schedule(self, schedule):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('schedule', ?)",
                            (json.dumps(schedule.to_dict()),))
