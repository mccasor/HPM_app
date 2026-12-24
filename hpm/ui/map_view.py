"""The Map page (the photos that have a position, grouped when they are close) and the place of a single photo."""
from __future__ import annotations

import math
import time

import numpy as np

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton, QSplitter, QToolTip, QVBoxLayout,
                               QWidget)

from ..i18n import tr, trn
from ..core.geo import Group, Place, World, group_places, place_name, project, read_places
from ..core.library import DateCache, Entry
from .grid import MediaGrid, _cover_rect
from .tasks import Task
from .thumbnails import ThumbnailProvider
from .tiles import MAX_ZOOM, SIDE
from .widgets import photo_count

SEA, LAND, BORDER = QColor(28, 34, 44), QColor(54, 56, 60), QColor(98, 101, 108)
ACCENT = QColor(10, 132, 255)
BUBBLE = 52              # side of the thumbnail of a group
CELL = (108.0, 88.0)     # room for a group: thumbnail and name of the city
MAX_SCALE = 1_500_000.0  # pixels of the whole world: the data say nothing more beyond this
CLOSE = 60_000.0         # for a single place: not so close that nothing around it can be recognized
# the same with the online map, which has the streets
ONLINE_MAX_SCALE = float(SIDE * 2 ** MAX_ZOOM)
ONLINE_CLOSE = float(SIDE * 2 ** 14)


class MapWidget(QWidget):
    """Draws the map and the groups; dragging, wheel, double click and keys move it."""

    clicked = Signal(object)  # Group
    online_close = ONLINE_CLOSE

    def __init__(self, provider: ThumbnailProvider | None, parent=None):
        super().__init__(parent)
        self.provider = provider
        self.tiles = provider.tiles if provider else None
        self.entries: list[Entry] = []
        self.places: list[Place] = []
        self.xy = np.zeros((0, 2))
        self.scale = 0.0             # 0: not decided yet (it depends on the size of the window)
        self.cx, self.cy = 0.5, 0.4  # centre of the window, in 0..1
        self.selected: frozenset[str] = frozenset()  # photos of the open group
        self._moved = False          # by the user: then it isn't framed again by itself
        self._groups: list[Group] = []
        self._groups_scale = 0.0
        self._names: dict[int, str] = {}
        self._back: tuple | None = None
        self._press: tuple | None = None
        self._dragging = False
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(240, 200)
        self.setAccessibleName(tr("Map"))
        # the licence of OpenStreetMap wants it always in sight
        self.credit = QLabel('<a style="color: #1a4f8b;" href="https://www.openstreetmap.org/copyright">'
                             '© OpenStreetMap contributors</a>', self)
        self.credit.setObjectName("mapCredit")
        self.credit.setOpenExternalLinks(True)
        self.notice = QLabel(tr("The online map can't be reached: this is the simple one"), self)
        self.notice.setObjectName("mapNotice")
        # asked when the map stops: zooming with the wheel goes through many levels
        self._ask = QTimer(self, singleShot=True, interval=200)
        self._ask.timeout.connect(self._ask_tiles)
        if provider:
            provider.ready.connect(self._photo_ready)
        if self.tiles:
            self.tiles.ready.connect(self._tiles_ready)
            self.tiles.changed.connect(self._online_changed)
        self._sync_labels()

    # --- online map ----------------------------------------------------------
    @property
    def online(self) -> bool:
        return self.tiles is not None and self.tiles.on

    def _photo_ready(self, _path: str):
        if self.isVisible():
            self.update()

    def _tiles_ready(self):
        self._sync_labels()
        if self.isVisible():
            self.update()

    def _online_changed(self):
        self._sync_labels()
        if self.scale and not self._moved:
            self.show_all()
        elif self.scale:
            self._set_view(self.scale, self.cx, self.cy)
        self.update()

    def _sync_labels(self):
        self.credit.setVisible(self.online)
        self.notice.setVisible(self.online and self.tiles.error)
        for label in (self.credit, self.notice):
            label.adjustSize()
        self.credit.move(self.width() - self.credit.width(), self.height() - self.credit.height())
        self.notice.move(12, 12)

    def _tiles_in_sight(self) -> tuple[int, float, float, list[tuple[int, int]]]:
        """Zoom level, corner of the window and the squares in it, from the centre outwards."""
        z = min(MAX_ZOOM, max(0, round(math.log2(self.scale / SIDE))))
        size = self.scale / 2 ** z
        left, top = self.cx * self.scale - self.width() / 2, self.cy * self.scale - self.height() / 2
        last = 2 ** z - 1
        cols = range(max(0, int(left // size)), min(last, int((left + self.width()) // size)) + 1)
        rows = range(max(0, int(top // size)), min(last, int((top + self.height()) // size)) + 1)
        cx, cy = self.cx * 2 ** z - 0.5, self.cy * 2 ** z - 0.5
        return z, left, top, sorted(((x, y) for x in cols for y in rows),
                                    key=lambda t: (t[0] - cx) ** 2 + (t[1] - cy) ** 2)

    def _ask_tiles(self):
        if self.online and self.isVisible() and self.scale:
            z, _, _, squares = self._tiles_in_sight()
            self.tiles.want(self, [(z, x, y) for x, y in squares])

    def _draw_tiles(self, p: QPainter):
        """Over the simple map, which stays where the tiles haven't arrived."""
        z, left, top, squares = self._tiles_in_sight()
        size, missing = self.scale / 2 ** z, False
        for x, y in squares:
            x0, y0 = round(x * size - left), round(y * size - top)
            target = QRectF(x0, y0, round((x + 1) * size - left) - x0, round((y + 1) * size - top) - y0)
            pm = self.tiles.get((z, x, y))
            if pm is not None:
                p.drawPixmap(target, pm, QRectF(pm.rect()))
                continue
            missing = True
            for up in range(1, min(z, 5) + 1):  # in the meantime, a part of a less detailed one
                pm, n = self.tiles.get((z - up, x >> up, y >> up)), 2 ** up
                if pm is not None:
                    side = pm.width() / n
                    p.drawPixmap(target, pm, QRectF(x % n * side, y % n * side, side, side))
                    break
        if missing and not self._ask.isActive():
            self._ask.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        if self.tiles:
            self.tiles.release(self)

    # --- photos ------------------------------------------------------------
    def set_photos(self, entries: list[Entry], places: list[Place]):
        self.entries, self.places = entries, places
        self.xy = np.stack(project([p.lon for p in places], [p.lat for p in places]), axis=1) if places \
            else np.zeros((0, 2))
        self._groups_scale = 0.0
        self._back = None
        if not self._moved:
            self.show_all()
        self.update()

    def groups(self) -> list[Group]:
        if self._groups_scale != self.scale:
            self._groups = group_places(self.xy, self.scale, CELL)
            self._groups_scale = self.scale
            self._names = {}
        return self._groups

    def name_of(self, g: Group) -> str:
        return place_name(self.places[i] for i in g.members)

    # --- position ----------------------------------------------------------
    def _min_scale(self) -> float:
        return float(max(self.width(), self.height() * 0.8, 200))

    def _max_scale(self) -> float:
        return ONLINE_MAX_SCALE if self.online else MAX_SCALE

    def _set_view(self, scale: float, cx: float, cy: float):
        self.scale = min(self._max_scale(), max(self._min_scale(), scale))
        if self.online:
            self._ask.start()
        half_w, half_h = self.width() / 2 / self.scale, self.height() / 2 / self.scale
        self.cx = 0.5 if half_w >= 0.5 else min(1 - half_w, max(half_w, cx))
        self.cy = 0.5 if half_h >= 0.5 else min(1 - half_h, max(half_h, cy))
        self.update()

    def show_all(self):
        """Frames all the photos (the whole world if there are none)."""
        self._moved = False
        self._frame(self.xy)

    def _frame(self, xy: np.ndarray):
        if not len(xy):
            self._set_view(0, 0.5, 0.4)
            return
        low, high = xy.min(axis=0), xy.max(axis=0)
        room = max(60, self.width() - 2 * CELL[0]), max(60, self.height() - 2 * CELL[1])
        span = max(1e-9, high[0] - low[0]), max(1e-9, high[1] - low[1])
        close = self.online_close if self.online else CLOSE
        self._set_view(min(room[0] / span[0], room[1] / span[1], close), *((low + high) / 2))

    def zoom(self, factor: float, at: QPointF | None = None):
        """Zooms keeping still the point under the mouse."""
        at = at or QPointF(self.width() / 2, self.height() / 2)
        dx, dy = at.x() - self.width() / 2, at.y() - self.height() / 2
        x, y = self.cx + dx / self.scale, self.cy + dy / self.scale
        new = min(self._max_scale(), max(self._min_scale(), self.scale * factor))
        self._moved = True
        self._set_view(new, x - dx / new, y - dy / new)

    def zoom_to(self, g: Group):
        self._moved = True
        xy, before = self.xy[g.members], self.scale
        self._frame(xy)
        if self.scale < before * 1.5:  # all in the same place: closer anyway
            self._set_view(before * 3, g.x, g.y)

    def _screen(self, x: float, y: float) -> QPointF:
        return QPointF((x - self.cx) * self.scale + self.width() / 2, (y - self.cy) * self.scale + self.height() / 2)

    def _bubble(self, g: Group) -> QRectF:
        c = self._screen(g.x, g.y)
        return QRectF(c.x() - BUBBLE / 2, c.y() - BUBBLE / 2, BUBBLE, BUBBLE)

    def group_at(self, pos: QPointF) -> Group | None:
        return next((g for g in self.groups() if self._bubble(g).adjusted(-3, -8, 8, 18).contains(pos)), None)

    # --- events --------------------------------------------------------------
    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.scale == 0 or not self._moved:
            self.show_all()
        else:
            self._set_view(self.scale, self.cx, self.cy)
        self._sync_labels()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press, self._dragging = (e.position(), self.cx, self.cy), False

    def mouseMoveEvent(self, e):
        if self._press:
            start, cx, cy = self._press
            d = e.position() - start
            if not self._dragging and d.manhattanLength() < 6:
                return
            self._dragging = self._moved = True
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._set_view(self.scale, cx - d.x() / self.scale, cy - d.y() / self.scale)
            return
        g = self.group_at(e.position())
        self.setCursor(Qt.CursorShape.PointingHandCursor if g else Qt.CursorShape.ArrowCursor)
        if g:
            QToolTip.showText(e.globalPosition().toPoint(), " · ".join(
                x for x in (self.name_of(g), photo_count(len(g.members))) if x), self)
        else:
            QToolTip.hideText()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or not self._press:
            return
        dragged, self._press, self._dragging = self._dragging, None, False
        self.unsetCursor()
        g = None if dragged else self.group_at(e.position())
        if g:
            self.clicked.emit(g)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            g = self.group_at(e.position())
            self.zoom_to(g) if g else self.zoom(2, e.position())

    def wheelEvent(self, e):
        delta = e.angleDelta().y() or e.pixelDelta().y()
        if delta:
            self.zoom(2 ** (max(-240, min(240, delta)) / 240), e.position())
        e.accept()

    def keyPressEvent(self, e):
        step = 80 / self.scale
        moves = {Qt.Key.Key_Left: (-step, 0), Qt.Key.Key_Right: (step, 0), Qt.Key.Key_Up: (0, -step),
                 Qt.Key.Key_Down: (0, step)}
        if e.key() in moves:
            dx, dy = moves[e.key()]
            self._moved = True
            self._set_view(self.scale, self.cx + dx, self.cy + dy)
        elif e.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom(1.5)
        elif e.key() == Qt.Key.Key_Minus:
            self.zoom(1 / 1.5)
        elif e.key() == Qt.Key.Key_0:
            self.show_all()
        else:
            super().keyPressEvent(e)

    # --- drawing ---------------------------------------------------------------
    def paintEvent(self, _e):
        p = QPainter(self)
        p.drawPixmap(0, 0, self._background())
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self.online:
            self._draw_tiles(p)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._draw_photos(p)

    def _draw_photos(self, p: QPainter):
        window = QRectF(self.rect()).adjusted(-CELL[0], -CELL[1], CELL[0], CELL[1])
        for n, g in enumerate(self.groups()):
            r = self._bubble(g)
            if window.intersects(r):
                if n not in self._names:
                    self._names[n] = self.name_of(g)
                self._draw_group(p, g, r, self._names[n])

    def _background(self) -> QPixmap:
        """Land, lakes and cities: drawn again only when the map moves."""
        ratio = self.devicePixelRatioF()
        key = (self.scale, self.cx, self.cy, self.width(), self.height(), ratio)
        if self._back and self._back[0] == key:
            return self._back[1]
        pm = QPixmap(QSize(max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio))))
        pm.setDevicePixelRatio(ratio)
        pm.fill(SEA)
        world = World.get()
        left, top = self.cx * self.scale - self.width() / 2, self.cy * self.scale - self.height() / 2
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for shapes, fill, line in ((world.land, LAND, BORDER), (world.lakes, SEA, SEA)):
            path = QPainterPath()
            for ring in shapes.visible(self.scale, left, top, self.width(), self.height()):
                path.addPolygon(QPolygonF([QPointF(x, y) for x, y in ring.tolist()]))
                path.closeSubpath()
            p.setPen(QPen(line, 0.8))
            p.setBrush(fill)
            p.drawPath(path)
        self._draw_cities(p, world, left, top)
        p.end()
        self._back = (key, pm)
        return pm

    def _draw_cities(self, p: QPainter, world: World, left: float, top: float):
        """The most important cities among those in the window, as long as there is room for their names."""
        at = world.city_xy * self.scale - (left, top)
        seen = np.flatnonzero((at[:, 0] > 0) & (at[:, 0] < self.width()) & (at[:, 1] > 8) &
                              (at[:, 1] < self.height() - 8))
        font = QFont(self.font())
        font.setPixelSize(11)
        p.setFont(font)
        fm = QFontMetricsF(font)
        # the photos cover the names below them, and say themselves where they are
        photos = [self._bubble(g).adjusted(-14, -8, 14, 20) for g in self.groups()]
        photos = [r for r in photos if r.intersects(QRectF(self.rect()))]
        used: list[QRectF] = []
        for i in seen[:300].tolist():
            x, y = at[i]
            name = world.city_name(i)
            box = QRectF(x - 4, y - fm.height() / 2 - 2, fm.horizontalAdvance(name) + 14, fm.height() + 4)
            if box.right() > self.width() or any(box.adjusted(-14, -7, 14, 7).intersects(u) for u in used) \
                    or any(box.intersects(r) for r in photos):
                continue
            used.append(box)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 120))
            p.drawEllipse(QPointF(x, y), 1.8, 1.8)
            p.setPen(QColor(255, 255, 255, 120))
            p.drawText(QPointF(x + 6, y + fm.ascent() / 2 - 1), name)
            if len(used) >= 45:
                break

    def _draw_group(self, p: QPainter, g: Group, r: QRectF, name: str):
        e = self.entries[g.members[0]]  # the most recent one
        chosen = bool(self.selected) and e.path in self.selected
        frame = QPainterPath()
        frame.addRoundedRect(r, 9, 9)
        p.fillPath(frame, QColor(44, 44, 46))
        pm = self.provider.get(e.path, e.mtime)
        if pm is not None:
            p.save()
            p.setClipPath(frame)
            p.drawPixmap(r.toRect(), pm, _cover_rect(pm.size(), r.toRect()))
            p.restore()
        if self.online:  # the white frame would be lost on the light map
            p.strokePath(frame, QPen(QColor(0, 0, 0, 120), 5))
        p.setPen(QPen(ACCENT if chosen else Qt.GlobalColor.white, 3 if chosen else 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(frame)
        font = QFont(self.font())
        font.setPixelSize(11)
        font.setBold(True)
        p.setFont(font)
        fm = QFontMetricsF(font)
        if len(g.members) > 1:
            text = f"{len(g.members)}"
            w = max(20.0, fm.horizontalAdvance(text) + 12)
            badge = QRectF(r.right() - w + 8, r.top() - 8, w, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ACCENT)
            p.drawRoundedRect(badge, 10, 10)
            p.setPen(Qt.GlobalColor.white)
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
        if name:
            text = fm.elidedText(name, Qt.TextElideMode.ElideRight, CELL[0] - 14)
            w = fm.horizontalAdvance(text) + 10
            label = QRectF(r.center().x() - w / 2, r.bottom() + 4, w, 16)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(20, 20, 22, 215))
            p.drawRoundedRect(label, 5, 5)
            p.setPen(Qt.GlobalColor.white)
            p.drawText(label, Qt.AlignmentFlag.AlignCenter, text)


class PinMap(MapWidget):
    """A single photo: a pin with its tip on the exact point."""

    online_close = float(SIDE * 2 ** 16)

    def groups(self) -> list[Group]:
        return []

    def _draw_photos(self, p: QPainter):
        for x, y in self.xy.tolist():
            tip = self._screen(x, y)
            path = QPainterPath(tip)
            path.cubicTo(tip + QPointF(-8, -14), tip + QPointF(-14, -20), tip + QPointF(-14, -28))
            path.arcTo(QRectF(tip.x() - 14, tip.y() - 42, 28, 28), 180, -180)
            path.cubicTo(tip + QPointF(14, -20), tip + QPointF(8, -14), tip)
            p.setPen(QPen(Qt.GlobalColor.white, 2))
            p.setBrush(QColor(255, 69, 58))
            p.drawPath(path)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(Qt.GlobalColor.white)
            p.drawEllipse(tip + QPointF(0, -28), 5, 5)


class PhotoMapDialog(QDialog):
    """Where a photo was taken."""

    def __init__(self, entry: Entry, at: tuple[float, float], provider: ThumbnailProvider | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Position of {name}", name=entry.name))
        self.resize(860, 620)
        place = Place(*at, *World.get().nearest_cities([at])[0])
        self.title = QLabel(" · ".join(x for x in (place_name([place]), f"{at[0]:.5f}, {at[1]:.5f}") if x))
        self.title.setObjectName("tagHeader")
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.map = PinMap(provider)
        self.map.set_photos([entry], [place])
        top = QHBoxLayout()
        top.setContentsMargins(0, 6, 16, 6)
        top.addWidget(self.title, 1)
        for b in zoom_buttons(self.map, tr("Centre")):
            top.addWidget(b)
        hint = QLabel(tr("This map is approximate. To see the streets, turn on the online map in Settings → Map."))
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        hint.setVisible(not self.map.online)
        close_b = QPushButton(tr("Close"))
        close_b.clicked.connect(self.accept)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(16, 10, 16, 12)
        bottom.addWidget(hint, 1)
        if self.map.online:
            bottom.addStretch(1)
        bottom.addWidget(close_b)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(top)
        lay.addWidget(self.map, 1)
        lay.addLayout(bottom)
        self.map.setFocus()


def zoom_buttons(m: MapWidget, all_text: str) -> list[QPushButton]:
    out_b, in_b, all_b = QPushButton("−"), QPushButton("+"), QPushButton(all_text)
    out_b.setToolTip(tr("Zoom out"))
    in_b.setToolTip(tr("Zoom in"))
    out_b.clicked.connect(lambda: m.zoom(1 / 2))
    in_b.clicked.connect(lambda: m.zoom(2))
    all_b.clicked.connect(m.show_all)
    for b in (out_b, in_b, all_b):
        b.setProperty("compact", True)
        b.setAutoDefault(False)
    return [out_b, in_b, all_b]


class MapView(QWidget):
    """The map with the photos of the chosen group beside it. The positions are read from the files the first
    time the map is opened, and then only for the new or modified photos."""

    actions_requested = Signal(object)  # where the menu goes on the screen

    def __init__(self, provider: ThumbnailProvider, cache: DateCache, grid: MediaGrid, parent=None):
        super().__init__(parent)
        self.cache, self.grid = cache, grid
        self.root = ""
        self.all: list[Entry] = []
        self.task: Task | None = None
        self.found: dict[str, Place | None] = {}  # positions known so far
        self._versions: dict[str, float] = {}     # {path: mtime} of the files whose position has been asked
        self._active = False    # the map has been opened: its positions are kept up to date
        self._drawn = 0.0
        self._title = ""

        self.map = MapWidget(provider)
        self.map.clicked.connect(self.open_group)
        self.info = QLabel()
        self.info.setObjectName("hint")
        head = QWidget()
        head.setObjectName("mapHead")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(16, 6, 16, 6)
        hl.addWidget(self.info, 1)
        for b in zoom_buttons(self.map, tr("Show all")):
            hl.addWidget(b)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)
        ll.addWidget(head)
        ll.addWidget(self.map, 1)

        self.side = QWidget()
        self.title = QLabel()
        self.title.setObjectName("tagHeader")
        close_b = QPushButton(tr("Close"))
        close_b.setProperty("compact", True)
        close_b.clicked.connect(self.close_group)
        # the same menu as the right click, for the selected photos
        self.actions_b = QPushButton(tr("Actions…"))
        self.actions_b.setProperty("compact", True)
        self.actions_b.setToolTip(tr("What can be done with the selected photos"))
        self.actions_b.setEnabled(False)
        self.actions_b.clicked.connect(self._actions)
        grid.selectionModel().selectionChanged.connect(self._sync_actions)
        grid.model_.modelReset.connect(self._sync_actions)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 16, 0)
        top.addWidget(self.title, 1)
        top.addWidget(self.actions_b)
        top.addWidget(close_b)
        sl = QVBoxLayout(self.side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        sl.addLayout(top)
        sl.addWidget(grid, 1)
        self.side.hide()
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(self.side)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([600, 400])
        split.setChildrenCollapsible(False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)

    def _sync_actions(self, *_):
        self.actions_b.setEnabled(bool(self.grid.selected_entries()))

    def _actions(self):
        at = self.actions_b.mapToGlobal(self.actions_b.rect().bottomLeft())
        self.actions_requested.emit(at)

    def showEvent(self, e):
        super().showEvent(e)
        self.activate()

    # --- photos ------------------------------------------------------------
    def set_entries(self, root: str, entries: list[Entry]):
        """The photos of the library (without the private ones)."""
        if root != self.root:
            self.close_group()
            self.found, self._versions = {}, {}
            self.map._moved = False
        self.root, self.all = root, entries
        if self._active:
            self._read()

    def activate(self):
        if not self._active:
            self._active = True
            self._read()

    def _read(self):
        if not self.root:  # no library yet: the page says so
            return
        now = {e.path: e.mtime for e in self.all}
        if any(self._versions.get(p) != m for p, m in now.items()):
            if self.task:  # it was reading an older list
                self.task.cancel()
            root, entries, cache = self.root, list(self.all), self.cache
            found = self.found = {p: v for p, v in self.found.items() if now.get(p) == self._versions.get(p)}
            self._versions = now
            task = self.task = Task(lambda task: read_places(
                root, entries, cache, found, lambda d, t: task.report("", d, t), task.is_cancelled))
            task.progress.connect(lambda _phase, done, total, t=task: t is self.task and self._progress(done, total))
            task.finished.connect(lambda _r, t=task: t is self.task and self._finished())
            task.failed.connect(lambda msg, t=task: t is self.task and self._finished(msg))
            task.start()
        self._show()

    def _progress(self, done: int, total: int):
        if time.monotonic() - self._drawn > 2:  # the photos appear while the others are being read
            self._show()
        self.info.setText(tr("Reading the positions… {done}/{total}", done=done, total=total) +
                          self.task.time_left())

    def _finished(self, error: str = ""):
        self.task = None
        self._show()
        if error:
            self._versions = {}  # tried again next time
            self.info.setText(tr("Error: {error}", error=error))

    def _show(self):
        self._drawn = time.monotonic()
        found = dict(self.found)  # the thread may be adding others
        placed = [e for e in self.all if found.get(e.path)]
        self.map.set_photos(placed, [found[e.path] for e in placed])
        if self.task:
            self.info.setText(tr("Reading the positions…"))
        else:
            n = len(self.all) - len(placed)
            self.info.setText(" · ".join((
                trn(len(placed), "{n} photo on the map", "{n} photos on the map"),
                trn(n, "{n} without position", "{n} without position"))))
        if not self.side.isHidden():  # photos deleted, or made private, in the meantime
            self._show_group([e for e in placed if e.path in self.map.selected], keep_view=True)

    # --- group ---------------------------------------------------------------
    def open_group(self, g: Group):
        self._title = self.map.name_of(g)
        self._show_group([self.map.entries[i] for i in g.members])

    def _show_group(self, items: list[Entry], keep_view: bool = False):
        if not items:
            self.close_group()
            return
        self.title.setText(" · ".join(x for x in (self._title, photo_count(len(items))) if x))
        self.map.selected = frozenset(e.path for e in items)
        self.map.update()
        self.side.show()
        if keep_view:
            self.grid.update_items(items)
        else:
            self.grid.set_items(items)

    def close_group(self):
        self.side.hide()
        self.map.selected = frozenset()
        self.map.update()
        if self.grid.model_.items:
            self.grid.set_items([])
