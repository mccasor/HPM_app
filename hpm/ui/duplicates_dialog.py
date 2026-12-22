"""Finestra di scelta dei doppioni: per ogni gruppo di foto simili si spuntano quelle da tenere."""
from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from ..core.organizer import MediaItem, default_keep
from .thumbnails import ThumbnailProvider
from .widgets import ElidedLabel, run_modal
from .viewer import Viewer, format_date


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


class _Card(QFrame):
    SIZE = 190

    def __init__(self, item: MediaItem, provider: ThumbnailProvider, checked: bool, on_open):
        super().__init__()
        self.item = item
        self.provider = provider
        self.setObjectName("dupCard")
        self.thumb = QLabel()
        self.thumb.setFixedSize(QSize(self.SIZE, self.SIZE))
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setObjectName("dupThumb")
        self.thumb.setCursor(Qt.CursorShape.PointingHandCursor)
        # clic = cambia «Tieni», doppio clic = apre la foto. Il clic aspetta l'intervallo del doppio clic:
        # cosi' aprire una foto non cambia di nascosto cosa tenere
        self._click = QTimer(self, singleShot=True, interval=QApplication.doubleClickInterval())
        self._click.timeout.connect(lambda: self.check.toggle())
        self.thumb.mouseReleaseEvent = lambda e: (e.button() == Qt.MouseButton.LeftButton and self._click.start())
        self.thumb.mouseDoubleClickEvent = lambda e: (self._click.stop(), on_open(item))
        self.check = QCheckBox("Tieni")
        self.check.setChecked(checked)
        self.check.toggled.connect(self._restyle)
        info = [item.name]
        if item.pixels:
            info.append(f"{item.pixels[0]}×{item.pixels[1]} px · {human_size(item.size)}")
        else:
            info.append(human_size(item.size))
        info.append(format_date(item.date))
        label = QLabel("\n".join(info))
        label.setObjectName("dupInfo")
        label.setWordWrap(True)
        label.setMaximumWidth(self.SIZE)
        label.setToolTip(item.path)
        folder = ElidedLabel(os.path.dirname(item.path))
        folder.setObjectName("dupInfo")
        folder.setFixedWidth(self.SIZE)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.addWidget(self.thumb)
        if item.in_destination:
            tag = QLabel("già nella destinazione")
            tag.setObjectName("dupTag")
            lay.addWidget(tag)
        lay.addWidget(self.check)
        lay.addWidget(label)
        lay.addWidget(folder)
        self.refresh_thumb()
        self._restyle()

    def refresh_thumb(self):
        try:
            mtime = os.path.getmtime(self.item.path)
        except OSError:
            mtime = 0
        pm = self.provider.get(self.item.path, mtime)
        if pm is not None:
            self.thumb.setPixmap(pm.scaled(self.SIZE, self.SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
        elif self.provider.is_failed(self.item.path):
            self.thumb.setText("(anteprima non disponibile)")
        else:
            self.thumb.setText("…")

    def _restyle(self):
        self.setProperty("kept", self.check.isChecked())
        self.style().unpolish(self)
        self.style().polish(self)


class DuplicatesDialog(QDialog):
    def __init__(self, groups: list[list[MediaItem]], provider: ThumbnailProvider, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Foto doppie o simili")
        self.resize(1100, 760)
        self.groups = groups
        self.provider = provider
        self.cards: list[list[_Card]] = []
        self._by_path: dict[str, _Card] = {}

        head = QLabel(f"Trovati <b>{len(groups)}</b> gruppi di foto uguali o simili. "
                      "Spunta quelle da <b>tenere</b> (anche più di una). Clic sull'anteprima per "
                      "spuntare, doppio clic per vederla in grande.")
        head.setWordWrap(True)
        head.setObjectName("dupHead")

        all_best = QPushButton("Tieni solo la migliore ovunque")
        all_best.clicked.connect(lambda: self._set_all("best"))
        all_keep = QPushButton("Tieni tutte ovunque")
        all_keep.clicked.connect(lambda: self._set_all("all"))
        tools = QHBoxLayout()
        tools.addWidget(all_best)
        tools.addWidget(all_keep)
        tools.addStretch(1)

        body = QWidget()
        body_l = QVBoxLayout(body)
        body_l.setSpacing(18)
        for gi, group in enumerate(groups):
            keep = default_keep(group)
            box = QFrame()
            box.setObjectName("dupGroup")
            box_l = QVBoxLayout(box)
            title = QHBoxLayout()
            t = QLabel(f"Gruppo {gi + 1} di {len(groups)} · {len(group)} foto")
            t.setObjectName("dupGroupTitle")
            title.addWidget(t)
            title.addStretch(1)
            for text, mode in (("Solo la migliore", "best"), ("Tutte", "all"), ("Nessuna", "none")):
                b = QPushButton(text)
                b.setProperty("compact", True)
                b.clicked.connect(lambda _=False, gi=gi, mode=mode: self._set_group(gi, mode))
                title.addWidget(b)
            box_l.addLayout(title)
            grid = QGridLayout()
            grid.setHorizontalSpacing(10)
            row_cards = []
            for ci, item in enumerate(group):
                card = _Card(item, provider, item.path in keep, self._open)
                grid.addWidget(card, ci // 5, ci % 5, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
                row_cards.append(card)
                self._by_path[item.path] = card
            grid.setColumnStretch(5, 1)
            box_l.addLayout(grid)
            body_l.addWidget(box)
            self.cards.append(row_cards)
        body_l.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        # le richieste di miniature troppo vecchie vengono scartate: si richiedono di nuovo
        # quelle delle schede che tornano visibili
        scroll.verticalScrollBar().valueChanged.connect(self._refresh_visible)

        buttons = QDialogButtonBox()
        ok = buttons.addButton("Continua", QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setObjectName("primary")
        buttons.addButton("Annulla", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        self.warn = QLabel()
        self.warn.setObjectName("warn")

        lay = QVBoxLayout(self)
        lay.addWidget(head)
        lay.addLayout(tools)
        lay.addWidget(scroll, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(self.warn, 1)
        bottom.addWidget(buttons)
        lay.addLayout(bottom)

        provider.ready.connect(self._on_thumb)

    def _on_thumb(self, path: str):
        card = self._by_path.get(path)
        if card:
            card.refresh_thumb()

    def _refresh_visible(self):
        for card in self._by_path.values():
            if card.thumb.pixmap().isNull() and not card.visibleRegion().isEmpty():
                card.refresh_thumb()

    def _open(self, item: MediaItem):
        from ..core.library import Entry
        entries = []
        group = next(g for g in self.groups if item in g)
        for m in group:
            try:
                entries.append(Entry(m.path, m.date, os.path.getmtime(m.path)))
            except OSError:
                pass
        idx = next((i for i, e in enumerate(entries) if e.path == item.path), 0)
        run_modal(Viewer(entries, idx, self.provider, self))

    def _set_group(self, gi: int, mode: str):
        keep = default_keep(self.groups[gi]) if mode == "best" else None
        for card in self.cards[gi]:
            card.check.setChecked(mode == "all" or (keep is not None and card.item.path in keep))

    def _set_all(self, mode: str):
        for gi in range(len(self.groups)):
            self._set_group(gi, mode)

    def _accept(self):
        empty = [gi + 1 for gi, cards in enumerate(self.cards) if not any(c.check.isChecked() for c in cards)]
        if empty and self.warn.property("confirmed") != tuple(empty):
            self.warn.setText(f"Attenzione: nei gruppi {', '.join(map(str, empty[:8]))}"
                              f"{'…' if len(empty) > 8 else ''} non tieni nessuna foto. "
                              "Premi di nuovo Continua per confermare.")
            self.warn.setProperty("confirmed", tuple(empty))
            return
        self.accept()

    def rejected_paths(self) -> list[str]:
        return [c.item.path for cards in self.cards for c in cards if not c.check.isChecked()]
