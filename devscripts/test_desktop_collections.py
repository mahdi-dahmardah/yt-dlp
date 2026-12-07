#!/usr/bin/env python3
"""Opt-in live playlist/channel, queue restart, and multi-download GUI test."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from yt_dlp_gui.app import DownloadWindow


def main():
    destination = Path(__file__).resolve().parents[1] / '.venv' / 'collection-test'
    destination.mkdir(parents=True, exist_ok=True)
    run_directory = Path(tempfile.mkdtemp(prefix='run-', dir=destination))
    queue_directory = tempfile.TemporaryDirectory()
    queue_path = Path(queue_directory.name) / 'queue.sqlite3'
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    state = {'stage': 'playlist', 'ticks': 0}
    windows = []

    def make_window():
        window = DownloadWindow(queue_path=queue_path)
        window.folder.setText(str(run_directory / 'videos'))
        window.quality.setCurrentIndex(window.quality.findData(360))
        window.show()
        windows.append(window)
        return window

    def finish(error=None):
        state['passed'] = error is None
        if error:
            state['error'] = str(error)
        state.pop('stage', None)
        (destination / 'result.json').write_text(json.dumps(state, indent=2), encoding='utf-8')
        print(json.dumps(state, indent=2), flush=True)
        for window in windows:
            window.close()
        app.exit(0 if state['passed'] else 1)

    def collection_ready(exit_code, exit_status):
        nonlocal window
        try:
            assert exit_code == 0, window.status.text()
            assert window.entries, window.status.text()
            assert not any((run_directory / 'videos').glob('*')), 'Listing started a download'
            if state['stage'] == 'playlist':
                state['playlist_count'] = len(window.entries)
                QTest.mouseClick(window.add_button, Qt.MouseButton.LeftButton)
                count = len(window.store.jobs())
                assert count >= 1
                QTest.mouseClick(window.add_button, Qt.MouseButton.LeftButton)
                assert len(window.store.jobs()) == count
                state['duplicate_skipped'] = True
                window.close()
                window = make_window()
                assert len(window.store.jobs()) == count
                assert not window.busy
                state['playlist_saved_after_restart'] = True
                state['stage'] = 'channel'
                window.source_type.setCurrentIndex(window.source_type.findData('channel'))
                window.url.setText('https://www.youtube.com/channel/UCiu-3thuViMebBjw_5nWYrA')
                window.collection_process.finished.connect(collection_ready)
                QTimer.singleShot(100, window.fetch_collection)
            else:
                state['channel_count'] = len(window.entries)
                window.check_entries(False)
                # Two new short videos and the already queued playlist video.
                ids = ('wCslYcJhHDw', 'f6HNySwZV4c', 'gHKT4uU8Zng')
                for row, entry in enumerate(window.entries):
                    if any(video_id in entry['url'] for video_id in ids):
                        window.preview.item(row, 0).setCheckState(Qt.CheckState.Checked)
                QTest.mouseClick(window.add_button, Qt.MouseButton.LeftButton)
                assert len(window.store.jobs()) == 3, window.store.jobs()
                state['selected_unique_videos'] = 3
                window.close()
                window = make_window()
                assert len(window.store.jobs()) == 3
                assert all(job['status'] == 'pending' for job in window.store.jobs())
                state['channel_saved_after_restart'] = True
                state['stage'] = 'downloading'
                state['download_tick'] = state['ticks']
                QTest.mouseClick(window.run_button, Qt.MouseButton.LeftButton)
        except Exception as error:
            finish(error)

    def poll():
        state['ticks'] += 1
        if state.get('stage') != 'downloading' or window.busy or window.queue_running:
            return
        try:
            jobs = window.store.jobs()
            assert all(job['status'] == 'completed' for job in jobs), jobs
            checked = []
            for job in jobs:
                info = json.loads(subprocess.check_output([
                    'ffprobe', '-v', 'error', '-show_streams', '-of', 'json', job['output_file'],
                ]))
                assert any(stream['codec_type'] == 'audio' for stream in info['streams'])
                video = next(stream for stream in info['streams'] if stream['codec_type'] == 'video')
                assert video['height'] <= 360
                subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-i', job['output_file'],
                                '-f', 'null', '-'], check=True, capture_output=True)
                checked.append({'title': job['title'], 'height': video['height'], 'file': job['output_file']})
            state['downloads'] = checked
            state['responsive_ticks'] = state['ticks'] - state['download_tick']
            assert state['responsive_ticks'] > 5
            window.grab().save(str(destination / 'success.png'))
            window.close()
            restored = make_window()
            assert all(job['status'] == 'completed' for job in restored.store.jobs())
            state['completed_history_saved'] = True
            finish()
        except Exception as error:
            finish(error)

    window = make_window()
    window.source_type.setCurrentIndex(window.source_type.findData('playlist'))
    window.url.setText('https://www.youtube.com/playlist?list=PLt5yu3-wZAlQAaPZ5Z-rJoTdbT-45Q7c0')
    window.collection_process.finished.connect(collection_ready)
    ticker = QTimer()
    ticker.timeout.connect(poll)
    ticker.start(100)
    QTimer.singleShot(500, window.fetch_collection)
    QTimer.singleShot(180000, lambda: finish('Live test timed out'))
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
