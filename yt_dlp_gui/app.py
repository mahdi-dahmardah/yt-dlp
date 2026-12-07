import codecs
import json
import os
import shutil
import signal
import sqlite3
import sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QDate, QLockFile, QProcess, Qt, QTime, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateEdit, QFileDialog, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton,
    QScrollArea, QTabWidget, QTableWidget, QTableWidgetItem, QTimeEdit, QVBoxLayout, QWidget,
)

from .downloads import QueueLease, download_command, runtime_args
from .queue import QueueStore, collection_entry
from .schedule import Schedule


def data_directory():
    return Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local/share')) / 'yt-dlp-desktop'


def valid_url(url):
    try:
        parts = urlsplit(url)
        return parts.scheme in ('http', 'https') and bool(parts.hostname)
    except ValueError:
        return False


class DownloadWindow(QWidget):
    def __init__(self, queue_path=None, service_installer=None, clock=None):
        super().__init__()
        self.store = QueueStore(queue_path or data_directory() / 'queue.sqlite3')
        self.lease = QueueLease(self.store.path)
        if self.lease.acquire():
            self.store.recover_interrupted()
            self.lease.release()
        self.queue_running = False
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.service_installer = service_installer
        self.external_active = False
        self._manual_schedule_end = None
        self.current_job = None
        self.stopping = False
        self._closing = False
        self.entries = []
        self.entry_urls = set()
        self.collection_error = ''
        self.collection_cancelled = False
        self.output_file = None
        self.last_error = ''
        self.reset_buffers()
        self._collection_buffer = ''
        self._collection_decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self._collection_stderr = ''

        self.setWindowTitle('دانلود ویدئو و مجموعه')
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.resize(850, 820)
        root_layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root_layout.addWidget(self.tabs)
        download_page = QWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(download_page)
        self.tabs.addTab(scroll, 'دانلود و صف')
        layout = QVBoxLayout(download_page)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)
        heading = QLabel('دانلود ویدئو و مجموعه')
        heading.setStyleSheet('font-size: 23px; font-weight: bold')
        layout.addWidget(heading)
        source_row = QHBoxLayout()
        self.source_type = QComboBox()
        self.source_type.addItem('یک ویدئو', 'single')
        self.source_type.addItem('پلی‌لیست', 'playlist')
        self.source_type.addItem('کانال', 'channel')
        source_row.addWidget(QLabel('نوع دانلود'))
        source_row.addWidget(self.source_type, 1)
        layout.addLayout(source_row)
        self.url = QLineEdit()
        self.url.setPlaceholderText('https://www.youtube.com/…')
        self.url.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.url.setClearButtonEnabled(True)
        layout.addWidget(self.url)

        folder_row = QHBoxLayout()
        self.folder = QLineEdit(str(Path.home() / 'Downloads'))
        self.folder.setReadOnly(True)
        self.folder.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.choose_folder = QPushButton('انتخاب پوشه')
        self.choose_folder.clicked.connect(self.select_folder)
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(self.choose_folder)
        layout.addLayout(folder_row)
        quality_row = QHBoxLayout()
        quality_row.addWidget(QLabel('کیفیت ویدئو'))
        self.quality = QComboBox()
        self.quality.addItem('خودکار — بهترین کیفیت', None)
        for height in (144, 240, 360, 480, 720, 1080, 1440, 2160):
            self.quality.addItem(f'حداکثر \u2066{height}p\u2069', height)
        quality_row.addWidget(self.quality, 1)
        layout.addLayout(quality_row)
        quality_note = QLabel('اگر کیفیت انتخاب‌شده موجود نباشد، بهترین کیفیت پایین‌تر دانلود می‌شود.')
        quality_note.setWordWrap(True)
        layout.addWidget(quality_note)

        self.collection_panel = QWidget()
        collection_layout = QVBoxLayout(self.collection_panel)
        collection_layout.setContentsMargins(0, 0, 0, 0)
        collection_controls = QHBoxLayout()
        self.fetch_button = QPushButton('دریافت فهرست ویدئوها')
        self.fetch_button.clicked.connect(self.fetch_collection)
        self.select_all = QPushButton('انتخاب همه')
        self.select_none = QPushButton('لغو انتخاب همه')
        self.select_all.clicked.connect(lambda: self.check_entries(True))
        self.select_none.clicked.connect(lambda: self.check_entries(False))
        for button in (self.fetch_button, self.select_all, self.select_none):
            collection_controls.addWidget(button)
        collection_layout.addLayout(collection_controls)
        self.preview = QTableWidget(0, 3)
        self.preview.setHorizontalHeaderLabels(['انتخاب', 'عنوان ویدئو', 'مدت'])
        self.preview.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.preview.setColumnWidth(0, 65)
        self.preview.setColumnWidth(2, 75)
        self.preview.setMaximumHeight(170)
        self.preview.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        collection_layout.addWidget(self.preview)
        self.collection_count = QLabel('ابتدا فهرست را دریافت کنید؛ هنوز چیزی دانلود نمی‌شود.')
        collection_layout.addWidget(self.collection_count)
        layout.addWidget(self.collection_panel)
        self.collection_panel.hide()

        add_row = QHBoxLayout()
        self.add_button = QPushButton('افزودن به صف')
        self.add_button.clicked.connect(self.add_to_queue)
        self.start_button = QPushButton('شروع دانلود')
        self.start_button.setMinimumHeight(38)
        self.start_button.clicked.connect(self.start_download)
        add_row.addWidget(self.add_button)
        add_row.addWidget(self.start_button)
        layout.addLayout(add_row)
        self.url.returnPressed.connect(self.start_download)

        self.queue_summary = QLabel()
        layout.addWidget(self.queue_summary)
        self.queue_table = QTableWidget(0, 4)
        self.queue_table.setHorizontalHeaderLabels(['عنوان', 'کیفیت', 'وضعیت', 'مجموعه'])
        self.queue_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.queue_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.queue_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.queue_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue_table.setMinimumHeight(140)
        layout.addWidget(self.queue_table, 1)
        queue_controls = QHBoxLayout()
        self.run_button = QPushButton('شروع / ادامهٔ صف')
        self.stop_button = QPushButton('توقف صف')
        self.retry_button = QPushButton('تلاش دوبارهٔ ناموفق‌ها')
        self.remove_button = QPushButton('حذف موارد انتخاب‌شده')
        self.run_button.clicked.connect(self.run_queue)
        self.stop_button.clicked.connect(self.stop_queue)
        self.retry_button.clicked.connect(self.retry_failed)
        self.remove_button.clicked.connect(self.remove_selected)
        for button in (self.run_button, self.stop_button, self.retry_button, self.remove_button):
            queue_controls.addWidget(button)
        layout.addLayout(queue_controls)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.status = QLabel('صف ذخیره شده است؛ برای ادامه، دکمهٔ شروع صف را بزنید.')
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.open_folder = QPushButton('بازکردن پوشهٔ دانلود')
        self.open_folder.setEnabled(False)
        self.open_folder.clicked.connect(self.show_download_folder)
        layout.addWidget(self.open_folder)
        schedule_page = QWidget()
        schedule_layout = QVBoxLayout(schedule_page)
        self.build_schedule_panel(schedule_layout)
        schedule_layout.addStretch()
        self.tabs.addTab(schedule_page, 'زمان‌بندی شبانه')

        self.process = QProcess(self)
        if sys.platform.startswith('linux'):
            self.process.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)
        self.process.readyReadStandardOutput.connect(lambda: self.read_output('stdout'))
        self.process.readyReadStandardError.connect(lambda: self.read_output('stderr'))
        self.process.finished.connect(self.download_finished)
        self.process.errorOccurred.connect(self.process_error)
        self.collection_process = QProcess(self)
        self.collection_process.readyReadStandardOutput.connect(self.read_collection)
        self.collection_process.readyReadStandardError.connect(self.read_collection_error)
        self.collection_process.finished.connect(self.collection_finished)
        self.collection_process.errorOccurred.connect(self.collection_process_error)
        self.source_type.currentIndexChanged.connect(self.source_changed)
        self.url.textChanged.connect(self.clear_preview)
        self.refresh_queue()
        self.set_busy(False)
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self.poll_background)
        self.poll_timer.start(1000)
        self.update_schedule_label()

    def build_schedule_panel(self, layout):
        schedule = self.store.schedule()
        panel = QGroupBox('زمان‌بندی دانلود — به وقت کابل')
        rows = QVBoxLayout(panel)
        controls = QHBoxLayout()
        self.schedule_enabled = QCheckBox('فعال')
        self.schedule_enabled.setChecked(schedule.enabled)
        self.schedule_start = QTimeEdit(QTime.fromString(schedule.start, 'HH:mm'))
        self.schedule_end = QTimeEdit(QTime.fromString(schedule.end, 'HH:mm'))
        for control in (self.schedule_start, self.schedule_end):
            control.setDisplayFormat('HH:mm')
            control.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.schedule_daily = QCheckBox('هر شب')
        self.schedule_daily.setChecked(schedule.daily)
        for widget in (self.schedule_enabled, QLabel('شروع'), self.schedule_start,
                       QLabel('پایان'), self.schedule_end, self.schedule_daily):
            controls.addWidget(widget)
        rows.addLayout(controls)
        once_row = QHBoxLayout()
        self.schedule_date = QDateEdit()
        self.schedule_date.setDisplayFormat('yyyy-MM-dd')
        self.schedule_date.setCalendarPopup(True)
        today = schedule.local(self.clock()).date()
        self.schedule_date.setDate(QDate.fromString(schedule.one_date, 'yyyy-MM-dd') if schedule.one_date
                                   else QDate(today.year, today.month, today.day))
        self.schedule_date.setEnabled(not schedule.daily)
        self.schedule_daily.toggled.connect(lambda daily: self.schedule_date.setEnabled(not daily))
        once_row.addWidget(QLabel('تاریخ شروع برای اجرای یک‌باره'))
        once_row.addWidget(self.schedule_date)
        self.save_schedule_button = QPushButton('ذخیرهٔ زمان‌بندی')
        self.save_schedule_button.clicked.connect(self.save_schedule)
        once_row.addWidget(self.save_schedule_button)
        rows.addLayout(once_row)
        self.schedule_label = QLabel()
        self.schedule_label.setWordWrap(True)
        rows.addWidget(self.schedule_label)
        note = QLabel('در ساعت پایان، دانلود ناتمام برای نوبت بعد حفظ می‌شود.\n'
                      'می‌توانید پنجره را ببندید؛ کامپیوتر روشن بماند. «توقف صف» فقط همین نوبت را متوقف می‌کند.')
        note.setWordWrap(True)
        rows.addWidget(note)
        layout.addWidget(panel)

    def save_schedule(self):
        try:
            schedule = Schedule(
                enabled=self.schedule_enabled.isChecked(), start=self.schedule_start.time().toString('HH:mm'),
                end=self.schedule_end.time().toString('HH:mm'), daily=self.schedule_daily.isChecked(),
                one_date=self.schedule_date.date().toString('yyyy-MM-dd'))
            if schedule.expired(self.clock()):
                raise ValueError('The selected window has already ended')
            if schedule.enabled and self.service_installer:
                self.service_installer(self.store.path)
            self.store.save_schedule(schedule)
        except (ValueError, OSError) as error:
            self.status.setText(f'ذخیره نشد؛ ساعت شروع و پایان باید متفاوت و بازه در آینده باشد.\n{error}')
            return False
        except Exception as error:
            self.status.setText(f'راه‌اندازی اجرای پس‌زمینه ممکن نشد؛ تنظیمات ذخیره نشد.\n{error}')
            return False
        self.update_schedule_label()
        self.status.setText('زمان‌بندی ذخیره شد؛ هنگام روشن‌بودن کامپیوتر، با پنجرهٔ بسته هم اجرا می‌شود.'
                            if schedule.enabled else 'زمان‌بندی غیرفعال شد.')
        return True

    def update_schedule_label(self):
        schedule = self.store.schedule()
        now = self.clock()
        active = schedule.active_window(now)
        future = schedule.next_window(now)
        if not schedule.enabled:
            text = 'زمان‌بندی غیرفعال است.'
        elif active:
            text = f'بازهٔ دانلود فعال است؛ توقف در {active[1]:%H:%M} به وقت کابل.'
        elif future:
            text = (f'اجرای بعدی: \u2066{future[0]:%Y-%m-%d %H:%M}\u2069 تا '
                    f'\u2066{future[1]:%Y-%m-%d %H:%M}\u2069 — وقت کابل')
        else:
            text = 'بازهٔ یک‌باره پایان یافته است.'
        self.schedule_label.setText(text)

    def poll_background(self):
        if self._closing:
            return
        self.update_schedule_label()
        if self.busy and self._manual_schedule_end and self.clock() >= self._manual_schedule_end:
            self.stop_queue(pause_schedule=False)
        if self.busy or self.loading:
            return
        probe = QueueLease(self.store.path)
        external = False if self.lease.stream else not probe.acquire()
        probe.release()
        if self.store.jobs() != self._last_jobs:
            self.refresh_queue()
        if external:
            self.set_busy(True)
            self.progress.setRange(0, 0)
            self.status.setText('صف در پس‌زمینه در حال دانلود است؛ توقف صف، دانلود را تا نوبت بعد متوقف می‌کند.')
        elif self.external_active:
            self.set_busy(False)
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.status.setText('اجرای پس‌زمینه پایان یافت یا متوقف شد؛ وضعیت موارد در صف ذخیره شده است.')
        self.external_active = external

    def reset_buffers(self):
        self._buffers = {'stdout': '', 'stderr': ''}
        self._decoders = {key: codecs.getincrementaldecoder('utf-8')(errors='replace') for key in self._buffers}

    @property
    def busy(self):
        return self.process.state() != QProcess.ProcessState.NotRunning

    @property
    def loading(self):
        return self.collection_process.state() != QProcess.ProcessState.NotRunning

    def source_changed(self):
        self.collection_panel.setVisible(self.source_type.currentData() != 'single')
        self.clear_preview()

    def clear_preview(self):
        self.entries.clear()
        self.entry_urls.clear()
        self.preview.setRowCount(0)
        self.collection_count.setText('ابتدا فهرست را دریافت کنید؛ هنوز چیزی دانلود نمی‌شود.')

    def select_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'محل ذخیرهٔ ویدئو', self.folder.text())
        if folder:
            self.folder.setText(folder)

    def set_busy(self, busy):
        for control in (self.start_button, self.add_button, self.choose_folder,
                        self.url, self.quality, self.source_type, self.fetch_button):
            control.setEnabled(not busy)
        self.run_button.setEnabled(not busy)
        self.stop_button.setEnabled(busy or self.queue_running)
        self.retry_button.setEnabled(not busy)
        self.remove_button.setEnabled(not busy)

    def validate_input(self):
        if not valid_url(self.url.text().strip()):
            self.status.setText('لطفاً یک لینک معتبر با http یا https وارد کنید.')
            return False
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
            self.status.setText('برای دانلود و ترکیب صدا و تصویر، FFmpeg باید نصب باشد.')
            return False
        return self.validate_folder(self.folder.text())

    def validate_folder(self, folder):
        destination = Path(folder)
        try:
            destination.mkdir(parents=True, exist_ok=True)
            if not destination.is_dir() or not os.access(destination, os.W_OK):
                raise OSError('Destination is not writable')
        except OSError:
            self.status.setText('پوشهٔ انتخاب‌شده قابل نوشتن نیست؛ پوشهٔ دیگری انتخاب کنید.')
            return False
        return True

    def fetch_collection(self):
        if self.busy or self.loading:
            return
        if not valid_url(self.url.text().strip()):
            self.status.setText('لطفاً یک لینک معتبر با http یا https وارد کنید.')
            return
        self.clear_preview()
        self.collection_error = ''
        self.collection_cancelled = False
        self._collection_buffer = ''
        self._collection_stderr = ''
        self._collection_decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self.progress.setRange(0, 0)
        self.status.setText('در حال دریافت فهرست؛ هنوز ویدئویی دانلود نمی‌شود…')
        self.set_busy(True)
        args = ['-m', 'yt_dlp', '--ignore-config', '--flat-playlist', '--lazy-playlist',
                '--dump-json', '--skip-download', '--yes-playlist', '--ignore-errors',
                '--socket-timeout', '20', '--extractor-retries', '2',
                *runtime_args(), '--', self.url.text().strip()]
        self.collection_process.start(sys.executable, args)

    def read_collection(self):
        self._collection_buffer += self._collection_decoder.decode(bytes(self.collection_process.readAllStandardOutput()))
        lines = self._collection_buffer.split('\n')
        self._collection_buffer = lines.pop()
        for line in lines:
            self.parse_collection_line(line)

    def parse_collection_line(self, line):
        try:
            entry = collection_entry(json.loads(line))
        except (ValueError, TypeError):
            return
        if not entry or entry['url'] in self.entry_urls:
            return
        self.entry_urls.add(entry['url'])
        self.entries.append(entry)
        row = self.preview.rowCount()
        self.preview.insertRow(row)
        check = QTableWidgetItem()
        check.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
        check.setCheckState(Qt.CheckState.Checked)
        self.preview.setItem(row, 0, check)
        self.preview.setItem(row, 1, QTableWidgetItem(entry['title']))
        duration = entry.get('duration')
        self.preview.setItem(row, 2, QTableWidgetItem(f'{int(duration) // 60}:{int(duration) % 60:02}' if duration else '—'))
        self.collection_count.setText(f'{len(self.entries)} ویدئو یافت شد؛ موارد دلخواه را انتخاب کنید.')

    def read_collection_error(self):
        self._collection_stderr += bytes(self.collection_process.readAllStandardError()).decode('utf-8', errors='replace')
        self._collection_stderr = self._collection_stderr[-8000:]

    def collection_finished(self, exit_code, exit_status):
        self.read_collection()
        if self._collection_buffer.strip():
            self.parse_collection_line(self._collection_buffer)
            self._collection_buffer = ''
        self.read_collection_error()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.set_busy(False)
        if self.collection_cancelled:
            self.status.setText('دریافت فهرست متوقف شد؛ موارد دریافت‌شده قابل انتخاب‌اند.')
        elif exit_code != 0 or 'ERROR:' in self._collection_stderr:
            self.status.setText('دریافت فهرست کامل نشد؛ اینترنت و لینک را بررسی کنید. موارد دریافت‌شده قابل انتخاب‌اند.')
        elif self.entries:
            self.status.setText('فهرست آماده است؛ انتخاب‌ها را به صف اضافه یا دانلود را شروع کنید.')
        else:
            self.status.setText('ویدئوی قابل دریافت یافت نشد؛ لینک و دسترسی به مجموعه را بررسی کنید.')

    def collection_process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.set_busy(False)
            self.progress.setRange(0, 100)
            self.status.setText('اجرای دریافت فهرست ممکن نشد.')

    def check_entries(self, checked):
        for row in range(self.preview.rowCount()):
            self.preview.item(row, 0).setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)

    def add_to_queue(self):
        if self.busy or self.loading or self.external_active or not self.validate_input():
            return False
        if self.source_type.currentData() == 'single':
            entries = [{'url': self.url.text().strip(), 'title': self.url.text().strip()}]
        else:
            entries = [entry for row, entry in enumerate(self.entries)
                       if self.preview.item(row, 0).checkState() == Qt.CheckState.Checked]
            if not entries:
                self.status.setText('ابتدا فهرست را دریافت و دست‌کم یک ویدئو انتخاب کنید.')
                return False
        added = self.store.add(entries, self.folder.text(), self.quality.currentData())
        self.refresh_queue()
        self.status.setText(f'{added} مورد به صف ذخیره‌شونده اضافه شد؛ {len(entries) - added} مورد تکراری بود.')
        return added > 0

    def start_download(self):
        if self.add_to_queue():
            self.run_queue()

    def run_queue(self):
        if self.busy or self.loading or self._closing:
            return
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
            self.status.setText('برای اجرای صف، FFmpeg باید نصب باشد.')
            return
        if not self.lease.acquire():
            self.status.setText('صف در حال اجرای زمان‌بندی‌شده است؛ اجرای هم‌زمان ممکن نیست.')
            return
        self.store.recover_interrupted()
        active = self.store.schedule().active_window(self.clock())
        self._manual_schedule_end = active[1] if active else None
        self.queue_running = True
        self.start_next()

    def start_next(self):
        if not self.queue_running or self._closing or self.busy:
            return
        self.current_job = self.store.claim_next()
        if not self.current_job:
            self.queue_running = False
            self.lease.release()
            self.set_busy(False)
            self.refresh_queue()
            return
        job = self.current_job
        self.output_file = None
        self.last_error = ''
        self.stopping = False
        self.reset_buffers()
        if not self.validate_folder(job['destination']):
            self.store.update(job['id'], 'failed', error=self.status.text())
            self.current_job = None
            self.refresh_queue()
            QTimer.singleShot(0, self.start_next)
            return
        self.open_folder.setEnabled(False)
        self.progress.setRange(0, 0)
        self.status.setText(f'در حال دریافت: {job["title"]}')
        command = download_command(job)
        self.set_busy(True)
        self.refresh_queue()
        self.process.start(command[0], command[1:])

    def read_output(self, channel):
        data = (self.process.readAllStandardOutput() if channel == 'stdout'
                else self.process.readAllStandardError())
        self._buffers[channel] += self._decoders[channel].decode(bytes(data))
        lines = self._buffers[channel].split('\n')
        self._buffers[channel] = lines.pop()
        for line in lines:
            self.handle_line(line.strip())

    def handle_line(self, line):
        try:
            if line.startswith('GUI_PROGRESS '):
                data = json.loads(line.removeprefix('GUI_PROGRESS '))
                if data.get('status') == 'finished':
                    self.progress.setRange(0, 0)
                    self.status.setText('در حال آماده‌سازی فایل نهایی…')
                    return
                total = data.get('total_bytes') or data.get('total_bytes_estimate')
                if total:
                    percent = max(0, min(100, int(100 * data.get('downloaded_bytes', 0) / total)))
                    self.progress.setRange(0, 100)
                    self.progress.setValue(percent)
                self.status.setText('در حال دانلود…')
            elif line.startswith('GUI_TITLE '):
                title = json.loads(line.removeprefix('GUI_TITLE '))
                self.status.setText(f'در حال دانلود: {title}')
            elif line.startswith('GUI_FILE '):
                self.output_file = Path(json.loads(line.removeprefix('GUI_FILE ')))
            elif 'ERROR:' in line:
                self.last_error = line.split('ERROR:', 1)[1].strip()
        except (ValueError, TypeError, ZeroDivisionError):
            pass

    def download_finished(self, exit_code, exit_status):
        for channel in self._buffers:
            self.read_output(channel)
            if self._buffers[channel]:
                self.handle_line(self._buffers[channel].strip())
                self._buffers[channel] = ''
        self.progress.setRange(0, 100)
        job = self.current_job
        self.current_job = None
        if self.stopping:
            if job:
                self.store.update(job['id'], 'pending')
            self.progress.setValue(0)
            self.status.setText('صف متوقف و ذخیره شد؛ ادامهٔ دانلود از دکمهٔ شروع صف.')
        elif exit_code == 0 and self.output_file and self.output_file.is_file():
            if job:
                self.store.update(job['id'], 'completed', output_file=self.output_file)
            self.progress.setValue(100)
            self.status.setText(f'دانلود کامل شد: {self.output_file.name}')
            self.open_folder.setEnabled(True)
        else:
            detail = self.last_error or 'اتصال اینترنت و لینک را بررسی و دوباره تلاش کنید.'
            if job:
                self.store.update(job['id'], 'failed', error=detail)
            self.progress.setValue(0)
            self.status.setText(f'دانلود انجام نشد.\n{detail}')
        self.set_busy(False)
        self.refresh_queue()
        if self.queue_running and not self._closing:
            QTimer.singleShot(0, self.start_next)

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.last_error = 'اجرای موتور دانلود ممکن نشد. نصب برنامه را بررسی کنید.'
            self.download_finished(-1, QProcess.ExitStatus.CrashExit)

    def stop_queue(self, checked=False, *, pause_schedule=True):
        self.queue_running = False
        if pause_schedule:
            schedule = self.store.schedule()
            active = schedule.active_window(self.clock())
            if active:
                self.store.save_schedule(replace(schedule, paused_until=active[1].isoformat()))
        if self.loading:
            self.collection_cancelled = True
            self.collection_process.kill()
            self.collection_process.waitForFinished(2000)
        if self.busy:
            self.stopping = True
            pid = self.process.processId()
            if sys.platform.startswith('linux'):
                try:
                    os.killpg(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            else:
                self.process.terminate()
            if not self.process.waitForFinished(1500):
                if sys.platform.startswith('linux'):
                    try:
                        os.killpg(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                self.process.kill()
                self.process.waitForFinished(1500)
        self.lease.release()
        self.set_busy(False)

    def refresh_queue(self):
        jobs = self.store.jobs()
        self._last_jobs = jobs
        labels = {'pending': 'در انتظار', 'downloading': 'در حال دانلود',
                  'completed': 'کامل‌شده', 'failed': 'ناموفق'}
        self.queue_table.setRowCount(len(jobs))
        for row, job in enumerate(jobs):
            title = QTableWidgetItem(job['title'])
            title.setData(Qt.ItemDataRole.UserRole, job['id'])
            self.queue_table.setItem(row, 0, title)
            self.queue_table.setItem(row, 1, QTableWidgetItem(f"{job['height']}p" if job['height'] else 'خودکار'))
            state = QTableWidgetItem(labels[job['status']])
            state.setToolTip(job['error'] or job['output_file'] or job['destination'])
            self.queue_table.setItem(row, 2, state)
            self.queue_table.setItem(row, 3, QTableWidgetItem(job['source']))
        counts = {status: sum(job['status'] == status for job in jobs) for status in labels}
        self.queue_summary.setText(
            f"صف ذخیره‌شده: {len(jobs)} مورد  |  در انتظار: {counts['pending']}  |  "
            f"کامل: {counts['completed']}  |  ناموفق: {counts['failed']}")

    def retry_failed(self):
        if self.busy or self.loading:
            return
        count = self.store.retry_failed()
        self.refresh_queue()
        self.status.setText(f'{count} مورد برای تلاش دوباره آماده شد؛ شروع صف را بزنید.')

    def remove_selected(self):
        if self.busy or self.loading:
            return
        ids = [self.queue_table.item(index.row(), 0).data(Qt.ItemDataRole.UserRole)
               for index in self.queue_table.selectionModel().selectedRows()]
        self.store.remove(ids)
        self.refresh_queue()

    def show_download_folder(self):
        folder = self.output_file.parent if self.output_file else Path(self.folder.text())
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def closeEvent(self, event):
        if not self._closing:
            self._closing = True
            self.poll_timer.stop()
            self.stop_queue(pause_schedule=False)
            self.store.close()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName('دانلود ویدئو')
    directory = data_directory()
    directory.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(directory / 'queue.lock'))
    if not lock.tryLock(100):
        QMessageBox.information(None, 'دانلود ویدئو', 'برنامه از قبل باز است؛ از همان پنجره استفاده کنید.')
        return 1
    try:
        from .service import install_user_service
        window = DownloadWindow(service_installer=install_user_service)
    except (sqlite3.Error, OSError) as error:
        QMessageBox.critical(None, 'خطای صف', f'بازکردن صف ذخیره‌شده ممکن نشد.\n{error}')
        return 1
    window.show()
    result = app.exec()
    lock.unlock()
    return result
