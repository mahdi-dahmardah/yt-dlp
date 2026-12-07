"""Headless queue scheduler; does not require Qt or a display server."""

import argparse
import codecs
import json
import os
import signal
import subprocess
import threading
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from .downloads import QueueLease, download_command
from .queue import QueueStore


class SchedulerWorker:
    def __init__(self, queue_path, clock=None):
        self.store = QueueStore(queue_path)
        self.lease = QueueLease(queue_path)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.process = None
        self.job = None
        self.output_file = None
        self.error = ''
        self.buffer = ''

    def tick(self):
        now = self.clock()
        schedule = self.store.schedule()
        if schedule.expired(now):
            schedule = replace(schedule, enabled=False)
            self.store.save_schedule(schedule)
        active = schedule.active_window(now)
        if self.process:
            self.read_output()
            result = self.process.poll()
            if result is None:
                if not active:
                    self.stop_current()
                return
            self.read_output(final=True)
            self.process.stdout.close()
            self.process = None
            if result == 0 and self.output_file and self.output_file.is_file():
                self.store.update(self.job['id'], 'completed', output_file=self.output_file)
            else:
                self.store.update(self.job['id'], 'failed', error=self.error or 'Background download failed')
            self.job = None
        if not active:
            self.lease.release()
            return
        if not self.lease.stream:
            if not self.lease.acquire():
                return
            self.store.recover_interrupted()
        self.job = self.store.claim_next()
        if not self.job:
            self.lease.release()
            return
        self.output_file = None
        self.error = ''
        self.buffer = ''
        self.decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        try:
            self.process = subprocess.Popen(download_command(self.job), stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, start_new_session=True)
            os.set_blocking(self.process.stdout.fileno(), False)
        except OSError as error:
            self.store.update(self.job['id'], 'failed', error=str(error))
            self.job = None

    def read_output(self, final=False):
        while True:
            try:
                chunk = os.read(self.process.stdout.fileno(), 65536)
            except BlockingIOError:
                break
            if not chunk:
                break
            self.buffer += self.decoder.decode(chunk)
        lines = self.buffer.split('\n')
        self.buffer = lines.pop()
        if final and self.buffer:
            lines.append(self.buffer)
            self.buffer = ''
        for line in lines:
            if line.startswith('GUI_FILE '):
                try:
                    self.output_file = Path(json.loads(line.removeprefix('GUI_FILE ')))
                except (ValueError, TypeError):
                    pass
            elif 'ERROR:' in line:
                self.error = line.split('ERROR:', 1)[1].strip()

    def stop_current(self):
        if self.process:
            pid = self.process.pid
            try:
                os.killpg(pid, signal.SIGTERM)
                self.process.wait(timeout=1.5)
            except ProcessLookupError:
                self.process.wait()
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                self.process.wait()
            self.process.stdout.close()
            self.process = None
            self.store.update(self.job['id'], 'pending')
            self.job = None
        self.lease.release()

    def close(self):
        self.stop_current()
        self.store.close()


def main():
    parser = argparse.ArgumentParser(description='Run the saved nightly download schedule')
    parser.add_argument('--queue', type=Path, required=True)
    args = parser.parse_args()
    singleton = QueueLease(args.queue, suffix='.scheduler.lock')
    if not singleton.acquire():
        return 0
    worker = SchedulerWorker(args.queue)
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    try:
        while not stop.is_set():
            worker.tick()
            stop.wait(0.5)
    finally:
        worker.close()
        singleton.release()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
