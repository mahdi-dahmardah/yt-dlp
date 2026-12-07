import json
from collections import Counter
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QStyle, QVBoxLayout, QWidget,
)

from .subtitles import SubtitleOptions


STATUS_LABELS = {
    'pending': 'در انتظار',
    'downloading': 'در حال دانلود',
    'completed': 'کامل‌شده',
    'failed': 'ناموفق',
}
QUEUE_ORDER = {'downloading': 0, 'pending': 1, 'failed': 2}


def label(text='', role=None):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if role:
        widget.setProperty('role', role)
    return widget


def button(text, role=None):
    widget = QPushButton(text)
    if role:
        widget.setProperty('role', role)
    return widget


class QueueView(QWidget):
    retry = Signal(int)
    remove = Signal(int)
    open_folder = Signal(str)

    def __init__(self, progress, progress_label):
        super().__init__()
        self.jobs = []
        self.status_filter = None
        self.running = False
        self.pending_count = 0
        self.progress = progress
        self.progress_label = progress_label
        self.expanded = set()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        tools = QHBoxLayout()
        self.filters = QButtonGroup(self)
        self.filter_buttons = {}
        for status, text in ((None, 'صف دانلود'), ('pending', 'در انتظار'), ('failed', 'ناموفق'), ('completed', 'کامل‌شده')):
            control = button(text, 'filter')
            control.setCheckable(True)
            control.setChecked(status is None)
            control.clicked.connect(lambda checked, value=status: self.set_filter(value))
            self.filters.addButton(control)
            self.filter_buttons[status] = control
            tools.addWidget(control)
        tools.addStretch()
        self.run_button = button('شروع / ادامهٔ صف')
        self.stop_button = button('توقف صف')
        tools.addWidget(self.run_button)
        tools.addWidget(self.stop_button)
        layout.addLayout(tools)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.rows = QWidget()
        self.rows.setObjectName('queueRows')
        self.rows_layout = QVBoxLayout(self.rows)
        self.rows_layout.setContentsMargins(0, 0, 5, 0)
        self.rows_layout.setSpacing(0)
        self.scroll.setWidget(self.rows)
        layout.addWidget(self.scroll, 1)

    def set_filter(self, status):
        self.status_filter = status
        self.filter_buttons[status].setChecked(True)
        self.render(self.jobs)

    def set_running(self, running):
        self.running = running
        self.run_button.setVisible(not running)
        self.run_button.setEnabled(not running and self.pending_count > 0)
        self.stop_button.setVisible(running)
        self.stop_button.setEnabled(running)

    def render(self, jobs):
        self.jobs = jobs
        counts = Counter(job['status'] for job in jobs)
        self.pending_count = counts['pending']
        self.set_running(self.running)
        self.expanded.intersection_update(job['id'] for job in jobs)
        for item in (self.progress, self.progress_label):
            item.hide()
            item.setParent(self)
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        if self.status_filter is None:
            shown = [job for job in jobs if job['status'] in QUEUE_ORDER]
            shown.sort(key=lambda job: (QUEUE_ORDER[job['status']], job['id']))
        else:
            shown = [job for job in jobs if job['status'] == self.status_filter]
            if self.status_filter == 'completed':
                shown.sort(key=lambda job: (job['completed_at'] or job['created_at'], job['id']), reverse=True)
        if not shown:
            messages = {
                None: ('صف دانلود خالی است. موارد انجام‌شده در بخش «کامل‌شده» هستند.'
                       if counts['completed'] else 'صف دانلود خالی است.'),
                'pending': 'ویدئویی در انتظار دانلود نیست.',
                'failed': 'دانلود ناموفقی وجود ندارد.',
                'completed': 'هنوز دانلودی کامل نشده است.',
            }
            empty = label(messages[self.status_filter], 'hint')
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setWordWrap(True)
            empty.setMinimumHeight(105)
            self.rows_layout.addWidget(empty)
        for job in shown:
            self.rows_layout.addWidget(self.build_row(job))
        self.rows_layout.addStretch()
        return counts

    def build_row(self, job):
        row = QFrame()
        row.setObjectName('queueRow')
        column = QVBoxLayout(row)
        column.setContentsMargins(0, 14, 0, 14)
        column.setSpacing(8)
        top = QHBoxLayout()
        top.setAlignment(Qt.AlignmentFlag.AlignTop)
        top.setSpacing(12)
        tile = label('▤' if job['source'] else '▶', 'tile')
        tile.setFixedSize(58, 42)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(tile)

        info = QVBoxLayout()
        title = label(job['title'], 'title')
        title.setWordWrap(True)
        title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info.addWidget(title)
        status = job['status']
        quality = f"\u2066{job['height']}p\u2069" if job['height'] else 'خودکار'
        meta = label(
            f"{job['source'] or 'یک ویدئو'}  ·  {quality}  ·  {STATUS_LABELS[status]}",
            'error' if status == 'failed' else 'hint',
        )
        meta.setWordWrap(True)
        info.addWidget(meta)
        if status == 'downloading':
            info.addWidget(self.progress)
            info.addWidget(self.progress_label)
            self.progress.show()
            self.progress_label.show()
        top.addLayout(info, 1)
        if status == 'failed':
            retry = button('تلاش دوباره')
            retry.clicked.connect(lambda: self.retry.emit(job['id']))
            top.addWidget(retry)
        if status == 'completed' and job['output_file']:
            folder = button('پوشه', 'details')
            folder.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon))
            folder.setAccessibleName('بازکردن پوشهٔ ویدئو')
            folder.clicked.connect(lambda: self.open_folder.emit(str(Path(job['output_file']).parent)))
            top.addWidget(folder)
        details_button = button('جزئیات', 'details')
        details_button.setCheckable(True)
        top.addWidget(details_button)
        column.addLayout(top)

        details = QWidget()
        detail_layout = QVBoxLayout(details)
        detail_layout.setContentsMargins(12, 4, 0, 0)
        if job['error']:
            error = label(job['error'], 'error')
            error.setWordWrap(True)
            detail_layout.addWidget(error)
        preferences = SubtitleOptions.from_job(job)
        if requested := preferences.languages:
            languages = '، '.join(f'\u2066{code}\u2069' for code in requested)
            subtitle_text = f'زبان‌های زیرنویس: {languages}'
            if status == 'completed':
                files = set(json.loads(job['subtitle_files']))
                subtitle_text += f' · {len(files)} از {len(requested)} دریافت شد.'
                if job['output_file']:
                    missing = [code for code in requested if str(preferences.path_for(job['output_file'], code)) not in files]
                    if missing:
                        missing_codes = '، '.join(f'\u2066{code}\u2069' for code in missing)
                        subtitle_text += f' دریافت‌نشده: {missing_codes}'
            subtitle_summary = label(subtitle_text, 'hint')
            subtitle_summary.setWordWrap(True)
            detail_layout.addWidget(subtitle_summary)
        path = label(job['output_file'] or job['destination'], 'hint')
        path.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        path.setAlignment(Qt.AlignmentFlag.AlignRight)
        path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        path.setWordWrap(True)
        detail_layout.addWidget(path)
        if status != 'downloading':
            remove = button('حذف از سابقه' if status == 'completed' else 'حذف از صف', 'details')
            remove.clicked.connect(lambda: self.remove.emit(job['id']))
            detail_layout.addWidget(remove, 0, Qt.AlignmentFlag.AlignRight)
        column.addWidget(details)
        details_button.setChecked(job['id'] in self.expanded)
        details.setVisible(details_button.isChecked())

        def toggle(visible):
            details.setVisible(visible)
            if visible:
                self.expanded.add(job['id'])
            else:
                self.expanded.discard(job['id'])

        details_button.toggled.connect(toggle)
        return row
