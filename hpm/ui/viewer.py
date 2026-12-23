"""Visualizzatore a tutto schermo: frecce per scorrere, rotellina per lo zoom, video riproducibili."""
from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, QSize, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSlider, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..core.library import Entry
from ..core.media import MONTH_NAMES
from ..core.rotate import RotateError, can_rotate
from ..core.rotate import rotate as rotate_file
from ..core.tags import FAVORITE
from .icons import heart_icon, rotate_icon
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
    from ..core.media import load_oriented  # registra anche il supporto HEIC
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


def format_date(dt) -> str:
    return f"{dt.day} {MONTH_NAMES[dt.month].lower()} {dt.year}, {dt:%H:%M}"


class _FileEvents(QObject):
    """Avvisa le altre viste quando il visualizzatore modifica un file (es. lo ruota)."""
    changed = Signal(str)


file_events = _FileEvents()


FULL_SIDE = 6000  # lato massimo della foto a piena risoluzione (solo per lo zoom)


class _Loader(QObject):
    loaded = Signal(str, QImage, bool)  # percorso, immagine, a piena risoluzione

    def __init__(self):
        super().__init__()
        self.wanted: set[str] = set()    # foto ancora utili (corrente e vicine)
        self.pending: set[str] = set()   # gia' in coda: non si decodificano due volte


class _LoadJob(QRunnable):
    def __init__(self, path: str, relay: _Loader, max_side: int, full: bool = False):
        super().__init__()
        self.path, self.relay, self.max_side, self.full = path, relay, max_side, full

    def run(self):
        if self.path not in self.relay.wanted:   # scorrendo veloce: questa foto non serve piu'
            self.relay.pending.discard(self.path)
            return
        try:
            img = load_full_image(self.path, self.max_side)
        except Exception:
            img = QImage()
        if not self.full:
            self.relay.pending.discard(self.path)
        self.relay.loaded.emit(self.path, img, self.full)


class ImageCanvas(QWidget):
    zoomed_in = Signal()  # serve più dettaglio: il visualizzatore carica la piena risoluzione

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

    def replace_image(self, img: QImage):
        """Stessa foto a una risoluzione diversa: zoom e posizione restano (sono relativi alla
        dimensione adattata alla finestra, che non cambia)."""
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
    drawer_open = False  # il pannello delle etichette resta come lo si è lasciato, anche nella foto dopo

    def __init__(self, entries: list[Entry], index: int, provider=None, parent=None, tags=None):
        super().__init__(parent)
        self.tags = tags
        self.setObjectName("viewer")
        self.setWindowTitle("Home Photo Manager")
        self.entries, self.index, self.provider = entries, index, provider
        self.relay = _Loader()   # senza genitore: i lavori in corso possono finire anche dopo la chiusura
        self.relay.loaded.connect(self._on_loaded)
        # foto decodificate alla misura dello schermo (non a piena risoluzione: con 6 foto da 24 MP
        # si arrivava a ~500 MB); la piena risoluzione si carica solo per lo zoom della corrente
        self._cache: dict[str, QImage] = {}
        self._detail: str | None = None  # foto corrente già caricata (o in caricamento) a piena risoluzione
        screen = self.screen() or QApplication.primaryScreen()
        size = screen.size() if screen else QSize(1920, 1080)
        dpr = screen.devicePixelRatio() if screen else 1.0
        self.screen_side = max(1600, int(max(size.width(), size.height()) * dpr))

        self.canvas = ImageCanvas()
        self.canvas.zoomed_in.connect(self._want_detail)
        self.video = None
        self.stack = QStackedWidget()
        self.stack.addWidget(self.canvas)

        # nome e data possono essere lunghissimi: si accorciano con «…» (testo intero
        # nel tooltip) invece di allargare il visualizzatore oltre lo schermo
        self.title = ElidedLabel(mode=Qt.TextElideMode.ElideRight)
        self.title.setObjectName("viewerTitle")
        self.counter = QLabel()
        self.counter.setObjectName("viewerCounter")
        prev_b, next_b = QPushButton("‹"), QPushButton("›")
        for b, tip in ((prev_b, "Foto precedente (←)"), (next_b, "Foto successiva (→)")):
            b.setObjectName("viewerNav")
            b.setToolTip(tip)
            b.setFixedSize(28, 28)
        prev_b.clicked.connect(lambda: self.step(-1))
        next_b.clicked.connect(lambda: self.step(1))
        reveal = QPushButton("Mostra nella cartella")
        reveal.clicked.connect(lambda: reveal_in_file_manager(self.current.path))
        open_b = QPushButton("Apri con…")
        open_b.clicked.connect(lambda: open_with_default_app(self.current.path))
        self.fav_b = QPushButton()
        self.fav_b.setObjectName("iconBtn")
        self.fav_b.setFixedSize(28, 28)
        self.fav_b.setIconSize(QSize(16, 16))
        self.fav_b.clicked.connect(self.toggle_favorite)
        self.fav_b.setVisible(tags is not None)
        self.rot_l, self.rot_r = QPushButton(), QPushButton()
        for b, cw, tip in ((self.rot_l, False, f"Ruota a sinistra ({ROT_LEFT_KEY})"),
                           (self.rot_r, True, f"Ruota a destra ({ROT_RIGHT_KEY})")):
            b.setObjectName("iconBtn")
            b.setFixedSize(28, 28)
            b.setIcon(rotate_icon(cw))
            b.setIconSize(QSize(16, 16))
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, cw=cw: self.rotate(cw))
        reveal.setToolTip("Apre la cartella che contiene il file")
        open_b.setToolTip("Apre il file con l'app predefinita del sistema")

        top = QHBoxLayout()
        top.setContentsMargins(16, 8, 16, 8)
        top.addWidget(self.title, 1)
        top.addWidget(self.counter)
        top.addSpacing(8)
        for b in (prev_b, next_b, self.fav_b, self.rot_l, self.rot_r, reveal, open_b):
            # senza focus: frecce, Spazio e T restano alle scorciatoie del visore, nessun bottone le "ruba"
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            top.addWidget(b)
        top_w = QWidget()
        top_w.setObjectName("viewerBar")
        top_w.setLayout(top)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(top_w)
        # accanto alla foto, non sopra: non la copre e funziona anche con i video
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
                        (Qt.Key.Key_T, self.edit_tags), (Qt.Key.Key_Period, self.toggle_favorite),
                        ("Ctrl+R", lambda: self.rotate(False)), ("Ctrl+Alt+R", lambda: self.rotate(True))):
            QShortcut(QKeySequence(key), self, activated=fn)
        self.resize(1200, 800)
        if tags is not None:
            tags.changed.connect(self._update_title)
        self.go(index)

    @property
    def current(self) -> Entry:
        return self.entries[self.index]

    @staticmethod
    def _on_drawer(is_open: bool):
        Viewer.drawer_open = is_open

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
        self._detail = None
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
        near = [self.entries[j] for j in (self.index, self.index + 1, self.index - 1) if 0 <= j < len(self.entries)]
        self.relay.wanted = {n.path for n in near if not n.is_video}
        if e.path in self._cache:
            self.canvas.set_image(self._cache[e.path])
        else:
            preview = self.provider.get(e.path, e.mtime) if self.provider else None
            self.canvas.set_image(preview.toImage() if preview else QImage(), "Caricamento…")
        # la corrente per prima, poi le vicine (precaricate)
        for n in near:
            if not n.is_video and n.path not in self._cache and n.path not in self.relay.pending:
                self.relay.pending.add(n.path)
                QThreadPool.globalInstance().start(_LoadJob(n.path, self.relay, self.screen_side),
                                                   1 if n is e else 0)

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
            QMessageBox.warning(self, "Ruota", f"Impossibile ruotare la foto:\n{err}")
            return
        new = Entry(e.path, e.date, mtime)
        self.entries[self.index] = new
        self._cache.pop(e.path, None)
        self._detail = None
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
            self.fav_b.setToolTip(("Togli dai Preferiti" if fav else "Aggiungi ai Preferiti") + " (.)")
        rotatable = can_rotate(e.path)
        for b in (self.rot_l, self.rot_r):
            b.setEnabled(rotatable)
        self.title.setText(f"{e.name}   ·   {format_date(e.date)}")
        if self.tags is not None:  # i Preferiti si vedono già dal cuore
            self.drawer.set_names([n for n in self.tags.tags_of(e.path) if n != FAVORITE])

    def edit_tags(self):
        if self.tags is None or not self.entries:
            return
        from .tags_ui import TagDialog
        run_modal(TagDialog(self.tags, [self.current.path], self))

    def _want_detail(self):
        e = self.current if self.entries else None
        if not e or e.is_video or self._detail == e.path:
            return
        img = self.canvas.image
        if img.isNull() or max(img.width(), img.height()) < self.screen_side:
            return  # la foto è già intera: non c'è altro dettaglio da caricare
        self._detail = e.path
        QThreadPool.globalInstance().start(_LoadJob(e.path, self.relay, FULL_SIDE, full=True), 1)

    def _on_loaded(self, path: str, img: QImage, full: bool = False):
        if full:
            if path == self.current.path and self._detail == path and not img.isNull():
                self.canvas.replace_image(img)  # non va in cache: serve solo finché la si guarda
            return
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

    def keyPressEvent(self, e):
        # come su macOS: Esc in schermo intero esce solo dallo schermo intero
        if e.key() == Qt.Key.Key_Escape and self.isFullScreen():
            self.showNormal()
            e.accept()
            return
        super().keyPressEvent(e)

    def done(self, r):
        # Esc passa da reject()/done() e non da closeEvent: il video va fermato qui
        self.relay.wanted = set()
        if self.video:
            self.video.stop()
        super().done(r)

    def closeEvent(self, e):
        if self.video:
            self.video.stop()
        super().closeEvent(e)
