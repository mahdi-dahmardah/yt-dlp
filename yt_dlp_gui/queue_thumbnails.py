"""Load small queue thumbnails without blocking the download view."""

import re
from collections import OrderedDict
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import QBuffer, QIODevice, QObject, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest


MAX_IMAGE_BYTES = 512 * 1024
VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')


def job_thumbnail(job):
    if job.get('thumbnail'):
        return job['thumbnail']
    page = urlsplit(job['url'])
    if page.hostname == 'www.youtube.com' and page.path == '/watch':
        video_id = parse_qs(page.query).get('v', [''])[0]
        if VIDEO_ID.fullmatch(video_id):
            return f'https://i.ytimg.com/vi/{video_id}/mqdefault.jpg'
    return ''


class QueueThumbnails(QObject):
    loaded = Signal(str, QPixmap)

    def __init__(self, parent):
        super().__init__(parent)
        self.network = QNetworkAccessManager(self)
        self.visible = []
        self.cache = OrderedDict()
        self.pending = {}

    def cached(self, url):
        if url in self.cache:
            self.cache.move_to_end(url)
        return self.cache.get(url, QPixmap())

    def request_visible(self, urls):
        self.visible = list(dict.fromkeys(urls))
        self._load_visible()

    def _load_visible(self):
        for url in self.visible:
            if len(self.pending) >= 4:
                return
            if url in self.cache or url in self.pending:
                continue
            request = QNetworkRequest(QUrl(url))
            request.setTransferTimeout(8000)
            reply = self.network.get(request)
            reply.setReadBufferSize(MAX_IMAGE_BYTES + 1)
            self.pending[url] = reply
            reply.readyRead.connect(lambda item=reply: self._check_size(item))
            reply.finished.connect(lambda key=url: self._finish(key))

    def _check_size(self, reply):
        if reply.bytesAvailable() > MAX_IMAGE_BYTES:
            reply.abort()

    def _finish(self, url):
        reply = self.pending.pop(url)
        pixmap = QPixmap()
        if reply.error() == QNetworkReply.NetworkError.NoError and reply.bytesAvailable() <= MAX_IMAGE_BYTES:
            buffer = QBuffer()
            buffer.setData(reply.readAll())
            buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            reader = QImageReader(buffer)
            size = reader.size()
            if size.isValid() and 0 < size.width() <= 4096 and 0 < size.height() <= 4096:
                reader.setScaledSize(size.scaled(QSize(320, 320), Qt.AspectRatioMode.KeepAspectRatio))
                pixmap = QPixmap.fromImage(reader.read())
        reply.deleteLater()
        self.cache[url] = pixmap
        if len(self.cache) > 128:
            self.cache.popitem(last=False)
        if not pixmap.isNull():
            self.loaded.emit(url, pixmap)
        self._load_visible()
