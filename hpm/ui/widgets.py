"""Small shared widgets."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QSizePolicy, QWidget

from ..i18n import trn


def photo_count(n: int) -> str:
    return trn(n, "1 photo", "{n} photos")


def face_count(n: int) -> str:
    return trn(n, "1 face", "{n} faces")


def run_modal(dlg) -> int:
    """exec() and then deletes the dialog: with a parent set it would stay alive (with its images)."""
    try:
        return dlg.exec()
    finally:
        dlg.deleteLater()


def segmented(buttons: list[QWidget]) -> QWidget:
    """macOS-style segmented control: gray capsule with the chosen segment lighter."""
    box = QWidget()
    box.setObjectName("segmented")
    box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    lay = QHBoxLayout(box)
    lay.setContentsMargins(2, 2, 2, 2)
    lay.setSpacing(0)
    for b in buttons:
        lay.addWidget(b)
    box.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return box


class ProgressBar(QWidget):
    """Thin progress bar with the percentage on its right. The label has a fixed width, so the bar
    doesn't move going from 9% to 100%."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.percent = QLabel()
        self.percent.setObjectName("percent")
        self.percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.percent.ensurePolished()
        self.percent.setFixedWidth(self.percent.fontMetrics().horizontalAdvance("100%") + 6)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.bar, 1)
        lay.addWidget(self.percent)

    def setRange(self, low: int, high: int):
        self.bar.setRange(low, high)
        self._show_percent()

    def setValue(self, value: int):
        self.bar.setValue(value)
        self._show_percent()

    def _show_percent(self):
        low, high = self.bar.minimum(), self.bar.maximum()
        done = self.bar.value() - low
        # (0, 0) means waiting without a total: no percentage
        self.percent.setText(f"{max(0, done) * 100 // (high - low)}%" if high > low else "")


class ElidedLabel(QLabel):
    """One-line label that shortens the text with “…” instead of widening the window.

    The full text stays in the tooltip.
    """

    def __init__(self, text: str = "", mode=Qt.TextElideMode.ElideMiddle, parent=None):
        super().__init__(parent)
        self._full = ""
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text: str):
        self._full = text or ""
        self.setToolTip(self._full)
        self._elide()

    def text(self) -> str:
        return self._full

    def minimumSizeHint(self) -> QSize:
        return QSize(40, super().minimumSizeHint().height())

    def sizeHint(self) -> QSize:
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 4, super().sizeHint().height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._elide()

    def _elide(self):
        shown = self.fontMetrics().elidedText(self._full, self._mode, max(0, self.width() - 2))
        super().setText(shown)
