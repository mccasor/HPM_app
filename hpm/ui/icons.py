"""Icons drawn with lines: the same on Windows and macOS (emoji change from one system to another)."""
from __future__ import annotations

import os

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

NORMAL = "#c9ccd6"
ACTIVE = "#ffffff"
DISABLED = "#4a4d55"


def _pen(color: str, u: float, width: float = 1.8) -> QPen:
    return QPen(QColor(color), width * u, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin)


def _icon(draw, px: int = 40, colors=((QIcon.Mode.Normal, NORMAL), (QIcon.Mode.Active, ACTIVE),
                                      (QIcon.Mode.Selected, ACTIVE), (QIcon.Mode.Disabled, DISABLED))) -> QIcon:
    """`draw(painter, u, color)` draws on a 24×24 grid (u = one unit)."""
    icon = QIcon()
    for mode, color in colors:
        pm = QPixmap(px, px)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        u = px / 24
        p.setPen(_pen(color, u))
        p.setBrush(Qt.BrushStyle.NoBrush)
        draw(p, u, color)
        p.end()
        icon.addPixmap(pm, mode)
    return icon


def _photo(p: QPainter, u: float, color: str, rect: QRectF | None = None):
    r = rect or QRectF(3 * u, 5 * u, 18 * u, 14 * u)
    p.drawRoundedRect(r, 2 * u, 2 * u)
    s = r.width() / 18
    path = QPainterPath(QPointF(r.left() + 1.5 * s, r.bottom() - 2 * s))
    path.lineTo(r.left() + 6.5 * s, r.top() + 7 * s)
    path.lineTo(r.left() + 10.5 * s, r.bottom() - 4 * s)
    path.lineTo(r.left() + 13 * s, r.top() + 9 * s)
    path.lineTo(r.right() - 1.5 * s, r.bottom() - 2 * s)
    p.drawPath(path)
    p.drawEllipse(QPointF(r.right() - 4 * s, r.top() + 3.8 * s), 1.4 * s, 1.4 * s)


def library_icon() -> QIcon:
    return _icon(_photo)


def organize_icon() -> QIcon:
    def draw(p, u, _c):
        path = QPainterPath(QPointF(3 * u, 7 * u))
        path.lineTo(3 * u, 18.5 * u)
        path.quadTo(3 * u, 20 * u, 4.5 * u, 20 * u)
        path.lineTo(19.5 * u, 20 * u)
        path.quadTo(21 * u, 20 * u, 21 * u, 18.5 * u)
        path.lineTo(21 * u, 9.5 * u)
        path.quadTo(21 * u, 8 * u, 19.5 * u, 8 * u)
        path.lineTo(12 * u, 8 * u)
        path.lineTo(10 * u, 5 * u)
        path.lineTo(4.5 * u, 5 * u)
        path.quadTo(3 * u, 5 * u, 3 * u, 6.5 * u)
        p.drawPath(path)
        p.drawLine(QPointF(8 * u, 14 * u), QPointF(16 * u, 14 * u))
        p.drawLine(QPointF(13 * u, 11 * u), QPointF(16 * u, 14 * u))
        p.drawLine(QPointF(13 * u, 17 * u), QPointF(16 * u, 14 * u))
    return _icon(draw)


def people_icon() -> QIcon:
    def draw(p, u, _c):
        p.drawEllipse(QPointF(12 * u, 8.5 * u), 3.8 * u, 3.8 * u)
        path = QPainterPath(QPointF(4.5 * u, 20.5 * u))
        path.cubicTo(5 * u, 15 * u, 19 * u, 15 * u, 19.5 * u, 20.5 * u)
        p.drawPath(path)
    return _icon(draw)


def tag_icon() -> QIcon:
    def draw(p, u, _c):
        path = QPainterPath(QPointF(3.5 * u, 4.5 * u))
        path.lineTo(11 * u, 4.5 * u)
        path.lineTo(20 * u, 13.5 * u)
        path.lineTo(13.5 * u, 20 * u)
        path.lineTo(3.5 * u, 11 * u)
        path.closeSubpath()
        p.drawPath(path)
        p.drawEllipse(QPointF(8 * u, 9 * u), 1.5 * u, 1.5 * u)
    return _icon(draw, colors=((QIcon.Mode.Normal, "#e0b450"), (QIcon.Mode.Selected, "#ffe3a3")))


def home_icon() -> QIcon:
    def draw(p, u, _c):
        path = QPainterPath(QPointF(3.5 * u, 11.5 * u))
        path.lineTo(12 * u, 4 * u)
        path.lineTo(20.5 * u, 11.5 * u)
        p.drawPath(path)
        walls = QPainterPath(QPointF(6 * u, 9.8 * u))
        walls.lineTo(6 * u, 20 * u)
        walls.lineTo(18 * u, 20 * u)
        walls.lineTo(18 * u, 9.8 * u)
        p.drawPath(walls)
        p.drawLine(QPointF(12 * u, 20 * u), QPointF(12 * u, 15 * u))
    return _icon(draw)


def album_icon() -> QIcon:
    """A photo with the edge of two more behind it."""
    def draw(p, u, c):
        _photo(p, u, c, QRectF(3 * u, 9 * u, 18 * u, 11.5 * u))
        p.drawLine(QPointF(5 * u, 6.3 * u), QPointF(19 * u, 6.3 * u))
        p.drawLine(QPointF(7 * u, 3.6 * u), QPointF(17 * u, 3.6 * u))
    return _icon(draw)


def search_icon() -> QIcon:
    def draw(p, u, _c):
        p.drawEllipse(QPointF(10.5 * u, 10.5 * u), 6.5 * u, 6.5 * u)
        p.drawLine(QPointF(15.5 * u, 15.5 * u), QPointF(20.5 * u, 20.5 * u))
    return _icon(draw)


def map_icon() -> QIcon:
    """The pin of the maps."""
    def draw(p, u, _c):
        path = QPainterPath(QPointF(12 * u, 21 * u))
        path.cubicTo(8 * u, 16.5 * u, 5.5 * u, 13 * u, 5.5 * u, 9.5 * u)
        path.arcTo(QRectF(5.5 * u, 3 * u, 13 * u, 13 * u), 180, -180)
        path.cubicTo(18.5 * u, 13 * u, 16 * u, 16.5 * u, 12 * u, 21 * u)
        p.drawPath(path)
        p.drawEllipse(QPointF(12 * u, 9.5 * u), 2.3 * u, 2.3 * u)
    return _icon(draw)


def play_icon() -> QIcon:
    def draw(p, u, color):
        p.setBrush(QColor(color))
        path = QPainterPath(QPointF(7.5 * u, 5 * u))
        path.lineTo(19 * u, 12 * u)
        path.lineTo(7.5 * u, 19 * u)
        path.closeSubpath()
        p.drawPath(path)
    return _icon(draw)


def duplicates_icon() -> QIcon:
    """Two overlapping photos."""
    def draw(p, u, _c):
        p.drawRoundedRect(QRectF(3.5 * u, 3.5 * u, 12 * u, 12 * u), 2 * u, 2 * u)
        back = QPainterPath(QPointF(19 * u, 8.5 * u))
        back.quadTo(20.5 * u, 8.5 * u, 20.5 * u, 10 * u)
        back.lineTo(20.5 * u, 18.5 * u)
        back.quadTo(20.5 * u, 20.5 * u, 18.5 * u, 20.5 * u)
        back.lineTo(10 * u, 20.5 * u)
        back.quadTo(8.5 * u, 20.5 * u, 8.5 * u, 19 * u)
        p.drawPath(back)
    return _icon(draw)


def discard_icon() -> QIcon:
    """A photo with a cross."""
    def draw(p, u, _c):
        p.drawRoundedRect(QRectF(3.5 * u, 4.5 * u, 17 * u, 15 * u), 2 * u, 2 * u)
        p.drawLine(QPointF(9 * u, 9 * u), QPointF(15 * u, 15 * u))
        p.drawLine(QPointF(15 * u, 9 * u), QPointF(9 * u, 15 * u))
    return _icon(draw)


def import_icon() -> QIcon:
    """An arrow going down into a tray."""
    def draw(p, u, _c):
        p.drawLine(QPointF(12 * u, 3.5 * u), QPointF(12 * u, 14.5 * u))
        p.drawPolyline([QPointF(7.5 * u, 10 * u), QPointF(12 * u, 14.5 * u), QPointF(16.5 * u, 10 * u)])
        p.drawPolyline([QPointF(3.5 * u, 14 * u), QPointF(3.5 * u, 20 * u), QPointF(20.5 * u, 20 * u),
                        QPointF(20.5 * u, 14 * u)])
    return _icon(draw)


def heart_path(r: QRectF) -> QPainterPath:
    """Heart inscribed in the rectangle `r` (for Favorites)."""
    x, y, w, h = r.x(), r.y(), r.width(), r.height()
    path = QPainterPath(QPointF(x + w / 2, y + h * 0.92))
    path.cubicTo(x + w * 0.1, y + h * 0.62, x - w * 0.02, y + h * 0.3, x + w * 0.2, y + h * 0.12)
    path.cubicTo(x + w * 0.36, y - h * 0.02, x + w * 0.48, y + h * 0.1, x + w / 2, y + h * 0.24)
    path.cubicTo(x + w * 0.52, y + h * 0.1, x + w * 0.64, y - h * 0.02, x + w * 0.8, y + h * 0.12)
    path.cubicTo(x + w * 1.02, y + h * 0.3, x + w * 0.9, y + h * 0.62, x + w / 2, y + h * 0.92)
    path.closeSubpath()
    return path


def heart_icon(filled: bool = True) -> QIcon:
    def draw(p, u, color):
        if filled:
            p.setBrush(QColor(color))
        p.drawPath(heart_path(QRectF(3.5 * u, 4.5 * u, 17 * u, 16 * u)))
    red = "#ff453a"
    colors = ((QIcon.Mode.Normal, red), (QIcon.Mode.Active, red), (QIcon.Mode.Selected, "#ff8a80"),
              (QIcon.Mode.Disabled, DISABLED)) if filled else None
    return _icon(draw, colors=colors) if colors else _icon(draw)


def rotate_icon(clockwise: bool) -> QIcon:
    def draw(p, u, _c):
        # 3/4 circle arc with the arrow tip at the top
        r = QRectF(5 * u, 6 * u, 14 * u, 14 * u)
        start, span = (90 * 16, 270 * 16) if clockwise else (90 * 16, -270 * 16)
        p.drawArc(r, start, span)
        tip = QPointF(12 * u, 6 * u)
        d = 1 if clockwise else -1
        p.drawPolyline([QPointF(tip.x() - d * 3 * u, tip.y() - 3 * u), tip,
                        QPointF(tip.x() - d * 3 * u, tip.y() + 3 * u)])
    return _icon(draw)


def small_photo_icon() -> QIcon:
    return _icon(lambda p, u, c: _photo(p, u, c, QRectF(7 * u, 8.5 * u, 10 * u, 8 * u)))


def large_photo_icon() -> QIcon:
    return _icon(lambda p, u, c: _photo(p, u, c, QRectF(2.5 * u, 4.5 * u, 19 * u, 15 * u)))


def check_image(path: str, px: int = 30) -> str:
    """Saves the check mark for the checkboxes and returns its path, with / for style sheets."""
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        pm = QPixmap(px, px)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        u = px / 24
        p.setPen(_pen("#ffffff", u, 3.0))
        path_ = QPainterPath(QPointF(5.5 * u, 12.5 * u))
        path_.lineTo(10 * u, 17 * u)
        path_.lineTo(18.5 * u, 7.5 * u)
        p.drawPath(path_)
        p.end()
        pm.save(path, "PNG")
    return path.replace("\\", "/")


def chevron_image(path: str, px: int = 20) -> str:
    """The two up/down arrows of macOS pop-up menus, for style sheets."""
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        pm = QPixmap(px, px)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        u = px / 24
        p.setPen(_pen("#d9d9d9", u, 2.6))
        for y0, y1 in ((9.5, 5.0), (14.5, 19.0)):
            path_ = QPainterPath(QPointF(7.5 * u, y0 * u))
            path_.lineTo(12 * u, y1 * u)
            path_.lineTo(16.5 * u, y0 * u)
            p.drawPath(path_)
        p.end()
        pm.save(path, "PNG")
    return path.replace("\\", "/")
