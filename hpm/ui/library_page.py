"""Pagina Libreria: modalità Cartelle, Raccolta e Per data."""
from __future__ import annotations

import os

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QButtonGroup, QFileDialog, QHBoxLayout, QLabel, QMenu, QProgressBar,
                               QPushButton, QSlider, QSplitter, QStackedWidget, QToolButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core.library import DateCache, Entry, group_by_month, scan_library
from ..core.media import MONTH_NAMES
from .grid import FolderItem, MediaGrid
from .tasks import Task
from .thumbnails import ThumbnailProvider
from .viewer import Viewer, open_with_default_app, reveal_in_file_manager


class FolderIndex:
    """Conteggi e copertine delle cartelle calcolati dall'indice (niente accessi al disco)."""

    def __init__(self, root: str, entries: list[Entry]):
        self.root = os.path.normpath(root)
        self.count: dict[str, int] = {}
        self.cover: dict[str, Entry] = {}
        self.children: dict[str, set[str]] = {}
        self.files: dict[str, list[Entry]] = {}
        for e in entries:  # già ordinate dalla più recente
            folder = os.path.normpath(e.folder)
            self.files.setdefault(folder, []).append(e)
            cur = folder
            while True:
                self.count[cur] = self.count.get(cur, 0) + 1
                old = self.cover.get(cur)
                if old is None or (old.is_video and not e.is_video):  # meglio una foto come copertina
                    self.cover[cur] = e
                if cur == self.root or len(cur) <= len(self.root):
                    break
                parent = os.path.dirname(cur)
                self.children.setdefault(parent, set()).add(cur)
                cur = parent

    def items_in(self, folder: str) -> list:
        folder = os.path.normpath(folder)
        subs = sorted(self.children.get(folder, ()), key=lambda p: os.path.basename(p).lower())
        out: list = [FolderItem(s, self.count[s], self.cover.get(s)) for s in subs]
        out += self.files.get(folder, [])
        return out


class Breadcrumb(QWidget):
    navigate = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(8, 4, 8, 4)
        self.lay.setSpacing(2)

    def set_path(self, root: str, folder: str):
        while self.lay.count():
            w = self.lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        root, folder = os.path.normpath(root), os.path.normpath(folder)
        parts = [root]
        rel = os.path.relpath(folder, root)
        if rel != ".":
            cur = root
            for piece in rel.split(os.sep):
                cur = os.path.join(cur, piece)
                parts.append(cur)
        for i, p in enumerate(parts):
            if i:
                sep = QLabel("›")
                sep.setObjectName("crumbSep")
                self.lay.addWidget(sep)
            b = QPushButton(os.path.basename(p) or p)
            b.setObjectName("crumb")
            b.setFlat(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setEnabled(i < len(parts) - 1)
            b.clicked.connect(lambda _=False, p=p: self.navigate.emit(p))
            self.lay.addWidget(b)
        self.lay.addStretch(1)


class LibraryPage(QWidget):
    status = Signal(str)

    def __init__(self, cache_dir: str, settings: QSettings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.provider = ThumbnailProvider(os.path.join(cache_dir, "thumbs"), self)
        self.dates = DateCache(os.path.join(cache_dir, "dates.sqlite"))
        self.root = ""
        self.entries: list[Entry] = []
        self.index: FolderIndex | None = None
        self.folder = ""
        self.task: Task | None = None

        # barra superiore
        self.root_label = QLabel("Nessuna cartella scelta")
        self.root_label.setObjectName("rootLabel")
        choose = QPushButton("Scegli cartella…")
        choose.setObjectName("primary")
        choose.clicked.connect(self.choose_root)
        self.refresh_btn = QPushButton("Aggiorna")
        self.refresh_btn.clicked.connect(lambda: self.load(self.root))
        self.mode_group = QButtonGroup(self)
        modes = QHBoxLayout()
        modes.setSpacing(0)
        for i, name in enumerate(("Cartelle", "Raccolta", "Per data")):
            b = QToolButton()
            b.setText(name)
            b.setCheckable(True)
            b.setObjectName("segment")
            self.mode_group.addButton(b, i)
            modes.addWidget(b)
        self.mode_group.idClicked.connect(self.set_mode)
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(90, 400)
        self.zoom.setValue(int(settings.value("thumb_size", 180)))
        self.zoom.setFixedWidth(130)
        self.zoom.setToolTip("Dimensione delle miniature")
        self.zoom.valueChanged.connect(self._on_zoom)
        self.progress = QProgressBar()
        self.progress.setFixedWidth(180)
        self.progress.setTextVisible(False)
        self.progress.hide()

        bar = QHBoxLayout()
        bar.setContentsMargins(16, 12, 16, 8)
        bar.addWidget(choose)
        bar.addWidget(self.refresh_btn)
        bar.addSpacing(10)
        bar.addWidget(self.root_label, 1)
        bar.addWidget(self.progress)
        bar.addSpacing(10)
        bar.addLayout(modes)
        bar.addSpacing(14)
        bar.addWidget(QLabel("🔍"))
        bar.addWidget(self.zoom)

        # modalità Cartelle
        self.crumbs = Breadcrumb()
        self.crumbs.navigate.connect(self.open_folder)
        self.folder_grid = self._make_grid(False)
        up = QWidget()
        up_l = QVBoxLayout(up)
        up_l.setContentsMargins(0, 0, 0, 0)
        up_l.setSpacing(0)
        up_l.addWidget(self.crumbs)
        up_l.addWidget(self.folder_grid, 1)

        # modalità Raccolta
        self.all_grid = self._make_grid(True)

        # modalità Per data
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setMinimumWidth(190)
        self.tree.currentItemChanged.connect(self._on_tree)
        self.date_grid = self._make_grid(True)
        split = QSplitter()
        split.addWidget(self.tree)
        split.addWidget(self.date_grid)
        split.setStretchFactor(1, 1)
        split.setSizes([220, 900])

        self.empty = QLabel("Scegli una cartella per vedere le tue foto")
        self.empty.setObjectName("emptyHint")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.stack = QStackedWidget()
        for w in (up, self.all_grid, split, self.empty):
            self.stack.addWidget(w)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(bar)
        lay.addWidget(self.stack, 1)

        mode = int(settings.value("library_mode", 1))
        self.mode_group.button(mode).setChecked(True)
        self.stack.setCurrentWidget(self.empty)
        self._on_zoom(self.zoom.value())

    # ------------------------------------------------------------------
    def _make_grid(self, popup: bool) -> MediaGrid:
        g = MediaGrid(self.provider, show_date_popup=popup)
        g.activatedItem.connect(lambda it, g=g: self._activate(g, it))
        g.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        g.customContextMenuRequested.connect(lambda pos, g=g: self._context_menu(g, pos))
        return g

    def _grids(self):
        return (self.folder_grid, self.all_grid, self.date_grid)

    def _on_zoom(self, v: int):
        self.settings.setValue("thumb_size", v)
        for g in self._grids():
            g.set_target_size(v)

    def choose_root(self):
        d = QFileDialog.getExistingDirectory(self, "Cartella da visualizzare", self.root or os.path.expanduser("~"))
        if d:
            self.load(d)

    def load(self, root: str):
        if not root or not os.path.isdir(root):
            return
        if self.task:
            self.task.cancel()
        self.root = os.path.normpath(root)
        self.settings.setValue("library_root", self.root)
        self.root_label.setText(self.root)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.status.emit("Lettura della libreria…")

        def work(task):
            return scan_library(self.root, self.dates,
                                progress=lambda d, t: task.report("", d, t), cancelled=task.is_cancelled)

        task = Task(work)
        task.progress.connect(self._on_progress)
        task.finished.connect(lambda entries, t=task: self._on_loaded(t, entries))
        task.failed.connect(lambda msg: (self.progress.hide(), self.status.emit(f"Errore: {msg}")))
        self.task = task.start()

    def _on_progress(self, _phase, done, total):
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        self.status.emit(f"Lettura della libreria… {done}/{total}")

    def _on_loaded(self, task, entries):
        if task is not self.task:
            return
        self.task = None
        self.progress.hide()
        self.entries = entries
        self.index = FolderIndex(self.root, entries)
        videos = sum(1 for e in entries if e.is_video)
        self.status.emit(f"{len(entries) - videos} foto e {videos} video in {self.root}")
        keep_folder = self.folder if self.folder and self.folder.startswith(self.root) else self.root
        self.open_folder(keep_folder)
        self.all_grid.set_items(entries)
        self._fill_tree()
        self.set_mode(self.mode_group.checkedId())

    def set_mode(self, mode: int):
        self.settings.setValue("library_mode", mode)
        if not self.root:
            self.stack.setCurrentWidget(self.empty)
            return
        self.stack.setCurrentIndex(mode)

    # --- Cartelle -------------------------------------------------------
    def open_folder(self, folder: str):
        if not self.index:
            return
        self.folder = os.path.normpath(folder)
        self.crumbs.set_path(self.root, self.folder)
        self.folder_grid.set_items(self.index.items_in(self.folder))

    # --- Per data -------------------------------------------------------
    def _fill_tree(self):
        self.tree.blockSignals(True)
        self.tree.clear()
        grouped = group_by_month(self.entries)
        first = None
        for year, months in grouped.items():
            total = sum(len(v) for v in months.values())
            yi = QTreeWidgetItem([f"{year}   ({total})"])
            yi.setData(0, Qt.ItemDataRole.UserRole, (year, None))
            for month, items in months.items():
                mi = QTreeWidgetItem([f"{MONTH_NAMES[month]}   ({len(items)})"])
                mi.setData(0, Qt.ItemDataRole.UserRole, (year, month))
                yi.addChild(mi)
            self.tree.addTopLevelItem(yi)
            if first is None:
                first = yi
                yi.setExpanded(True)
        self.tree.blockSignals(False)
        self._grouped = grouped
        if first:
            self.tree.setCurrentItem(first)
        else:
            self.date_grid.set_items([])

    def _on_tree(self, item, _prev):
        if not item:
            return
        year, month = item.data(0, Qt.ItemDataRole.UserRole)
        months = self._grouped.get(year, {})
        if month is None:
            items = [e for m in months.values() for e in m]
        else:
            items = months.get(month, [])
        self.date_grid.set_items(items)

    # --- apertura e menu -------------------------------------------------
    def _activate(self, grid: MediaGrid, it):
        if isinstance(it, FolderItem):
            self.open_folder(it.path)
            return
        entries = grid.model_.entries()
        try:
            i = entries.index(it)
        except ValueError:
            return
        Viewer(entries, i, self.provider, self.window()).exec()

    def _context_menu(self, grid: MediaGrid, pos):
        idx = grid.indexAt(pos)
        if not idx.isValid():
            return
        from .grid import ItemRole
        it = idx.data(ItemRole)
        path = it.path
        menu = QMenu(self)
        if isinstance(it, Entry):
            menu.addAction("Apri", lambda: self._activate(grid, it))
            menu.addAction("Apri con l'app predefinita", lambda: open_with_default_app(path))
        else:
            menu.addAction("Apri cartella", lambda: self.open_folder(path))
        menu.addAction("Mostra nella cartella", lambda: reveal_in_file_manager(path))
        if isinstance(it, Entry) and self.mode_group.checkedId() != 0:
            act = QAction("Vai alla cartella in HPM", menu)
            act.triggered.connect(lambda: (self.mode_group.button(0).setChecked(True), self.set_mode(0),
                                           self.open_folder(it.folder)))
            menu.addAction(act)
        menu.exec(grid.viewport().mapToGlobal(pos))

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Backspace and self.stack.currentIndex() == 0 and self.folder != self.root:
            self.open_folder(os.path.dirname(self.folder))
        else:
            super().keyPressEvent(e)

    def shutdown(self):
        if self.task:
            self.task.cancel()
        self.dates.close()
