"""Griglia di miniature: cartelle e foto, con popup del mese durante lo scorrimento."""
from __future__ import annotations

import os
from dataclasses import dataclass

from PySide6.QtCore import (QAbstractListModel, QEasingCurve, QModelIndex, QPoint, QPointF, QPropertyAnimation,
                            QRect, QRectF, QSize, Qt, QTimer, Signal)
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (QAbstractItemView, QGraphicsOpacityEffect, QLabel, QListView,
                               QStyle, QStyledItemDelegate)

from ..core.library import Entry
from ..core.media import month_label
from .thumbnails import ThumbnailProvider


@dataclass
class FolderItem:
    path: str
    count: int
    cover: Entry | None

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
        """Toglie le foto indicate senza azzerare il modello (la vista resta dov'era)."""
        rows = [i for i, it in enumerate(self.items) if isinstance(it, Entry) and it.path in paths]
        for i in reversed(rows):
            self.beginRemoveRows(QModelIndex(), i, i)
            del self.items[i]
            self.endRemoveRows()
        if rows:
            self._reindex()
        return len(rows)

    def entries(self) -> list[Entry]:
        return [it for it in self.items if isinstance(it, Entry)]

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
                return f"{it.name}\n{it.count} elementi"
            return f"{it.name}\n{it.date:%d/%m/%Y %H:%M}"
        return None

    def _on_thumb(self, path: str):
        for row in self._row_of.get(path, ()):
            idx = self.index(row)
            self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.DecorationRole])


def _cover_rect(src: QSize, dst: QRect) -> QRect:
    """Ritaglio centrale di `src` con le proporzioni di `dst` (riempimento tipo 'cover')."""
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
        p.fillRect(r, QColor(44, 46, 52))

        entry = it.cover if isinstance(it, FolderItem) else it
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
        if isinstance(it, Entry) and self.tags is not None and r.width() >= 100:
            names = self.tags.tags_of(it.path)
            if names:
                self._paint_tags(p, r, names)

        p.setClipping(False)
        if option.state & QStyle.StateFlag.State_Selected:
            p.setPen(QPen(QColor(90, 160, 255), 3))
            p.setBrush(QColor(90, 160, 255, 50))
            p.drawRoundedRect(QRectF(r).adjusted(1.5, 1.5, -1.5, -1.5), 6, 6)
        elif option.state & QStyle.StateFlag.State_MouseOver:
            p.fillRect(r, QColor(255, 255, 255, 18))
        p.restore()

    def _paint_folder(self, p: QPainter, r: QRect, it: FolderItem, has_cover: bool):
        if not has_cover:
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
        p.drawText(r.adjusted(10, 0, -10, -8), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft,
                   f"📁  {it.count} elementi")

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
    """Lista a griglia che riempie la larghezza disponibile."""

    activatedItem = Signal(object)  # FolderItem o Entry

    def __init__(self, provider: ThumbnailProvider, show_date_popup: bool = False, parent=None, tags=None):
        super().__init__(parent)
        self.provider = provider
        self.model_ = MediaModel(provider, self)
        self.delegate = MediaDelegate(provider, self, tags)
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
        self.doubleClicked.connect(lambda idx: self.activatedItem.emit(idx.data(ItemRole)))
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

    def _on_activated(self, idx):
        # 'activated' arriva anche col doppio clic: lo usiamo solo per Invio
        from PySide6.QtWidgets import QApplication
        if QApplication.mouseButtons() == Qt.MouseButton.NoButton:
            self.activatedItem.emit(idx.data(ItemRole))

    def set_items(self, items):
        self.provider.clear_pending()
        self.model_.set_items(items)
        self.scrollToTop()
        QTimer.singleShot(0, self.scrollToTop)  # dopo il nuovo layout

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
        if w <= 0:
            return
        cols = max(1, round(w / self.target_size))
        cell = max(60, w // cols)
        if cell != self.delegate.cell:
            self.delegate.cell = cell
            self.setGridSize(QSize(cell, cell))
            self.model_.layoutChanged.emit()

    def selected_entries(self) -> list[Entry]:
        return [i.data(ItemRole) for i in self.selectedIndexes() if isinstance(i.data(ItemRole), Entry)]

    # --- popup mese/anno -------------------------------------------------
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
        e = self.top_left_entry()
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
