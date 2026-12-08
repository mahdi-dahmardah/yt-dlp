"""Headless queue scheduler; does not require Qt or a display server."""

import argparse
import codecs
import json
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .channel_store import ChannelStore, RETRY_INTERVAL, next_channel_check
from .channels import check_command
from .downloads import QueueLease, download_command
from .inbox import settings_path
from .queue import QueueStore
from .retry import failure_kind, internet_reachable


class SchedulerWorker:
    def __init__(self, queue_path, clock=None, check_internet=internet_reachable):
        self.store = QueueStore(queue_path)
        self.channels = ChannelStore(self.store)
        self.lease = QueueLease(queue_path)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.check_internet = check_internet
        self.next_internet_check = None
        self.process = None
        self.job = None
        self.output_file = None
        self.subtitle_files = []
        self.error = ''
        self.buffer = ''
        self.channel_check = None
        self.channel_backoff = {}
        self.inbox_process = None
        self.inbox_next_check = 0
        self.inbox_config = settings_path(queue_path)
        self.inbox_config_time = 0

    def tick(self):
        self.tick_inbox()
        now = self.clock()
        schedule = self.store.schedule()
        if schedule.expired(now):
            schedule = replace(schedule, enabled=False)
            self.store.save_schedule(schedule)
        active = schedule.active_window(now)
        waiting = self.store.waiting_for_internet()
        checking_channels = self.tick_channels(schedule, now, active and not waiting)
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
                self.store.update(self.job['id'], 'completed', output_file=self.output_file,
                                  subtitle_files=self.subtitle_files)
            else:
                self.handle_failure(self.error or 'Background download failed', now)
            self.job = None
            # Recheck the window before launching anything after diagnosing a failure.
            return
        if not active:
            self.lease.release()
            return
        if waiting:
            self.lease.release()
            if self.next_internet_check is None or now >= self.next_internet_check:
                if self.check_internet():
                    self.store.internet_restored()
                    self.next_internet_check = None
                else:
                    self.next_internet_check = now + timedelta(seconds=30)
            return
        if checking_channels:
            self.lease.release()
            return
        if not self.lease.stream:
            if not self.lease.acquire():
                return
            self.store.recover_interrupted()
        self.job = self.store.claim_next(retry_now=now.timestamp())
        if not self.job:
            self.lease.release()
            return
        self.output_file = None
        self.subtitle_files = []
        self.error = ''
        self.buffer = ''
        self.decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        try:
            self.process = subprocess.Popen(download_command(self.job), stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, start_new_session=True)
            os.set_blocking(self.process.stdout.fileno(), False)
        except OSError as error:
            self.handle_failure(str(error), now, startup=True)
            self.job = None

    def handle_failure(self, error, now, *, startup=False):
        kind = failure_kind(error)
        reasons = {
            'disk': 'فضای ذخیره کافی نیست.',
            'permission': 'مجوز نوشتن در پوشهٔ دانلود را بررسی کنید.',
            'account': 'دسترسی به ویدئو را در حساب خود بررسی کنید.',
            'unavailable': 'ویدئو در دسترس نیست. لینک آن را بررسی کنید.',
            'settings': 'لینک و کیفیت انتخاب‌شده را بررسی کنید.',
        }
        if startup or kind in reasons:
            reason = reasons.get(kind, 'اجرای دانلودر ممکن نشد.')
            self.store.update(self.job['id'], 'failed', error=f'{reason}\n{error}', reset_retry=True)
        elif kind == 'network' and not self.check_internet():
            self.store.wait_for_internet(self.job['id'], error, now)
            self.next_internet_check = now + timedelta(seconds=30)
            self.lease.release()
        else:
            self.store.fail_scheduled(self.job['id'], error, now)

    def tick_inbox(self):
        try:
            modified = self.inbox_config.stat().st_mtime_ns
        except FileNotFoundError:
            return
        if self.inbox_process and self.inbox_process.poll() is None:
            return
        now = time.monotonic()
        if modified == self.inbox_config_time and now < self.inbox_next_check:
            return
        self.inbox_config_time = modified
        self.inbox_next_check = now + 60
        try:
            self.inbox_process = subprocess.Popen(
                [sys.executable, '-m', 'yt_dlp_gui.inbox', '--queue', str(self.store.path)], start_new_session=True)
        except OSError:
            self.store.save_inbox_status('error')

    def tick_channels(self, schedule, now, active):
        if self.channel_check and self.channel_check.poll() is None:
            if active:
                return True
            stop_group(self.channel_check)
            self.channel_backoff.clear()
        self.channel_check = None
        if not active:
            return False
        for channel in self.channels.all():
            due = next_channel_check(channel, schedule, now)
            if due is None or due > now or self.channel_backoff.get(channel['id'], now) > now:
                continue
            # A simultaneous manual check or child startup failure should not spin.
            self.channel_backoff[channel['id']] = now + RETRY_INTERVAL
            command = check_command(self.store.path, channel['id'], scheduled=True)
            try:
                self.channel_check = subprocess.Popen(command, start_new_session=True)
            except OSError as error:
                self.channels.fail(channel, now, str(error))
            return self.channel_check is not None
        return False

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
            elif line.startswith('GUI_SUBTITLE_FILES '):
                try:
                    self.subtitle_files = json.loads(line.removeprefix('GUI_SUBTITLE_FILES '))
                except ValueError:
                    pass
            elif 'ERROR:' in line:
                self.error = line.split('ERROR:', 1)[1].strip()

    def stop_current(self):
        if self.process:
            stop_group(self.process)
            self.process.stdout.close()
            self.process = None
            self.store.update(self.job['id'], 'pending')
            self.job = None
        self.lease.release()

    def close(self):
        if self.inbox_process and self.inbox_process.poll() is None:
            stop_group(self.inbox_process)
        if self.channel_check and self.channel_check.poll() is None:
            stop_group(self.channel_check)
        self.stop_current()
        self.store.close()


def stop_group(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=1.5)
    except ProcessLookupError:
        process.wait()
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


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
