#!/usr/bin/env python3
"""Opt-in live YouTube channel test using an isolated queue and background worker."""

import json
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from PySide6.QtWidgets import QApplication

from yt_dlp_gui.app import DownloadWindow
from yt_dlp_gui.channel_store import ChannelStore
from yt_dlp_gui.queue import QueueStore
from yt_dlp_gui.schedule import Schedule


CHANNEL = 'https://www.youtube.com/channel/UCiu-3thuViMebBjw_5nWYrA'
VIDEO = 'f6HNySwZV4c'


def wait_for(predicate, app, timeout=90):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.05)
    raise RuntimeError('Timed out waiting for the channel check or queued download')


def main():
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    root = Path(__file__).resolve().parents[1] / '.venv' / 'channel-follow-test'
    root.mkdir(parents=True, exist_ok=True)
    destination = Path(tempfile.mkdtemp(prefix='run-', dir=root))
    queue_path = destination / 'queue.sqlite3'
    window = DownloadWindow(queue_path)
    window.show()
    window.channels_nav.click()
    view = window.channel_view
    view.add_channel.click()
    view.link.setText(CHANNEL)
    view.folder.setText(str(destination))
    view.quality.setCurrentIndex(view.quality.findData(360))
    assert view.future.isChecked()
    view.save_channel.click()
    subscription, = view.store.all()
    view.check_now(subscription)
    wait_for(lambda: view.checking is None, app)
    baseline = view.store.get(subscription['id'])
    assert baseline['initialized'] and not baseline['last_error'], baseline
    assert not window.store.jobs(), 'The first check queued existing uploads'
    view.check_now(baseline)
    wait_for(lambda: view.checking is None, app)
    assert not window.store.jobs(), 'The unchanged channel produced duplicate downloads'
    app.processEvents()
    window.grab().save(str(root / 'channels.png'))
    window.close()

    # Simulate an earlier successful scan before one of these real test uploads existed.
    store = QueueStore(queue_path)
    channels = ChannelStore(store)
    checked = datetime.now(ZoneInfo('Asia/Kabul'))
    start = checked - timedelta(minutes=3)
    end = checked + timedelta(minutes=5)
    with store.db:
        removed = store.db.execute('DELETE FROM subscription_videos WHERE subscription_id=? AND video_id=?',
                                   (baseline['id'], VIDEO))
        assert removed.rowcount == 1, 'The test upload is no longer in the channel'
        store.db.execute('UPDATE subscriptions SET checked_at=? WHERE id=?',
                         ((start - timedelta(hours=1)).timestamp(), baseline['id']))
    store.save_schedule(Schedule(enabled=True, start=start.strftime('%H:%M'), end=end.strftime('%H:%M')))
    worker = subprocess.Popen([sys.executable, '-m', 'yt_dlp_gui.scheduler', '--queue', str(queue_path)])
    try:
        def completed():
            jobs = store.jobs()
            assert not jobs or jobs[0]['status'] != 'failed', jobs
            return bool(jobs) and jobs[0]['status'] == 'completed'
        assert not window.isVisible()
        wait_for(completed, app)
        job, = store.jobs()
        assert job['url'].endswith(VIDEO)
        assert job['height'] == 360
        subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-i', job['output_file'], '-f', 'null', '-'], check=True)
        assert channels.get(baseline['id'])['last_added'] == 1
        assert len(store.jobs()) == 1
        report = {
            'channel': baseline['title'], 'first_check_queued': 0, 'unchanged_check_queued': 0,
            'new_upload_simulated_with_prior_history': True, 'downloaded_with_window_closed': job['output_file'],
        }
        (root / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(report, indent=2), flush=True)
    finally:
        worker.terminate()
        worker.wait(timeout=10)
        store.close()


if __name__ == '__main__':
    main()
