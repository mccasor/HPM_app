"""Grid of photos to choose with a click: a click adds or removes, a double click opens the photo."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QDialog, QHBoxLayout, QLabel, QPushButton,
                               QStackedWidget, QToolButton, QVBoxLayout)

from ..i18n import tr, trn
from ..core.library import Entry
from ..core.organizer import MediaItem
from .duplicates_dialog import human_size
from .grid import MediaGrid
from .thumbnails import ThumbnailProvider
from .viewer import Viewer
from .widgets import run_modal, segmented


class PickGrid(MediaGrid):
    def __init__(self, provider: ThumbnailProvider, months: bool = False, parent=None, tags=None):
        super().__init__(provider, months, parent, tags)
        self.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)

    def mouseDoubleClickEvent(self, e):
        idx = self.indexAt(e.position().toPoint())
        if idx.isValid():  # the first click of the two had changed it
            self.selectionModel().select(idx, self.selectionModel().SelectionFlag.Toggle)
        super().mouseDoubleClickEvent(e)


class PickDialog(QDialog):
    """`sections`: (title, photos) shown one at a time; the selection of each one stays."""

    def __init__(self, title: str, intro: str, sections: list[tuple[str, list[MediaItem]]],
                 provider: ThumbnailProvider, parent=None, months: bool = False, tags=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(1100, 760)
        self.provider = provider
        self.size_of = {m.path: m.size for _, items in sections for m in items}
        self._titles = [t for t, _ in sections]
        head = QLabel(intro)
        head.setObjectName("dupHead")
        head.setWordWrap(True)

        self.grids: list[PickGrid] = []
        self.tabs: list[QToolButton] = []
        self.stack = QStackedWidget()
        group = QButtonGroup(self)
        for i, (_, items) in enumerate(sections):
            grid = PickGrid(provider, months, tags=tags)
            entries = []
            for m in items:
                try:
                    entries.append(Entry(m.path, m.date, os.path.getmtime(m.path)))
                except OSError:
                    pass
            grid.set_items(entries)
            grid.activatedItem.connect(self._open)
            grid.selectionModel().selectionChanged.connect(lambda *_: self._count_timer.start())
            self.grids.append(grid)
            self.stack.addWidget(grid)
            tab = QToolButton()
            tab.setObjectName("segment")
            tab.setCheckable(True)
            tab.clicked.connect(lambda _=False, i=i: self.show_section(i))
            group.addButton(tab)
            self.tabs.append(tab)
        # “Select all” changes many photos at once: count only once, afterwards
        self._count_timer = QTimer(self, singleShot=True, interval=0)
        self._count_timer.timeout.connect(self._sync)

        every, none = QPushButton(tr("Select all")), QPushButton(tr("Deselect all"))
        every.clicked.connect(lambda: self.grid().selectAll())
        none.clicked.connect(lambda: self.grid().clearSelection())
        self.tools = QHBoxLayout()
        if len(sections) > 1:
            self.tools.addWidget(segmented(self.tabs))
            self.tools.addSpacing(12)
        self.tools.addWidget(every)
        self.tools.addWidget(none)
        self.tools.addStretch(1)
        self.count = QLabel()
        self.count.setObjectName("hint")
        self.tools.addWidget(self.count)

        self.ok = QPushButton()
        self.ok.setObjectName("primary")
        self.ok.clicked.connect(self.accept)
        self.close_btn = QPushButton(tr("Cancel"))
        self.close_btn.clicked.connect(self.reject)
        for b in (every, none, self.close_btn, self.ok):
            b.setAutoDefault(False)  # Enter opens the current photo
        self.bottom = QHBoxLayout()
        self.bottom.addStretch(1)
        self.bottom.addWidget(self.close_btn)
        self.bottom.addWidget(self.ok)

        lay = QVBoxLayout(self)
        lay.addWidget(head)
        lay.addLayout(self.tools)
        lay.addWidget(self.stack, 1)
        lay.addLayout(self.bottom)
        self.show_section(next((i for i, g in enumerate(self.grids) if g.model_.rowCount()), 0))

    def grid(self) -> PickGrid:
        return self.stack.currentWidget()

    def show_section(self, i: int):
        self.stack.setCurrentIndex(i)
        self.tabs[i].setChecked(True)
        self._sync()

    def _picked(self, grids) -> list[str]:
        out = []
        for g in grids:
            chosen = {e.path for e in g.selected_entries()}
            out += [e.path for e in g.model_.entries() if e.path in chosen]
        return out

    def chosen(self) -> list[str]:
        """The photos selected in all the sections."""
        return self._picked(self.grids)

    def chosen_text(self, paths: list[str]) -> str:
        return trn(len(paths), "Selected: 1 file of {total} · {size}", "Selected: {n} files of {total} · {size}",
                   total=sum(g.model_.rowCount() for g in self.grids),
                   size=human_size(sum(self.size_of[p] for p in paths)))

    def _sync(self):
        for tab, title, g in zip(self.tabs, self._titles, self.grids):
            tab.setText(f"{title} ({g.model_.rowCount()})")
        paths = self.chosen()
        self.count.setText(self.chosen_text(paths))
        self.ok.setEnabled(bool(paths))

    def _open(self, entry: Entry):
        entries = self.grid().model_.entries()
        if entry in entries:
            run_modal(Viewer(entries, entries.index(entry), self.provider, self))
