"""Pagina Libreria: modalità Cartelle, Raccolta e Per data."""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QPointF, QRectF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QInputDialog,
                               QLabel, QListWidget, QListWidgetItem, QMenu, QMessageBox, QProgressBar,
                               QPushButton, QSlider, QSplitter, QStackedWidget, QToolButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core.fsutil import inside, move_to_trash
from ..core import thumbs
from ..core.library import DateCache, Entry, changes_since, group_by_month, scan_library
from ..core.media import MONTH_NAMES
from ..core.tags import FAVORITE, clean_name
from ..core.private import is_private, make_private, make_public, private_dir
from .grid import FolderItem, MediaGrid
from .icons import heart_icon, large_photo_icon, people_icon, small_photo_icon, tag_icon
from .tags_ui import TagDialog, Tags
from .tasks import Task
from .thumbnails import ThumbnailProvider
from .viewer import Viewer, file_events, open_with_default_app, reveal_in_file_manager
from .widgets import ElidedLabel, run_modal, segmented


# il tasto per il cestino come lo chiama la tastiera: «delete» (⌫) sui Mac, Canc altrove
DEL_KEY = "⌘⌫" if sys.platform == "darwin" else "Canc"


def trash_icon(px: int = 36) -> QIcon:
    """Icona del cestino disegnata a linee: chiara se attiva, spenta se non c'è selezione."""
    icon = QIcon()
    for mode, color in ((QIcon.Mode.Normal, "#e8e8ec"), (QIcon.Mode.Active, "#ffffff"),
                        (QIcon.Mode.Disabled, "#4a4d55")):
        pm = QPixmap(px, px)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        u = px / 24
        pen = QPen(QColor(color), 1.9 * u, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                   Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.drawLine(QPointF(4 * u, 6.5 * u), QPointF(20 * u, 6.5 * u))            # bordo
        p.drawRoundedRect(QRectF(9.5 * u, 3 * u, 5 * u, 3.5 * u), u, u)            # maniglia
        p.drawRoundedRect(QRectF(6 * u, 6.5 * u, 12 * u, 14.5 * u), 2 * u, 2 * u)  # contenitore
        for x in (10, 14):
            p.drawLine(QPointF(x * u, 10.5 * u), QPointF(x * u, 17 * u))
        p.end()
        icon.addPixmap(pm, mode)
    return icon


class FolderIndex:
    """Conteggi e copertine delle cartelle calcolati dall'indice (niente accessi al disco)."""

    def __init__(self, root: str, entries: list[Entry]):
        self.root = os.path.normpath(root)
        self.private = os.path.normpath(private_dir(root))
        self.count: dict[str, int] = {}
        self.cover: dict[str, Entry] = {}
        self.children: dict[str, set[str]] = {}
        self.files: dict[str, list[Entry]] = {}
        for e in entries:  # già ordinate dalla più recente
            folder = os.path.normpath(e.folder)
            self.files.setdefault(folder, []).append(e)
            hidden = is_private(e.path, self.root)
            cur = folder
            while True:
                self.count[cur] = self.count.get(cur, 0) + 1
                old = self.cover.get(cur)
                if old is None or (old.is_video and not e.is_video):  # meglio una foto come copertina
                    self.cover[cur] = e
                if cur == self.root or len(cur) <= len(self.root):
                    break
                if hidden and cur == self.private:  # «private» si vede solo come cartella, chiusa
                    self.children.setdefault(self.root, set()).add(cur)
                    break
                parent = os.path.dirname(cur)
                self.children.setdefault(parent, set()).add(cur)
                cur = parent

    def items_in(self, folder: str) -> list:
        folder = os.path.normpath(folder)
        subs = sorted(self.children.get(folder, ()), key=lambda p: os.path.basename(p).lower())
        out: list = [FolderItem(s, self.count[s], self.cover.get(s), is_private(s, self.root)) for s in subs]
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


def changes_text(new: list[str], missing: list[str]) -> str:
    """Es. «12 nuovi, 3 mancanti» (solo quello che c'è)."""
    parts = []
    if new:
        parts.append(f"{len(new)} {'nuovo' if len(new) == 1 else 'nuovi'}")
    if missing:
        parts.append(f"{len(missing)} {'mancante' if len(missing) == 1 else 'mancanti'}")
    return ", ".join(parts)


class ChangesDialog(QDialog):
    """Elenco dei file nuovi e mancanti dall'ultima apertura della libreria."""

    def __init__(self, root: str, new: list[str], missing: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("File nuovi e mancanti")
        self.resize(640, 480)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        for title, paths in (("Nuovi", new), ("Mancanti", missing)):
            if not paths:
                continue
            top = QTreeWidgetItem([f"{title}   ({len(paths)})"])
            top.addChildren([QTreeWidgetItem([os.path.relpath(p, root)]) for p in paths])
            self.tree.addTopLevelItem(top)
            top.setExpanded(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.addWidget(self.tree, 1)
        if missing:
            note = QLabel("I file mancanti sono stati spostati, rinominati o eliminati fuori da HPM. "
                          "Se sono ancora nella libreria, etichette e volti li hanno seguiti. I volti di "
                          "quelli eliminati restano salvati: puoi toglierli da Persone.")
            note.setObjectName("hint")
            note.setWordWrap(True)
            lay.addWidget(note)
        buttons = QDialogButtonBox()
        buttons.addButton("Chiudi", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)


class LibraryPage(QWidget):
    status = Signal(str)
    deleted = Signal(list)  # file spostati nel cestino
    moved = Signal(list)    # [(da, a)]: file spostati dentro o fuori da «private»
    analyze_requested = Signal(list)  # foto nuove in cui cercare i volti

    def __init__(self, cache_dir: str, settings: QSettings, tags: Tags, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.tags = tags
        self.faces = None  # FaceService, impostato dalla finestra principale
        self.provider = ThumbnailProvider(os.path.join(cache_dir, "thumbs"), self)
        self.dates = DateCache(os.path.join(cache_dir, "dates.sqlite"))
        self.root = ""
        self.entries: list[Entry] = []  # tutte, private comprese (servono alla vista Cartelle)
        self.public: list[Entry] = []   # senza le private: Raccolta, Per data, Etichette, Persone
        self.index: FolderIndex | None = None
        self.folder = ""
        self.unreachable = ""  # cartella che non si è potuta aprire (es. disco scollegato): «Aggiorna» riprova
        self.changes: tuple[list[str], list[str]] = ([], [])  # file nuovi e mancanti dall'ultima apertura
        self._quiet = False    # la prossima lettura non segnala i file cambiati (li ha spostati HPM)
        self.task: Task | None = None

        # barra superiore
        self.root_label = ElidedLabel("Nessuna cartella scelta")
        self.root_label.setObjectName("rootLabel")
        choose = QPushButton("Scegli cartella…")
        choose.setObjectName("primary")
        choose.clicked.connect(self.choose_root)
        self.refresh_btn = QPushButton("Aggiorna")
        self.refresh_btn.clicked.connect(lambda: self.refresh())
        self.mode_group = QButtonGroup(self)
        for i, name in enumerate(("Cartelle", "Raccolta", "Per data", "Etichette")):
            b = QToolButton()
            b.setText(name)
            b.setCheckable(True)
            b.setObjectName("segment")
            self.mode_group.addButton(b, i)
        self.modes = modes = segmented(self.mode_group.buttons())
        self.mode_group.idClicked.connect(self.set_mode)
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(90, 400)
        self.zoom.setValue(int(settings.value("thumb_size", 180)))
        self.zoom.setFixedWidth(130)
        self.zoom.setToolTip("Dimensione delle miniature")
        self.zoom.valueChanged.connect(self._on_zoom)
        self.trash_btn = QToolButton()
        self.trash_btn.setObjectName("trashBtn")
        self.trash_btn.setIcon(trash_icon())
        self.trash_btn.setIconSize(QSize(16, 16))
        self.trash_btn.setFixedSize(28, 28)
        self.trash_btn.setToolTip(f"Sposta nel cestino le foto selezionate ({DEL_KEY})")
        self.trash_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.trash_btn.setEnabled(False)
        self.trash_btn.clicked.connect(lambda: self.delete_selected())
        self.progress = QProgressBar()
        self.progress.setFixedWidth(180)
        self.progress.setTextVisible(False)
        self.progress.hide()

        bar = QHBoxLayout()
        bar.setContentsMargins(16, 12, 16, 8)
        bar.setSpacing(8)   # dentro un layout a spaziatura 0 la erediterebbe
        bar.addWidget(choose)
        bar.addWidget(self.refresh_btn)
        bar.addSpacing(8)
        bar.addWidget(self.root_label, 1)
        bar.addWidget(self.progress)
        bar.addSpacing(8)
        self.view_count = QLabel()
        self.view_count.setObjectName("viewCount")
        self.view_count.setToolTip("Elementi nella vista corrente")
        bar.addWidget(self.view_count)
        bar.addSpacing(8)
        bar.addWidget(modes)
        bar.addSpacing(8)
        for icon, tip, pos in ((small_photo_icon(), "Miniature più piccole", 0),
                               (large_photo_icon(), "Miniature più grandi", 1)):
            lbl = QLabel()
            lbl.setPixmap(icon.pixmap(QSize(18, 18)))
            lbl.setToolTip(tip)
            if pos:
                bar.addWidget(self.zoom)
            bar.addWidget(lbl)
        bar.addSpacing(8)
        bar.addWidget(self.trash_btn)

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

        # modalità Etichette
        self.tag_list = QListWidget()
        self.tag_list.setObjectName("tagList")
        self.tag_list.setIconSize(QSize(16, 16))
        self.tag_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tag_list.itemSelectionChanged.connect(self._on_tag_selection)
        self.tag_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tag_list.customContextMenuRequested.connect(self._tag_list_menu)
        tag_hint = QLabel("Ctrl/⌘ + clic per vedere le foto con più etichette insieme.\n"
                          "Per etichettare: seleziona le foto e premi T, oppure usa il tasto destro.")
        tag_hint.setObjectName("hint")
        tag_hint.setWordWrap(True)
        rename_b, delete_b = QPushButton("Rinomina…"), QPushButton("Elimina…")
        rename_b.clicked.connect(self._rename_tag)
        delete_b.clicked.connect(self._delete_tag)
        tag_btns = QHBoxLayout()
        tag_btns.addWidget(rename_b)
        tag_btns.addWidget(delete_b)
        left = QWidget()
        left.setObjectName("tagSide")
        left_l = QVBoxLayout(left)
        left_l.setContentsMargins(8, 8, 8, 8)
        left_l.addWidget(self.tag_list, 1)
        left_l.addLayout(tag_btns)
        left_l.addWidget(tag_hint)
        self.tag_header = QLabel()
        self.tag_header.setObjectName("tagHeader")
        self.tag_grid = self._make_grid(True)
        right = QWidget()
        right_l = QVBoxLayout(right)
        right_l.setContentsMargins(0, 0, 0, 0)
        right_l.setSpacing(0)
        right_l.addWidget(self.tag_header)
        right_l.addWidget(self.tag_grid, 1)
        tsplit = QSplitter()
        tsplit.addWidget(left)
        tsplit.addWidget(right)
        tsplit.setStretchFactor(1, 1)
        tsplit.setSizes([240, 900])
        tags.changed.connect(self._fill_tags)
        file_events.changed.connect(self._file_changed)

        self.empty = QLabel("Scegli una cartella per vedere le tue foto")
        self.empty.setObjectName("emptyHint")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.stack = QStackedWidget()
        for w in (up, self.all_grid, split, tsplit, self.empty):
            self.stack.addWidget(w)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(bar)
        lay.addWidget(self._make_changes_bar())
        lay.addWidget(self._make_selection_bar())
        lay.addWidget(self.stack, 1)

        QShortcut(QKeySequence(Qt.Key.Key_T), self, activated=self.edit_selected_tags,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        mode = int(settings.value("library_mode", 1))
        self.mode_group.button(mode).setChecked(True)
        self.stack.setCurrentWidget(self.empty)
        self._on_zoom(self.zoom.value())
        self._sync_controls()

    # ------------------------------------------------------------------
    def _sync_controls(self):
        """Senza una libreria aperta, i comandi che non farebbero nulla sono spenti."""
        for w in (self.modes, self.zoom):
            w.setEnabled(self.index is not None)
        self.refresh_btn.setEnabled(bool(self.root or self.unreachable))

    def _make_changes_bar(self) -> QWidget:
        """Avviso con i file nuovi o mancanti dall'ultima apertura."""
        self.changes_bar = QWidget()
        self.changes_bar.setObjectName("changesBar")
        self.changes_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.changes_label = QLabel()
        show_b, close_b = QPushButton("Mostra elenco…"), QPushButton("Chiudi")
        show_b.clicked.connect(lambda: run_modal(ChangesDialog(self.root, *self.changes, self.window())))
        close_b.clicked.connect(self.changes_bar.hide)
        self.analyze_b = QPushButton()
        self.analyze_b.setToolTip("Cerca i volti solo nelle foto nuove; i nomi li dai tu in Persone")
        self.analyze_b.clicked.connect(lambda: self.analyze_requested.emit(self.to_analyze))
        self.analyze_b.hide()
        self.to_analyze: list[str] = []  # foto nuove non ancora analizzate
        l = QHBoxLayout(self.changes_bar)
        l.setContentsMargins(16, 6, 16, 6)
        l.addWidget(self.changes_label)
        l.addSpacing(8)
        l.addWidget(show_b)
        l.addWidget(self.analyze_b)
        l.addStretch(1)
        l.addWidget(close_b)
        for b in (show_b, self.analyze_b, close_b):
            b.setProperty("compact", True)
        self.changes_bar.hide()
        return self.changes_bar

    def sync_analyze(self, *_):
        """Quante foto nuove restano da analizzare (cambia mentre si usa Persone)."""
        ok = self.faces is not None and self.faces.available()
        self.to_analyze = self.faces.store.not_scanned(self.to_analyze) if ok else []
        n = len(self.to_analyze)
        self.analyze_b.setText(f"Analizza {'la nuova' if n == 1 else 'le nuove'} ({n})")
        self.analyze_b.setVisible(n > 0)
        self.analyze_b.setEnabled(ok and not self.faces.is_busy())

    def _make_selection_bar(self) -> QWidget:
        """Barra che compare quando ci sono foto selezionate, con le azioni possibili."""
        self.sel_bar = QWidget()
        self.sel_bar.setObjectName("selectionBar")
        self.sel_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.sel_count = QLabel()
        tag_b = QPushButton("Etichette…  (T)")
        tag_b.clicked.connect(lambda: self.edit_selected_tags())
        open_b = QPushButton("Apri")
        open_b.clicked.connect(self._open_selected)
        fav_b = QPushButton("Preferiti")
        fav_b.setIcon(heart_icon())
        fav_b.setToolTip("Aggiunge le foto ai Preferiti, o le toglie se lo sono già (.)")
        fav_b.clicked.connect(lambda: self.toggle_favorite())
        self.private_b = QPushButton("Sposta in private")
        self.private_b.setToolTip("Sposta le foto nella cartella «private»: non compariranno in Raccolta, "
                                  "Per data ed Etichette. Le vedi solo aprendo la cartella in Cartelle.")
        self.private_b.clicked.connect(lambda: self.toggle_private())
        trash_b = QPushButton(f"Sposta nel cestino…  ({DEL_KEY})")
        trash_b.setObjectName("danger")
        trash_b.clicked.connect(lambda: self.delete_selected())
        clear_b = QPushButton("Deseleziona  (Esc)")
        clear_b.clicked.connect(lambda: self.current_grid().clearSelection())
        l = QHBoxLayout(self.sel_bar)
        l.setContentsMargins(16, 6, 16, 6)
        l.addWidget(self.sel_count)
        l.addSpacing(8)
        for b in (open_b, fav_b, tag_b, self.private_b, trash_b):
            b.setProperty("compact", True)
            l.addWidget(b)
        l.addStretch(1)
        clear_b.setProperty("compact", True)
        l.addWidget(clear_b)
        self.sel_bar.hide()
        return self.sel_bar

    def _open_selected(self):
        g = self.current_grid()
        sel = g.selected_entries()
        if sel:
            self._activate(g, sel[0])

    def _make_grid(self, popup: bool) -> MediaGrid:
        g = MediaGrid(self.provider, show_date_popup=popup, tags=self.tags)
        g.activatedItem.connect(lambda it, g=g: self._activate(g, it))
        g.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        g.customContextMenuRequested.connect(lambda pos, g=g: self._context_menu(g, pos))
        g.selectionModel().selectionChanged.connect(lambda *_: self._update_trash())
        for sig in (g.model_.modelReset, g.model_.rowsRemoved):
            sig.connect(lambda *_: self._update_view_count())
        for seq in (QKeySequence(QKeySequence.StandardKey.Delete), QKeySequence("Ctrl+Backspace")):
            QShortcut(seq, g, activated=lambda g=g: self.delete_selected(g),
                      context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), g, activated=g.clearSelection,
                  context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Period), g, activated=lambda g=g: self.toggle_favorite(g),
                  context=Qt.ShortcutContext.WidgetShortcut)
        return g

    def toggle_favorite(self, grid: MediaGrid | None = None):
        """Aggiunge le foto selezionate ai Preferiti (o le toglie se lo sono già tutte)."""
        sel = (grid or self.current_grid()).selected_entries()
        if not sel:
            return
        now = self.tags.toggle_favorite([e.path for e in sel])
        what = "1 foto" if len(sel) == 1 else f"{len(sel)} foto"
        self.status.emit(f"{what} {'aggiunte ai' if now else 'tolte dai'} Preferiti")

    def _grids(self):
        return (self.folder_grid, self.all_grid, self.date_grid, self.tag_grid)

    def current_grid(self) -> MediaGrid:
        return self._grids()[max(0, self.mode_group.checkedId())]

    def edit_selected_tags(self, grid: MediaGrid | None = None):
        grid = grid or self.current_grid()
        paths = [e.path for e in grid.selected_entries()]
        if not paths:
            self.status.emit("Seleziona prima una o più foto")
            return
        run_modal(TagDialog(self.tags, paths, self.window()))

    def _update_trash(self):
        n = len(self.current_grid().selected_entries()) if self.stack.currentIndex() < 4 else 0
        self.trash_btn.setEnabled(n > 0)
        total = len(self.current_grid().model_.entries())
        if n:
            sel = self.current_grid().selected_entries()
            back = all(is_private(e.path, self.root) for e in sel)
            self.private_b.setText("Togli da private" if back else "Sposta in private")
        self.sel_count.setText(f"{n} {'elemento selezionato' if n == 1 else 'elementi selezionati'} su {total}")
        self.sel_bar.setVisible(n > 0)

    def _update_view_count(self):
        """Quante foto e video (e cartelle) mostra la vista corrente."""
        if self.stack.currentIndex() >= 4 or not self.root or \
                (self.stack.currentIndex() == 3 and not self._selected_tags() and not self.tag_grid.model_.items):
            self.view_count.setText("")
            return
        items = self.current_grid().model_.items
        folders = sum(1 for it in items if isinstance(it, FolderItem))
        videos = sum(1 for it in items if isinstance(it, Entry) and it.is_video)
        photos = len(items) - folders - videos
        parts = [f"{photos} foto"] if photos or not (videos or folders) else []
        if videos:
            parts.append(f"{videos} video")
        if folders:
            parts.append(f"{folders} {'cartella' if folders == 1 else 'cartelle'}")
        self.view_count.setText(" · ".join(parts))
        self._update_trash()

    def delete_selected(self, grid: MediaGrid | None = None):
        grid = grid or self.current_grid()
        entries = grid.selected_entries()
        if not entries:
            self.status.emit("Seleziona prima una o più foto")
            return
        n = len(entries)
        what = f"«{entries[0].name}»" if n == 1 else f"questi {n} elementi"
        box = QMessageBox(QMessageBox.Icon.Question, "Spostare nel cestino?",
                          f"Spostare nel cestino {what}?", parent=self.window())
        box.setInformativeText("Potrai recuperarli dal Cestino del sistema. "
                               "Le loro etichette e i volti riconosciuti verranno tolti da HPM.")
        ok = box.addButton("Sposta nel cestino", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Annulla", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(ok)
        box.exec()
        if box.clickedButton() is not ok:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            done, failed = move_to_trash([e.path for e in entries])
        finally:
            QApplication.restoreOverrideCursor()
        if done:
            self.dates.update_seen(self.root, removed=done)  # tolti da HPM: non sono «mancanti»
            self._remove_entries(done)
            self.tags.forget(done)
            self.deleted.emit(done)
            self.status.emit(f"{len(done)} {'elemento spostato' if len(done) == 1 else 'elementi spostati'} nel cestino")
        if failed:
            lines = "\n".join(f"• {os.path.basename(p)}: {err}" for p, err in failed[:10])
            more = f"\n… e altri {len(failed) - 10}" if len(failed) > 10 else ""
            QMessageBox.warning(self.window(), "Cestino",
                                f"Non è stato possibile spostare {len(failed)} file:\n{lines}{more}")

    def toggle_private(self, grid: MediaGrid | None = None):
        """Sposta le foto selezionate in «private», o le rimette al loro posto se sono già tutte private."""
        grid = grid or self.current_grid()
        sel = grid.selected_entries()
        if not sel or not self.root:
            self.status.emit("Seleziona prima una o più foto")
            return
        back = all(is_private(e.path, self.root) for e in sel)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            done, failed = (make_public if back else make_private)(self.root, [e.path for e in sel])
        finally:
            QApplication.restoreOverrideCursor()
        if done:
            self.tags.move_tags(done)
            # le foto private non lasciano tracce nelle cache: miniature e date dei vecchi percorsi
            mtimes = {e.path: e.mtime for e in self.entries}
            for src, _dst in done:
                if src in mtimes:
                    self.provider.discard(src, mtimes[src])
            self.dates.forget([src for src, _dst in done])
            self.dates.update_seen(self.root, removed=[src for src, _dst in done],
                                   added=[dst for _src, dst in done if not is_private(dst, self.root)])
            self.moved.emit(done)
            new_path = dict(done)
            old = {e.path: e for e in self.entries}
            rows = []
            for src, dst in done:
                e = old.get(src)
                if e:
                    rows.append((dst, e.mtime, os.path.getsize(dst), e.date.timestamp()))
            self.dates.store(rows)  # niente da rileggere: la data di scatto è la stessa
            entries = [Entry(new_path[e.path], e.date, e.mtime) if e.path in new_path else e
                       for e in self.entries]
            entries.sort(key=lambda e: (e.date, e.name), reverse=True)
            self._set_entries(entries)
            n = len(done)
            what = "1 foto" if n == 1 else f"{n} foto"
            self.status.emit(f"{what} rimess{'a' if n == 1 else 'e'} al loro posto" if back else
                             f"{what} spostat{'a' if n == 1 else 'e'} in «private»: le trovi in Cartelle")
        if failed:
            lines = "\n".join(f"• {os.path.basename(p)}: {err}" for p, err in failed[:10])
            more = f"\n… e altri {len(failed) - 10}" if len(failed) > 10 else ""
            QMessageBox.warning(self.window(), "Foto private",
                                f"Non è stato possibile spostare {len(failed)} file:\n{lines}{more}")

    def _remove_entries(self, paths: list[str]):
        gone = set(paths)
        # come Finder e Foto: dopo l'eliminazione diventa corrente la foto che veniva dopo
        rows = {}
        for g in self._grids():
            cur = g.currentIndex().row()
            above = sum(1 for it in g.model_.items[:max(0, cur)] if isinstance(it, Entry) and it.path in gone)
            rows[g] = cur - above if cur >= 0 else -1
        self.entries = [e for e in self.entries if e.path not in gone]
        self.public = [e for e in self.public if e.path not in gone]
        self.index = FolderIndex(self.root, self.entries)
        for g in (self.all_grid, self.date_grid, self.tag_grid):
            g.model_.remove_paths(gone)
            if rows[g] >= 0:
                self._select_row(g, rows[g])
        # cartelle: conteggi e copertine cambiano, ma la vista resta dov'era
        bar = self.folder_grid.verticalScrollBar()
        pos = bar.value()
        self.folder_grid.model_.set_items(self.index.items_in(self.folder))
        bar.setValue(pos)
        if rows[self.folder_grid] >= 0:
            self._select_row(self.folder_grid, rows[self.folder_grid])
        cur = self.tree.currentItem()
        self._fill_tree(keep=cur.data(0, Qt.ItemDataRole.UserRole) if cur else None)
        self._update_trash()

    @staticmethod
    def _select_row(grid: MediaGrid, row: int):
        """Rende corrente la riga `row` (o l'ultima, se la lista è più corta), saltando le
        intestazioni e le cartelle."""
        items = grid.model_.items
        if not items:
            return
        row = min(max(0, row), len(items) - 1)
        order = list(range(row, len(items))) + list(range(row - 1, -1, -1))
        target = next((i for i in order if isinstance(items[i], Entry)), None)
        if target is None:
            return
        idx = grid.model_.index(target)
        grid.selectionModel().setCurrentIndex(idx, grid.selectionModel().SelectionFlag.ClearAndSelect)

    def _file_changed(self, path: str):
        """Un file è stato modificato (es. ruotato nel visualizzatore): aggiorna la sua voce,
        così la miniatura viene rifatta."""
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return
        self.provider.invalidate(path)
        old = next((e for e in self.entries if e.path == path), None)
        if old is None:
            return
        new = Entry(path, old.date, mtime)
        self.entries = [new if e.path == path else e for e in self.entries]
        self.public = [new if e.path == path else e for e in self.public]
        self.index = FolderIndex(self.root, self.entries)
        for g in (self.all_grid, self.date_grid, self.tag_grid):
            g.model_.replace_entries({path: new})
        bar = self.folder_grid.verticalScrollBar()
        pos = bar.value()
        self.folder_grid.model_.set_items(self.index.items_in(self.folder))
        bar.setValue(pos)

    def _on_zoom(self, v: int):
        self.settings.setValue("thumb_size", v)
        for g in self._grids():
            g.set_target_size(v)

    def choose_root(self):
        d = QFileDialog.getExistingDirectory(self, "Cartella da visualizzare", self.root or os.path.expanduser("~"))
        if d:
            self.load(d)

    def refresh(self):
        """Rilegge la libreria aperta, o riprova con la cartella che non era raggiungibile."""
        root = self.root or self.unreachable
        if root:
            self.load(root)
        else:
            self.status.emit("Scegli prima una cartella")

    def _show_unreachable(self, root: str):
        """La cartella non c'è (es. disco esterno scollegato): lo si dice, senza dare per mancanti le foto."""
        self.status.emit(f"Cartella non raggiungibile: {root}")
        if self.index is None:
            self.unreachable = root
            self.root_label.setText(root)
            self.empty.setText("La cartella della libreria non è raggiungibile.\n"
                               "Se è su un disco esterno o di rete, collegalo e premi «Aggiorna».\n"
                               "Etichette e volti restano salvati.")
        self._sync_controls()

    def load(self, root: str, quiet: bool = False):
        """Legge la libreria. `quiet`: i file sono appena stati spostati da HPM, non vanno segnalati."""
        if not root:
            return
        if not os.path.isdir(root):
            self._show_unreachable(root)
            return
        self._quiet = self._quiet or quiet
        if self.task:
            self.task.cancel()
        # self.root resta quello della libreria mostrata finché la nuova non è pronta: le azioni
        # sulle foto ancora a schermo (private, cestino…) devono agire sulla loro libreria
        root = os.path.normpath(root)
        self.root_label.setText(root)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.status.emit("Lettura della libreria…")
        if self.index is None:
            self.empty.setText("Caricamento della libreria…")

        def work(task):
            errors: list = []
            entries = scan_library(root, self.dates, progress=lambda d, t: task.report("", d, t),
                                   cancelled=task.is_cancelled, errors=errors)
            if not os.path.isdir(root):  # disco scollegato durante la lettura: l'elenco non è completo
                raise OSError("cartella non raggiungibile")
            seen = self.dates.last_seen(root)
            public = [e.path for e in entries if not is_private(e.path, root)]
            changes = (public, []) if seen is None else changes_since(
                seen, public, [e.filename for e in errors if e.filename])
            # etichette di foto spostate o rinominate fuori dall'app
            relinked = self.tags.store.relink(e.path for e in entries) if entries else 0
            gone = []
            if self.faces is not None and entries:  # libreria vuota: forse il disco non è montato
                self.faces.store.relink(public)
                gone = self.faces.store.missing_photos(root, [e.filename for e in errors if e.filename])
            thumbs.prune(self.provider.cache_dir)  # la cache delle miniature non cresce all'infinito
            return entries, relinked, len(errors), changes, seen is None, gone

        task = Task(work)
        # i segnali di una lettura vecchia (annullata) non toccano piu' la barra
        task.progress.connect(lambda *a, t=task: t is self.task and self._on_progress(*a))
        task.finished.connect(lambda entries, t=task: self._on_loaded(t, root, entries))
        task.failed.connect(lambda msg, t=task: t is self.task and self._load_failed(root, msg))
        self.task = task.start()

    def _load_failed(self, root: str, msg: str):
        self.task = None
        self.root_label.setText(self.root or "Nessuna cartella scelta")
        self.progress.hide()
        if not os.path.isdir(root):
            self._show_unreachable(root)
            return
        self.status.emit(f"Errore: {msg}")
        if self.index is None:
            self.empty.setText("Impossibile leggere la cartella. Scegline un'altra.")

    def _on_progress(self, _phase, done, total):
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        self.status.emit(f"Lettura della libreria… {done}/{total}")

    def _on_loaded(self, task, root: str, result):
        if task is not self.task:
            return
        entries, relinked, unreadable, (new, missing), first_time, gone = result
        self.task = None
        self.root = root
        self.unreachable = ""
        self.settings.setValue("library_root", root)
        if self.index is None:  # all'avvio si riapre anche la sottocartella
            saved = str(self.settings.value("library_folder", "") or "")
            if saved and inside(saved, root):
                self.folder = os.path.normpath(saved)
        self.dates.update_seen(root, added=new, removed=missing)
        report = not first_time and not self._quiet
        self._quiet = False
        self.changes = (new, missing) if report else ([], [])
        text = changes_text(*self.changes)
        self.changes_label.setText(f"Dall'ultima apertura: {text}")
        self.changes_bar.setVisible(bool(text))
        self.to_analyze = list(self.changes[0])
        self.sync_analyze()
        if self.faces is not None:
            self.faces.set_missing(gone)
        self.provider.retry_failed()
        self.progress.hide()
        self._set_entries(entries)
        if unreadable:
            self.status.emit(f"{len(self.public)} foto e video · {unreadable} "
                             f"{'cartella non leggibile' if unreadable == 1 else 'cartelle non leggibili'} "
                             "(permessi)" + (f" · {text}" if text else ""))
        elif text:
            self.status.emit(f"{len(self.public)} foto e video · {text}")
        if relinked:
            self.tags.changed.emit()

    def _set_entries(self, entries: list[Entry]):
        self.entries = entries
        self.public = [e for e in entries if not is_private(e.path, self.root)]
        self.index = FolderIndex(self.root, entries)
        videos = sum(1 for e in self.public if e.is_video)
        self.status.emit(f"{len(self.public) - videos} foto e {videos} video")
        keep_folder = self.folder if self.folder and inside(self.folder, self.root) else self.root
        while keep_folder != self.root and not os.path.isdir(keep_folder):  # sparita: la più vicina sopra
            up = os.path.dirname(keep_folder)
            keep_folder = up if inside(up, self.root) and up != keep_folder else self.root
        bar = self.folder_grid.verticalScrollBar()
        pos = bar.value() if keep_folder == self.folder else 0
        self.open_folder(keep_folder)
        bar.setValue(pos)
        self.all_grid.set_items(self.public)
        cur = self.tree.currentItem()
        self._fill_tree(keep=cur.data(0, Qt.ItemDataRole.UserRole) if cur else None)
        self._fill_tags()
        self.set_mode(self.mode_group.checkedId())
        self._sync_controls()

    def set_mode(self, mode: int):
        self.settings.setValue("library_mode", mode)
        if not self.root:
            self.stack.setCurrentWidget(self.empty)
            return
        self.stack.setCurrentIndex(mode)
        self._update_trash()
        self._update_view_count()

    # --- Cartelle -------------------------------------------------------
    def open_folder(self, folder: str):
        if not self.index:
            return
        self.folder = os.path.normpath(folder)
        # «private» non si riapre da sola al prossimo avvio
        self.settings.setValue("library_folder", self.root if is_private(self.folder, self.root) else self.folder)
        self.crumbs.set_path(self.root, self.folder)
        self.folder_grid.set_items(self.index.items_in(self.folder))

    # --- Per data -------------------------------------------------------
    def _fill_tree(self, keep=None):
        self.tree.blockSignals(True)
        self.tree.clear()
        grouped = group_by_month(self.public)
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
        self._grouped = grouped
        kept = self._find_tree_item(keep) if keep else None
        if kept:  # dopo un'eliminazione: resta sullo stesso mese senza ricaricare la griglia
            if kept.parent():
                kept.parent().setExpanded(True)
            self.tree.setCurrentItem(kept)
            self.tree.blockSignals(False)
            self._on_tree(kept, None)   # ricarica solo se il contenuto e' cambiato (es. foto spostata in private)
            return
        self.tree.blockSignals(False)
        if first:
            self.tree.setCurrentItem(first)
        else:
            self.date_grid.set_items([])

    def _find_tree_item(self, data):
        for i in range(self.tree.topLevelItemCount()):
            yi = self.tree.topLevelItem(i)
            if yi.data(0, Qt.ItemDataRole.UserRole) == data:
                return yi
            for j in range(yi.childCount()):
                if yi.child(j).data(0, Qt.ItemDataRole.UserRole) == data:
                    return yi.child(j)
        return None

    def _on_tree(self, item, _prev):
        if not item:
            return
        year, month = item.data(0, Qt.ItemDataRole.UserRole)
        months = self._grouped.get(year, {})
        if month is None:
            items = [e for m in months.values() for e in m]
        else:
            items = months.get(month, [])
        if [x.path for x in self.date_grid.model_.entries()] != [x.path for x in items]:
            self.date_grid.set_items(items)

    # --- Etichette -------------------------------------------------------
    def _fill_tags(self):
        selected = {i.data(Qt.ItemDataRole.UserRole) for i in self.tag_list.selectedItems()}
        counts: dict[str, int] = {}
        untagged = 0
        for e in self.public:
            names = self.tags.tags_of(e.path)
            untagged += not names
            for n in names:
                counts[n] = counts.get(n, 0) + 1
        self.tag_list.blockSignals(True)
        self.tag_list.clear()
        blank = QPixmap(16, 16)
        blank.fill(Qt.GlobalColor.transparent)
        none_item = QListWidgetItem(QIcon(blank), f"Senza etichetta   ({untagged})")
        none_item.setData(Qt.ItemDataRole.UserRole, "")
        self.tag_list.addItem(none_item)
        persons = {p.label.casefold() for p in self.faces.store.persons()} if self.faces is not None else set()
        for name in sorted(counts, key=lambda n: (n != FAVORITE, n.casefold())):
            icon = heart_icon() if name == FAVORITE else people_icon() if name.casefold() in persons else tag_icon()
            it = QListWidgetItem(icon, f"{name}   ({counts[name]})")
            it.setData(Qt.ItemDataRole.UserRole, name)
            self.tag_list.addItem(it)
            it.setSelected(name in selected)
        none_item.setSelected("" in selected)
        self.tag_list.blockSignals(False)
        self._on_tag_selection()

    def _selected_tags(self) -> list[str]:
        return [i.data(Qt.ItemDataRole.UserRole) for i in self.tag_list.selectedItems()]

    def _on_tag_selection(self):
        names = self._selected_tags()
        if not names:
            self.tag_header.setText("Scegli un'etichetta a sinistra")
            if self.tag_grid.model_.rowCount():   # set_items svuota la coda delle miniature di tutte le griglie
                self.tag_grid.set_items([])
            return
        if "" in names:
            items = [e for e in self.public if not self.tags.tags_of(e.path)]
            self.tag_header.setText(f"Foto senza etichetta · {len(items)}")
        else:
            keys = self.tags.paths_with(names)
            items = [e for e in self.public if self.tags.key(e.path) in keys]
            self.tag_header.setText(f"{' + '.join(names)} · {len(items)} foto")
        old = [e.path for e in self.tag_grid.model_.entries()]
        if old != [e.path for e in items]:
            self.tag_grid.set_items(items)

    def _tag_list_menu(self, pos):
        it = self.tag_list.itemAt(pos)
        if not it or not it.data(Qt.ItemDataRole.UserRole):
            return
        if not it.isSelected():
            self.tag_list.clearSelection()
            it.setSelected(True)
        menu = QMenu(self)
        menu.addAction("Rinomina…", self._rename_tag)
        menu.addAction("Elimina…", self._delete_tag)
        menu.exec(self.tag_list.viewport().mapToGlobal(pos))

    def _one_selected_tag(self) -> str | None:
        names = [n for n in self._selected_tags() if n]
        if len(names) != 1:
            QMessageBox.information(self, "Etichette", "Seleziona una sola etichetta.")
            return None
        return names[0]

    def _person_of_tag(self, name: str):
        """La persona (in Persone) che usa questa etichetta, se c'è."""
        return self.faces.store.person_by_label(name) if self.faces is not None else None

    def _rename_tag(self):
        old = self._one_selected_tag()
        if not old:
            return
        person = self._person_of_tag(old)
        title = "Rinomina persona" if person else "Rinomina etichetta"
        new, ok = QInputDialog.getText(self, title, "Nuovo nome:", text=old)
        new = clean_name(new)
        if not ok or not new or new == old:
            return
        if person:
            # è l'etichetta di una persona: si rinomina la persona, che aggiorna l'etichetta
            self.faces.rename(person.id, new)
            return
        existing = next((n for n in self.tags.all_names() if n.casefold() == new.casefold()), None)
        if existing and existing.casefold() != old.casefold():
            if QMessageBox.question(self, "Unire le etichette?",
                                    f"L'etichetta «{existing}» esiste già.\n"
                                    f"Vuoi unire «{old}» in «{existing}»?") != QMessageBox.StandardButton.Yes:
                return
        self.tags.rename(old, new)

    def _delete_tag(self):
        name = self._one_selected_tag()
        if not name:
            return
        n = len(self.tags.paths_with([name]))
        person = self._person_of_tag(name)
        if person:
            if QMessageBox.question(
                    self, "Eliminare la persona?",
                    f"«{name}» è l'etichetta di una persona riconosciuta in Persone.\n"
                    f"Eliminandola elimini anche la persona: i suoi volti tornano da identificare e "
                    f"l'etichetta viene tolta da {n} foto. Le foto non vengono toccate.") \
                    == QMessageBox.StandardButton.Yes:
                self.faces.delete_person(person.id)
            return
        if QMessageBox.question(self, "Eliminare l'etichetta?",
                                f"Eliminare «{name}» da {n} foto?\nLe foto non vengono toccate.") \
                == QMessageBox.StandardButton.Yes:
            self.tags.delete(name)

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
        run_modal(Viewer(entries, i, self.provider, self.window(), tags=self.tags))

    def _context_menu(self, grid: MediaGrid, pos):
        idx = grid.indexAt(pos)
        if not idx.isValid():
            return
        from .grid import ItemRole
        it = idx.data(ItemRole)
        path = it.path
        menu = QMenu(self)
        if isinstance(it, Entry):
            if not grid.selectionModel().isSelected(idx):
                from PySide6.QtCore import QItemSelectionModel
                grid.selectionModel().select(idx, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            n = len(grid.selected_entries())
            menu.addAction("Apri", lambda: self._activate(grid, it))
            fav = all(self.tags.is_favorite(e.path) for e in grid.selected_entries())
            menu.addAction(heart_icon(not fav), ("Togli dai Preferiti" if fav else "Aggiungi ai Preferiti") + "  (.)",
                           lambda: self.toggle_favorite(grid))
            menu.addAction(f"Etichette…  (T)" if n == 1 else f"Etichette di {n} foto…  (T)",
                           lambda: self.edit_selected_tags(grid))
            menu.addSeparator()
            menu.addAction("Apri con l'app predefinita", lambda: open_with_default_app(path))
            back = all(is_private(e.path, self.root) for e in grid.selected_entries())
            menu.addAction("Togli da private" if back else "Sposta in private",
                           lambda: self.toggle_private(grid))
            menu.addAction(f"Sposta nel cestino…  ({DEL_KEY})" if n == 1 else f"Sposta {n} elementi nel cestino…  ({DEL_KEY})",
                           lambda: self.delete_selected(grid))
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
        # Backspace (da solo) torna alla cartella superiore in Cartelle; per il cestino serve ⌘⌫ o Canc,
        # così un tasto premuto per sbaglio non sposta mai foto nel cestino
        if (e.key() == Qt.Key.Key_Backspace and e.modifiers() == Qt.KeyboardModifier.NoModifier
                and self.stack.currentIndex() == 0 and self.folder != self.root):
            self.open_folder(os.path.dirname(self.folder))
        else:
            super().keyPressEvent(e)

    def shutdown(self):
        if self.task:
            self.task.cancel()
        self.dates.close()
