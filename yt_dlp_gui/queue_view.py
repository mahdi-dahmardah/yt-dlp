import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QBoxLayout, QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QStyle,
    QVBoxLayout, QWidget,
)

from .queue_thumbnails import QueueThumbnails, job_thumbnail
from .queue import RETRY_DELAYS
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
    start_item = Signal(int)
    stop_item = Signal()
    retry = Signal(int)
    remove = Signal(int)
    clear_completed = Signal()
    open_folder = Signal(str)
    open_file = Signal(str)
    open_link = Signal(str)
    copy_link = Signal(str)

    def __init__(self, progress, progress_label):
        super().__init__()
        self.jobs = []
        self.status_filter = None
        self.running = False
        self.pending_count = 0
        self.progress = progress
        self.progress_label = progress_label
        self.item_starts = []
        self.item_stops = []
        self.cards = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(11)
        tools = QHBoxLayout()
        group = QFrame()
        group.setObjectName('queueFilters')
        filter_layout = QHBoxLayout(group)
        filter_layout.setContentsMargins(4, 4, 4, 4)
        filter_layout.setSpacing(3)
        self.filters = QButtonGroup(self)
        self.filter_buttons = {}
        for status, text in ((None, 'صف دانلود'), ('pending', 'در انتظار'), ('failed', 'ناموفق'), ('completed', 'کامل‌شده')):
            control = button(text, 'filter')
            control.setCheckable(True)
            control.setChecked(status is None)
            control.clicked.connect(lambda checked, value=status: self.set_filter(value))
            self.filters.addButton(control)
            self.filter_buttons[status] = control
            filter_layout.addWidget(control)
        tools.addWidget(group)
        tools.addStretch()
        self.clear_completed_button = button('حذف همهٔ کامل‌شده‌ها', 'queueRemove')
        self.clear_completed_button.setToolTip('حذف سابقهٔ دانلودهای کامل‌شده؛ فایل‌ها باقی می‌مانند')
        self.clear_completed_button.clicked.connect(self.clear_completed.emit)
        tools.addWidget(self.clear_completed_button)
        self.run_button = button('شروع / ادامهٔ صف', 'primary')
        self.stop_button = button('توقف صف', 'queueStop')
        self.stop_button.hide()
        layout.addLayout(tools)

        self.scroll = QScrollArea()
        self.scroll.setObjectName('queueScroll')
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.rows = QWidget()
        self.rows.setObjectName('queueRows')
        self.rows_layout = QVBoxLayout(self.rows)
        self.rows_layout.setContentsMargins(0, 1, 2, 2)
        self.rows_layout.setSpacing(8)
        self.scroll.setWidget(self.rows)
        layout.addWidget(self.scroll, 1)
        self.thumbnail_widgets = []
        self.thumbnails = QueueThumbnails(self)
        self.thumbnails.loaded.connect(self.thumbnail_loaded)
        self.thumbnail_timer = QTimer(self)
        self.thumbnail_timer.setSingleShot(True)
        self.thumbnail_timer.timeout.connect(self.request_visible_thumbnails)
        self.scroll.viewport().installEventFilter(self)
        self.scroll.verticalScrollBar().valueChanged.connect(self.schedule_thumbnails)

    def eventFilter(self, watched, event):
        if watched is self.scroll.viewport() and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            for card in self.cards:
                card.set_compact(watched.width() < 610)
            self.schedule_thumbnails()
        return super().eventFilter(watched, event)

    def schedule_thumbnails(self, *_):
        self.thumbnail_timer.start(0)

    def request_visible_thumbnails(self):
        viewport = self.scroll.viewport()
        visible = [url for widget, url in self.thumbnail_widgets
                   if widget.isVisible() and self.thumbnail_rect(widget).intersects(viewport.rect())]
        self.thumbnails.request_visible(visible)

    def thumbnail_rect(self, widget):
        viewport = self.scroll.viewport()
        rect = widget.rect()
        rect.moveTopLeft(widget.mapTo(viewport, rect.topLeft()))
        return rect

    def thumbnail_loaded(self, url, pixmap):
        for widget, source in self.thumbnail_widgets:
            if source == url:
                self.show_thumbnail(widget, pixmap)

    @staticmethod
    def show_thumbnail(widget, pixmap):
        size = widget.size()
        image = pixmap.scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        preview = QPixmap(size)
        preview.fill(Qt.GlobalColor.transparent)
        with QPainter(preview) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            clip = QPainterPath()
            clip.addRoundedRect(0, 0, size.width(), size.height(), 8, 8)
            painter.setClipPath(clip)
            painter.drawPixmap((size.width() - image.width()) // 2, (size.height() - image.height()) // 2, image)
        widget.setPixmap(preview)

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
        for control in self.item_starts:
            control.setEnabled(not running)
        for control in self.item_stops:
            control.setEnabled(running)

    def render(self, jobs):
        self.jobs = jobs
        counts = Counter(job['status'] for job in jobs)
        self.clear_completed_button.setVisible(self.status_filter == 'completed')
        self.clear_completed_button.setEnabled(counts['completed'] > 0)
        self.pending_count = counts['pending']
        self.item_starts.clear()
        self.item_stops.clear()
        self.cards.clear()
        self.thumbnail_widgets.clear()
        self.set_running(self.running)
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
            card = self.build_row(job)
            card.set_compact(self.scroll.viewport().width() < 610)
            self.cards.append(card)
            self.rows_layout.addWidget(card)
        self.rows_layout.addStretch()
        self.schedule_thumbnails()
        return counts

    def build_row(self, job):
        row = QueueCard()
        row.setProperty('state', job['status'])
        top = QHBoxLayout()
        top.setSpacing(12)
        tile = label('▶', 'queueThumbnail')
        tile.setFixedSize(104, 58)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(tile, 0, Qt.AlignmentFlag.AlignTop)
        if url := job_thumbnail(job):
            pixmap = self.thumbnails.cached(url)
            if not pixmap.isNull():
                self.show_thumbnail(tile, pixmap)
            else:
                self.thumbnail_widgets.append((tile, url))

        info = QVBoxLayout()
        info.setSpacing(4)
        title = label(job['title'], 'title')
        title.setWordWrap(True)
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter)
        title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        title.setToolTip(job['title'])
        info.addWidget(title)
        status = job['status']
        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)
        state = label(STATUS_LABELS[status], 'queueState')
        state.setProperty('state', status)
        meta_row.addWidget(state)
        quality = f"\u2066{job['height']}p\u2069" if job['height'] else 'خودکار'
        meta = label(f"{job['source'] or 'یک ویدئو'}  ·  {quality}", 'hint')
        meta.setWordWrap(True)
        meta.setToolTip(job['output_file'] or job['destination'])
        meta_row.addWidget(meta, 1)
        info.addLayout(meta_row)
        if status == 'downloading':
            info.addWidget(self.progress)
            info.addWidget(self.progress_label)
            self.progress.show()
            self.progress_label.show()
        if job['error']:
            error = label(job['error'], 'error')
            error.setWordWrap(True)
            error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            info.addWidget(error)
        if status == 'failed' and job.get('retry_count'):
            if job.get('retry_at'):
                next_retry = datetime.fromtimestamp(job['retry_at'], ZoneInfo('Asia/Kabul'))
                text = (f"تلاش خودکار {job['retry_count']} از {len(RETRY_DELAYS)} · "
                        f'از \u2066{next_retry:%Y-%m-%d %H:%M}\u2069 در بازهٔ شبانه')
            else:
                text = 'تلاش‌های خودکار پایان یافت. برای ادامه، «تلاش دوباره» را بزنید.'
            retry_status = label(text, 'hint')
            retry_status.setWordWrap(True)
            info.addWidget(retry_status)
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
            info.addWidget(subtitle_summary)
        top.addLayout(info, 1)
        row.parts.addLayout(top, 1)
        row.parts.addLayout(self.row_actions(job))
        return row

    def row_actions(self, job):
        actions = QHBoxLayout()
        actions.setAlignment(Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter)
        actions.setSpacing(5)

        def add(text, target, value=None, role='queueSecondary', hint=''):
            control = button(text, role)
            if hint:
                control.setToolTip(hint)
                control.setAccessibleName(hint)
            control.clicked.connect(lambda: target() if value is None else target(value))
            actions.addWidget(control)
            return control

        status = job['status']
        if status == 'pending':
            start = add('دانلود', self.start_item.emit, job['id'], 'queueAction', 'دانلود همین ویدئو')
            start.setEnabled(not self.running)
            self.item_starts.append(start)
        elif status == 'failed':
            add('تلاش دوباره', self.retry.emit, job['id'], 'queueAction', 'برگرداندن همین ویدئو به صف انتظار')
        elif status == 'downloading':
            stop = add('توقف', self.stop_item.emit, role='queueStop', hint='توقف اجرای صف')
            stop.setEnabled(self.running)
            self.item_stops.append(stop)
        elif job['output_file']:
            add('بازکردن', self.open_file.emit, job['output_file'], 'queueAction', 'بازکردن فایل ویدئو')
            add('پوشه', self.open_folder.emit, str(Path(job['output_file']).parent), hint='بازکردن پوشهٔ ویدئو')

        add('لینک', self.open_link.emit, job['url'], hint='بازکردن لینک ویدئو در مرورگر')
        add('کپی لینک', self.copy_link.emit, job['url'])
        if status != 'downloading':
            hint = 'حذف از سابقه' if status == 'completed' else 'حذف از صف'
            remove = add('حذف', self.remove.emit, job['id'], 'queueRemove', hint)
            remove.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TrashIcon))
        return actions


class QueueCard(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName('queueRow')
        self.parts = QBoxLayout(QBoxLayout.Direction.TopToBottom, self)
        self.parts.setContentsMargins(12, 11, 12, 11)
        self.parts.setSpacing(10)

    def set_compact(self, compact):
        direction = QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight
        if self.parts.direction() != direction:
            self.parts.setDirection(direction)
            self.updateGeometry()
