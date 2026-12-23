"""Etichette della foto nel visualizzatore: pannello a destra che si apre e si chiude a cascata."""
from __future__ import annotations

from PySide6.QtCore import QAbstractAnimation, Qt, QVariantAnimation, Signal
from PySide6.QtWidgets import (QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QScrollArea, QStyle,
                               QVBoxLayout, QWidget)

from .widgets import ElidedLabel

TAB_WIDTH = 34      # linguetta, sempre visibile
PANEL_WIDTH = 236
ROW_HEIGHT, ROW_GAP = 30, 8
SLIDE_MS = 220      # il pannello si allarga
FIRST_ROW_MS = 130  # quando parte la prima etichetta
ROW_MS = 190        # quanto dura l'entrata di una etichetta
STAGGER_MS = 45     # ritardo di ogni etichetta sulla precedente…
CASCADE_MS = 500    # …ma l'ultima parte al massimo dopo questo tempo, anche se sono tante


def _ease(t: float) -> float:
    return 1 - (1 - max(0.0, min(1.0, t))) ** 3


class TagDrawer(QWidget):
    removed = Signal(str)   # ✕ su un'etichetta
    add_requested = Signal()
    toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.names: list[str] = []
        self.is_open = False
        self._time = 0.0  # millisecondi dall'inizio dell'apertura; la chiusura torna indietro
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

        # larghezza fissa: aprendosi il pannello si scopre, il contenuto non si deforma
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
        # senza focus: frecce e Spazio restano alle scorciatoie del visualizzatore
        for w in (self.tab, self.scroll):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.anim = QVariantAnimation(self)
        self.anim.valueChanged.connect(self._apply)
        self._rebuild()

    # --- contenuto -----------------------------------------------------------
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
            empty = QLabel("Nessuna etichetta")
            empty.setObjectName("hint")
            rows.append(empty)
        self.add_btn = QPushButton("+ Aggiungi etichetta…")
        self.add_btn.setObjectName("drawerAdd")
        self.add_btn.setToolTip("Etichette della foto (T)")
        self.add_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.add_btn.clicked.connect(self.add_requested)
        rows.append(self.add_btn)
        self._rows = rows
        width = PANEL_WIDTH - 32  # a destra resta il posto per la barra di scorrimento
        for w in rows:
            w.setParent(self.list)
            w.setFixedSize(width, ROW_HEIGHT)
            effect = QGraphicsOpacityEffect(w)
            w.setGraphicsEffect(effect)
            w.show()
        self.list.setFixedSize(width, len(rows) * (ROW_HEIGHT + ROW_GAP))
        n = len(self.names)
        self.title.setText(f"Etichette ({n})" if n else "Etichette")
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
        x.setToolTip("Togli l'etichetta")
        x.setAccessibleName(f"Togli l'etichetta {name}")
        x.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        x.clicked.connect(lambda: self.removed.emit(name))
        lay = QHBoxLayout(chip)
        lay.setContentsMargins(14, 0, 6, 0)
        lay.setSpacing(4)
        lay.addWidget(ElidedLabel(name, Qt.TextElideMode.ElideRight), 1)
        lay.addWidget(x)
        return chip

    # --- apertura e chiusura ---------------------------------------------------
    def toggle(self):
        self.set_open(not self.is_open)

    def set_open(self, value: bool, animate: bool = True):
        if value != self.is_open:
            self.is_open = value
            self.toggled.emit(value)
        # se nel sistema le animazioni sono disattivate, si apre e si chiude di colpo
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
        """Va dal punto in cui è (anche a metà di un'altra animazione) fino ad aperto o chiuso."""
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
        text = "Nascondi le etichette" if self.is_open else "Mostra le etichette"
        self.tab.setToolTip(text)
        self.tab.setAccessibleName(text)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.panel.setGeometry(TAB_WIDTH, 0, PANEL_WIDTH, self.height())
