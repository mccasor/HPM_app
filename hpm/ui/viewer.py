"""Full-screen viewer: arrows to move through the photos, wheel to zoom, playable videos."""
from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, QSize, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSlider, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..i18n import tr
from ..core.library import Entry
from ..core.media import format_date
from ..core.rotate import RotateError, can_rotate
from ..core.rotate import rotate as rotate_file
from ..core.tags import FAVORITE
from .icons import heart_icon, play_icon, rotate_icon
from .tag_drawer import TagDrawer
from .widgets import ElidedLabel, run_modal

ROT_LEFT_KEY = "⌘R" if sys.platform == "darwin" else "Ctrl+R"
ROT_RIGHT_KEY = "⌥⌘R" if sys.platform == "darwin" else "Ctrl+Alt+R"


def pil_to_qimage(img) -> QImage:
    img = img.convert("RGBA")
    data = img.tobytes("raw", "RGBA")
    return QImage(data, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888).copy()


def load_full_image(path: str, max_side: int = 6000) -> QImage:
    from PIL import Image
    from ..core.media import load_oriented  # also registers HEIC support
    img = load_oriented(path, "RGB", (max_side, max_side))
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


class _FileEvents(QObject):
    """Tells the other views when the viewer modifies a file (e.g. rotates it)."""
    changed = Signal(str)


file_events = _FileEvents()


FULL_SIDE = 6000  # longest side of the photo at full resolution (only for zooming)


class _Loader(QObject):
    loaded = Signal(str, QImage, bool)  # path, image, at full resolution
    placed = Signal(str, object)  # path, (latitude, longitude) or None

    def __init__(self):
        super().__init__()
        self.current = ""
        self.wanted: set[str] = set()    # photos still useful (current and nearby)
        self.versions: dict[str, int] = {}  # photos modified while the viewer is open
        self.pending: set[str] = set()   # already queued: they are not decoded twice


class _LoadJob(QRunnable):
    def __init__(self, path: str, relay: _Loader, max_side: int, full: bool = False):
        super().__init__()
        self.path, self.relay, self.max_side, self.full = path, relay, max_side, full
        self.version = relay.versions.get(path, 0)

    def run(self):
        if self.path not in self.relay.wanted:   # scrolling fast: this photo is no longer needed
            self.relay.pending.discard(self.path)
            return
        try:
            img = load_full_image(self.path, self.max_side)
        except Exception:
            img = QImage()
        if self.version != self.relay.versions.get(self.path, 0):
            return  # rotated in the meantime: another job is loading it as it is now
        if not self.full:
            self.relay.pending.discard(self.path)
        self.relay.loaded.emit(self.path, img, self.full)


class _PlaceJob(QRunnable):
    """Reads where the photo was taken, not to keep the window waiting."""

    def __init__(self, path: str, relay: _Loader):
        super().__init__()
        self.path, self.relay = path, relay

    def run(self):
        if self.path != self.relay.current:  # scrolling fast
            return
        from ..core.media import media_place
        try:
            place = media_place(self.path)
        except Exception:
            place = None
        self.relay.placed.emit(self.path, place)


class ImageCanvas(QWidget):
    zoomed_in = Signal()  # more detail is needed: the viewer loads the full resolution

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = QImage()
        self.zoom = 1.0   # 1 = fits the window
        self.offset = QPointF()
        self._drag = None
        self.message = ""
        self.setMouseTracking(True)

    def set_image(self, img: QImage, message: str = ""):
        self.image = img
        self.message = message
        self.reset()

    def replace_image(self, img: QImage):
        """Same photo at a different resolution: zoom and position stay (they are relative to the size
        fitted to the window, which doesn't change)."""
        self.image = img
        self.update()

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
        p.fillRect(self.rect(), QColor(0, 0, 0))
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
        if self.zoom > 1.0:
            self.zoomed_in.emit()
        if self.zoom == 1.0:
            self.offset = QPointF()
        else:  # zoom around the cursor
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
            self.zoomed_in.emit()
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
    ended = Signal()
    failed = Signal()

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
        self.play_btn.setFixedSize(28, 28)
        self.play_btn.clicked.connect(self.toggle)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.sliderMoved.connect(self.player.setPosition)
        self.time = QLabel("0:00 / 0:00")
        self.player.durationChanged.connect(lambda d: self.slider.setRange(0, d))
        self.player.positionChanged.connect(self._on_pos)
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.mediaStatusChanged.connect(
            lambda s: s == QMediaPlayer.MediaStatus.EndOfMedia and self.ended.emit())
        self.player.errorOccurred.connect(lambda *_: self.failed.emit())
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 6, 12, 6)
        bar.addWidget(self.play_btn)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.time)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.video, 1)
        self.bar = QWidget()
        self.bar.setLayout(bar)
        lay.addWidget(self.bar)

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

    def play(self, path: str, paused: bool = False):
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.pause() if paused else self.player.play()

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
    drawer_open = False  # the tag panel stays as it was left, on the next photo too
    SLIDE_MS = 5000

    def __init__(self, entries: list[Entry], index: int, provider=None, parent=None, tags=None,
                 slideshow: bool = False):
        super().__init__(parent)
        self.tags = tags
        self.setObjectName("viewer")
        self.setWindowTitle("Home Photo Manager")
        self.entries, self.index, self.provider = entries, index, provider
        self.relay = _Loader()   # no parent: running jobs can finish even after closing
        self.relay.loaded.connect(self._on_loaded)
        self.relay.placed.connect(self._on_placed)
        self.place: tuple[float, float] | None = None  # where the current photo was taken
        # photos decoded at screen size (not at full resolution: 6 photos of 24 MP took ~500 MB);
        # the full resolution is loaded only to zoom the current one
        self._cache: dict[str, QImage] = {}
        self._detail: str | None = None  # current photo already loaded (or loading) at full resolution
        screen = self.screen() or QApplication.primaryScreen()
        size = screen.size() if screen else QSize(1920, 1080)
        dpr = screen.devicePixelRatio() if screen else 1.0
        self.screen_side = max(1600, int(max(size.width(), size.height()) * dpr))

        self.canvas = ImageCanvas()
        self.canvas.zoomed_in.connect(self._want_detail)
        self.video = None
        self.stack = QStackedWidget()
        self.stack.addWidget(self.canvas)

        # name and date can be very long: they are shortened with “…” (full text in the
        # tooltip) instead of widening the viewer beyond the screen
        self.title = ElidedLabel(mode=Qt.TextElideMode.ElideRight)
        self.title.setObjectName("viewerTitle")
        self.counter = QLabel()
        self.counter.setObjectName("viewerCounter")
        prev_b, next_b = QPushButton("‹"), QPushButton("›")
        for b, tip in ((prev_b, tr("Previous photo (←)")), (next_b, tr("Next photo (→)"))):
            b.setObjectName("viewerNav")
            b.setToolTip(tip)
            b.setFixedSize(28, 28)
        prev_b.clicked.connect(lambda: self.step(-1))
        next_b.clicked.connect(lambda: self.step(1))
        play_b = QPushButton()
        play_b.setObjectName("iconBtn")
        play_b.setFixedSize(28, 28)
        play_b.setIcon(play_icon())
        play_b.setIconSize(QSize(16, 16))
        play_b.setToolTip(tr("Slideshow (S)"))
        play_b.clicked.connect(self.start_slideshow)
        self.map_b = QPushButton(tr("Map"))
        self.map_b.clicked.connect(self.show_map)
        reveal = QPushButton(tr("Show in folder"))
        reveal.clicked.connect(lambda: reveal_in_file_manager(self.current.path))
        open_b = QPushButton(tr("Open with…"))
        open_b.clicked.connect(lambda: open_with_default_app(self.current.path))
        self.fav_b = QPushButton()
        self.fav_b.setObjectName("iconBtn")
        self.fav_b.setFixedSize(28, 28)
        self.fav_b.setIconSize(QSize(16, 16))
        self.fav_b.clicked.connect(self.toggle_favorite)
        self.fav_b.setVisible(tags is not None)
        self.rot_l, self.rot_r = QPushButton(), QPushButton()
        for b, cw, tip in ((self.rot_l, False, tr("Rotate left ({key})", key=ROT_LEFT_KEY)),
                           (self.rot_r, True, tr("Rotate right ({key})", key=ROT_RIGHT_KEY))):
            b.setObjectName("iconBtn")
            b.setFixedSize(28, 28)
            b.setIcon(rotate_icon(cw))
            b.setIconSize(QSize(16, 16))
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, cw=cw: self.rotate(cw))
        reveal.setToolTip(tr("Opens the folder that contains the file"))
        open_b.setToolTip(tr("Opens the file with the system's default app"))

        top = QHBoxLayout()
        top.setContentsMargins(16, 8, 16, 8)
        top.addWidget(self.title, 1)
        top.addWidget(self.counter)
        top.addSpacing(8)
        for b in (prev_b, next_b, play_b, self.fav_b, self.rot_l, self.rot_r, self.map_b, reveal,
                  open_b):
            # no focus: arrows, Space and T stay with the viewer's shortcuts, no button “steals” them
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            top.addWidget(b)
        self.bar = top_w = QWidget()
        top_w.setObjectName("viewerBar")
        top_w.setLayout(top)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(top_w)
        # next to the photo, not over it: it doesn't cover it and works with videos too
        self.drawer = TagDrawer()
        self.drawer.setVisible(tags is not None)
        self.drawer.set_open(Viewer.drawer_open, animate=False)
        self.drawer.toggled.connect(self._on_drawer)
        self.drawer.add_requested.connect(self.edit_tags)
        self.drawer.removed.connect(lambda name: self.tags.remove([self.current.path], name))
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.stack, 1)
        body.addWidget(self.drawer)
        lay.addLayout(body, 1)

        for key, fn in ((Qt.Key.Key_Left, lambda: self.step(-1)), (Qt.Key.Key_Right, lambda: self.step(1)),
                        (Qt.Key.Key_Home, lambda: self.go(0)),
                        (Qt.Key.Key_End, lambda: self.go(len(self.entries) - 1)),
                        (Qt.Key.Key_Space, self._space), (Qt.Key.Key_F, self._toggle_full),
                        (Qt.Key.Key_S, self.start_slideshow),
                        (Qt.Key.Key_T, self.edit_tags), (Qt.Key.Key_M, self.show_map), (Qt.Key.Key_Period, self.toggle_favorite),
                        ("Ctrl+R", lambda: self.rotate(False)), ("Ctrl+Alt+R", lambda: self.rotate(True))):
            QShortcut(QKeySequence(key), self, activated=fn)
        # slideshow: only the photo with its date, and the next one after a few seconds
        self.slideshow = False
        self._paused = False
        self._only_slides = False  # opened for the slideshow: when it ends, the viewer closes
        self._next_slide = QTimer(self, singleShot=True, interval=self.SLIDE_MS)
        self._next_slide.timeout.connect(self._advance)
        self.caption = QLabel(self)
        self.caption.setObjectName("slideCaption")
        self.caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.caption.hide()
        self.resize(1200, 800)
        if tags is not None:
            tags.changed.connect(self._update_title)
        if slideshow:
            self._only_slides = True
            self.index = index
            self.start_slideshow()
        else:
            self.go(index)

    # --- slideshow -----------------------------------------------------------
    def start_slideshow(self):
        if self.slideshow or not self.entries:
            return
        self.slideshow, self._paused = True, False
        self.bar.hide()
        self.drawer.hide()
        self.setCursor(Qt.CursorShape.BlankCursor)
        self.caption.show()
        # not showFullScreen: opened for the slideshow, the window is not on screen yet
        self.setWindowState(self.windowState() | Qt.WindowState.WindowFullScreen)
        self.go(self.index)

    def stop_slideshow(self):
        self._next_slide.stop()
        self.slideshow = False
        self.unsetCursor()
        self.caption.hide()
        self.bar.show()
        self.drawer.setVisible(self.tags is not None)
        if self.video:
            self.video.bar.show()
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowFullScreen)

    def _advance(self):
        if self.slideshow and not self._paused:
            self.go((self.index + 1) % len(self.entries))  # after the last one it starts again

    def _slide_shown(self, playing_video: bool):
        """The time starts again at every photo; a video is left to finish."""
        self._next_slide.stop()
        if self.slideshow and not self._paused and not playing_video:
            self._next_slide.start()
        self._place_caption()

    def _pause_slideshow(self):
        self._paused = not self._paused
        playing = self.video is not None and self.stack.currentWidget() is self.video
        if playing:
            self.video.toggle()
        self._slide_shown(playing)

    def _place_caption(self):
        if not self.slideshow:
            return
        self.caption.setText(format_date(self.current.date) + (f"   ·   {tr('Paused')}" if self._paused else ""))
        self.caption.adjustSize()
        self.caption.move(24, self.height() - self.caption.height() - 24)
        self.caption.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_caption()

    @property
    def current(self) -> Entry:
        return self.entries[self.index]

    @staticmethod
    def _on_drawer(is_open: bool):
        Viewer.drawer_open = is_open

    def _toggle_full(self):
        if self.slideshow:
            self._leave_slideshow()
        else:
            self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def _leave_slideshow(self):
        if self._only_slides:
            self.reject()
        else:
            self.stop_slideshow()

    def _space(self):
        if self.slideshow:
            self._pause_slideshow()
        elif self.video and self.stack.currentWidget() is self.video:
            self.video.toggle()
        else:
            self.step(1)

    def step(self, d: int):
        self.go(self.index + d)

    def go(self, i: int):
        self._detail = None
        if not self.entries:
            return
        self.index = max(0, min(len(self.entries) - 1, i))
        e = self.current
        self._update_title()
        self._on_placed(e.path, None)
        self.relay.current = e.path
        QThreadPool.globalInstance().start(_PlaceJob(e.path, self.relay), 1)
        self.counter.setText(f"{self.index + 1} / {len(self.entries)}")
        if self.video:
            self.video.stop()
        if e.is_video:
            if self.video is None:
                try:
                    self.video = VideoPanel()
                    self.stack.addWidget(self.video)
                    self.video.ended.connect(self._advance)
                    self.video.failed.connect(lambda: self._slide_shown(False))
                except Exception:
                    self.video = None
            if self.video:
                self.stack.setCurrentWidget(self.video)
                self.video.bar.setVisible(not self.slideshow)
                self._slide_shown(True)
                self.video.play(e.path, paused=self.slideshow and self._paused)
                return
            self.stack.setCurrentWidget(self.canvas)
            self.canvas.set_image(QImage(), tr("Video playback not available: use “Open with…”"))
            self._slide_shown(False)
            return
        self.stack.setCurrentWidget(self.canvas)
        near = [self.entries[j] for j in (self.index, self.index + 1, self.index - 1) if 0 <= j < len(self.entries)]
        self.relay.wanted = {n.path for n in near if not n.is_video}
        if e.path in self._cache:
            self.canvas.set_image(self._cache[e.path])
        else:
            preview = self.provider.get(e.path, e.mtime) if self.provider else None
            self.canvas.set_image(preview.toImage() if preview else QImage(), tr("Loading…"))
        # the current one first, then the nearby ones (preloaded)
        for n in near:
            if not n.is_video and n.path not in self._cache and n.path not in self.relay.pending:
                self.relay.pending.add(n.path)
                QThreadPool.globalInstance().start(_LoadJob(n.path, self.relay, self.screen_side),
                                                   1 if n is e else 0)
        self._slide_shown(False)

    def _on_placed(self, path: str, place):
        if path == self.current.path:
            self.place = place
            self.map_b.setEnabled(place is not None)
            self.map_b.setToolTip(tr("Shows where it was taken") + " (M)" if place else tr("Its position is not known"))

    def show_map(self):
        if self.place is None or self.slideshow:
            return
        from .map_view import PhotoMapDialog
        run_modal(PhotoMapDialog(self.current, self.place, self.provider, self))

    def toggle_favorite(self):
        if self.tags is None or not self.entries:
            return
        self.tags.toggle_favorite([self.current.path])

    def rotate(self, clockwise: bool):
        if not self.entries:
            return
        e = self.current
        if not can_rotate(e.path):
            return
        try:
            rotate_file(e.path, clockwise)
            mtime = os.path.getmtime(e.path)
        except (OSError, RotateError, ValueError) as err:
            QMessageBox.warning(self, tr("Rotate"), tr("The photo can't be rotated:\n{error}", error=err))
            return
        new = Entry(e.path, e.date, mtime)
        self.entries[self.index] = new
        self._cache.pop(e.path, None)
        self._detail = None
        self.relay.versions[e.path] = self.relay.versions.get(e.path, 0) + 1
        self.relay.pending.discard(e.path)
        if self.provider is not None:
            self.provider.invalidate(e.path)
        if self.tags is not None:
            self.tags.store.refresh_fingerprints([e.path])
        file_events.changed.emit(e.path)
        self.go(self.index)

    def _update_title(self):
        e = self.current
        if self.tags is not None:
            fav = self.tags.is_favorite(e.path)
            self.fav_b.setIcon(heart_icon(fav))
            self.fav_b.setToolTip((tr("Remove from Favorites") if fav else tr("Add to Favorites")) + " (.)")
        rotatable = can_rotate(e.path)
        for b in (self.rot_l, self.rot_r):
            b.setEnabled(rotatable)
        self.title.setText(f"{e.name}   ·   {format_date(e.date)}")
        if self.tags is not None:  # Favorites are already shown by the heart
            self.drawer.set_names([n for n in self.tags.tags_of(e.path) if n != FAVORITE])

    def edit_tags(self):
        if self.tags is None or not self.entries:
            return
        from .tags_ui import TagDialog
        held = self.slideshow and not self._paused
        if held:  # the slideshow waits
            self._pause_slideshow()
        if self.slideshow:
            self.unsetCursor()
        run_modal(TagDialog(self.tags, [self.current.path], self))
        if self.slideshow:
            self.setCursor(Qt.CursorShape.BlankCursor)
            if held:
                self._pause_slideshow()

    def _want_detail(self):
        e = self.current if self.entries else None
        if not e or e.is_video or self._detail == e.path:
            return
        img = self.canvas.image
        if img.isNull() or max(img.width(), img.height()) < self.screen_side:
            return  # the photo is already whole: there is no more detail to load
        self._detail = e.path
        QThreadPool.globalInstance().start(_LoadJob(e.path, self.relay, FULL_SIDE, full=True), 1)

    def _on_loaded(self, path: str, img: QImage, full: bool = False):
        if full:
            if path == self.current.path and self._detail == path and not img.isNull():
                self.canvas.replace_image(img)  # doesn't go in the cache: it's needed only while it's being looked at
            return
        if img.isNull():
            if path == self.current.path:
                self.canvas.set_image(QImage(), tr("This photo can't be opened"))
            return
        self._cache[path] = img
        if len(self._cache) > 6:
            keep = {self.entries[j].path for j in range(self.index - 2, self.index + 3)
                    if 0 <= j < len(self.entries)}
            for k in [k for k in self._cache if k not in keep]:
                del self._cache[k]
        if path == self.current.path:
            self.canvas.set_image(img)

    def keyPressEvent(self, e):
        # as on macOS: Esc in full screen only leaves full screen
        if e.key() == Qt.Key.Key_Escape and self.slideshow:
            self._leave_slideshow()
            e.accept()
            return
        if e.key() == Qt.Key.Key_Escape and self.isFullScreen():
            self.showNormal()
            e.accept()
            return
        super().keyPressEvent(e)

    def done(self, r):
        # Esc goes through reject()/done() and not closeEvent: the video must be stopped here
        self.relay.wanted = set()
        self.relay.current = ""
        self._next_slide.stop()
        if self.video:
            self.video.stop()
        super().done(r)

    def closeEvent(self, e):
        self._next_slide.stop()
        if self.video:
            self.video.stop()
        super().closeEvent(e)
