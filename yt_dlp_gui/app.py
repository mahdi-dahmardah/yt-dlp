import codecs
import json
import os
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QProcess, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

from .formats import video_format


class DownloadWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('دانلود ویدئو')
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.resize(680, 380)
        self.output_file = None
        self.last_error = ''
        self._buffers = {'stdout': '', 'stderr': ''}
        self._decoders = {key: codecs.getincrementaldecoder('utf-8')(errors='replace') for key in self._buffers}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)
        heading = QLabel('دانلود ویدئو')
        heading.setStyleSheet('font-size: 24px; font-weight: bold')
        layout.addWidget(heading)
        layout.addWidget(QLabel('لینک ویدئو را وارد کنید و محل ذخیره را انتخاب کنید.'))
        self.url = QLineEdit()
        self.url.setPlaceholderText('https://www.youtube.com/watch?v=…')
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

        self.start_button = QPushButton('شروع دانلود')
        self.start_button.setMinimumHeight(42)
        self.start_button.clicked.connect(self.start_download)
        self.url.returnPressed.connect(self.start_download)
        layout.addWidget(self.start_button)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.status = QLabel('آمادهٔ دانلود')
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.open_folder = QPushButton('بازکردن پوشهٔ دانلود')
        self.open_folder.setEnabled(False)
        self.open_folder.clicked.connect(self.show_download_folder)
        layout.addWidget(self.open_folder)

        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(lambda: self.read_output('stdout'))
        self.process.readyReadStandardError.connect(lambda: self.read_output('stderr'))
        self.process.finished.connect(self.download_finished)
        self.process.errorOccurred.connect(self.process_error)

    @property
    def busy(self):
        return self.process.state() != QProcess.ProcessState.NotRunning

    def select_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'محل ذخیرهٔ ویدئو', self.folder.text())
        if folder:
            self.folder.setText(folder)

    def set_busy(self, busy):
        self.start_button.setEnabled(not busy)
        self.choose_folder.setEnabled(not busy)
        self.url.setEnabled(not busy)
        self.quality.setEnabled(not busy)

    def start_download(self):
        if self.busy:
            return
        url = self.url.text().strip()
        try:
            parsed = urlsplit(url)
            valid = parsed.scheme in ('http', 'https') and bool(parsed.hostname)
        except ValueError:
            valid = False
        if not valid:
            self.status.setText('لطفاً یک لینک معتبر با http یا https وارد کنید.')
            return
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
            self.status.setText('برای دانلود و ترکیب صدا و تصویر، FFmpeg باید نصب باشد.')
            return
        destination = Path(self.folder.text())
        try:
            destination.mkdir(parents=True, exist_ok=True)
            if not destination.is_dir() or not os.access(destination, os.W_OK):
                raise OSError('Destination is not writable')
        except OSError:
            self.status.setText('پوشهٔ انتخاب‌شده قابل نوشتن نیست؛ پوشهٔ دیگری انتخاب کنید.')
            return

        self.output_file = None
        self.last_error = ''
        self._buffers = {'stdout': '', 'stderr': ''}
        self._decoders = {key: codecs.getincrementaldecoder('utf-8')(errors='replace') for key in self._buffers}
        self.open_folder.setEnabled(False)
        self.progress.setRange(0, 0)
        self.status.setText('در حال دریافت اطلاعات ویدئو…')
        args = [
            '-m', 'yt_dlp', '--ignore-config', '--no-playlist', '--newline', '--progress',
            '--no-simulate', '--socket-timeout', '20', '--retries', '2',
            '--format', video_format(self.quality.currentData()),
            '--extractor-retries', '2', '--progress-delta', '0.2',
            '--progress-template', 'download:GUI_PROGRESS %(progress)j',
            '--print', 'before_dl:GUI_TITLE %(title)j',
            '--print', 'after_move:GUI_FILE %(filepath)j',
            '--paths', str(destination), '--output', '%(title).150B [%(id)s] [%(height)sp].%(ext)s',
        ]
        if shutil.which('node'):
            args += ['--js-runtimes', 'node']
        args += ['--', url]
        self.set_busy(True)
        self.process.start(sys.executable, args)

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
        self.set_busy(False)
        self.progress.setRange(0, 100)
        if exit_code == 0 and self.output_file and self.output_file.is_file():
            self.progress.setValue(100)
            self.status.setText(f'دانلود کامل شد: {self.output_file.name}')
            self.open_folder.setEnabled(True)
        else:
            self.progress.setValue(0)
            detail = self.last_error or 'اتصال اینترنت و لینک را بررسی و دوباره تلاش کنید.'
            self.status.setText(f'دانلود انجام نشد.\n{detail}')

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.set_busy(False)
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.status.setText('اجرای موتور دانلود ممکن نشد. نصب برنامه را بررسی کنید.')

    def show_download_folder(self):
        folder = self.output_file.parent if self.output_file else Path(self.folder.text())
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def closeEvent(self, event):
        if self.busy:
            self.status.setText('دانلود در جریان است؛ پس از پایان آن پنجره را ببندید.')
            event.ignore()
        else:
            event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName('دانلود ویدئو')
    window = DownloadWindow()
    window.show()
    return app.exec()
