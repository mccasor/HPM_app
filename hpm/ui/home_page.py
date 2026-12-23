"""Home page: photos of today and of the days around it in the past years, and some Favorites.

The groups are only a way of looking at the library: no album, folder or file is created or changed."""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
                               QWidget)

from ..core import memories
from ..core.library import Entry
from ..core.tags import FAVORITE
from ..i18n import tr, trn
from .grid import MediaDelegate, _cover_rect
from .icons import play_icon
from .library_page import LibraryPage
from .tags_ui import FlowLayout
from .viewer import Viewer
from .widgets import run_modal

CELL, GAP = 150, 6
FAVORITES = 40  # photos picked every day; the strip shows those that fit


def item_count(entries: list[Entry]) -> str:
    videos = sum(e.is_video for e in entries)
    parts = []
    if len(entries) > videos:
        parts.append(trn(len(entries) - videos, "1 photo", "{n} photos"))
    if videos:
        parts.append(trn(videos, "1 video", "{n} videos"))
    return " · ".join(parts)


class _Painted(QWidget):
    """Base of the widgets that paint thumbnails: it repaints when one of them is ready."""

    def __init__(self, entries: list[Entry], provider, parent=None):
        super().__init__(parent)
        self.entries = entries
        self.provider = provider
        self._paths = {e.path for e in entries}
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        provider.ready.connect(self._ready)

    def _ready(self, path: str):
        if path in self._paths:
            self.update()

    def _paint_photo(self, p: QPainter, r: QRect, e: Entry, radius: float, dark: float = 0):
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(r), radius, radius)
        p.setClipPath(clip)
        p.fillRect(r, QColor(44, 44, 46))
        pm = self.provider.get(e.path, e.mtime)
        if pm is not None:
            p.drawPixmap(r, pm, _cover_rect(pm.size(), r))
        if dark:
            p.fillRect(r, QColor(0, 0, 0, int(255 * dark)))
        p.restore()

    @staticmethod
    def _paint_focus(p: QPainter, r: QRect, radius: float):
        p.setPen(QPen(QColor(10, 132, 255), 3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(r).adjusted(1.5, 1.5, -1.5, -1.5), radius, radius)


class PhotoStrip(_Painted):
    """One row of photos, as many as fit. With `overflow` the last one says how many are left."""

    opened = Signal(int)

    def __init__(self, entries, provider, overflow: bool = True, parent=None):
        super().__init__(entries, provider, parent)
        self.overflow = overflow
        self.current = 0
        self.setFixedHeight(CELL)
        self.setMinimumWidth(CELL)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(item_count(entries))

    def shown(self) -> int:
        return min(len(self.entries), max(1, (self.width() + GAP) // (CELL + GAP)))

    def _cell(self, i: int) -> QRect:
        return QRect(i * (CELL + GAP), 0, CELL, CELL)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        n = self.shown()
        for i in range(n):
            r, e = self._cell(i), self.entries[i]
            left = len(self.entries) - n
            more = self.overflow and left > 0 and i == n - 1
            self._paint_photo(p, r, e, 8, 0.55 if more else 0)
            if more:
                f = QFont(p.font())
                f.setPointSizeF(17)
                f.setBold(True)
                p.setFont(f)
                p.setPen(Qt.GlobalColor.white)
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, f"+{left + 1}")
            elif e.is_video:
                MediaDelegate._paint_play(None, p, r)
            if self.hasFocus() and i == self.current:
                self._paint_focus(p, r, 8)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            for i in range(self.shown()):
                if self._cell(i).contains(e.position().toPoint()):
                    self.current = i
                    QTimer.singleShot(0, lambda: self.opened.emit(i))  # after the mouse event has finished
                    return

    def keyPressEvent(self, e):
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(e.key())
        if step:
            self.current = max(0, min(self.shown() - 1, self.current + step))
            self.update()
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.opened.emit(min(self.current, self.shown() - 1))
        else:
            super().keyPressEvent(e)


class MemoryCard(_Painted):
    """Cover of a group, with its days and how many photos it has."""

    opened = Signal()

    def __init__(self, entries, provider, parent=None):
        super().__init__(entries, provider, parent)
        photos = [e for e in entries if not e.is_video]
        self.cover = (photos or entries)[len(photos or entries) // 2]
        self._paths = {self.cover.path}
        self.title = memories.range_label(entries[0].date, entries[-1].date)
        self.count = item_count(entries)
        self.setFixedSize(240, 170)
        self.setAccessibleName(f"{self.title}, {self.count}")
        self.setToolTip(f"{self.title}\n{self.count}")

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        r = self.rect()
        self._paint_photo(p, r, self.cover, 12)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(r), 12, 12)
        shade = QLinearGradient(QPointF(0, r.height() * 0.45), QPointF(0, r.height()))
        shade.setColorAt(0, QColor(0, 0, 0, 0))
        shade.setColorAt(1, QColor(0, 0, 0, 210))
        p.fillPath(clip, shade)
        p.setPen(Qt.GlobalColor.white)
        f = QFont(p.font())
        f.setBold(True)
        p.setFont(f)
        text = r.adjusted(14, 0, -14, -30)
        align = Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft
        p.drawText(text, align | Qt.TextFlag.TextWordWrap, self.title)
        f.setBold(False)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255, 190))
        p.drawText(r.adjusted(14, 0, -14, -11), align, self.count)
        if self.hasFocus():
            self._paint_focus(p, r, 12)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            QTimer.singleShot(0, self.opened.emit)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.opened.emit()
        else:
            super().keyPressEvent(e)


class _Cards(QWidget):
    """Cards in rows that wrap. The height is set for the current width: a scroll area would otherwise
    reserve the one needed by the narrowest page, with an empty space below."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.flow = FlowLayout(self, spacing=12)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.setFixedHeight(self.flow.heightForWidth(self.width()))


class HomePage(QWidget):
    organize_requested = Signal()
    choose_requested = Signal()
    favorites_requested = Signal()

    def __init__(self, library: LibraryPage, parent=None):
        super().__init__(parent)
        self.library = library
        self.provider = library.provider
        self.tags = library.tags
        self.today = date.today  # replaced in the tests
        self._shown_day: date | None = None
        self._dirty = True

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.scroll)
        library.changed.connect(self.invalidate)
        self._favorites: list[str] = []
        self.tags.changed.connect(self._tags_changed)
        # if the app stays open past midnight
        QTimer(self, interval=60_000, timeout=self._check_day).start()

    # --- updating ------------------------------------------------------------
    def invalidate(self):
        """The library has changed: the page is rebuilt when it is seen."""
        self._dirty = True
        if self.isVisible():
            self.rebuild()

    def _tags_changed(self):
        if self._favorite_keys() != self._favorites:
            self.invalidate()

    def _favorite_keys(self) -> list[str]:
        return sorted(self.tags.paths_with([FAVORITE]))

    def _check_day(self):
        if self.today() != self._shown_day:
            self.invalidate()

    def showEvent(self, e):
        super().showEvent(e)
        if self._dirty or self.today() != self._shown_day:
            self.rebuild()

    def rebuild(self):
        self._dirty = False
        self._shown_day = today = self.today()
        self._favorites = self._favorite_keys()
        pos = self.scroll.verticalScrollBar().value()
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(24, 18, 24, 24)
        lay.setSpacing(12)
        title = QLabel(tr("Today, {day}", day=memories.day_label(today)))
        title.setObjectName("pageTitle")
        lay.addWidget(title)
        if self.library.index is None:
            self._no_library(lay)
        else:
            self._memories(lay, self.library.public, today)
        lay.addStretch(1)
        old = self.scroll.takeWidget()
        if old is not None:
            old.hide()
            old.deleteLater()
        self.scroll.setWidget(content)
        self.scroll.verticalScrollBar().setValue(pos)

    # --- contents ------------------------------------------------------------
    def _no_library(self, lay: QVBoxLayout):
        if self.library.task or self.library.unreachable:  # being read, or its drive is disconnected
            text = QLabel(self.library.empty.text())
            text.setObjectName("hint")
            lay.addWidget(text)
            if self.library.unreachable and not self.library.task:
                b = QPushButton(tr("Refresh"))
                b.clicked.connect(self.library.refresh)
                self._row(lay, b)
            return
        text = QLabel(tr("Choose the folder with your photos: here you will find the ones taken on this day in the "
                         "past years, those of the days around it and your Favorites."))
        text.setObjectName("hint")
        text.setWordWrap(True)
        lay.addWidget(text)
        choose = QPushButton(tr("Choose folder…"))
        choose.setObjectName("primary")
        choose.clicked.connect(self.choose_requested)
        organize = QPushButton(tr("Organize the photos first…"))
        organize.clicked.connect(self.organize_requested)
        self._row(lay, choose, organize)

    @staticmethod
    def _row(lay: QVBoxLayout, *widgets):
        row = QHBoxLayout()
        for w in widgets:
            row.addWidget(w)
        row.addStretch(1)
        lay.addLayout(row)

    @staticmethod
    def _section(lay: QVBoxLayout, text: str, *buttons):
        label = QLabel(text)
        label.setObjectName("emptyTitle")
        row = QHBoxLayout()
        row.setContentsMargins(0, 14, 0, 0)
        row.addWidget(label)
        row.addStretch(1)
        for b in buttons:
            b.setProperty("compact", True)
            row.addWidget(b)
        lay.addLayout(row)

    def _play_button(self, entries: list[Entry], text: str = "") -> QPushButton:
        b = QPushButton(play_icon(), text or tr("Slideshow"))
        b.setProperty("compact", True)
        b.clicked.connect(lambda: self.open(entries, 0, slideshow=True))
        return b

    def _memories(self, lay: QVBoxLayout, entries: list[Entry], today: date):
        years = memories.on_this_day(entries, today)
        near = memories.nearby(entries, today)
        everything = [e for _, group in years for e in group]
        if years:
            self._section(lay, tr("On this day"), *(
                [self._play_button(everything, tr("Slideshow of every year"))] if len(years) > 1 else []))
        for year, group in years:
            ago = today.year - year
            head = QLabel(f"<b>{year}</b> &nbsp;·&nbsp; " + trn(ago, "1 year ago", "{n} years ago")
                          + f" &nbsp;·&nbsp; {item_count(group)}")
            row = QHBoxLayout()
            row.addWidget(head)
            row.addStretch(1)
            row.addWidget(self._play_button(group))
            lay.addLayout(row)
            strip = PhotoStrip(group, self.provider)
            strip.opened.connect(lambda i, group=group: self.open(group, i))
            lay.addWidget(strip)
        if near:
            if not years:
                none = QLabel(tr("No photos taken on this day in the past years: here are the closest days."))
                none.setObjectName("hint")
                none.setWordWrap(True)
                lay.addWidget(none)
            self._section(lay, tr("Around this day"))
            box = _Cards()
            for group in near:
                card = MemoryCard(group, self.provider)
                card.opened.connect(lambda group=group: self.open(group, 0))
                box.flow.addWidget(card)
            lay.addWidget(box)
        if not years and not near:
            none = QLabel(tr("There are no photos from the past years in this library yet."))
            none.setObjectName("hint")
            lay.addWidget(none)

        keys = set(self._favorites)
        favorites = [e for e in entries if self.tags.key(e.path) in keys] if keys else []
        if favorites:
            see_all = QPushButton(tr("See all ({n})", n=len(favorites)))
            see_all.clicked.connect(self.favorites_requested)
            chosen = memories.pick(favorites, FAVORITES, today)
            self._section(lay, tr("Favorites"), self._play_button(chosen), see_all)
            strip = PhotoStrip(chosen, self.provider, overflow=False)
            strip.opened.connect(lambda i: self.open(chosen, i))
            lay.addWidget(strip)
        else:
            self._section(lay, tr("Favorites"))
            hint = QLabel(tr("Press . (period) on the photos you like best: you will find some of them here every day."))
            hint.setObjectName("hint")
            hint.setWordWrap(True)
            lay.addWidget(hint)

    def open(self, entries: list[Entry], index: int, slideshow: bool = False):
        run_modal(Viewer(list(entries), index, self.provider, self.window(), tags=self.tags, slideshow=slideshow))
