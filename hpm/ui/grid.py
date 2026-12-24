"""Thumbnail grid: folders and photos, with a popup showing the month while scrolling."""
from __future__ import annotations

import os
from dataclasses import dataclass

from PySide6.QtCore import (QAbstractListModel, QMimeData, QEasingCurve, QModelIndex, QPoint, QPointF, QPropertyAnimation,
                            QRect, QRectF, QSize, Qt, QTimer, Signal)
from PySide6.QtGui import QBrush, QColor, QDrag, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (QAbstractItemView, QGraphicsOpacityEffect, QLabel, QListView,
                               QStyle, QStyledItemDelegate)

from ..i18n import trn
from ..core.library import Entry
from ..core.media import format_date, month_label
from ..core.tags import FAVORITE
from .icons import heart_path
from .thumbnails import ThumbnailProvider


@dataclass
class FolderItem:
    path: str
    count: int
    cover: Entry | None
    private: bool = False  # “private” folder: no cover, only the padlock

    @property
    def name(self) -> str:
        return os.path.basename(self.path.rstrip("\\/")) or self.path


ItemRole = Qt.ItemDataRole.UserRole + 1


class MediaModel(QAbstractListModel):
    def __init__(self, provider: ThumbnailProvider, parent=None):
        super().__init__(parent)
        self.provider = provider
        self.items: list[FolderItem | Entry] = []
        self._row_of: dict[str, list[int]] = {}
        provider.ready.connect(self._on_thumb)

    def set_items(self, items):
        self.beginResetModel()
        self.items = list(items)
        self._reindex()
        self.endResetModel()

    def _reindex(self):
        self._row_of = {}
        for i, it in enumerate(self.items):
            key = it.cover.path if isinstance(it, FolderItem) and it.cover else getattr(it, "path", None)
            if key:
                self._row_of.setdefault(key, []).append(i)

    def remove_paths(self, paths: set[str]) -> int:
        """Removes the given photos without resetting the model (the view stays where it was)."""
        rows = [i for i, it in enumerate(self.items) if isinstance(it, Entry) and it.path in paths]
        removed = 0
        while rows:  # from the bottom, a block of consecutive rows at a time
            last = first = rows.pop()
            while rows and rows[-1] == first - 1:
                first = rows.pop()
            self.beginRemoveRows(QModelIndex(), first, last)
            del self.items[first:last + 1]
            self.endRemoveRows()
            removed += last - first + 1
        if removed:
            self._reindex()
        return removed

    def replace_entries(self, by_path: dict[str, Entry]):
        """Updates the given entries (e.g. rotated photo: its modification date changes)."""
        for i, it in enumerate(self.items):
            if isinstance(it, Entry) and it.path in by_path:
                self.items[i] = by_path[it.path]
                idx = self.index(i)
                self.dataChanged.emit(idx, idx)

    def entries(self) -> list[Entry]:
        return [it for it in self.items if isinstance(it, Entry)]

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemFlag.ItemIsDragEnabled if index.isValid() else flags

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        it = self.items[index.row()]
        if role == ItemRole:
            return it
        if role == Qt.ItemDataRole.DisplayRole:
            return it.name
        if role == Qt.ItemDataRole.ToolTipRole:
            if isinstance(it, FolderItem):
                return f"{it.name}\n" + trn(it.count, "1 item", "{n} items")
            return f"{it.name}\n{format_date(it.date)}"
        return None

    def _on_thumb(self, path: str):
        for row in self._row_of.get(path, ()):
            idx = self.index(row)
            self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.DecorationRole])


def _cover_rect(src: QSize, dst: QRect) -> QRect:
    """Central crop of `src` with the proportions of `dst` ('cover' fill)."""
    if src.width() <= 0 or src.height() <= 0:
        return QRect()
    sr, dr = src.width() / src.height(), dst.width() / max(1, dst.height())
    if sr > dr:
        w = int(src.height() * dr)
        return QRect((src.width() - w) // 2, 0, w, src.height())
    h = int(src.width() / dr)
    return QRect(0, (src.height() - h) // 2, src.width(), h)


class MediaDelegate(QStyledItemDelegate):
    PAD = 2

    def __init__(self, provider: ThumbnailProvider, parent=None, tags=None):
        super().__init__(parent)
        self.provider = provider
        self.tags = tags
        self.cell = 180
        self.month_marks = False  # month label on the first photo of each month

    def sizeHint(self, option, index):
        return QSize(self.cell, self.cell)

    def paint(self, p: QPainter, option, index):
        it = index.data(ItemRole)
        r = option.rect.adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(r), 6, 6)
        p.setClipPath(clip)
        p.fillRect(r, QColor(44, 44, 46))

        entry = it.cover if isinstance(it, FolderItem) and not it.private else \
            (None if isinstance(it, FolderItem) else it)
        pm = self.provider.get(entry.path, entry.mtime) if entry else None
        if pm is not None:
            p.drawPixmap(r, pm, _cover_rect(pm.size(), r))
        elif entry and self.provider.is_failed(entry.path):
            p.setPen(QColor(140, 140, 150))
            p.drawText(r.adjusted(6, 0, -6, -6), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter,
                       p.fontMetrics().elidedText(entry.name, Qt.TextElideMode.ElideMiddle, r.width() - 12))

        if isinstance(it, FolderItem):
            self._paint_folder(p, r, it, pm is not None)
        elif it.is_video:
            self._paint_play(p, r)
        if isinstance(it, Entry) and self.tags is not None:
            names = self.tags.tags_of(it.path)
            if FAVORITE in names:
                self._paint_heart(p, r)
                names = [n for n in names if n != FAVORITE]
            if names and r.width() >= 100:
                self._paint_tags(p, r, names)
        if isinstance(it, Entry) and self.month_marks and self._starts_month(index, it):
            self._paint_month(p, r, it)

        p.setClipping(False)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if selected:
            p.setPen(QPen(QColor(10, 132, 255), 3))
            p.setBrush(QColor(10, 132, 255, 50))
            p.drawRoundedRect(QRectF(r).adjusted(1.5, 1.5, -1.5, -1.5), 6, 6)
            if isinstance(it, Entry):
                self._paint_check(p, r)
        elif option.state & QStyle.StateFlag.State_MouseOver:
            p.fillRect(r, QColor(255, 255, 255, 18))
        p.restore()

    @staticmethod
    def _starts_month(index, it: Entry) -> bool:
        if index.row() == 0:
            return True
        prev = index.model().index(index.row() - 1).data(ItemRole)
        return not isinstance(prev, Entry) or (prev.date.year, prev.date.month) != (it.date.year, it.date.month)

    def _paint_month(self, p: QPainter, r: QRect, it: Entry):
        f = QFont(p.font())
        f.setPointSizeF(max(8.0, min(10.5, r.width() / 18)))
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()
        text = fm.elidedText(month_label(it.date), Qt.TextElideMode.ElideRight, r.width() - 24)
        w, h = fm.horizontalAdvance(text) + 18, fm.height() + 8
        pill = QRectF(r.left() + 6, r.top() + 6, w, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(30, 30, 30, 215))
        p.drawRoundedRect(pill, h / 2, h / 2)
        p.setPen(Qt.GlobalColor.white)
        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_check(self, p: QPainter, r: QRect):
        d = max(18.0, min(26.0, r.width() * 0.14))
        c = QRectF(r.right() - d - 6, r.top() + 6, d, d)
        p.setPen(QPen(Qt.GlobalColor.white, 1.5))
        p.setBrush(QColor(10, 132, 255))
        p.drawEllipse(c)
        pen = QPen(Qt.GlobalColor.white, max(2.0, d / 9), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                   Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(c.left() + d * 0.27, c.top() + d * 0.52),
                                  QPointF(c.left() + d * 0.44, c.top() + d * 0.69),
                                  QPointF(c.left() + d * 0.74, c.top() + d * 0.34)]))

    def _paint_folder(self, p: QPainter, r: QRect, it: FolderItem, has_cover: bool):
        if it.private:
            self._lock_icon(p, r)
        elif not has_cover:
            self._folder_icon(p, r)
        grad = QLinearGradient(0, r.bottom() - r.height() * 0.5, 0, r.bottom())
        grad.setColorAt(0, QColor(0, 0, 0, 0))
        grad.setColorAt(1, QColor(0, 0, 0, 200))
        p.fillRect(r, QBrush(grad))
        f = QFont(p.font())
        f.setBold(True)
        f.setPointSizeF(max(9.0, min(13.0, r.width() / 16)))
        p.setFont(f)
        p.setPen(Qt.GlobalColor.white)
        text_r = r.adjusted(10, 0, -10, -26)
        name = p.fontMetrics().elidedText(it.name, Qt.TextElideMode.ElideRight, text_r.width())
        p.drawText(text_r, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft, name)
        f.setBold(False)
        f.setPointSizeF(max(8.0, f.pointSizeF() - 2))
        p.setFont(f)
        p.setPen(QColor(220, 220, 225))
        line_h = p.fontMetrics().height()
        base = r.bottom() - 8
        ih = line_h * 0.62
        iw = ih * 1.3
        iy = base - line_h / 2 - ih / 2
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(246, 200, 90))
        p.drawRoundedRect(QRectF(r.left() + 10, iy, iw * 0.45, ih * 0.35), 1.5, 1.5)
        p.drawRoundedRect(QRectF(r.left() + 10, iy + ih * 0.18, iw, ih * 0.82), 2, 2)
        p.restore()
        p.drawText(r.adjusted(int(16 + iw), 0, -10, -8), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft,
                   trn(it.count, "1 item", "{n} items"))

    def _lock_icon(self, p: QPainter, r: QRect):
        w = r.width() * 0.26
        x = r.center().x() - w / 2
        y = r.center().y() - r.height() * 0.12
        p.setPen(QPen(QColor(200, 205, 215), max(2.0, w * 0.13), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        arc = QRectF(x + w * 0.18, y - w * 0.62, w * 0.64, w * 0.9)
        p.drawArc(arc, 0, 180 * 16)
        p.drawLine(QPointF(arc.left(), arc.center().y()), QPointF(arc.left(), y))
        p.drawLine(QPointF(arc.right(), arc.center().y()), QPointF(arc.right(), y))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(200, 205, 215))
        p.drawRoundedRect(QRectF(x, y, w, w * 0.78), w * 0.12, w * 0.12)
        p.setBrush(QColor(44, 44, 46))
        p.drawEllipse(QPointF(x + w / 2, y + w * 0.36), w * 0.09, w * 0.09)

    def _folder_icon(self, p: QPainter, r: QRect):
        w = r.width() * 0.42
        h = w * 0.72
        x = r.center().x() - w / 2
        y = r.center().y() - h / 2 - r.height() * 0.08
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(232, 180, 70))
        p.drawRoundedRect(QRectF(x, y, w * 0.45, h * 0.3), 4, 4)
        p.setBrush(QColor(246, 200, 90))
        p.drawRoundedRect(QRectF(x, y + h * 0.15, w, h * 0.85), 5, 5)

    def _paint_tags(self, p: QPainter, r: QRect, names: list[str]):
        f = QFont(p.font())
        f.setPointSizeF(8.5)
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()
        text = names[0] if len(names) == 1 else f"{names[0]}  +{len(names) - 1}"
        text = fm.elidedText(text, Qt.TextElideMode.ElideRight, r.width() - 34)
        w, h = fm.horizontalAdvance(text) + 22, fm.height() + 6
        pill = QRectF(r.left() + 6, r.bottom() - h - 6, w, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(20, 22, 28, 200))
        p.drawRoundedRect(pill, h / 2, h / 2)
        p.setBrush(QColor(255, 196, 70))
        p.drawEllipse(QPointF(pill.left() + 9, pill.center().y()), 3, 3)
        p.setPen(Qt.GlobalColor.white)
        p.drawText(pill.adjusted(16, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)

    def _paint_heart(self, p: QPainter, r: QRect):
        d = max(14.0, min(22.0, r.width() * 0.12))
        box = QRectF(r.right() - d - 7, r.bottom() - d - 7, d, d * 0.94)
        p.setPen(QPen(QColor(0, 0, 0, 120), 2.5))
        p.setBrush(Qt.GlobalColor.white)
        path = heart_path(box)
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPath(path)

    def _paint_play(self, p: QPainter, r: QRect):
        d = max(24.0, min(44.0, r.width() * 0.22))
        c = QRectF(r.center().x() - d / 2, r.center().y() - d / 2, d, d)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 140))
        p.drawEllipse(c)
        p.setBrush(Qt.GlobalColor.white)
        tri = QPolygonF([QPointF(c.left() + d * 0.38, c.top() + d * 0.28),
                         QPointF(c.left() + d * 0.38, c.bottom() - d * 0.28),
                         QPointF(c.right() - d * 0.24, c.center().y())])
        p.drawPolygon(tri)


class MediaGrid(QListView):
    """Grid list that fills the available width."""

    activatedItem = Signal(object)  # FolderItem or Entry
    dropped = Signal(int)  # the selected photos were dragged before this row (see enable_reorder)

    def __init__(self, provider: ThumbnailProvider, show_date_popup: bool = False, parent=None, tags=None):
        super().__init__(parent)
        self.provider = provider
        self.model_ = MediaModel(provider, self)
        self.delegate = MediaDelegate(provider, self, tags)
        self.delegate.month_marks = show_date_popup
        if tags is not None:
            tags.changed.connect(self.viewport().update)
        self.setModel(self.model_)
        self.setItemDelegate(self.delegate)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(40)
        self.setMouseTracking(True)
        self.setSpacing(0)
        self.setFrameShape(QListView.Shape.NoFrame)
        self.setWordWrap(False)
        self.target_size = 180
        self._drop_row: int | None = None
        self.clicking = False  # a mouse button is being pressed or released on the photos
        self._shifting = False
        self.activated.connect(self._on_activated)

        self.popup = None
        if show_date_popup:
            self.popup = QLabel(self)
            self.popup.setObjectName("datePopup")
            self.popup.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.popup.hide()
            self._fx = QGraphicsOpacityEffect(self.popup)
            self.popup.setGraphicsEffect(self._fx)
            self._fade = QPropertyAnimation(self._fx, b"opacity", self)
            self._fade.setDuration(350)
            self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._fade.finished.connect(lambda: self._fx.opacity() < 0.05 and self.popup.hide())
            self._hide_timer = QTimer(self, singleShot=True, interval=1400)
            self._hide_timer.timeout.connect(self._fade_out)
            self.verticalScrollBar().valueChanged.connect(self._update_popup)

    def _mouse(self, handler, e):
        self.clicking = True
        try:
            handler(e)
        finally:
            self.clicking = False

    def mousePressEvent(self, e):
        self._mouse(super().mousePressEvent, e)

    def mouseMoveEvent(self, e):
        self._mouse(super().mouseMoveEvent, e)

    def mouseReleaseEvent(self, e):
        self._mouse(super().mouseReleaseEvent, e)

    def shift(self, dy: int):
        """Scrolls to keep the photos where they are on the screen when the grid itself moves."""
        self._shifting = True  # it isn't the user scrolling: the date isn't shown
        try:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + dy)
        finally:
            self._shifting = False

    def keyPressEvent(self, e):
        # on macOS Qt doesn't turn Enter into 'activated': we do it ourselves, the same on every system
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentIndex().isValid():
            self._on_activated(self.currentIndex())
            return
        super().keyPressEvent(e)

    def _on_activated(self, idx):
        # 'activated' arrives only once, both with the double click and from the keyboard. Opening (often
        # a modal dialog) starts after the mouse event: if it started inside it, on closing Qt would
        # finish handling the double click and the view could open again.
        item = idx.data(ItemRole)
        QTimer.singleShot(0, lambda: self.activatedItem.emit(item))

    def set_items(self, items):
        # the thumbnail queue is shared between the grids: it is emptied only if this grid is the
        # visible one (the others still have useful requests)
        if self.isVisible():
            self.provider.clear_pending()
        self.model_.set_items(items)
        self.scrollToTop()
        QTimer.singleShot(0, self.scrollToTop)  # after the new layout

    def update_items(self, items):
        """The same view with something changed: it stays where it was, and so does the selection of the photos
        that are still there."""
        items = list(items)
        if items == self.model_.items:
            self.viewport().update()  # thumbnails that failed may be tried again
            return
        bar = self.verticalScrollBar()
        pos = bar.value()
        left = {it.path for it in items}
        if [it for it in self.model_.items if it.path in left] == items:
            self.model_.remove_paths({it.path for it in self.model_.items if it.path not in left})
        else:
            self.model_.set_items(items)
        self.doItemsLayout()
        bar.setValue(pos)

    def set_target_size(self, px: int):
        self.target_size = px
        self._relayout()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relayout()
        if self.popup and self.popup.isVisible():
            self._place_popup()

    def _relayout(self):
        w = self.viewport().width()
        bar = self.verticalScrollBar()
        if not bar.isVisibleTo(self):  # Qt leaves room for it even when there are few photos
            w -= self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, bar)
        if w <= 0:
            return
        cols = max(1, round(w / self.target_size))
        cell = max(60, (w - 1) // cols)  # if the row fills the width exactly, Qt moves the last photo down
        if cell != self.delegate.cell:
            self.delegate.cell = cell
            self.setGridSize(QSize(cell, cell))
            self.model_.layoutChanged.emit()

    def selected_entries(self) -> list[Entry]:
        return [i.data(ItemRole) for i in self.selectedIndexes() if isinstance(i.data(ItemRole), Entry)]

    # --- dragging to change the order ----------------------------------------
    def enable_reorder(self):
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)

    def startDrag(self, _actions):
        if not self.selected_entries():
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData("application/x-hpm-order", b"1")
        drag.setMimeData(mime)
        pm = self.provider.get(self.selected_entries()[0].path)
        if pm is not None:
            drag.setPixmap(pm.scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation))
        drag.exec(Qt.DropAction.MoveAction)
        self._set_drop_row(None)

    def drop_row_at(self, pos: QPoint) -> int:
        """Row before which a photo dropped in `pos` goes."""
        idx = self.indexAt(pos)
        if not idx.isValid():  # empty space at the end of a row, or below the last one
            idx = self.indexAt(QPoint(self.delegate.cell // 2, pos.y()))
            if not idx.isValid():
                return self.model_.rowCount()
            cols = max(1, self.viewport().width() // self.delegate.cell)
            return min(self.model_.rowCount(), idx.row() + cols)
        return idx.row() + (pos.x() > self.visualRect(idx).center().x())

    def _set_drop_row(self, row: int | None):
        if row != self._drop_row:
            self._drop_row = row
            self.viewport().update()

    def dragEnterEvent(self, e):
        e.acceptProposedAction() if e.source() is self else e.ignore()

    def dragMoveEvent(self, e):
        if e.source() is not self:
            e.ignore()
            return
        pos = e.position().toPoint()
        self._set_drop_row(self.drop_row_at(pos))
        bar, edge = self.verticalScrollBar(), 40
        if pos.y() < edge:
            bar.setValue(bar.value() - 15)
        elif pos.y() > self.viewport().height() - edge:
            bar.setValue(bar.value() + 15)
        e.acceptProposedAction()

    def dragLeaveEvent(self, _e):
        self._set_drop_row(None)

    def dropEvent(self, e):
        if e.source() is not self:
            e.ignore()
            return
        row = self.drop_row_at(e.position().toPoint())
        self._set_drop_row(None)
        e.acceptProposedAction()
        QTimer.singleShot(0, lambda: self.dropped.emit(row))  # when the drag has finished

    def paintEvent(self, e):
        super().paintEvent(e)
        if self._drop_row is None or not self.model_.rowCount():
            return
        last = self._drop_row >= self.model_.rowCount()
        r = self.visualRect(self.model_.index(self.model_.rowCount() - 1 if last else self._drop_row))
        x = r.right() if last else r.left()
        p = QPainter(self.viewport())
        p.fillRect(QRect(max(0, x - 2), r.top() + 2, 4, r.height() - 4), QColor(10, 132, 255))

    # --- month/year popup --------------------------------------------------
    def top_left_entry(self) -> Entry | None:
        c = self.delegate.cell
        for dx in (c // 2, c + c // 2):
            idx = self.indexAt(QPoint(dx, c // 4))
            if idx.isValid():
                it = idx.data(ItemRole)
                if isinstance(it, Entry):
                    return it
        idx = self.indexAt(QPoint(c // 2, c // 4 + c))
        it = idx.data(ItemRole) if idx.isValid() else None
        return it if isinstance(it, Entry) else None

    def _update_popup(self):
        e = None if self._shifting else self.top_left_entry()
        if e is None:
            return
        self.popup.setText(month_label(e.date))
        self.popup.adjustSize()
        self._place_popup()
        if not self.popup.isVisible() or self._fx.opacity() < 1:
            self._fade.stop()
            self._fx.setOpacity(1.0)
            self.popup.show()
            self.popup.raise_()
        self._hide_timer.start()

    def _place_popup(self):
        vp = self.viewport().geometry()
        self.popup.move(vp.right() - self.popup.width() - 14, vp.top() + 14)

    def _fade_out(self):
        self._fade.stop()
        self._fade.setStartValue(self._fx.opacity())
        self._fade.setEndValue(0.0)
        self._fade.start()
