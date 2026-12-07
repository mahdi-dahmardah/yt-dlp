#!/usr/bin/env python3
"""Opt-in live GUI/YouTube smoke test. Requires a graphical desktop session."""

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
    root = Path(__file__).resolve().parents[1]
    destination = root / '.venv' / 'gui-quality-test'
    destination.mkdir(parents=True, exist_ok=True)
    destination = Path(tempfile.mkdtemp(prefix='run-', dir=destination))
    app = QApplication([])
    queue_directory = tempfile.TemporaryDirectory()
    window = DownloadWindow(queue_path=Path(queue_directory.name) / 'queue.sqlite3')
    window.show()
    cases = iter(((360, 360), (480, 360), (720, 720)))
    state = {'ticks': 0, 'cases': []}
    ticker = QTimer()
    ticker.timeout.connect(lambda: state.update(ticks=state['ticks'] + 1))
    ticker.start(50)

    def finish(error=None):
        state['passed'] = error is None
        if error:
            state['error'] = str(error)
        (destination / 'result.json').write_text(json.dumps(state, indent=2), encoding='utf-8')
        print(json.dumps(state, indent=2), flush=True)
        window.close()
        app.exit(0 if state['passed'] else 1)

    def start_case():
        try:
            ceiling, expected = next(cases)
        except StopIteration:
            window.grab().save(str(destination / 'success.png'))
            finish()
            return
        state.update(ceiling=ceiling, expected=expected)
        window.show_add_dialog()
        window.folder.setText(str(destination / f'{ceiling}p'))
        window.quality.setCurrentIndex(window.quality.findData(ceiling))
        window.url.setText('https://www.youtube.com/watch?v=el3E4MbxRqQ')
        QTest.mouseClick(window.fetch_button, Qt.MouseButton.LeftButton)

    def inspected(exit_code, _exit_status):
        if exit_code != 0 or not window.start_button.isEnabled():
            finish(window.dialog_status.text())
            return
        state['started_at_tick'] = state['ticks']
        QTest.mouseClick(window.start_button, Qt.MouseButton.LeftButton)
        if not window.busy or window.add_dialog.isVisible():
            finish('Download did not start or the dialog stayed open')

    def completed(exit_code, exit_status):
        try:
            assert exit_code == 0, window.status.text()
            assert window.output_file and window.output_file.is_file(), window.status.text()
            assert window.progress.value() == 100
            ticks = state['ticks'] - state['started_at_tick']
            assert ticks > 5, 'GUI event loop was not responsive'
            info = json.loads(subprocess.check_output([
                'ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(window.output_file),
            ]))
            video = next(stream for stream in info['streams'] if stream['codec_type'] == 'video')
            assert any(stream['codec_type'] == 'audio' for stream in info['streams'])
            assert video['height'] == state['expected'], video
            assert f"[{video['height']}p]" in window.output_file.name
            subprocess.run([
                'ffmpeg', '-v', 'error', '-xerror', '-i', str(window.output_file), '-f', 'null', '-',
            ], check=True, capture_output=True)
            state['cases'].append({
                'selected': state['ceiling'], 'actual': video['height'],
                'file': str(window.output_file), 'responsive_ticks': ticks,
            })
            QTimer.singleShot(400, start_case)
        except Exception as error:
            finish(error)

    def timeout():
        window.process.finished.disconnect(completed)
        window.process.kill()
        window.process.waitForFinished(2000)
        finish('Live test timed out')

    window.collection_process.finished.connect(inspected)
    window.process.finished.connect(completed)
    QTimer.singleShot(500, start_case)
    QTimer.singleShot(120000, timeout)
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
