"""Receive the online inbox into the local queue in a short-lived worker."""

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from .collections import inspect_inbox_playlist
from .downloads import QueueLease
from .queue import QueueStore, canonical_url, youtube_playlist_url


@dataclass(frozen=True)
class InboxSettings:
    endpoint: str
    token: str
    destination: str
    height: int | None

    def __post_init__(self):
        site = urlsplit(self.endpoint.strip())
        if (site.scheme != 'https' or not (site.hostname or '').endswith('.vercel.app')
                or site.username or site.password or site.port is not None):
            raise ValueError('A public HTTPS vercel.app address is required')
        if not self.token or not all('!' <= character <= '~' for character in self.token):
            raise ValueError('A valid sync token is required')
        if not self.destination.strip():
            raise ValueError('A download folder is required')
        object.__setattr__(self, 'endpoint', f'https://{site.hostname}/api/inbox')
        object.__setattr__(self, 'destination', str(Path(self.destination).expanduser().resolve()))


def settings_path(queue_path):
    return Path(f'{queue_path}.inbox.json')


def load_settings(queue_path):
    try:
        return InboxSettings(**json.loads(settings_path(queue_path).read_text(encoding='utf-8')))
    except FileNotFoundError:
        return None


def save_settings(queue_path, settings):
    path = settings_path(queue_path)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as temporary:
        pending = Path(temporary.name)
        try:
            json.dump(asdict(settings), temporary)
            temporary.close()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_inbox(settings, method, item=None):
    request = Request(settings.endpoint, method=method, headers={
        'Authorization': f'Bearer {settings.token}',
        'Content-Type': 'application/json',
    }, data=json.dumps(item).encode() if item else None)
    with build_opener(NoRedirect).open(request, timeout=8) as response:
        return json.loads(response.read(1024 * 1024))


def sync_inbox(store, settings):
    active = sorted({hashlib.sha256(job['url'].encode()).hexdigest() for job in store.jobs()})
    items = request_inbox(settings, 'PUT', {'active': active})['items']
    if not isinstance(items, list):
        raise ValueError('Invalid inbox response')
    for item in items:
        identifier = UUID(item['id'])
        if identifier.version != 4 or str(identifier) != item['id']:
            raise ValueError('Invalid inbox receipt')
        if load_settings(store.path) != settings:
            return
        if youtube_playlist_url(item['url']):
            state = store.receive_inbox_playlist(settings.endpoint, item, settings.destination, settings.height)
            if state != 'pending':
                acknowledge_playlist(settings, item)
            continue
        store.add_inbox_item(settings.endpoint, item, settings.destination, settings.height)
        present = any(job['url'] == canonical_url(item['url']) for job in store.jobs())
        request_inbox(settings, 'DELETE', {'id': item['id'], 'url': item['url'], 'active': present})

    pending = store.next_inbox_playlist(settings.endpoint, time.time())
    if pending is None:
        return
    try:
        entries, playlist, partial = inspect_inbox_playlist(youtube_playlist_url(pending['url']))
        if load_settings(store.path) != settings:
            return
        store.finish_inbox_playlist(pending, entries, playlist, partial)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        if load_settings(store.path) != settings or store.retry_inbox_playlist(pending, time.time()):
            return
    acknowledge_playlist(settings, pending)


def acknowledge_playlist(settings, item):
    request_inbox(settings, 'DELETE', {'id': item['id'], 'url': item['url'], 'active': False})


def main():
    parser = argparse.ArgumentParser(description='Receive links from the online inbox')
    parser.add_argument('--queue', type=Path, required=True)
    args = parser.parse_args()
    lease = QueueLease(args.queue, suffix='.inbox.lock')
    if not lease.acquire():
        return 0
    store = QueueStore(args.queue)
    try:
        settings = load_settings(store.path)
        if settings:
            sync_inbox(store, settings)
            store.save_inbox_status('ok')
    except HTTPError as error:
        store.save_inbox_status('unauthorized' if error.code == 401 else 'error')
        print(f'Online inbox returned HTTP {error.code}', file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error):
        store.save_inbox_status('error')
        print('Could not synchronize the online inbox', file=sys.stderr)
        return 1
    finally:
        store.close()
        lease.release()


if __name__ == '__main__':
    raise SystemExit(main())
