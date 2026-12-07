"""Desktop page for channel subscriptions."""

import os
import signal
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFrame, QHBoxLayout, QLineEdit, QMessageBox, QRadioButton,
    QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from .channel_store import ChannelStore, next_channel_check
from .channels import check_command
from .queue_view import button, label


class ChannelView(QStackedWidget):
    schedule_requested = Signal()
    queue_changed = Signal()

    def __init__(self, queue, clock):
        super().__init__()
        self.queue = queue
        self.store = ChannelStore(queue)
        self.clock = clock
        self.editing = None
        self.checking = None
        self.closing = False
        self.last_render = None
        self.process = QProcess(self)
        self.process.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)
        self.process.setStandardOutputFile(QProcess.nullDevice())
        self.process.setStandardErrorFile(QProcess.nullDevice())
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.process_error)
        self.build_overview()
        self.build_editor()
        self.refresh()

    def build_overview(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(23, 20, 23, 17)
        layout.setSpacing(14)
        heading = QHBoxLayout()
        intro = QVBoxLayout()
        intro.addWidget(label('کانال‌های دنبال‌شده', 'heading'))
        intro.addWidget(label('ویدئوهای تازه به صف دانلود اضافه می‌شوند.', 'hint'))
        heading.addLayout(intro, 1)
        self.add_channel = button('＋ دنبال‌کردن کانال', 'primary')
        self.add_channel.clicked.connect(lambda: self.open_editor())
        heading.addWidget(self.add_channel)
        layout.addLayout(heading)

        strip = QFrame()
        strip.setObjectName('scheduleStrip')
        strip_layout = QHBoxLayout(strip)
        self.schedule_summary = label(role='hint')
        self.schedule_summary.setWordWrap(True)
        strip_layout.addWidget(self.schedule_summary, 1)
        schedule = button('دیدن زمان‌بندی', 'details')
        schedule.clicked.connect(self.schedule_requested.emit)
        strip_layout.addWidget(schedule)
        layout.addWidget(strip)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        rows = QWidget()
        rows.setObjectName('queueRows')
        self.rows = QVBoxLayout(rows)
        self.rows.setContentsMargins(0, 0, 5, 0)
        self.rows.setSpacing(0)
        scroll.setWidget(rows)
        layout.addWidget(scroll, 1)
        self.feedback = label(role='accent')
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        self.addWidget(page)

    def build_editor(self):
        page = QWidget()
        page.setObjectName('schedulePage')
        layout = QVBoxLayout(page)
        layout.setContentsMargins(23, 20, 23, 17)
        layout.setSpacing(14)
        heading = QHBoxLayout()
        self.form_title = label('دنبال‌کردن کانال', 'heading')
        heading.addWidget(self.form_title, 1)
        back = button('بازگشت به کانال‌ها', 'details')
        back.clicked.connect(self.show_overview)
        heading.addWidget(back)
        layout.addLayout(heading)

        panel = QFrame()
        panel.setObjectName('scheduleCard')
        form = QVBoxLayout(panel)
        form.setContentsMargins(16, 16, 16, 16)
        form.setSpacing(12)
        self.link = QLineEdit()
        self.link.setPlaceholderText('https://www.youtube.com/@channel')
        self.link.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        caption = label('لینک کانال یوتیوب')
        caption.setBuddy(self.link)
        form.addWidget(caption)
        form.addWidget(self.link)

        fields = QHBoxLayout()
        quality_column = QVBoxLayout()
        self.quality = QComboBox()
        self.quality.addItem('بهترین کیفیت موجود', None)
        for height in (144, 240, 360, 480, 720, 1080, 1440, 2160):
            self.quality.addItem(f'حداکثر \u2066{height}p\u2069', height)
        caption = label('کیفیت ویدئو')
        caption.setBuddy(self.quality)
        quality_column.addWidget(caption)
        quality_column.addWidget(self.quality)
        fields.addLayout(quality_column, 1)
        folder_column = QVBoxLayout()
        self.folder = QLineEdit()
        self.folder.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.folder.setReadOnly(True)
        caption = label('پوشهٔ ذخیره')
        caption.setBuddy(self.folder)
        folder_column.addWidget(caption)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder, 1)
        choose = button('انتخاب')
        choose.setAccessibleName('انتخاب پوشهٔ ذخیره')
        choose.clicked.connect(self.choose_folder)
        folder_row.addWidget(choose)
        folder_column.addLayout(folder_row)
        fields.addLayout(folder_column, 2)
        form.addLayout(fields)

        self.first_options = QWidget()
        first_layout = QVBoxLayout(self.first_options)
        first_layout.setContentsMargins(0, 0, 0, 0)
        first_layout.addWidget(label('در اولین بررسی', 'title'))
        self.future = QRadioButton('فقط ویدئوهای بعدی')
        self.backlog = QRadioButton('ویدئوهای موجود و بعدی')
        self.future.setChecked(True)
        first_layout.addWidget(self.future)
        first_layout.addWidget(self.backlog)
        self.first_note = label(role='hint')
        self.first_note.setWordWrap(True)
        self.future.toggled.connect(self.explain_first)
        first_layout.addWidget(self.first_note)
        form.addWidget(self.first_options)

        self.form_error = label(role='error')
        self.form_error.setWordWrap(True)
        self.form_error.hide()
        form.addWidget(self.form_error)
        actions = QHBoxLayout()
        self.remove_channel = button('حذف از فهرست', 'details')
        self.remove_channel.clicked.connect(self.remove_current)
        actions.addWidget(self.remove_channel)
        actions.addStretch()
        cancel = button('انصراف')
        cancel.clicked.connect(self.show_overview)
        actions.addWidget(cancel)
        self.save_channel = button('ذخیره', 'primary')
        self.save_channel.clicked.connect(self.save)
        actions.addWidget(self.save_channel)
        form.addLayout(actions)
        layout.addWidget(panel)
        layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        self.addWidget(scroll)

    def show_overview(self):
        self.setCurrentIndex(0)
        self.refresh()

    def open_editor(self, channel=None):
        self.editing = channel
        self.form_title.setText('ویرایش کانال' if channel else 'دنبال‌کردن کانال')
        self.link.setText(channel['url'] if channel else '')
        self.link.setReadOnly(bool(channel))
        self.folder.setText(channel['destination'] if channel else str(Path.home() / 'Downloads'))
        self.quality.setCurrentIndex(self.quality.findData(channel['height'] if channel else 720))
        self.future.setChecked(True)
        self.explain_first()
        self.first_options.setVisible(not channel)
        self.remove_channel.setVisible(bool(channel))
        self.form_error.hide()
        self.setCurrentIndex(1)
        self.link.setFocus()

    def explain_first(self):
        self.first_note.setText('ویدئوهای فعلی ثبت می‌شوند و وارد صف نمی‌شوند.' if self.future.isChecked()
                                else 'ویدئوهای موجود نیز پس از بررسی به صف اضافه می‌شوند.')

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'پوشهٔ ذخیرهٔ ویدئوها', self.folder.text())
        if folder:
            self.folder.setText(folder)

    def save(self):
        try:
            if self.editing:
                self.store.edit(self.editing['id'], self.folder.text(), self.quality.currentData())
            else:
                self.store.add(self.link.text(), self.folder.text(), self.quality.currentData(), self.backlog.isChecked())
        except ValueError as error:
            self.form_error.setText(str(error))
            self.form_error.show()
            return False
        self.show_overview()
        self.feedback.setText('تنظیمات کانال ذخیره شد.' if self.editing else 'کانال به فهرست اضافه شد.')
        return True

    def remove_current(self):
        if QMessageBox.question(self, 'حذف کانال', 'دنبال‌کردن این کانال از فهرست حذف شود؟') != QMessageBox.StandardButton.Yes:
            return
        self.store.remove(self.editing['id'])
        self.show_overview()
        self.feedback.setText('کانال از فهرست حذف شد. موارد قبلی در صف باقی می‌مانند.')

    def toggle(self, channel):
        self.store.set_active(channel['id'], not channel['active'])
        self.refresh()
        self.feedback.setText('دنبال‌کردن متوقف شد.' if channel['active'] else 'دنبال‌کردن از سر گرفته شد.')

    def check_now(self, channel):
        if self.checking is not None:
            return
        self.checking = channel['id']
        self.feedback.setText(f'در حال بررسی {channel["title"]}…')
        self.refresh()
        command = check_command(self.queue.path, self.checking)
        self.process.start(command[0], command[1:])

    def finished(self, exit_code, _exit_status):
        channel_id, self.checking = self.checking, None
        if self.closing:
            return
        channel = self.store.get(channel_id)
        if exit_code == 0 or (channel and channel['last_error']):
            self.feedback.clear()
        else:
            self.feedback.setText('این بررسی انجام نشد. اگر کانال در حال بررسی است، کمی بعد دوباره امتحان کنید.')
        self.refresh()
        self.queue_changed.emit()

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.finished(1, QProcess.ExitStatus.CrashExit)

    def shutdown(self):
        self.closing = True
        if self.process.state() == QProcess.ProcessState.Running:
            try:
                os.killpg(self.process.processId(), signal.SIGKILL)
            except ProcessLookupError:
                pass
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(1500)

    @staticmethod
    def result_text(channel):
        if channel['last_error']:
            return f'بررسی ناموفق: {channel["last_error"]}'
        if channel['checked_at'] is None:
            return 'در انتظار اولین بررسی'
        if channel['last_added']:
            return f'{channel["last_added"]} ویدئو به صف اضافه شد.'
        return 'ویدئوی تازه‌ای به صف اضافه نشد.'

    def refresh(self):
        schedule = self.queue.schedule()
        now = self.clock()
        channels = self.store.all()
        state = (channels, schedule, now.replace(second=0, microsecond=0), self.checking)
        if state == self.last_render:
            return
        self.last_render = state
        if schedule.enabled and schedule.next_window(now):
            self.schedule_summary.setText(
                f'بررسی خودکار در بازهٔ شبانه، هر یک ساعت · \u2066{schedule.start}\u2069 تا \u2066{schedule.end}\u2069')
        else:
            self.schedule_summary.setText('زمان‌بندی شبانه غیرفعال است. می‌توانید کانال‌ها را دستی بررسی کنید.')
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        for channel in channels:
            self.rows.addWidget(self.channel_row(channel, schedule, now))
        if not channels:
            self.rows.addWidget(label('هنوز هیچ کانالی را دنبال نمی‌کنید.', 'hint'))
        self.rows.addStretch()

    def channel_row(self, channel, schedule, now):
        row = QFrame()
        row.setObjectName('queueRow')
        layout = QVBoxLayout(row)
        layout.setContentsMargins(0, 13, 0, 13)
        top = QHBoxLayout()
        mark = label('▶', 'tile')
        mark.setFixedSize(44, 44)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(mark)
        info = QVBoxLayout()
        title = label(channel['title'], 'title')
        title.setWordWrap(True)
        title.setAlignment(Qt.AlignmentFlag.AlignRight)
        info.addWidget(title)
        quality = f"\u2066{channel['height']}p\u2069" if channel['height'] else 'خودکار'
        info.addWidget(label(f"{quality}  ·  {'فعال' if channel['active'] else 'متوقف'}", 'hint'))
        address = label(channel['url'].removeprefix('https://www.youtube.com/'), 'hint')
        address.setWordWrap(True)
        address.setAlignment(Qt.AlignmentFlag.AlignRight)
        info.addWidget(address)
        top.addLayout(info, 1)
        check = button('بررسی اکنون')
        check.setEnabled(channel['active'] and self.checking is None)
        check.clicked.connect(lambda: self.check_now(channel))
        top.addWidget(check)
        toggle = button('توقف' if channel['active'] else 'ادامه', 'details')
        toggle.clicked.connect(lambda: self.toggle(channel))
        top.addWidget(toggle)
        edit = button('ویرایش', 'details')
        edit.clicked.connect(lambda: self.open_editor(channel))
        top.addWidget(edit)
        layout.addLayout(top)
        checked = channel['checked_at']
        checked = datetime.fromtimestamp(checked, timezone.utc) if checked is not None else None
        next_check = next_channel_check(channel, schedule, now)
        last = f'\u2066{schedule.local(checked):%Y-%m-%d %H:%M}\u2069' if checked else '—'
        following = (f'\u2066{schedule.local(max(next_check, now)):%Y-%m-%d %H:%M}\u2069'
                     if next_check else '—')
        timing = label(f'آخرین بررسی: {last}  ·  بررسی بعدی: {following}', 'hint')
        timing.setWordWrap(True)
        layout.addWidget(timing)
        result = 'در حال بررسی…' if self.checking == channel['id'] else self.result_text(channel)
        outcome = label(result, 'error' if channel['last_error'] else 'accent')
        outcome.setWordWrap(True)
        layout.addWidget(outcome)
        return row
