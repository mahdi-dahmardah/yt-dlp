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
from PySide6.QtGui import QDesktopServices, QFont, QFontDatabase, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QDialog,
    QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLineEdit, QMessageBox, QProgressBar,
    QScrollArea, QStackedWidget, QTableWidget, QTableWidgetItem, QTimeEdit,
    QVBoxLayout, QWidget,
)

from yt_dlp.utils import format_bytes

from .channel_view import ChannelView
from .downloads import QueueLease, download_command, runtime_args
from .formats import QUALITY_HEIGHTS
from .inbox_view import InboxView
from .queue import QueueStore, collection_entry, playlist_details
from .queue_view import QueueView, button, label
from .schedule import Schedule
from .subtitle_view import SubtitleView
from .subtitles import SubtitleOptions, subtitle_catalog
from .theme import desktop_style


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
        self._single_job_id = None
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.service_installer = service_installer
        self.external_active = False
        self._manual_schedule_end = None
        self.current_job = None
        self.stopping = False
        self._closing = False
        self.entries = []
        self.entry_urls = set()
        self.playlist = None
        self.collection_cancelled = False
        self.output_file = None
        self.subtitle_files = []
        self.last_error = ''
        self.reset_buffers()
        self._collection_buffer = ''
        self._collection_decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self._collection_stderr = ''

        self.setWindowTitle('دانلودر')
        self.setObjectName('downloader')
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.resize(940, 690)
        self.setMinimumSize(710, 480)
        self.setStyleSheet(desktop_style())
        self.build_workspace()
        self.build_add_dialog()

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
        self.url.textChanged.connect(self.clear_preview)
        self.refresh_queue()
        self.set_busy(False)
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self.poll_background)
        self.poll_timer.start(1000)
        self.update_schedule_label()

    def build_workspace(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QFrame()
        header.setObjectName('header')
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 12, 20, 12)
        mark = label('↓', 'tile')
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedSize(32, 32)
        header_layout.addWidget(mark)
        header_layout.addWidget(label('دانلودر', 'brand'))
        header_layout.addStretch()
        root.addWidget(header)

        body = QHBoxLayout()
        body.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName('sidebar')
        sidebar.setFixedWidth(170)
        navigation = QVBoxLayout(sidebar)
        navigation.setContentsMargins(12, 18, 12, 18)
        body.addWidget(sidebar)
        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)
        root.addLayout(body, 1)
        sections = QButtonGroup(self)
        self.queue_nav = button('دانلودها', 'nav')
        self.schedule_nav = button('زمان‌بندی شبانه', 'nav')
        self.channels_nav = button('کانال‌های دنبال‌شده', 'nav')
        self.inbox_nav = button('صف آنلاین', 'nav')
        for page, action in ((0, self.queue_nav), (2, self.channels_nav), (3, self.inbox_nav), (1, self.schedule_nav)):
            action.setCheckable(True)
            sections.addButton(action, page)
            action.clicked.connect(lambda checked, index=page: self.pages.setCurrentIndex(index))
            navigation.addWidget(action)
        self.pages.currentChanged.connect(lambda index: sections.button(index).setChecked(True))
        self.queue_nav.setChecked(True)
        navigation.addStretch()

        queue_page = QWidget()
        queue_container = QHBoxLayout(queue_page)
        queue_container.setContentsMargins(0, 0, 0, 0)
        queue_container.setSpacing(0)
        queue_content = QWidget()
        queue_content.setMaximumWidth(1200)
        queue_container.addStretch()
        queue_container.addWidget(queue_content, 100)
        queue_container.addStretch()
        queue_layout = QVBoxLayout(queue_content)
        queue_layout.setContentsMargins(23, 20, 23, 17)
        queue_layout.setSpacing(12)
        title_row = QHBoxLayout()
        title_column = QVBoxLayout()
        title_column.addWidget(label('دانلودهای شما', 'heading'))
        self.queue_summary = label(role='hint')
        self.queue_summary.setWordWrap(True)
        title_column.addWidget(self.queue_summary)
        title_row.addLayout(title_column, 1)
        self.new_download = button('افزودن دانلود', 'queueAction')
        self.new_download.clicked.connect(self.show_add_dialog)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.progress_label = label(role='hint')
        self.queue_view = QueueView(self.progress, self.progress_label)
        self.run_button = self.queue_view.run_button
        self.stop_button = self.queue_view.stop_button
        for control in (self.new_download, self.run_button, self.stop_button):
            title_row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        queue_layout.addLayout(title_row)
        self.run_button.clicked.connect(self.run_queue)
        self.stop_button.clicked.connect(self.stop_queue)
        self.queue_view.start_item.connect(lambda job_id: self.run_queue(job_id=job_id))
        self.queue_view.stop_item.connect(self.stop_queue)
        self.queue_view.retry.connect(self.retry_job)
        self.queue_view.remove.connect(self.remove_job)
        self.queue_view.clear_completed.connect(self.clear_completed_jobs)
        self.queue_view.open_folder.connect(self.show_download_folder)
        self.queue_view.open_file.connect(self.open_download_file)
        self.queue_view.open_link.connect(self.open_video_link)
        self.queue_view.copy_link.connect(self.copy_video_link)
        queue_layout.addWidget(self.queue_view, 1)
        strip = QFrame()
        strip.setObjectName('scheduleStrip')
        strip_layout = QHBoxLayout(strip)
        self.night_summary = label(role='hint')
        self.night_summary.setWordWrap(True)
        strip_layout.addWidget(self.night_summary, 1)
        edit = button('تنظیم ساعت‌ها', 'details')
        edit.clicked.connect(lambda: self.pages.setCurrentIndex(1))
        strip_layout.addWidget(edit)
        queue_layout.addWidget(strip)
        self.pages.addWidget(queue_page)

        schedule_page = QWidget()
        schedule_page.setObjectName('schedulePage')
        schedule_layout = QVBoxLayout(schedule_page)
        schedule_layout.setContentsMargins(23, 20, 23, 17)
        schedule_layout.setSpacing(14)
        schedule_layout.addWidget(label('دانلود شبانه', 'heading'))
        schedule_layout.addWidget(label('ساعت‌ها به وقت کابل', 'hint'))
        self.build_schedule_panel(schedule_layout)
        schedule_layout.addStretch()
        schedule_scroll = QScrollArea()
        schedule_scroll.setWidgetResizable(True)
        schedule_scroll.setWidget(schedule_page)
        self.pages.addWidget(schedule_scroll)
        self.channel_view = ChannelView(self.store, self.clock)
        self.channel_view.schedule_requested.connect(lambda: self.pages.setCurrentIndex(1))
        self.channel_view.queue_changed.connect(self.refresh_queue)
        self.pages.addWidget(self.channel_view)
        self.inbox_view = InboxView(self.store, self.service_installer)
        self.pages.addWidget(self.inbox_view)

        self.status = label(role='hint')
        self.status.setWordWrap(True)
        self.status.setContentsMargins(17, 5, 17, 8)
        root.addWidget(self.status)

    def build_add_dialog(self):
        self.add_dialog = QDialog(self)
        self.add_dialog.setObjectName('addDownload')
        self.add_dialog.setWindowTitle('افزودن دانلود')
        self.add_dialog.setMinimumWidth(540)
        self.add_dialog.setStyleSheet(desktop_style())
        self.add_dialog.rejected.connect(self.cancel_inspection)
        dialog_layout = QVBoxLayout(self.add_dialog)
        dialog_layout.setContentsMargins(0, 0, 0, 10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.add_content = QWidget()
        self.add_content.setObjectName('queueRows')
        scroll.setWidget(self.add_content)
        dialog_layout.addWidget(scroll, 1)
        layout = QVBoxLayout(self.add_content)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(label('افزودن دانلود', 'heading'))
        self.url = QLineEdit()
        self.url.setPlaceholderText('https://www.youtube.com/…')
        self.url.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.url.setClearButtonEnabled(True)
        url_label = label('لینک ویدئو، پلی‌لیست یا کانال')
        url_label.setBuddy(self.url)
        layout.addWidget(url_label)
        link_row = QHBoxLayout()
        link_row.addWidget(self.url, 1)
        self.fetch_button = button('بررسی لینک', 'primary')
        self.fetch_button.clicked.connect(self.fetch_collection)
        self.fetch_button.setAutoDefault(False)
        self.url.returnPressed.connect(self.fetch_collection)
        link_row.addWidget(self.fetch_button)
        layout.addLayout(link_row)

        self.dialog_status = label(role='hint')
        self.dialog_status.setWordWrap(True)
        layout.addWidget(self.dialog_status)
        self.collection_panel = QWidget()
        result = QVBoxLayout(self.collection_panel)
        result.setContentsMargins(0, 0, 0, 0)
        self.inspected_title = label(role='title')
        self.inspected_title.setWordWrap(True)
        result.addWidget(self.inspected_title)
        self.selection_controls = QWidget()
        selection = QHBoxLayout(self.selection_controls)
        selection.setContentsMargins(0, 0, 0, 0)
        self.collection_count = label()
        selection.addWidget(self.collection_count, 1)
        self.select_all = QCheckBox('همه')
        self.select_all.clicked.connect(self.check_entries)
        selection.addWidget(self.select_all)
        result.addWidget(self.selection_controls)
        self.preview = QTableWidget(0, 3)
        self.preview.setHorizontalHeaderLabels(['انتخاب', 'عنوان ویدئو', 'مدت'])
        self.preview.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.preview.verticalHeader().hide()
        self.preview.setColumnWidth(0, 65)
        self.preview.setColumnWidth(2, 65)
        self.preview.setMaximumHeight(175)
        self.preview.setWordWrap(False)
        self.preview.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.preview.itemChanged.connect(self.update_selection)
        result.addWidget(self.preview)

        self.quality = QComboBox()
        self.quality.addItem('بهترین کیفیت موجود', None)
        for height in QUALITY_HEIGHTS:
            self.quality.addItem(f'حداکثر \u2066{height}p\u2069', height)
        quality_label = label('کیفیت ویدئو')
        quality_label.setBuddy(self.quality)
        self.quality.setToolTip('اگر کیفیت انتخاب‌شده موجود نباشد، بهترین کیفیت پایین‌تر دانلود می‌شود.')
        fields = QHBoxLayout()
        quality_field = QVBoxLayout()
        quality_field.addWidget(quality_label)
        quality_field.addWidget(self.quality)
        fields.addLayout(quality_field, 1)

        self.folder = QLineEdit(str(Path.home() / 'Downloads'))
        self.folder.setReadOnly(True)
        self.folder.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        folder_field = QVBoxLayout()
        folder_label = label('پوشهٔ ذخیره')
        folder_label.setBuddy(self.folder)
        folder_field.addWidget(folder_label)
        folder_row = QHBoxLayout()
        self.choose_folder = button('انتخاب پوشه')
        self.choose_folder.clicked.connect(self.select_folder)
        folder_row.addWidget(self.choose_folder)
        folder_row.addWidget(self.folder, 1)
        folder_field.addLayout(folder_row)
        fields.addLayout(folder_field, 2)
        result.addLayout(fields)
        self.subtitle_view = SubtitleView()
        result.addWidget(self.subtitle_view)
        self.subtitle_view.options_changed.connect(self.update_selection)
        self.subtitle_view.layout_changed.connect(self.resize_add_dialog)
        layout.addWidget(self.collection_panel)
        self.collection_panel.hide()

        actions = QHBoxLayout()
        cancel = button('بستن')
        cancel.clicked.connect(self.add_dialog.reject)
        actions.addWidget(cancel)
        actions.addStretch()
        self.add_button = button('فقط افزودن به صف')
        self.start_button = button('افزودن و شروع', 'primary')
        self.add_button.clicked.connect(self.submit_dialog)
        self.start_button.clicked.connect(lambda: self.submit_dialog(start=True))
        for control in (self.add_button, self.start_button, cancel):
            control.setAutoDefault(False)
        actions.addWidget(self.add_button)
        actions.addWidget(self.start_button)
        actions.setContentsMargins(20, 0, 20, 0)
        dialog_layout.addLayout(actions)

    def resize_add_dialog(self):
        self.add_content.layout().activate()
        available = self.add_dialog.screen().availableGeometry()
        height = min(self.add_content.sizeHint().height() + 58, max(300, available.height() - 68))
        self.add_dialog.resize(max(560, self.add_dialog.width()), height)

    def show_add_dialog(self):
        self.url.clear()
        self.clear_preview()
        self.dialog_status.clear()
        self.update_selection()
        self.resize_add_dialog()
        self.add_dialog.open()
        self.url.setFocus()

    def submit_dialog(self, checked=False, *, start=False):
        if self.add_to_queue():
            self.add_dialog.accept()
            self.queue_view.set_filter(None)
            if start:
                self.run_queue()

    def cancel_inspection(self):
        if self.loading:
            self.collection_cancelled = True
            self.collection_process.kill()

    def build_schedule_panel(self, layout):
        schedule = self.store.schedule()
        panel = QFrame()
        panel.setObjectName('scheduleCard')
        rows = QVBoxLayout(panel)
        rows.setContentsMargins(18, 18, 18, 18)
        rows.setSpacing(14)
        header = QHBoxLayout()
        header.addWidget(label('دانلود خودکار صف', 'title'), 1)
        self.schedule_enabled = QCheckBox('فعال')
        self.schedule_enabled.setChecked(schedule.enabled)
        header.addWidget(self.schedule_enabled)
        rows.addLayout(header)
        times = QHBoxLayout()
        self.schedule_start = QTimeEdit(QTime.fromString(schedule.start, 'HH:mm'))
        self.schedule_end = QTimeEdit(QTime.fromString(schedule.end, 'HH:mm'))
        for text, control in (('ساعت شروع', self.schedule_start), ('ساعت پایان', self.schedule_end)):
            field = QVBoxLayout()
            caption = label(text, 'hint')
            caption.setBuddy(control)
            field.addWidget(caption)
            control.setDisplayFormat('HH:mm')
            control.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            field.addWidget(control)
            times.addLayout(field, 1)
        rows.addLayout(times)
        self.schedule_daily = QCheckBox('هر شب تکرار شود')
        self.schedule_daily.setChecked(schedule.daily)
        rows.addWidget(self.schedule_daily)
        once_row = QHBoxLayout()
        self.schedule_date = QDateEdit()
        self.schedule_date.setDisplayFormat('yyyy-MM-dd')
        self.schedule_date.setCalendarPopup(True)
        today = schedule.local(self.clock()).date()
        self.schedule_date.setDate(QDate.fromString(schedule.one_date, 'yyyy-MM-dd') if schedule.one_date
                                   else QDate(today.year, today.month, today.day))
        date_caption = label('تاریخ شروع', 'hint')
        date_caption.setBuddy(self.schedule_date)
        once_row.addWidget(date_caption)
        once_row.addWidget(self.schedule_date, 1)
        date_row = QWidget()
        date_row.setLayout(once_row)
        date_row.setVisible(not schedule.daily)
        self.schedule_daily.toggled.connect(lambda daily: date_row.setVisible(not daily))
        rows.addWidget(date_row)
        self.schedule_label = label(role='accent')
        self.schedule_label.setWordWrap(True)
        rows.addWidget(self.schedule_label)
        note = label('در ساعت پایان، دانلود ناتمام برای نوبت بعد حفظ می‌شود. '
                     'برای دانلود با پنجرهٔ بسته، کامپیوتر باید روشن و بیدار بماند.', 'hint')
        note.setWordWrap(True)
        rows.addWidget(note)
        self.save_schedule_button = button('ذخیرهٔ زمان‌بندی', 'primary')
        self.save_schedule_button.clicked.connect(self.save_schedule)
        rows.addWidget(self.save_schedule_button, 0, Qt.AlignmentFlag.AlignRight)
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
        if schedule.enabled and (active or future):
            repeat = 'هر شب' if schedule.daily else 'یک نوبت'
            summary = f'دانلود شبانه · {repeat} · \u2066{schedule.start}\u2069 تا \u2066{schedule.end}\u2069'
            if self.store.waiting_for_internet():
                summary += ' · منتظر برگشت اینترنت'
            self.night_summary.setText(summary)
        else:
            self.night_summary.setText(text)

    def poll_background(self):
        if self._closing:
            return
        self.update_schedule_label()
        self.channel_view.refresh()
        if self.inbox_view.isVisible():
            self.inbox_view.refresh()
        if self.busy and self._manual_schedule_end and self.clock() >= self._manual_schedule_end:
            self.stop_queue(pause_schedule=False)
        if self.busy:
            return
        probe = QueueLease(self.store.path)
        external = False if self.lease.stream else not probe.acquire()
        probe.release()
        if self.store.jobs() != self._last_jobs:
            self.refresh_queue()
        was_external = self.external_active
        self.external_active = external
        if external:
            self.progress.setRange(0, 0)
            self.progress_label.setText('دانلود زمان‌بندی‌شده در پس‌زمینه')
            if not was_external:
                self.set_busy(True)
                self.status.setText('صف در پس‌زمینه در حال دانلود است.')
        elif was_external:
            self.set_busy(False)
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.status.setText('اجرای پس‌زمینه پایان یافت یا متوقف شد؛ وضعیت موارد در صف ذخیره شده است.')

    def reset_buffers(self):
        self._buffers = {'stdout': '', 'stderr': ''}
        self._decoders = {key: codecs.getincrementaldecoder('utf-8')(errors='replace') for key in self._buffers}

    @property
    def busy(self):
        return self.process.state() != QProcess.ProcessState.NotRunning

    @property
    def loading(self):
        return self.collection_process.state() != QProcess.ProcessState.NotRunning

    def clear_preview(self):
        self.entries.clear()
        self.entry_urls.clear()
        self.playlist = None
        self.preview.setRowCount(0)
        self.collection_panel.hide()
        self.subtitle_view.enabled.setChecked(False)
        self.subtitle_view.automatic.setChecked(False)
        self.subtitle_view.set_catalogue({})
        self.dialog_status.clear()
        self.update_selection()

    def update_selection(self):
        selected = sum(self.preview.item(row, 0).checkState() == Qt.CheckState.Checked
                       for row in range(self.preview.rowCount()))
        self.collection_count.setText(f'{selected} از {len(self.entries)} ویدئو انتخاب شده')
        self.select_all.setChecked(bool(selected) and selected == len(self.entries))
        subtitle_ready = not self.subtitle_view.enabled.isChecked() or bool(self.subtitle_view.preferences().languages)
        ready = bool(selected) and not self.loading and subtitle_ready
        self.add_button.setEnabled(ready)
        self.start_button.setEnabled(ready and not (self.busy or self.queue_running or self.external_active))

    def feedback(self, message):
        self.status.setText(message)
        if self.add_dialog.isVisible():
            self.dialog_status.setText(message)

    def select_folder(self):
        folder = QFileDialog.getExistingDirectory(self.add_dialog, 'محل ذخیرهٔ ویدئو', self.folder.text())
        if folder:
            self.folder.setText(folder)

    def set_busy(self, busy):
        self.queue_view.set_running(busy or self.queue_running)
        self.update_selection()

    def validate_input(self):
        if not valid_url(self.url.text().strip()):
            self.feedback('لطفاً یک لینک معتبر با http یا https وارد کنید.')
            return False
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
            self.feedback('برای دانلود و ترکیب صدا و تصویر، FFmpeg باید نصب باشد.')
            return False
        return self.validate_folder(self.folder.text())

    def validate_folder(self, folder):
        destination = Path(folder)
        try:
            destination.mkdir(parents=True, exist_ok=True)
            if not destination.is_dir() or not os.access(destination, os.W_OK):
                raise OSError('Destination is not writable')
        except OSError:
            self.feedback('پوشهٔ انتخاب‌شده قابل نوشتن نیست. پوشهٔ دیگری انتخاب کنید.')
            return False
        return True

    def fetch_collection(self):
        if self.loading:
            return
        if not valid_url(self.url.text().strip()):
            self.feedback('لطفاً یک لینک معتبر با http یا https وارد کنید.')
            return
        self.clear_preview()
        self.collection_cancelled = False
        self._collection_buffer = ''
        self._collection_stderr = ''
        self._collection_decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self.dialog_status.setText('در حال بررسی لینک…')
        self.url.setEnabled(False)
        self.fetch_button.setEnabled(False)
        args = ['-m', 'yt_dlp', '--ignore-config', '--flat-playlist', '--lazy-playlist',
                '--dump-json', '--simulate', '--write-subs', '--write-auto-subs', '--yes-playlist', '--ignore-errors',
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
            info = json.loads(line)
            entry = collection_entry(info)
        except (ValueError, TypeError):
            return
        if not entry or entry['url'] in self.entry_urls:
            return
        if self.playlist is None:
            self.playlist = playlist_details(info, self.url.text().strip())
        if info.get('_type') in (None, 'video'):
            entry['subtitle_catalogue'] = subtitle_catalog(info)
        self.entry_urls.add(entry['url'])
        self.entries.append(entry)
        row = self.preview.rowCount()
        self.preview.insertRow(row)
        check = QTableWidgetItem()
        check.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
        check.setCheckState(Qt.CheckState.Checked)
        self.preview.blockSignals(True)
        self.preview.setItem(row, 0, check)
        self.preview.setItem(row, 1, QTableWidgetItem(entry['title']))
        duration = entry.get('duration')
        self.preview.setItem(row, 2, QTableWidgetItem(f'{int(duration) // 60}:{int(duration) % 60:02}' if duration else '—'))
        self.preview.blockSignals(False)

    def read_collection_error(self):
        self._collection_stderr += bytes(self.collection_process.readAllStandardError()).decode('utf-8', errors='replace')
        self._collection_stderr = self._collection_stderr[-8000:]

    def collection_finished(self, exit_code, exit_status):
        self.read_collection()
        if self._collection_buffer.strip():
            self.parse_collection_line(self._collection_buffer)
            self._collection_buffer = ''
        self.read_collection_error()
        self.finish_inspection()
        if self.collection_cancelled:
            self.clear_preview()
        elif not self.entries:
            self.dialog_status.setText('ویدئوی قابل دریافت یافت نشد. لینک و اتصال اینترنت را بررسی کنید.')
        else:
            warning = exit_code != 0 or 'ERROR:' in self._collection_stderr
            self.dialog_status.setText('بخشی از فهرست دریافت نشد. موارد نمایش‌داده‌شده قابل انتخاب‌اند.' if warning else '')
            first = self.entries[0]
            single = len(self.entries) == 1 and first.get('subtitle_catalogue') is not None
            self.selection_controls.setVisible(not single)
            self.preview.setVisible(not single)
            self.inspected_title.setText(first['title'] if single else (first['source'] or 'ویدئوهای مجموعه'))
            self.subtitle_view.set_catalogue(first.get('subtitle_catalogue') if single else None)
            self.collection_panel.show()
            self.url.setCursorPosition(0)
            self.resize_add_dialog()

    def finish_inspection(self):
        self.url.setEnabled(True)
        self.fetch_button.setEnabled(True)
        self.update_selection()

    def collection_process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.finish_inspection()
            self.feedback('بررسی لینک ممکن نشد.')

    def check_entries(self, checked):
        self.preview.blockSignals(True)
        for row in range(self.preview.rowCount()):
            self.preview.item(row, 0).setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self.preview.blockSignals(False)
        self.update_selection()

    def add_to_queue(self):
        if self.loading or not self.validate_input():
            return False
        entries = [entry for row, entry in enumerate(self.entries)
                   if self.preview.item(row, 0).checkState() == Qt.CheckState.Checked]
        if not entries:
            self.feedback('ابتدا لینک را بررسی کنید و دست‌کم یک ویدئو انتخاب کنید.')
            return False
        preferences = self.subtitle_view.preferences()
        if self.subtitle_view.enabled.isChecked() and not preferences.languages:
            self.feedback('برای دانلود زیرنویس دست‌کم یک زبان انتخاب کنید.')
            return False
        try:
            added = self.store.add(entries, self.folder.text(), self.quality.currentData(), preferences,
                                   playlist=self.playlist)
        except OSError:
            self.feedback('پوشهٔ پلی‌لیست قابل استفاده نیست. محل ذخیرهٔ دیگری انتخاب کنید.')
            return False
        self.refresh_queue()
        self.feedback(f'{added} مورد به صف اضافه شد. {len(entries) - added} مورد تکراری بود.')
        return added > 0

    def run_queue(self, checked=False, *, job_id=None):
        if self.busy or self.queue_running or self.external_active or self._closing:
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
        self._single_job_id = job_id
        self.queue_running = True
        if self.queue_view.status_filter is not None:
            self.queue_view.set_filter(None)
        self.start_next()

    def start_next(self):
        if not self.queue_running or self._closing or self.busy:
            return
        self.current_job = self.store.claim_next(self._single_job_id)
        if not self.current_job:
            self.queue_running = False
            self._single_job_id = None
            self.lease.release()
            self.set_busy(False)
            self.refresh_queue()
            return
        job = self.current_job
        self.output_file = None
        self.subtitle_files = []
        self.last_error = ''
        self.stopping = False
        self.reset_buffers()
        if not self.validate_folder(job['destination']):
            self.store.update(job['id'], 'failed', error=self.status.text())
            self.current_job = None
            self.refresh_queue()
            QTimer.singleShot(0, self.start_next)
            return
        self.progress.setRange(0, 0)
        self.progress_label.setText('در حال آماده‌سازی…')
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
                    self.progress_label.setText('در حال آماده‌سازی فایل نهایی…')
                    return
                total = data.get('total_bytes') or data.get('total_bytes_estimate')
                if total:
                    downloaded = data.get('downloaded_bytes') or 0
                    percent = max(0, min(100, int(100 * downloaded / total)))
                    self.progress.setRange(0, 100)
                    self.progress.setValue(percent)
                    eta = data.get('eta')
                    remaining = f'  ·  حدود {eta} ثانیه باقی‌مانده' if isinstance(eta, int) else ''
                    self.progress_label.setText(
                        f'{percent}٪  ·  {format_bytes(downloaded)} از {format_bytes(total)}{remaining}')
            elif line.startswith('GUI_TITLE '):
                title = json.loads(line.removeprefix('GUI_TITLE '))
                self.status.setText(f'در حال دانلود: {title}')
            elif line.startswith('GUI_FILE '):
                self.output_file = Path(json.loads(line.removeprefix('GUI_FILE ')))
            elif line == 'GUI_SUBTITLE_STAGE':
                self.progress.setRange(0, 0)
                self.progress_label.setText('در حال دریافت زیرنویس…')
            elif line.startswith('GUI_SUBTITLE_FILES '):
                self.subtitle_files = json.loads(line.removeprefix('GUI_SUBTITLE_FILES '))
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
                self.store.update(job['id'], 'completed', output_file=self.output_file,
                                  subtitle_files=self.subtitle_files)
            self.progress.setValue(100)
            requested = len(SubtitleOptions.from_job(job).languages) if job else 0
            subtitles = f' · زیرنویس: {len(self.subtitle_files)} از {requested}' if requested else ''
            self.status.setText(f'دانلود کامل شد: {self.output_file.name}{subtitles}')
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
        self._single_job_id = None
        if pause_schedule:
            schedule = self.store.schedule()
            active = schedule.active_window(self.clock())
            if active:
                self.store.save_schedule(replace(schedule, paused_until=active[1].isoformat()))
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
        self.set_busy(self.external_active)

    def refresh_queue(self):
        jobs = self.store.jobs()
        self._last_jobs = jobs
        counts = self.queue_view.render(jobs)
        self.queue_nav.setText(f"دانلودها  ({len(jobs) - counts['completed']})")
        self.queue_summary.setText(
            f"{counts['downloading']} در حال دانلود  ·  {counts['pending']} در انتظار  ·  "
            f"{counts['completed']} کامل‌شده  ·  {counts['failed']} ناموفق")

    def retry_job(self, job_id):
        if self.store.retry_failed(job_id):
            self.refresh_queue()
            self.status.setText('ویدئو برای تلاش دوباره به صف برگشت.')

    def remove_job(self, job_id):
        self.store.remove([job_id])
        self.refresh_queue()

    def clear_completed_jobs(self):
        answer = QMessageBox.question(
            self, 'حذف سابقهٔ دانلودها',
            'همهٔ دانلودهای کامل‌شده از سابقه حذف شوند؟ فایل‌های دانلودشده حذف نمی‌شوند.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            count = self.store.clear_completed()
            self.refresh_queue()
            self.status.setText(f'{count} مورد کامل‌شده از سابقه حذف شد.')

    def show_download_folder(self, folder):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(folder)):
            self.status.setText('بازکردن پوشهٔ دانلود ممکن نشد.')

    def open_download_file(self, filename):
        if not Path(filename).is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(filename)):
            self.status.setText('بازکردن فایل دانلودشده ممکن نشد.')

    def open_video_link(self, url):
        if not valid_url(url) or not QDesktopServices.openUrl(QUrl(url)):
            self.status.setText('بازکردن لینک ویدئو ممکن نشد.')

    def copy_video_link(self, url):
        QApplication.clipboard().setText(url)
        self.status.setText('لینک ویدئو کپی شد.')

    def closeEvent(self, event):
        if not self._closing:
            self._closing = True
            self.poll_timer.stop()
            self.channel_view.shutdown()
            self.cancel_inspection()
            if self.loading:
                self.collection_process.waitForFinished(2000)
            self.stop_queue(pause_schedule=False)
            self.store.close()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName('دانلودر')
    app.setDesktopFileName('yt-dlp-desktop')
    app.setWindowIcon(QIcon(str(Path(__file__).with_name('icon.svg'))))
    if 'DejaVu Sans' in QFontDatabase.families():
        app.setFont(QFont('DejaVu Sans', 10))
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
