"""Tags of the photo in the viewer: panel on the right that opens and closes in a cascade."""
from __future__ import annotations

from PySide6.QtCore import QAbstractAnimation, Qt, QVariantAnimation, Signal
from PySide6.QtWidgets import (QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QScrollArea, QStyle,
                               QVBoxLayout, QWidget)

from ..i18n import tr
from .widgets import ElidedLabel

TAB_WIDTH = 34      # tab, always visible
PANEL_WIDTH = 236
ROW_HEIGHT, ROW_GAP = 30, 8
SLIDE_MS = 220      # the panel widens
FIRST_ROW_MS = 130  # when the first tag starts
ROW_MS = 190        # how long a tag takes to come in
STAGGER_MS = 45     # delay of each tag after the previous one…
CASCADE_MS = 500    # …but the last one starts at most after this time, even if there are many


def _ease(t: float) -> float:
    return 1 - (1 - max(0.0, min(1.0, t))) ** 3


class TagDrawer(QWidget):
    removed = Signal(str)   # ✕ on a tag
    add_requested = Signal()
    toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.names: list[str] = []
        self.is_open = False
        self._time = 0.0  # milliseconds since the start of the opening; closing goes backwards
        self._rows: list[QWidget] = []

        self.tab = QPushButton()
        self.tab.setObjectName("drawerTab")
        self.tab.setFixedSize(TAB_WIDTH, 64)
        self.tab.clicked.connect(self.toggle)
        self.arrow, self.count = QLabel(), QLabel()
        self.arrow.setObjectName("drawerArrow")
        self.count.setObjectName("drawerCount")
        self.count.setFixedSize(26, 18)
        tl = QVBoxLayout(self.tab)
        tl.setContentsMargins(4, 4, 4, 8)
        tl.setSpacing(2)
        for w in (self.arrow, self.count):
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            tl.addWidget(w, 0, Qt.AlignmentFlag.AlignHCenter)

        # fixed width: on opening the panel is uncovered, its content isn't deformed
        self.panel = QWidget(self)
        self.panel.setObjectName("drawerPanel")
        self.panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.title = QLabel()
        self.title.setObjectName("drawerTitle")
        self.list = QWidget()
        self.list.setObjectName("drawerList")
        self.scroll = QScrollArea()
        self.scroll.setObjectName("drawerScroll")
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.list)
        pl = QVBoxLayout(self.panel)
        pl.setContentsMargins(16, 12, 0, 12)
        pl.setSpacing(8)
        pl.addWidget(self.title)
        pl.addWidget(self.scroll, 1)

        self.tab.setParent(self)
        self.tab.move(0, 18)
        # no focus: arrows and Space stay with the viewer's shortcuts
        for w in (self.tab, self.scroll):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.anim = QVariantAnimation(self)
        self.anim.valueChanged.connect(self._apply)
        self._rebuild()

    # --- content ---------------------------------------------------------------
    def set_names(self, names: list[str]):
        if names != self.names:
            self.names = list(names)
            self._rebuild()

    def _rebuild(self):
        for w in self._rows:
            w.hide()
            w.deleteLater()
        rows = [self._chip(n) for n in self.names]
        if not rows:
            empty = QLabel(tr("No tags"))
            empty.setObjectName("hint")
            rows.append(empty)
        self.add_btn = QPushButton(tr("+ Add tag…"))
        self.add_btn.setObjectName("drawerAdd")
        self.add_btn.setToolTip(tr("Tags of the photo (T)"))
        self.add_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.add_btn.clicked.connect(self.add_requested)
        rows.append(self.add_btn)
        self._rows = rows
        width = PANEL_WIDTH - 32  # room for the scroll bar on the right
        for w in rows:
            w.setParent(self.list)
            w.setFixedSize(width, ROW_HEIGHT)
            effect = QGraphicsOpacityEffect(w)
            w.setGraphicsEffect(effect)
            w.show()
        self.list.setFixedSize(width, len(rows) * (ROW_HEIGHT + ROW_GAP))
        n = len(self.names)
        self.title.setText(tr("Tags ({n})", n=n) if n else tr("Tags"))
        self.count.setText(str(n) if n < 100 else "99+")
        self.count.setVisible(n > 0)
        if self.anim.state() == QAbstractAnimation.State.Running:
            self._run()
        else:
            self._apply(self._total() if self.is_open else 0)

    def _chip(self, name: str) -> QWidget:
        chip = QWidget()
        chip.setObjectName("drawerChip")
        chip.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        x = QPushButton("✕")
        x.setObjectName("chipBtn")
        x.setToolTip(tr("Remove the tag"))
        x.setAccessibleName(tr("Remove the tag {name}", name=name))
        x.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        x.clicked.connect(lambda: self.removed.emit(name))
        lay = QHBoxLayout(chip)
        lay.setContentsMargins(14, 0, 6, 0)
        lay.setSpacing(4)
        lay.addWidget(ElidedLabel(name, Qt.TextElideMode.ElideRight), 1)
        lay.addWidget(x)
        return chip

    # --- opening and closing ---------------------------------------------------
    def toggle(self):
        self.set_open(not self.is_open)

    def set_open(self, value: bool, animate: bool = True):
        if value != self.is_open:
            self.is_open = value
            self.toggled.emit(value)
        # if animations are turned off in the system, it opens and closes at once
        if animate and self.isVisible() and self.style().styleHint(
                QStyle.StyleHint.SH_Widget_Animation_Duration, None, self) > 0:
            self._run()
        else:
            self.anim.stop()
            self._apply(self._total() if value else 0)

    def _stagger(self) -> float:
        return min(STAGGER_MS, CASCADE_MS / max(1, len(self._rows) - 1))

    def _total(self) -> float:
        return FIRST_ROW_MS + self._stagger() * (len(self._rows) - 1) + ROW_MS

    def _run(self):
        """Goes from where it is (even halfway through another animation) to open or closed."""
        end = self._total() if self.is_open else 0.0
        start = self._time
        self.anim.stop()
        self.anim.setStartValue(float(start))
        self.anim.setEndValue(float(end))
        self.anim.setDuration(max(1, int(abs(end - start))))
        self.anim.start()

    def _apply(self, time: float):
        self._time = float(time)
        self.setFixedWidth(TAB_WIDTH + round(PANEL_WIDTH * _ease(self._time / SLIDE_MS)))
        for i, w in enumerate(self._rows):
            a = _ease((self._time - FIRST_ROW_MS - self._stagger() * i) / ROW_MS)
            w.move(0, round(i * (ROW_HEIGHT + ROW_GAP) - (1 - a) * 26))
            w.graphicsEffect().setOpacity(a)
            w.graphicsEffect().setEnabled(a < 1)
        self.arrow.setText("›" if self.is_open else "‹")
        text = tr("Hide the tags") if self.is_open else tr("Show the tags")
        self.tab.setToolTip(text)
        self.tab.setAccessibleName(text)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.panel.setGeometry(TAB_WIDTH, 0, PANEL_WIDTH, self.height())
