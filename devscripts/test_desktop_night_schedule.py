#!/usr/bin/env python3
"""Live Ubuntu user-service test: closed GUI, YouTube, and real clock cutoff.

This opt-in test takes about one to two minutes and uses an isolated queue.
"""

import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QTime
from PySide6.QtWidgets import QApplication

from yt_dlp_gui.app import DownloadWindow
from yt_dlp_gui.queue import QueueStore


def main():
    root = Path(__file__).resolve().parents[1]
    destination = root / '.venv' / 'night-schedule-test'
    destination.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix='run-', dir=destination))
    queue_path = run / 'queue.sqlite3'
    unit = f'yt-dlp-night-smoke-{os.getpid()}.service'
    now = datetime.now(ZoneInfo('Asia/Kabul'))
    start = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    end = start + timedelta(minutes=1)
    state = {'start': start.isoformat(), 'end': end.isoformat()}
    sample = run / 'sample.mp4'
    subprocess.run([
        'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=blue:s=320x180:r=10',
        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100',
        '-t', '3', '-c:v', 'libx264', '-c:a', 'aac', '-shortest', str(sample),
    ], check=True, capture_output=True)
    payload = sample.read_bytes() + struct.pack('>I4s', 4 * 1024 * 1024 + 8, b'free') + bytes(4 * 1024 * 1024)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            header = self.headers.get('Range')
            offset = int(header.split('=')[1].split('-')[0]) if header else 0
            self.send_response(206 if offset else 200)
            self.send_header('Content-Type', 'video/mp4')
            self.send_header('Content-Length', str(len(payload) - offset))
            self.send_header('Accept-Ranges', 'bytes')
            if offset:
                self.send_header('Content-Range', f'bytes {offset}-{len(payload) - 1}/{len(payload)}')
            self.end_headers()
            try:
                for position in range(offset, len(payload), 4096):
                    self.wfile.write(payload[position:position + 4096])
                    self.wfile.flush()
                    time.sleep(0.2)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)

    def install_isolated_service(path):
        subprocess.run([
            'systemd-run', '--user', '--quiet', '--collect', f'--unit={unit}',
            '--property=KillMode=control-group', '--property=TimeoutStopSec=5',
            f'--setenv=PATH={os.environ["PATH"]}', f'--working-directory={root}',
            sys.executable, '-m', 'yt_dlp_gui.scheduler', '--queue', str(path),
        ], check=True, capture_output=True)

    window = DownloadWindow(queue_path=queue_path, service_installer=install_isolated_service)
    window.store.add([{'url': 'https://www.youtube.com/watch?v=el3E4MbxRqQ', 'title': 'YouTube test'}], run / 'videos', 360)
    window.store.add([{'url': f'http://127.0.0.1:{server.server_port}/long.mp4', 'title': 'Cutoff test'}], run / 'videos', None)
    window.schedule_enabled.setChecked(True)
    window.schedule_start.setTime(QTime(start.hour, start.minute))
    window.schedule_end.setTime(QTime(end.hour, end.minute))
    window.pages.setCurrentIndex(1)
    window.show()
    observer = None
    try:
        assert window.save_schedule(), window.status.text()
        app.processEvents()
        window.grab().save(str(destination / 'schedule.png'))
        window.close()
        state['gui_closed'] = not window.isVisible()
        observer = QueueStore(queue_path)
        print(f'Waiting for real start at {start:%H:%M} Kabul; cutoff {end:%H:%M}.', flush=True)
        before_checked = False
        while datetime.now(start.tzinfo) < end + timedelta(seconds=4):
            current = datetime.now(start.tzinfo)
            jobs = observer.jobs()
            if current < start:
                assert all(job['status'] == 'pending' for job in jobs), jobs
                before_checked = True
            if jobs[0]['status'] == 'completed' and not state.get('youtube_completed'):
                state['youtube_completed'] = True
                state['youtube_file'] = jobs[0]['output_file']
                print('YouTube download completed with the GUI closed; waiting for cutoff.', flush=True)
            app.processEvents()
            time.sleep(0.2)
        jobs = observer.jobs()
        assert before_checked
        assert jobs[0]['status'] == 'completed', jobs
        assert jobs[1]['status'] == 'pending', jobs
        partials = list((run / 'videos').glob('*.part'))
        assert partials and any(path.stat().st_size for path in partials), 'Partial file was not preserved'
        assert observer.schedule().enabled and observer.schedule().daily
        assert observer.schedule().next_window(datetime.now(start.tzinfo))[0] > end
        subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-i', jobs[0]['output_file'], '-f', 'null', '-'],
                       check=True, capture_output=True)
        state.update(passed=True, waited_before_start=True, stopped_at_end=True,
                     partial_preserved=True, next_night_preserved=True)
        print(json.dumps(state, indent=2), flush=True)
        return 0
    except Exception as error:
        state.update(passed=False, error=str(error))
        print(json.dumps(state, indent=2), flush=True)
        return 1
    finally:
        subprocess.run(['systemctl', '--user', 'stop', unit], capture_output=True, timeout=15)
        window.close()
        if observer:
            observer.close()
        server.shutdown()
        server.server_close()
        (destination / 'result.json').write_text(json.dumps(state, indent=2), encoding='utf-8')


if __name__ == '__main__':
    sys.exit(main())
