"""Visualizzatore a tutto schermo: frecce per scorrere, rotellina per lo zoom, video riproducibili."""
from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton, QSlider, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..core.library import Entry
from ..core.media import MONTH_NAMES


def pil_to_qimage(img) -> QImage:
    img = img.convert("RGBA")
    data = img.tobytes("raw", "RGBA")
    return QImage(data, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888).copy()


def load_full_image(path: str, max_side: int = 6000) -> QImage:
    from PIL import Image, ImageOps
    from ..core import media  # noqa: F401 - registra il supporto HEIC
    with Image.open(path) as img:
        img.draft("RGB", (max_side, max_side))
        img = ImageOps.exif_transpose(img)
        if max(img.size) > max_side:
            img.thumbnail((max_side, max_side), Image.LANCZOS)
        return pil_to_qimage(img)


def reveal_in_file_manager(path: str):
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


def open_with_default_app(path: str):
    QDesktopServices.openUrl(QUrl.fromLocalFile(path))


def format_date(dt) -> str:
    return f"{dt.day} {MONTH_NAMES[dt.month].lower()} {dt.year}, {dt:%H:%M}"


class _Loader(QObject):
    loaded = Signal(str, QImage)


class _LoadJob(QRunnable):
    def __init__(self, path: str, relay: _Loader):
        super().__init__()
        self.path, self.relay = path, relay

    def run(self):
        try:
            img = load_full_image(self.path)
        except Exception:
            img = QImage()
        self.relay.loaded.emit(self.path, img)


class ImageCanvas(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = QImage()
        self.zoom = 1.0   # 1 = adatta alla finestra
        self.offset = QPointF()
        self._drag = None
        self.message = ""
        self.setMouseTracking(True)

    def set_image(self, img: QImage, message: str = ""):
        self.image = img
        self.message = message
        self.reset()

    def reset(self):
        self.zoom = 1.0
        self.offset = QPointF()
        self.update()

    def _fit_scale(self) -> float:
        if self.image.isNull():
            return 1.0
        return min(self.width() / self.image.width(), self.height() / self.image.height(), 1.0)

    def _target(self) -> QRectF:
        s = self._fit_scale() * self.zoom
        w, h = self.image.width() * s, self.image.height() * s
        return QRectF(self.width() / 2 - w / 2 + self.offset.x(),
                      self.height() / 2 - h / 2 + self.offset.y(), w, h)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(12, 12, 14))
        if self.image.isNull():
            p.setPen(QColor(160, 160, 170))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)
            return
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(self._target(), self.image)

    def wheelEvent(self, e):
        if self.image.isNull():
            return
        old = self._target()
        factor = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
        self.zoom = max(1.0, min(12.0, self.zoom * factor))
        if self.zoom == 1.0:
            self.offset = QPointF()
        else:  # zoom attorno al cursore
            pos = e.position()
            rel = QPointF((pos.x() - old.x()) / old.width(), (pos.y() - old.y()) / old.height())
            new = self._target()
            self.offset += QPointF(pos.x() - (new.x() + rel.x() * new.width()),
                                   pos.y() - (new.y() + rel.y() * new.height()))
        self.update()

    def mouseDoubleClickEvent(self, e):
        if self.zoom > 1.0:
            self.reset()
        else:
            self.zoom = 1.0 / max(0.01, self._fit_scale())  # 100%
            if self.zoom <= 1.0:
                self.zoom = 2.0
            self.update()

    def mousePressEvent(self, e):
        if self.zoom > 1.0 and e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.offset += e.position() - self._drag
            self._drag = e.position()
            self.update()

    def mouseReleaseEvent(self, e):
        self._drag = None
        self.unsetCursor()


class VideoPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.video = QVideoWidget(self)
        self.player.setVideoOutput(self.video)
        self.play_btn = QPushButton("⏸")
        self.play_btn.setObjectName("iconBtn")
        self.play_btn.setFixedSize(32, 32)
        self.play_btn.clicked.connect(self.toggle)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.sliderMoved.connect(self.player.setPosition)
        self.time = QLabel("0:00 / 0:00")
        self.player.durationChanged.connect(lambda d: self.slider.setRange(0, d))
        self.player.positionChanged.connect(self._on_pos)
        self.player.playbackStateChanged.connect(self._on_state)
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 6, 12, 6)
        bar.addWidget(self.play_btn)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.time)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.video, 1)
        lay.addLayout(bar)

    @staticmethod
    def _fmt(ms: int) -> str:
        s = ms // 1000
        return f"{s // 60}:{s % 60:02d}"

    def _on_pos(self, pos: int):
        if not self.slider.isSliderDown():
            self.slider.setValue(pos)
        self.time.setText(f"{self._fmt(pos)} / {self._fmt(self.player.duration())}")

    def _on_state(self, state):
        from PySide6.QtMultimedia import QMediaPlayer
        self.play_btn.setText("⏸" if state == QMediaPlayer.PlaybackState.PlayingState else "▶")

    def play(self, path: str):
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()

    def toggle(self):
        from PySide6.QtMultimedia import QMediaPlayer
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def stop(self):
        self.player.stop()
        self.player.setSource(QUrl())


class Viewer(QDialog):
    def __init__(self, entries: list[Entry], index: int, provider=None, parent=None, tags=None):
        super().__init__(parent)
        self.tags = tags
        self.setObjectName("viewer")
        self.setWindowTitle("Home Photo Manager")
        self.entries, self.index, self.provider = entries, index, provider
        self.relay = _Loader(self)
        self.relay.loaded.connect(self._on_loaded)
        self._cache: dict[str, QImage] = {}

        self.canvas = ImageCanvas()
        self.video = None
        self.stack = QStackedWidget()
        self.stack.addWidget(self.canvas)

        self.title = QLabel()
        self.title.setObjectName("viewerTitle")
        self.counter = QLabel()
        self.counter.setObjectName("viewerCounter")
        prev_b, next_b = QPushButton("‹"), QPushButton("›")
        for b, tip in ((prev_b, "Foto precedente (←)"), (next_b, "Foto successiva (→)")):
            b.setObjectName("viewerNav")
            b.setToolTip(tip)
            b.setFixedSize(32, 32)
        prev_b.clicked.connect(lambda: self.step(-1))
        next_b.clicked.connect(lambda: self.step(1))
        reveal = QPushButton("Mostra nella cartella")
        reveal.clicked.connect(lambda: reveal_in_file_manager(self.current.path))
        open_b = QPushButton("Apri con…")
        open_b.clicked.connect(lambda: open_with_default_app(self.current.path))
        tag_b = QPushButton("Etichette")
        tag_b.setToolTip("Etichette della foto (T)")
        tag_b.clicked.connect(self.edit_tags)
        tag_b.setVisible(tags is not None)
        close_b = QPushButton("✕")
        close_b.setObjectName("iconBtn")
        close_b.setFixedSize(32, 32)
        close_b.setToolTip("Chiudi (Esc)")
        reveal.setToolTip("Apre la cartella che contiene il file")
        open_b.setToolTip("Apre il file con l'app predefinita del sistema")
        close_b.clicked.connect(self.close)

        top = QHBoxLayout()
        top.setContentsMargins(14, 8, 10, 8)
        top.addWidget(self.title, 1)
        top.addWidget(self.counter)
        top.addSpacing(8)
        for b in (prev_b, next_b, tag_b, reveal, open_b, close_b):
            top.addWidget(b)
        top_w = QWidget()
        top_w.setObjectName("viewerBar")
        top_w.setLayout(top)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(top_w)
        lay.addWidget(self.stack, 1)

        for key, fn in ((Qt.Key.Key_Left, lambda: self.step(-1)), (Qt.Key.Key_Right, lambda: self.step(1)),
                        (Qt.Key.Key_Home, lambda: self.go(0)),
                        (Qt.Key.Key_End, lambda: self.go(len(self.entries) - 1)),
                        (Qt.Key.Key_Space, self._space), (Qt.Key.Key_F, self._toggle_full),
                        (Qt.Key.Key_T, self.edit_tags)):
            QShortcut(QKeySequence(key), self, activated=fn)
        self.resize(1200, 800)
        if tags is not None:
            tags.changed.connect(self._update_title)
        self.go(index)

    @property
    def current(self) -> Entry:
        return self.entries[self.index]

    def _toggle_full(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def _space(self):
        if self.video and self.stack.currentWidget() is self.video:
            self.video.toggle()
        else:
            self.step(1)

    def step(self, d: int):
        self.go(self.index + d)

    def go(self, i: int):
        if not self.entries:
            return
        self.index = max(0, min(len(self.entries) - 1, i))
        e = self.current
        self._update_title()
        self.counter.setText(f"{self.index + 1} / {len(self.entries)}")
        if self.video:
            self.video.stop()
        if e.is_video:
            if self.video is None:
                try:
                    self.video = VideoPanel()
                    self.stack.addWidget(self.video)
                except Exception:
                    self.video = None
            if self.video:
                self.stack.setCurrentWidget(self.video)
                self.video.play(e.path)
                return
            self.stack.setCurrentWidget(self.canvas)
            self.canvas.set_image(QImage(), "Riproduzione video non disponibile: usa «Apri con…»")
            return
        self.stack.setCurrentWidget(self.canvas)
        if e.path in self._cache:
            self.canvas.set_image(self._cache[e.path])
        else:
            preview = self.provider.get(e.path, e.mtime) if self.provider else None
            self.canvas.set_image(preview.toImage() if preview else QImage(), "Caricamento…")
            QThreadPool.globalInstance().start(_LoadJob(e.path, self.relay))
        # precarica le vicine
        for j in (self.index + 1, self.index - 1):
            if 0 <= j < len(self.entries):
                n = self.entries[j]
                if not n.is_video and n.path not in self._cache:
                    QThreadPool.globalInstance().start(_LoadJob(n.path, self.relay))

    def _update_title(self):
        e = self.current
        text = f"{e.name}   ·   {format_date(e.date)}"
        if self.tags is not None:
            names = self.tags.tags_of(e.path)
            if names:
                text += "   ·   Etichette: " + ", ".join(names)
        self.title.setText(text)

    def edit_tags(self):
        if self.tags is None or not self.entries:
            return
        from .tags_ui import TagDialog
        TagDialog(self.tags, [self.current.path], self).exec()

    def _on_loaded(self, path: str, img: QImage):
        if img.isNull():
            if path == self.current.path:
                self.canvas.set_image(QImage(), "Impossibile aprire questa foto")
            return
        self._cache[path] = img
        if len(self._cache) > 6:
            keep = {self.entries[j].path for j in range(self.index - 2, self.index + 3)
                    if 0 <= j < len(self.entries)}
            for k in [k for k in self._cache if k not in keep]:
                del self._cache[k]
        if path == self.current.path:
            self.canvas.set_image(img)

    def closeEvent(self, e):
        if self.video:
            self.video.stop()
        super().closeEvent(e)
