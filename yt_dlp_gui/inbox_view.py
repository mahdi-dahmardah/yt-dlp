"""Qt settings for receiving links sent from a browser."""

import os
import sqlite3
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from .formats import QUALITY_HEIGHTS
from .inbox import InboxSettings, load_settings, save_settings, settings_path
from .queue_view import button, label


class InboxView(QWidget):
    def __init__(self, store, service_installer):
        super().__init__()
        self.store = store
        self.service_installer = service_installer
        try:
            settings = load_settings(store.path)
        except (OSError, ValueError, TypeError):
            settings = None
        self.connected = settings is not None
        self.endpoint = settings.endpoint if settings else None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(23, 20, 23, 17)
        layout.setSpacing(14)
        layout.addWidget(label('صف آنلاین', 'heading'))
        note = label('لینک‌های فرستاده‌شده از مرورگر وارد صف دانلود می‌شوند. '
                     'وقتی زمان‌بندی خاموش است، می‌توانید صف را دستی شروع کنید.', 'hint')
        note.setWordWrap(True)
        layout.addWidget(note)

        panel = QFrame()
        panel.setObjectName('scheduleCard')
        placement = QVBoxLayout(panel)
        placement.setContentsMargins(18, 18, 18, 18)
        placement.setSpacing(14)
        form = QFormLayout()
        self.address = QLineEdit(settings.endpoint.removesuffix('/api/inbox') if settings else '')
        self.address.setPlaceholderText('https://example.vercel.app')
        self.token = QLineEdit(settings.token if settings else '')
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.folder = QLineEdit(settings.destination if settings else str(Path.home() / 'Downloads'))
        for field in (self.address, self.token, self.folder):
            field.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.quality = QComboBox()
        self.quality.addItem('بهترین کیفیت موجود', None)
        for height in QUALITY_HEIGHTS:
            self.quality.addItem(f'حداکثر \u2066{height}p\u2069', height)
        if settings:
            self.quality.setCurrentIndex(max(0, self.quality.findData(settings.height)))
        folder_row = QHBoxLayout()
        browse = button('انتخاب پوشه')
        browse.clicked.connect(self.choose_folder)
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(browse)
        form.addRow('آدرس پروژهٔ ورسل', self.address)
        form.addRow('کلید دریافت (INBOX_SYNC_TOKEN)', self.token)
        folder_caption = label('پوشهٔ ذخیره')
        folder_caption.setBuddy(self.folder)
        form.addRow(folder_caption, folder_row)
        form.addRow('کیفیت ویدئو', self.quality)
        placement.addLayout(form)

        self.connection_status = label(role='accent')
        self.connection_status.setWordWrap(True)
        self.playlist_status = label(role='hint')
        self.playlist_status.setWordWrap(True)
        self.feedback = label(role='hint')
        self.feedback.setWordWrap(True)
        placement.addWidget(self.connection_status)
        placement.addWidget(self.playlist_status)
        placement.addWidget(self.feedback)
        actions = QHBoxLayout()
        self.save = button('ذخیره و فعال‌سازی', 'primary')
        self.save.clicked.connect(self.activate)
        self.disconnect = button('قطع اتصال')
        self.disconnect.clicked.connect(self.deactivate)
        actions.addWidget(self.save)
        actions.addWidget(self.disconnect)
        actions.addStretch()
        placement.addLayout(actions)
        layout.addWidget(panel)
        layout.addStretch()
        self.refresh()

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'محل ذخیرهٔ ویدئو', self.folder.text())
        if folder:
            self.folder.setText(folder)

    def activate(self):
        try:
            settings = InboxSettings(self.address.text(), self.token.text().strip(),
                                     self.folder.text().strip(), self.quality.currentData())
        except ValueError:
            self.feedback.setText('آدرس عمومی ورسل، کلید دریافت و پوشهٔ ذخیره را بررسی کنید.')
            return
        try:
            destination = Path(settings.destination)
            destination.mkdir(parents=True, exist_ok=True)
            if not os.access(destination, os.W_OK):
                raise OSError('Destination is not writable')
        except OSError:
            self.feedback.setText('پوشهٔ انتخاب‌شده قابل نوشتن نیست. پوشهٔ دیگری انتخاب کنید.')
            return

        try:
            if self.service_installer:
                self.service_installer(self.store.path)
        except (OSError, subprocess.SubprocessError):
            self.feedback.setText('راه‌اندازی سرویس پس‌زمینه ممکن نشد.')
            return
        try:
            self.store.save_inbox_status('')
            save_settings(self.store.path, settings)
        except (OSError, sqlite3.Error):
            self.feedback.setText('ذخیرهٔ تنظیمات ممکن نشد.')
            return
        self.connected = True
        self.endpoint = settings.endpoint
        self.feedback.clear()
        self.refresh()

    def deactivate(self):
        try:
            settings_path(self.store.path).unlink(missing_ok=True)
        except OSError:
            self.feedback.setText('قطع اتصال ممکن نشد.')
            return
        self.connected = False
        self.endpoint = None
        self.token.clear()
        self.feedback.clear()
        self.refresh()

    def refresh(self):
        messages = {
            'ok': 'ارتباط برقرار است. صف آنلاین هر دقیقه بررسی می‌شود.',
            'unauthorized': 'کلید دریافت پذیرفته نشد. کلید را بررسی کنید.',
            'error': 'دریافت ممکن نشد. سرویس دوباره تلاش می‌کند.',
        }
        status = (messages.get(self.store.inbox_status(), 'در انتظار نخستین بررسی صف آنلاین…')
                  if self.connected else 'صف آنلاین غیرفعال است.')
        self.connection_status.setText(status)
        self.disconnect.setEnabled(self.connected)
        rows = self.store.recent_inbox_playlists(self.endpoint) if self.connected else []
        summaries = []
        for row in rows:
            name = row['title'] or row['url'].split('list=', 1)[-1][:128].split('&', 1)[0]
            if row['state'] == 'completed':
                summary = f"{row['added']} ویدئو اضافه شد، {row['duplicates']} مورد از قبل موجود بود."
                if row['partial']:
                    summary += ' بخشی از فهرست در دسترس نبود.'
            elif row['state'] == 'failed':
                summary = 'بررسی ناموفق بود. می‌توانید پلی‌لیست را دوباره بفرستید.'
            elif row['attempts']:
                summary = 'در انتظار تلاش دوباره برای بررسی فهرست.'
            else:
                summary = 'در انتظار بررسی فهرست.'
            summaries.append(f'پلی‌لیست \u2068{name}\u2069 — {summary}')
        self.playlist_status.setText('\n'.join(summaries))
        self.playlist_status.setVisible(bool(summaries))
