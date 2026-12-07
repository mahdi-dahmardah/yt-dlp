#!/usr/bin/env python3
"""Opt-in live test for downloading selected caption tracks through the GUI."""

import json
import subprocess
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from yt_dlp_gui.app import DownloadWindow
from yt_dlp_gui.subtitle_worker import valid_srt
from yt_dlp_gui.subtitles import SubtitleOptions


URL = 'https://www.youtube.com/watch?v=QRS8MkLhQmM'


def wait_for(app, predicate, description, timeout=150):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.03)
    raise RuntimeError(f'Timed out while {description}')


def main():
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    root = Path(__file__).resolve().parents[1] / '.venv' / 'subtitle-test'
    root.mkdir(parents=True, exist_ok=True)
    destination = Path(tempfile.mkdtemp(prefix='run-', dir=root))
    queue_path = destination / 'queue.sqlite3'
    window = DownloadWindow(queue_path)
    try:
        window.show()
        window.new_download.click()
        window.url.setText(URL)
        window.fetch_button.click()
        wait_for(app, lambda: not window.loading, 'inspecting the YouTube video')
        assert window.entries and not list(destination.glob('*.srt')), window.dialog_status.text()
        window.folder.setText(str(destination))
        window.quality.setCurrentIndex(window.quality.findData(360))
        subtitles = window.subtitle_view
        subtitles.enabled.setChecked(True)
        assert not window.add_button.isEnabled()
        items = {subtitles.languages.item(row, 0).data(Qt.ItemDataRole.UserRole)[0]:
                 subtitles.languages.item(row, 0) for row in range(subtitles.languages.rowCount())}
        chosen = ['en', 'fr']
        for code in chosen:
            items[code].setCheckState(Qt.CheckState.Checked)
        if 'fa' in items:
            assert not (items['fa'].flags() & Qt.ItemFlag.ItemIsEnabled)
            subtitles.automatic.setChecked(True)
            assert items['fa'].flags() & Qt.ItemFlag.ItemIsEnabled
            items['fa'].setCheckState(Qt.CheckState.Checked)
            chosen.append('fa')
        expected = SubtitleOptions(tuple(chosen), 'fa' in chosen)
        assert subtitles.preferences() == expected
        app.processEvents()
        window.add_dialog.grab().save(str(root / 'dialog.png'))
        window.add_button.click()
        assert not window.add_dialog.isVisible(), window.dialog_status.text()
        jobs = window.store.jobs()
        assert len(jobs) == 1 and SubtitleOptions.from_job(jobs[0]) == expected
        window.close()

        window = DownloadWindow(queue_path)
        window.show()
        assert SubtitleOptions.from_job(window.store.jobs()[0]) == expected
        window.run_button.click()
        wait_for(app, lambda: not (window.busy or window.queue_running), 'downloading video and subtitles')
        job, = window.store.jobs()
        assert job['status'] == 'completed', job
        output = Path(job['output_file'])
        subtitles = [Path(path) for path in json.loads(job['subtitle_files'])]
        downloaded = {file.stem.split('.')[-1] for file in subtitles}
        assert {'en', 'fr'} <= downloaded, job
        assert all(valid_srt(file) and file.parent == output.parent for file in subtitles)
        subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-i', str(output), '-f', 'null', '-'], check=True)
        report = {'selected': sorted(chosen), 'downloaded': sorted(downloaded), 'video': str(output),
                  'subtitles': [str(file) for file in subtitles], 'queue_restored': True}
        (root / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(report, indent=2))
    finally:
        window.close()


if __name__ == '__main__':
    main()
