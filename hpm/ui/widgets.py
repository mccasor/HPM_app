"""Piccoli widget condivisi."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget


def mark_segments(buttons: list[QWidget]) -> None:
    """Segna primo, mezzo e ultimo di un controllo segmentato: lo stile arrotonda solo gli estremi."""
    for i, b in enumerate(buttons):
        b.setProperty("seg", "first" if i == 0 else "last" if i == len(buttons) - 1 else "mid")


class ElidedLabel(QLabel):
    """Etichetta su una riga che accorcia il testo con «…» invece di allargare la finestra.

    Il testo completo resta nel tooltip.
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
