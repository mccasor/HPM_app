"""Fornitore di miniature asincrono: foto via Pillow in un pool di thread (prima le richieste
più recenti, cioè quelle visibili), video via QtMultimedia un fotogramma alla volta."""
from __future__ import annotations

import os
import threading
from collections import OrderedDict

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QImage, QPixmap

from ..core import thumbs
from ..core.media import is_video

_MAX_PENDING = 400
_MEM_BYTES = 200 * 1024 * 1024  # tetto della cache in memoria (una miniatura 360×270 pesa ~390 KB)


def _pixmap_bytes(pm: QPixmap) -> int:
    return pm.width() * pm.height() * max(1, pm.depth()) // 8


class _Relay(QObject):
    done = Signal(str, str)  # percorso originale, percorso miniatura ("" se fallita)


class _Worker(QRunnable):
    def __init__(self, provider: "ThumbnailProvider"):
        super().__init__()
        self.p = provider

    def run(self):
        while True:
            with self.p._lock:
                if not self.p._stack:
                    self.p._workers -= 1
                    return
                path, mtime = self.p._stack.pop()
            out = thumbs.make_thumbnail(path, self.p.cache_dir, mtime)
            self.p._relay.done.emit(path, out or "")


class ThumbnailProvider(QObject):
    ready = Signal(str)

    def __init__(self, cache_dir: str, parent=None):
        super().__init__(parent)
        self.cache_dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        self._mem: OrderedDict[str, QPixmap] = OrderedDict()
        self._mem_bytes = 0
        # miniature non riuscite, con la data di modifica del file di allora: se il file cambia
        # (es. era ancora in copia) si riprova
        self._failed: dict[str, float | None] = {}
        self._queued: set[str] = set()
        self._stack: list[tuple[str, float]] = []
        self._lock = threading.Lock()
        self._workers = 0
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(2, QThreadPool.globalInstance().maxThreadCount() - 1))
        self._relay = _Relay()
        self._relay.done.connect(self._on_done)
        self._video = _VideoGrabber(self)

    def get(self, path: str, mtime: float | None = None) -> QPixmap | None:
        pm = self._mem.get(path)
        if pm is not None:
            self._mem.move_to_end(path)
            return pm
        if path in self._queued:
            if not is_video(path):
                self._bump(path)
            return None
        if path in self._failed:
            if mtime is None or mtime == self._failed[path]:
                return None
            del self._failed[path]  # il file è cambiato: si riprova
        if mtime is None:
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                self._failed[path] = None
                return None
        cached = thumbs.cache_path(self.cache_dir, path, mtime)
        if os.path.exists(cached):
            pm = QPixmap(cached)
            if not pm.isNull():
                self._remember(path, pm)
                return pm
        self._queued.add(path)
        if is_video(path):
            self._video.enqueue(path, cached)
        else:
            self._push(path, mtime)
        return None

    def invalidate(self, path: str):
        """Il file è cambiato (es. ruotato): la miniatura va rifatta."""
        self._forget(path)
        self._failed.pop(path, None)

    def discard(self, path: str, mtime: float):
        """Il file non deve lasciare tracce (es. reso privato): miniatura via dalla memoria e dal
        disco. `mtime` è la data di modifica con cui era stata creata."""
        self.invalidate(path)
        try:
            os.remove(thumbs.cache_path(self.cache_dir, path, mtime))
        except OSError:
            pass

    def retry_failed(self):
        """Alla rilettura della libreria si riprovano tutte le miniature non riuscite."""
        self._failed.clear()

    def is_failed(self, path: str) -> bool:
        return path in self._failed

    def _push(self, path: str, mtime: float):
        with self._lock:
            self._stack.append((path, mtime))
            if len(self._stack) > _MAX_PENDING:  # le più vecchie non sono più a schermo
                for old, _ in self._stack[: len(self._stack) - _MAX_PENDING]:
                    self._queued.discard(old)
                del self._stack[: len(self._stack) - _MAX_PENDING]
            spawn = self._workers < self._pool.maxThreadCount()
            if spawn:
                self._workers += 1
        if spawn:
            self._pool.start(_Worker(self))

    def _bump(self, path: str):
        with self._lock:
            for i in range(len(self._stack) - 1, -1, -1):
                if self._stack[i][0] == path:
                    self._stack.append(self._stack.pop(i))
                    break

    def _forget(self, path: str):
        pm = self._mem.pop(path, None)
        if pm is not None:
            self._mem_bytes -= _pixmap_bytes(pm)

    def _remember(self, path: str, pm: QPixmap):
        self._forget(path)
        self._mem[path] = pm
        self._mem_bytes += _pixmap_bytes(pm)
        while self._mem_bytes > _MEM_BYTES and len(self._mem) > 1:
            _, old = self._mem.popitem(last=False)  # la meno usata di recente
            self._mem_bytes -= _pixmap_bytes(old)

    def memory_bytes(self) -> int:
        return self._mem_bytes

    def _on_done(self, path: str, out: str):
        self._queued.discard(path)
        pm = QPixmap(out) if out else QPixmap()
        if pm.isNull():
            try:
                self._failed[path] = os.path.getmtime(path)
            except OSError:
                self._failed[path] = None
        else:
            self._remember(path, pm)
        self.ready.emit(path)

    def clear_pending(self):
        with self._lock:
            for p, _ in self._stack:
                self._queued.discard(p)
            self._stack.clear()


class _VideoGrabber(QObject):
    """Estrae un fotogramma dai video con QMediaPlayer (in sequenza, nel thread principale)."""

    TIMEOUT_MS = 5000

    def __init__(self, provider: ThumbnailProvider):
        super().__init__(provider)
        self.provider = provider
        self.queue: list[tuple[str, str]] = []
        self.current: tuple[str, str] | None = None
        self.player = None
        self.timer = QTimer(self, singleShot=True, interval=self.TIMEOUT_MS)
        self.timer.timeout.connect(lambda: self._finish(None))

    def _ensure_player(self) -> bool:
        if self.player is not None:
            return True
        try:
            from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
        except Exception:
            return False
        self.player = QMediaPlayer(self)
        self.sink = QVideoSink(self)
        self.player.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self._on_frame)
        self.player.mediaStatusChanged.connect(self._on_status)
        self.player.errorOccurred.connect(lambda *_: self._finish(None))
        self._seeked = False
        return True

    def enqueue(self, path: str, out: str):
        self.queue.append((path, out))
        if self.current is None:
            QTimer.singleShot(0, self._next)

    def _next(self):
        if self.current is not None or not self.queue:
            return
        if not self._ensure_player():
            for p, _ in self.queue:
                self.provider._on_done(p, "")
            self.queue.clear()
            return
        self.current = self.queue.pop()  # prima le richieste più recenti
        self._seeked = False
        self.timer.start()
        self.player.setSource(QUrl.fromLocalFile(self.current[0]))
        self.player.play()

    def _on_status(self, status):
        from PySide6.QtMultimedia import QMediaPlayer
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia) \
                and not self._seeked and self.current:
            self._seeked = True
            dur = self.player.duration()
            if dur > 3000:
                self.player.setPosition(min(1500, dur // 4))
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._finish(None)

    def _on_frame(self, frame):
        if self.current is None or not frame.isValid():
            return
        if self.player.duration() > 3000 and self.player.position() < 500:
            return  # aspettiamo il fotogramma dopo il salto (il primo è spesso nero)
        img = frame.toImage()
        if img.isNull():
            return
        self._finish(img)

    def _finish(self, img: QImage | None):
        if self.current is None:
            return
        path, out = self.current
        self.current = None
        self.timer.stop()
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
        result = ""
        if img is not None:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            from PySide6.QtCore import Qt
            img = img.scaled(thumbs.THUMB_SIZE, thumbs.THUMB_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
            if img.save(out, "JPG", 85):
                result = out
        self.provider._on_done(path, result)
        QTimer.singleShot(0, self._next)
