"""Library page: Folders, All photos, By date, Tags and Albums modes."""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QPoint, QPointF, QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QInputDialog,
                               QLabel, QListWidget, QListWidgetItem, QMenu, QMessageBox, QProgressBar,
                               QPushButton, QSizePolicy, QSlider, QSplitter, QStackedWidget, QToolButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..i18n import tr, trn
from ..core.fsutil import compare_key, inside, move_to_trash
from ..core import crashlog, thumbs
from ..core.library import DateCache, Entry, changes_since, group_by_month, scan_library
from ..core.media import month_name
from ..core.search import SearchIndex, parse
from ..core.tags import FAVORITE, tag_label, typed_name
from ..core.private import PRIVATE_DIR, is_private, make_private, make_public, private_library
from .export_dialog import Exporter
from .grid import FolderItem, MediaGrid
from .icons import (album_icon, heart_icon, large_photo_icon, people_icon, search_icon, small_photo_icon,
                    tag_icon)
from .map_view import MapView
from .tiles import Tiles
from .search_bar import SearchField
from .tags_ui import FlowLayout, TagDialog, Tags
from .tasks import Task, run_with_progress
from .thumbnails import ThumbnailProvider
from .viewer import Viewer, file_events, open_with_default_app, reveal_in_file_manager
from .widgets import ElidedLabel, photo_count, run_modal, segmented


def del_key() -> str:
    """The key for the trash as the keyboard calls it: “delete” (⌫) on Macs, Del elsewhere."""
    return "⌘⌫" if sys.platform == "darwin" else tr("Del")


def find_key() -> str:
    return "⌘F" if sys.platform == "darwin" else "Ctrl+F"


def trash_icon(px: int = 36) -> QIcon:
    """Trash icon drawn with lines: light if active, dim if nothing is selected."""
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
        p.drawLine(QPointF(4 * u, 6.5 * u), QPointF(20 * u, 6.5 * u))            # rim
        p.drawRoundedRect(QRectF(9.5 * u, 3 * u, 5 * u, 3.5 * u), u, u)            # handle
        p.drawRoundedRect(QRectF(6 * u, 6.5 * u, 12 * u, 14.5 * u), 2 * u, 2 * u)  # bin
        for x in (10, 14):
            p.drawLine(QPointF(x * u, 10.5 * u), QPointF(x * u, 17 * u))
        p.end()
        icon.addPixmap(pm, mode)
    return icon


class FolderIndex:
    """Counts and covers of the folders computed from the index (no disk access)."""

    def __init__(self, root: str, entries: list[Entry]):
        self.root = os.path.normpath(root)
        self.count: dict[str, int] = {}
        self.cover: dict[str, Entry] = {}
        self.children: dict[str, set[str]] = {}
        self.files: dict[str, list[Entry]] = {}
        for e in entries:  # already sorted, most recent first
            folder = os.path.normpath(e.folder)
            self.files.setdefault(folder, []).append(e)
            library = private_library(e.path, self.root)  # its private folder is only visible closed
            private = compare_key(os.path.join(library, PRIVATE_DIR)) if library else None
            cur = folder
            while True:
                self.count[cur] = self.count.get(cur, 0) + 1
                old = self.cover.get(cur)
                if old is None or (old.is_video and not e.is_video):  # a photo makes a better cover
                    self.cover[cur] = e
                if cur == self.root or len(cur) <= len(self.root):
                    break
                if private and compare_key(cur) == private:
                    self._reach(cur)
                    break
                parent = os.path.dirname(cur)
                self.children.setdefault(parent, set()).add(cur)
                cur = parent

    def _reach(self, folder: str):
        """The folders above are there even if they have only private photos, which they don't count."""
        while folder != self.root and len(folder) > len(self.root):
            parent = os.path.dirname(folder)
            self.children.setdefault(parent, set()).add(folder)
            self.count.setdefault(folder, 0)
            folder = parent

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
    """E.g. “12 new, 3 missing” (only what there is)."""
    parts = []
    if new:
        parts.append(trn(len(new), "1 new", "{n} new"))
    if missing:
        parts.append(trn(len(missing), "1 missing", "{n} missing"))
    return ", ".join(parts)


def move_errors(failed: list[tuple[str, str]]) -> str:
    lines = [trn(len(failed), "1 file could not be moved:", "{n} files could not be moved:")]
    lines += [f"• {os.path.basename(p)}: {err}" for p, err in failed[:10]]
    if len(failed) > 10:
        lines.append(tr("… and {n} more", n=len(failed) - 10))
    return "\n".join(lines)


class ChangesDialog(QDialog):
    """List of the files that are new or missing since the library was last opened."""

    def __init__(self, root: str, new: list[str], missing: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("New and missing files"))
        self.resize(640, 480)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        for title, paths in ((tr("New"), new), (tr("Missing"), missing)):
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
            note = QLabel(tr("The missing files were moved, renamed or deleted outside HPM. If they are still in "
                             "the library, their tags and faces have followed them. The faces of the deleted "
                             "ones are kept: you can remove them from People."))
            note.setObjectName("hint")
            note.setWordWrap(True)
            lay.addWidget(note)
        buttons = QDialogButtonBox()
        buttons.addButton(tr("Close"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)


class LibraryPage(QWidget):
    status = Signal(str)
    deleted = Signal(list)  # files moved to the trash
    moved = Signal(list)    # [(from, to)]: files moved into or out of “private”
    page_requested = Signal()  # from the Map: the Library must be shown
    analyze_requested = Signal(list)  # new photos in which to look for faces
    changed = Signal()      # the photos shown, or whether there is a library, have changed

    def __init__(self, cache_dir: str, settings: QSettings, tags: Tags, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.tags = tags
        self.faces = None  # FaceService, set by the main window
        self.provider = ThumbnailProvider(os.path.join(cache_dir, "thumbs"), self)
        self.provider.tiles = Tiles(settings, cache_dir, self)
        self.dates = DateCache(os.path.join(cache_dir, "dates.sqlite"))
        self.root = ""
        self.entries: list[Entry] = []  # all of them, private included (needed by the Folders view)
        self.public: list[Entry] = []   # without the private ones: All photos, By date, Tags, People
        self.index: FolderIndex | None = None
        self.folder = ""
        self.unreachable = ""  # folder that couldn't be opened (e.g. disconnected drive): “Refresh” tries again
        self.changes: tuple[list[str], list[str]] = ([], [])  # files new and missing since the last opening
        self._shown_root = ""  # library whose photos are in the views
        self._removing = False  # photos are being removed from the grids: the counts are updated at the end
        self._stale = False    # something changed while the library was being read: it must be read again
        self._quiet = False    # the next read doesn't report changed files (HPM moved them)
        self.task: Task | None = None
        self.exporter = Exporter(settings, self)
        self.exporter.status.connect(self.status)
        self.exporter.done.connect(self._exported)
        self._by_key: dict[str, Entry] | None = None  # public photos by key, made when needed
        self._search_index: SearchIndex | None = None  # the same for the search
        self.searching = False  # the results of a search are shown instead of the view

        # top bar
        self.root_label = ElidedLabel(tr("No folder chosen"))
        self.root_label.setObjectName("rootLabel")
        choose = QPushButton(tr("Choose folder…"))
        choose.setObjectName("primary")
        choose.clicked.connect(self.choose_root)
        self.refresh_btn = QPushButton(tr("Refresh"))
        self.refresh_btn.clicked.connect(lambda: self.refresh())
        self.mode_group = QButtonGroup(self)
        for i, name in enumerate((tr("Folders"), tr("All photos"), tr("By date"), tr("Tags"),
                                  tr("Albums"))):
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
        self.zoom.setMinimumWidth(50)  # narrower in small windows
        self.zoom.setMaximumWidth(130)
        self.zoom.setToolTip(tr("Thumbnail size"))
        self.zoom.valueChanged.connect(self._on_zoom)
        self.trash_btn = QToolButton()
        self.trash_btn.setObjectName("trashBtn")
        self.trash_btn.setIcon(trash_icon())
        self.trash_btn.setIconSize(QSize(16, 16))
        self.trash_btn.setFixedSize(28, 28)
        self.trash_btn.setToolTip(tr("Move the selected photos to the trash ({key})", key=del_key()))
        self.trash_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.trash_btn.setEnabled(False)
        self.trash_btn.clicked.connect(lambda: self.delete_selected())
        self.progress = QProgressBar()
        self.progress.setFixedWidth(80)
        policy = self.progress.sizePolicy()  # its room stays: appearing, it would widen the page and move the photos
        policy.setRetainSizeWhenHidden(True)
        self.progress.setSizePolicy(policy)
        self.progress.setTextVisible(False)
        self.progress.hide()

        bar = QHBoxLayout()
        bar.setContentsMargins(16, 12, 16, 8)
        bar.setSpacing(8)   # inside a layout with spacing 0 it would inherit it
        bar.addWidget(choose)
        bar.addWidget(self.refresh_btn)
        bar.addSpacing(8)
        bar.addWidget(self.root_label, 1)
        bar.addWidget(self.progress)
        bar.addSpacing(8)
        self.search_btn = QToolButton()
        self.search_btn.setObjectName("trashBtn")
        self.search_btn.setIcon(search_icon())
        self.search_btn.setIconSize(QSize(16, 16))
        self.search_btn.setFixedSize(28, 28)
        self.search_btn.setToolTip(tr("Search by name, folder, date, tag and person ({key})", key=find_key()))
        self.search_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.search_btn.clicked.connect(lambda: self.open_search())
        bar.addWidget(self.search_btn)
        bar.addSpacing(8)
        self.view_count = QLabel()
        self.view_count.setObjectName("viewCount")
        self.view_count.setToolTip(tr("Items in the current view"))
        bar.addWidget(self.view_count)
        bar.addSpacing(8)
        bar.addWidget(modes)
        bar.addSpacing(8)
        for icon, tip, pos in ((small_photo_icon(), tr("Smaller thumbnails"), 0),
                               (large_photo_icon(), tr("Larger thumbnails"), 1)):
            lbl = QLabel()
            lbl.setPixmap(icon.pixmap(QSize(18, 18)))
            lbl.setToolTip(tip)
            if pos:
                bar.addWidget(self.zoom, 1)
            bar.addWidget(lbl)
        bar.addSpacing(8)
        bar.addWidget(self.trash_btn)

        # Folders mode
        self.crumbs = Breadcrumb()
        self.crumbs.navigate.connect(self.open_folder)
        self.folder_grid = self._make_grid(False)
        up = QWidget()
        up_l = QVBoxLayout(up)
        up_l.setContentsMargins(0, 0, 0, 0)
        up_l.setSpacing(0)
        up_l.addWidget(self.crumbs)
        up_l.addWidget(self.folder_grid, 1)

        # All photos mode
        self.all_grid = self._make_grid(True)

        # By date mode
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

        # Tags mode
        self.tag_list = QListWidget()
        self.tag_list.setObjectName("tagList")
        self.tag_list.setIconSize(QSize(16, 16))
        self.tag_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tag_list.itemSelectionChanged.connect(lambda: self._on_tag_selection())
        self.tag_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tag_list.customContextMenuRequested.connect(self._tag_list_menu)
        tag_hint = QLabel(tr("Ctrl/⌘ + click to see the photos with several tags together.\nTo tag: select the "
                             "photos and press T, or right-click."))
        tag_hint.setObjectName("hint")
        tag_hint.setWordWrap(True)
        rename_b, delete_b = QPushButton(tr("Rename…")), QPushButton(tr("Delete…"))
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
        tags.changed.connect(self._fill_albums)
        tags.changed.connect(self._search_again)
        self.search_grid = self._make_grid(True)
        file_events.changed.connect(self._file_changed)

        self.empty = QLabel(tr("Choose a folder to see your photos"))
        self.empty.setObjectName("emptyHint")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._make_map_view()

        self.stack = QStackedWidget()
        for w in (up, self.all_grid, split, tsplit, self._make_albums_view(), self.search_grid, self.empty):
            self.stack.addWidget(w)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(bar)
        lay.addWidget(self._make_search_bar())
        lay.addWidget(self._make_changes_bar())
        lay.addWidget(self._make_selection_bar())
        lay.addWidget(self.stack, 1)

        QShortcut(QKeySequence(Qt.Key.Key_T), self, activated=self.edit_selected_tags,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        mode = int(settings.value("library_mode", 1))
        (self.mode_group.button(mode) or self.mode_group.button(1)).setChecked(True)
        self.stack.setCurrentWidget(self.empty)
        self._on_zoom(self.zoom.value())
        self._sync_controls()

    # ------------------------------------------------------------------
    def _sync_controls(self):
        """Without an open library, the commands that would do nothing are off."""
        for w in (self.modes, self.zoom, self.search_btn):
            w.setEnabled(self.index is not None)
        self.refresh_btn.setEnabled(bool(self.root or self.unreachable))

    def _make_changes_bar(self) -> QWidget:
        """Notice with the files new or missing since the last opening."""
        self.changes_bar = QWidget()
        self.changes_bar.setObjectName("changesBar")
        self.changes_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.changes_label = QLabel()
        show_b, close_b = QPushButton(tr("Show list…")), QPushButton(tr("Close"))
        show_b.clicked.connect(lambda: run_modal(ChangesDialog(self.root, *self.changes, self.window())))
        close_b.clicked.connect(self.changes_bar.hide)
        self.analyze_b = QPushButton()
        self.analyze_b.setToolTip(tr("Looks for faces only in the new photos; you name them in People"))
        self.analyze_b.clicked.connect(lambda: self.analyze_requested.emit(self.to_analyze))
        self.analyze_b.hide()
        self.to_analyze: list[str] = []  # new photos not analyzed yet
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
        """How many new photos are left to analyze (it changes while using People)."""
        ok = self.faces is not None and self.faces.available()
        self.to_analyze = self.faces.store.not_scanned(self.to_analyze) if ok else []
        n = len(self.to_analyze)
        self.analyze_b.setText(trn(n, "Analyze the new one ({n})", "Analyze the new ones ({n})"))
        self.analyze_b.setVisible(n > 0)
        self.analyze_b.setEnabled(ok and not self.faces.is_busy())

    def _make_selection_bar(self) -> QWidget:
        """Bar that appears when photos are selected, with the possible actions."""
        self.sel_bar = QWidget()
        self.sel_bar.setObjectName("selectionBar")
        self.sel_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.sel_count = QLabel()
        tag_b = QPushButton(tr("Tags…  (T)"))
        tag_b.clicked.connect(lambda: self.edit_selected_tags())
        open_b = QPushButton(tr("Open"))
        open_b.clicked.connect(self._open_selected)
        fav_b = QPushButton(tr("Favorites"))
        fav_b.setIcon(heart_icon())
        fav_b.setToolTip(tr("Adds the photos to Favorites, or removes them if they already are (.)"))
        fav_b.clicked.connect(lambda: self.toggle_favorite())
        self.album_b = QPushButton(tr("Album…"))
        self.album_b.setToolTip(tr("Adds the photos to an album"))
        self.album_b.clicked.connect(lambda: self._album_menu(self.current_grid()).exec(
            self.album_b.mapToGlobal(self.album_b.rect().bottomLeft())))
        export_b = QPushButton(tr("Export…"))
        export_b.setToolTip(tr("Creates copies in a folder, also smaller or in another format"))
        export_b.clicked.connect(lambda: self.export_selected())
        self.private_b = QPushButton(tr("Move to private"))
        self.private_b.setToolTip(tr("Moves the photos to the “private” folder: they won't appear in All photos, "
                                     "By date, Tags and Albums. You only see them by opening the folder in Folders."))
        self.private_b.clicked.connect(lambda: self.toggle_private())
        trash_b = QPushButton(tr("Move to the trash…  ({key})", key=del_key()))
        trash_b.setObjectName("danger")
        trash_b.clicked.connect(lambda: self.delete_selected())
        clear_b = QPushButton(tr("Deselect  (Esc)"))
        clear_b.clicked.connect(lambda: self.current_grid().clearSelection())
        l = QHBoxLayout(self.sel_bar)
        l.setContentsMargins(16, 6, 16, 6)
        l.addWidget(self.sel_count)
        l.addSpacing(8)
        buttons = QWidget()  # in small windows they wrap
        buttons.setObjectName("selectionButtons")
        flow = FlowLayout(buttons)
        for b in (open_b, fav_b, tag_b, self.album_b, export_b, self.private_b, trash_b):
            b.setProperty("compact", True)
            flow.addWidget(b)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        buttons.setSizePolicy(policy)
        l.addWidget(buttons, 1)
        clear_b.setProperty("compact", True)
        l.addWidget(clear_b)
        self.sel_bar.hide()
        self._bar_timer = QTimer(self, singleShot=True, interval=QApplication.doubleClickInterval() + 50)
        self._bar_timer.timeout.connect(self._show_selection_bar)
        return self.sel_bar

    def _show_selection_bar(self):
        """After a click: at once, the second click of a double click would fall on the bar."""
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:  # still selecting by dragging
            self._bar_timer.start()
        else:
            self._set_selection_bar(bool(self.current_grid().selected_entries()))

    def _set_selection_bar(self, on: bool):
        """The bar takes its space above the photos, which stay where they are on the screen."""
        self._bar_timer.stop()
        if on == (not self.sel_bar.isHidden()):
            return
        grid = self.current_grid()
        before = grid.mapTo(self, QPoint()).y()
        self.sel_bar.setVisible(on)
        if grid.isVisible():
            self.layout().activate()
            grid.shift(grid.mapTo(self, QPoint()).y() - before)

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
        QShortcut(QKeySequence(Qt.Key.Key_Escape), g, activated=lambda g=g: self._escape(g),
                  context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Period), g, activated=lambda g=g: self.toggle_favorite(g),
                  context=Qt.ShortcutContext.WidgetShortcut)
        return g

    def toggle_favorite(self, grid: MediaGrid | None = None):
        """Adds the selected photos to Favorites (or removes them if they all are already)."""
        sel = (grid or self.current_grid()).selected_entries()
        if not sel:
            return
        now = self.tags.toggle_favorite([e.path for e in sel])
        n = len(sel)
        self.status.emit(trn(n, "1 photo added to Favorites", "{n} photos added to Favorites") if now else
                         trn(n, "1 photo removed from Favorites", "{n} photos removed from Favorites"))

    def _grids(self):
        return (self.folder_grid, self.all_grid, self.date_grid, self.tag_grid, self.album_grid,
                self.map_view.grid, self.search_grid)

    def current_grid(self) -> MediaGrid:
        if self.searching:
            return self.search_grid
        return self._grids()[max(0, self.mode_group.checkedId())]

    def edit_selected_tags(self, grid: MediaGrid | None = None):
        grid = grid or self.current_grid()
        paths = [e.path for e in grid.selected_entries()]
        if not paths:
            self.status.emit(tr("First select one or more photos"))
            return
        run_modal(TagDialog(self.tags, paths, self.window()))

    def _update_trash(self):
        if self._removing:
            return
        n = 0 if self.stack.currentWidget() is self.empty else len(self.current_grid().selected_entries())
        self.trash_btn.setEnabled(n > 0)
        total = len(self.current_grid().model_.entries())
        if n:
            sel = self.current_grid().selected_entries()
            back = all(is_private(e.path, self.root) for e in sel)
            self.private_b.setText(tr("Remove from private") if back else tr("Move to private"))
        self.sel_count.setText(trn(n, "{n} item selected of {total}", "{n} items selected of {total}", total=total))
        if n and self.sel_bar.isHidden() and (self._bar_timer.isActive() or self.current_grid().clicking):
            if not self._bar_timer.isActive():
                self._bar_timer.start()
        else:
            self._set_selection_bar(n > 0)
        self.album_remove_b.setEnabled(n > 0)

    def _update_view_count(self):
        """How many photos and videos (and folders) the current view shows."""
        if self._removing:
            return
        if self.stack.currentWidget() is self.empty or not self.root or \
                (self.stack.currentIndex() == 4 and self.current_album() is None) or \
                (self.stack.currentIndex() == 3 and not self._selected_tags() and not self.tag_grid.model_.items):
            self.view_count.setText("")
            self._update_trash()
            return
        items = self.current_grid().model_.items
        folders = sum(1 for it in items if isinstance(it, FolderItem))
        videos = sum(1 for it in items if isinstance(it, Entry) and it.is_video)
        photos = len(items) - folders - videos
        parts = [photo_count(photos)] if photos or not (videos or folders) else []
        if videos:
            parts.append(trn(videos, "1 video", "{n} videos"))
        if folders:
            parts.append(trn(folders, "1 folder", "{n} folders"))
        self.view_count.setText(" · ".join(parts))
        self._update_trash()

    def delete_selected(self, grid: MediaGrid | None = None):
        grid = grid or self.current_grid()
        entries = grid.selected_entries()
        if not entries:
            self.status.emit(tr("First select one or more photos"))
            return
        n = len(entries)
        question = tr("Move “{name}” to the trash?", name=entries[0].name) if n == 1 else \
            tr("Move these {n} items to the trash?", n=n)
        box = QMessageBox(QMessageBox.Icon.Question, tr("Move to the trash?"), question, parent=self.window())
        box.setInformativeText(tr("You can get them back from the system trash. Their tags and recognized faces "
                                  "will be removed from HPM."))
        ok = box.addButton(tr("Move to the trash"), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(ok)
        box.exec()
        if box.clickedButton() is not ok:
            return
        root = self.root
        crashlog.note(f"delete {n} items")
        QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        try:
            done, failed = run_with_progress(
                self.window(), tr("Moving to the trash…"), n, lambda task: move_to_trash(
                    [e.path for e in entries], lambda d, t: task.report("", d, t), task.is_cancelled))
        finally:
            QApplication.restoreOverrideCursor()
        crashlog.note(f"deleted {len(done)} items, {len(failed)} errors")
        if done:
            self.dates.update_seen(root, removed=done)  # removed by HPM: they are not “missing”
            self._remove_entries(done)
            self.tags.forget(done)
            self.deleted.emit(done)
            self.status.emit(trn(len(done), "1 item moved to the trash", "{n} items moved to the trash"))
        if failed:
            QMessageBox.warning(self.window(), tr("Trash"), move_errors(failed))

    def toggle_private(self, grid: MediaGrid | None = None):
        """Moves the selected photos to “private”, or puts them back if they are all already private."""
        grid = grid or self.current_grid()
        sel = grid.selected_entries()
        if not sel or not self.root:
            self.status.emit(tr("First select one or more photos"))
            return
        back = all(is_private(e.path, self.root) for e in sel)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            done, failed = (make_public if back else make_private)(self.root, [e.path for e in sel])
        finally:
            QApplication.restoreOverrideCursor()
        if done:
            self._stale = True
            self.tags.move_tags(done)
            # private photos leave no traces in the caches: thumbnails and dates of the old paths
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
                    rows.append((dst, e.mtime, os.path.getsize(dst), e.date.isoformat()))
            self.dates.store(rows)  # nothing to read again: the shooting date is the same
            entries = [Entry(new_path[e.path], e.date, e.mtime) if e.path in new_path else e
                       for e in self.entries]
            entries.sort(key=lambda e: (e.date, e.name), reverse=True)
            self._set_entries(entries)
            n = len(done)
            self.status.emit(
                trn(n, "1 photo put back in place", "{n} photos put back in place") if back else
                trn(n, "1 photo moved to “private”: you find it in Folders",
                    "{n} photos moved to “private”: you find them in Folders"))
        if failed:
            QMessageBox.warning(self.window(), tr("Private photos"), move_errors(failed))

    def _remove_entries(self, paths: list[str]):
        gone = set(paths)
        self._stale = True
        self._removing = True
        try:
            self._remove_from_views(gone)
        finally:
            self._removing = False
        self._update_view_count()
        self.changed.emit()

    def _remove_from_views(self, gone: set[str]):
        # like Finder and Photos: after deleting, the photo that came next becomes the current one
        rows = {}
        for g in self._grids():
            cur = g.currentIndex().row()
            above = sum(1 for it in g.model_.items[:max(0, cur)] if isinstance(it, Entry) and it.path in gone)
            rows[g] = cur - above if cur >= 0 else -1
        self.entries = [e for e in self.entries if e.path not in gone]
        self.public = [e for e in self.public if e.path not in gone]
        self._by_key = self._search_index = None
        self.index = FolderIndex(self.root, self.entries)
        for g in self._grids()[1:]:
            g.model_.remove_paths(gone)
            if rows[g] >= 0:
                self._select_row(g, rows[g])
        self.map_view.set_entries(self.root, self.public)
        # folders: counts and covers change, but the view stays where it was
        bar = self.folder_grid.verticalScrollBar()
        pos = bar.value()
        self.folder_grid.model_.set_items(self.index.items_in(self.folder))
        bar.setValue(pos)
        if rows[self.folder_grid] >= 0:
            self._select_row(self.folder_grid, rows[self.folder_grid])
        cur = self.tree.currentItem()
        self._fill_tree(keep=cur.data(0, Qt.ItemDataRole.UserRole) if cur else None)

    @staticmethod
    def _select_row(grid: MediaGrid, row: int):
        """Makes the row `row` current (or the last one, if the list is shorter), skipping headers and
        folders."""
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
        """A file was modified (e.g. rotated in the viewer): updates its entry, so that the thumbnail
        is made again."""
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return
        self._stale = True
        self.provider.invalidate(path)
        old = next((e for e in self.entries if e.path == path), None)
        if old is None:
            return
        new = Entry(path, old.date, mtime)
        self.entries = [new if e.path == path else e for e in self.entries]
        self.public = [new if e.path == path else e for e in self.public]
        self._by_key = self._search_index = None
        self.index = FolderIndex(self.root, self.entries)
        for g in self._grids()[1:]:
            g.model_.replace_entries({path: new})
        self.map_view.set_entries(self.root, self.public)
        bar = self.folder_grid.verticalScrollBar()
        pos = bar.value()
        self.folder_grid.model_.set_items(self.index.items_in(self.folder))
        bar.setValue(pos)
        self.changed.emit()

    def _on_zoom(self, v: int):
        self.settings.setValue("thumb_size", v)
        for g in self._grids():
            g.set_target_size(v)

    def choose_root(self):
        d = QFileDialog.getExistingDirectory(self, tr("Folder to view"), self.root or os.path.expanduser("~"))
        if d:
            self.load(d)

    def refresh(self):
        """Reads the open library again, or retries with the folder that couldn't be reached."""
        root = self.root or self.unreachable
        if root:
            self.load(root)
        else:
            self.status.emit(tr("First choose a folder"))

    def _show_unreachable(self, root: str):
        """The folder isn't there (e.g. disconnected external drive): say so, without reporting the photos as missing."""
        self.status.emit(tr("Folder not reachable: {folder}", folder=root))
        if self.index is None:
            self.unreachable = root
            self.root_label.setText(root)
            self.empty.setText(tr("The library folder can't be reached.\nIf it's on an external or network "
                                  "drive, connect it and press “Refresh”.\nTags and faces are kept."))
            self.changed.emit()
        self._sync_controls()

    def load(self, root: str, quiet: bool = False):
        """Reads the library. `quiet`: the files were just moved by HPM, they must not be reported."""
        if not root:
            return
        if not os.path.isdir(root):
            self._show_unreachable(root)
            return
        self._quiet = self._quiet or quiet
        if self.task:
            self.task.cancel()
        self._stale = False
        # self.root stays that of the library shown until the new one is ready: the actions on the
        # photos still on screen (private, trash…) must act on their own library
        root = os.path.normpath(root)
        self.root_label.setText(root)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.status.emit(tr("Reading the library…"))
        if self.index is None:
            self.empty.setText(tr("Loading the library…"))

        def work(task):
            errors: list = []
            entries = scan_library(root, self.dates, progress=lambda d, t: task.report("", d, t),
                                   cancelled=task.is_cancelled, errors=errors)
            if not os.path.isdir(root):  # drive disconnected while reading: the list isn't complete
                raise OSError(tr("folder not reachable"))
            seen = self.dates.last_seen(root)
            private = {e.path for e in entries if is_private(e.path, root)}
            public = [e.path for e in entries if e.path not in private]
            if seen is not None and private:  # seen by the versions that showed them: they are not missing
                self.dates.update_seen(root, removed=private)
                seen = self.dates.last_seen(root)
            changes = (public, []) if seen is None else changes_since(
                seen, public, [e.filename for e in errors if e.filename])
            # tags of photos moved or renamed outside the app
            relinked = self.tags.store.relink(e.path for e in entries) if entries else 0
            gone = []
            if self.faces is not None and entries:  # empty library: maybe the drive isn't mounted
                self.faces.store.relink(public)
                self.faces.store.forget(self.faces.store.scanned_among(private))  # analyzed by those versions
                gone = self.faces.store.missing_photos(root, [e.filename for e in errors if e.filename])
            thumbs.prune(self.provider.cache_dir)  # the thumbnail cache doesn't grow forever
            return entries, relinked, len(errors), changes, seen is None, gone

        task = Task(work)
        # signals from an old (cancelled) read no longer touch the bar
        task.progress.connect(lambda *a, t=task: t is self.task and self._on_progress(*a))
        task.finished.connect(lambda entries, t=task: self._on_loaded(t, root, entries))
        task.failed.connect(lambda msg, t=task: t is self.task and self._load_failed(root, msg))
        self.task = task.start()
        if self.index is None:
            self.changed.emit()

    def _load_failed(self, root: str, msg: str):
        self.task = None
        self.root_label.setText(self.root or tr("No folder chosen"))
        self.progress.hide()
        if not os.path.isdir(root):
            self._show_unreachable(root)
            return
        self.status.emit(tr("Error: {error}", error=msg))
        if self.index is None:
            self.empty.setText(tr("The folder can't be read. Choose another one."))
            self.changed.emit()

    def _on_progress(self, _phase, done, total):
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        self.status.emit(tr("Reading the library… {done}/{total}", done=done, total=total) + self.task.time_left())

    def _on_loaded(self, task, root: str, result):
        if task is not self.task:
            return
        entries, relinked, unreadable, (new, missing), first_time, gone = result
        self.task = None
        if self._stale:  # photos deleted, moved or modified while reading would come back as they were
            if relinked:
                self.tags.changed.emit()
            self.load(root)
            return
        self.root = root
        self.unreachable = ""
        self.settings.setValue("library_root", root)
        if crashlog.current():
            crashlog.current().set_library(root)
        if self.index is None:  # at startup the subfolder is opened again too
            saved = str(self.settings.value("library_folder", "") or "")
            if saved and inside(saved, root):
                self.folder = os.path.normpath(saved)
        self.dates.update_seen(root, added=new, removed=missing)
        report = not first_time and not self._quiet
        self._quiet = False
        self.changes = (new, missing) if report else ([], [])
        text = changes_text(*self.changes)
        self.changes_label.setText(tr("Since the last opening: {changes}", changes=text))
        self.changes_bar.setVisible(bool(text))
        self.to_analyze = list(self.changes[0])
        self.sync_analyze()
        if self.faces is not None:
            self.faces.set_missing(gone)
        self.provider.retry_failed()
        self.progress.hide()
        self._set_entries(entries)
        count = trn(len(self.public), "1 photo or video", "{n} photos and videos")
        if unreadable:
            self.status.emit(" · ".join(x for x in (count, trn(
                unreadable, "1 unreadable folder (permissions)",
                "{n} unreadable folders (permissions)"), text) if x))
        elif text:
            self.status.emit(f"{count} · {text}")
        if relinked:
            self.tags.changed.emit()

    def _set_entries(self, entries: list[Entry]):
        self.entries = entries
        self.public = [e for e in entries if not is_private(e.path, self.root)]
        self._by_key = self._search_index = None
        self.index = FolderIndex(self.root, entries)
        videos = sum(1 for e in self.public if e.is_video)
        self.status.emit(tr("{photos} photos and {videos} videos", photos=len(self.public) - videos, videos=videos))
        keep_folder = self.folder if self.folder and inside(self.folder, self.root) else self.root
        while keep_folder != self.root and not os.path.isdir(keep_folder):  # gone: the nearest one above
            up = os.path.dirname(keep_folder)
            keep_folder = up if inside(up, self.root) and up != keep_folder else self.root
        bar = self.folder_grid.verticalScrollBar()
        pos = bar.value() if keep_folder == self.folder else 0
        self.open_folder(keep_folder)
        bar.setValue(pos)
        if self._shown_root == self.root:
            self.all_grid.update_items(self.public)
        else:
            self.all_grid.set_items(self.public)
        self._shown_root = self.root
        cur = self.tree.currentItem()
        self._fill_tree(keep=cur.data(0, Qt.ItemDataRole.UserRole) if cur else None)
        self._fill_tags()
        self._fill_albums()
        self.map_view.set_entries(self.root, self.public)
        self._search_again()
        self._show_view()
        self._sync_controls()
        self.changed.emit()

    def set_mode(self, mode: int):
        self.settings.setValue("library_mode", mode)
        self.mode_group.button(mode).setChecked(True)
        if not self.search_bar.isHidden():
            self.close_search()
        self._show_view()

    def _show_view(self):
        """The view chosen above, or the results of the search."""
        if not self.root:
            self.stack.setCurrentWidget(self.empty)
            return
        if self.searching:
            self.stack.setCurrentWidget(self.search_grid)
        else:
            self.stack.setCurrentIndex(self.mode_group.checkedId())
        self._update_trash()
        self._update_view_count()

    # --- Map -------------------------------------------------------------
    def _make_map_view(self):
        """A page of its own in the main window, made here because its photos and what can be done with them
        are those of the library."""
        self.map_view = MapView(self.provider, self.dates, self._make_grid(True))
        grid = self.map_view.grid
        self.map_view.actions_requested.connect(lambda at: self._photo_menu(grid, grid.selected_entries()[0]).exec(at))
        QShortcut(QKeySequence(Qt.Key.Key_T), self.map_view, activated=lambda: self.edit_selected_tags(grid),
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.changed.connect(self._sync_map)
        self._sync_map()

    def _sync_map(self):
        if self.index is None:  # no library, being read or not reachable
            self.map_view.info.setText(self.empty.text().split("\n")[0])

    # --- Search ----------------------------------------------------------
    def _make_search_bar(self) -> QWidget:
        self.search_bar = QWidget()
        self.search_bar.setObjectName("changesBar")
        self.search_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.search_field = SearchField(self._tag_names, self._persons)
        self.search_field.search.connect(self._search)
        self.search_field.leave.connect(self.close_search)
        self.search_field.to_results.connect(self._focus_results)
        self.search_count = QLabel()
        close_b = QPushButton(tr("Close  (Esc)"))
        close_b.setProperty("compact", True)
        close_b.clicked.connect(self.close_search)
        l = QHBoxLayout(self.search_bar)
        l.setContentsMargins(16, 6, 16, 6)
        l.setSpacing(12)
        l.addWidget(self.search_field, 1)
        l.addWidget(self.search_count)
        l.addWidget(close_b)
        self.search_bar.hide()
        return self.search_bar

    def _tag_names(self) -> list[str]:
        """The tags of the photos shown: not those only used in other libraries or for private photos."""
        names = (self.tag_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.tag_list.count()))
        return [n for n in names if n]

    def _persons(self) -> set[str]:
        """Names (without case) of the tags that are people."""
        return {p.label.casefold() for p in self.faces.store.persons()} if self.faces is not None else set()

    def open_search(self):
        if self.index is None:
            self.status.emit(tr("First choose a folder"))
            return
        self.search_bar.show()
        self.search_field.setFocus()
        self.search_field.selectAll()

    def close_search(self):
        """Back to the view of before, as it was."""
        self.search_bar.hide()
        self.search_field.reset()
        self.searching = False
        self.search_count.setText("")
        if self.search_grid.model_.items:
            self.search_grid.set_items([])
        self._show_view()
        self.current_grid().setFocus()

    def _search(self, text: str, keep_view: bool = False):
        terms = parse(text)
        if self.search_bar.isHidden() or self.index is None:
            return
        was, self.searching = self.searching, bool(terms)
        if terms:
            if self._search_index is None:
                self._search_index = SearchIndex(self.root, self.public, self.tags.key)
            items = self._search_index.search(terms, self.tags.all_names(), self.tags.paths_with)
            self.search_count.setText(photo_count(len(items)) if items else tr("No photos found"))
            if keep_view:
                self.search_grid.update_items(items)
            elif items != self.search_grid.model_.items:
                self.search_grid.set_items(items)
        else:
            self.search_count.setText("")
        if was != self.searching:
            self._show_view()

    def _search_again(self):
        """The photos or their tags have changed: the results too, but they stay where they were."""
        if self.searching:
            self._search(self.search_field.text(), keep_view=True)

    def _focus_results(self):
        grid = self.search_grid
        if self.searching and grid.model_.items:
            grid.setFocus()
            if not grid.currentIndex().isValid():
                grid.setCurrentIndex(grid.model_.index(0))

    def _escape(self, grid: MediaGrid):
        if grid.selectedIndexes():
            grid.clearSelection()
        elif grid is self.map_view.grid:
            self.map_view.close_group()
        elif self.searching:
            self.close_search()

    # --- Folders ---------------------------------------------------------
    def open_folder(self, folder: str):
        if not self.index:
            return
        self.folder = os.path.normpath(folder)
        # “private” isn't opened again by itself at the next start
        self.settings.setValue("library_folder", self.root if is_private(self.folder, self.root) else self.folder)
        self.crumbs.set_path(self.root, self.folder)
        self.folder_grid.set_items(self.index.items_in(self.folder))

    # --- By date ---------------------------------------------------------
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
                mi = QTreeWidgetItem([f"{month_name(month)}   ({len(items)})"])
                mi.setData(0, Qt.ItemDataRole.UserRole, (year, month))
                yi.addChild(mi)
            self.tree.addTopLevelItem(yi)
            if first is None:
                first = yi
                yi.setExpanded(True)
        self._grouped = grouped
        kept = self._find_tree_item(keep) if keep else None
        if kept:  # after a deletion: stay on the same month without reloading the grid
            if kept.parent():
                kept.parent().setExpanded(True)
            self.tree.setCurrentItem(kept)
            self.tree.blockSignals(False)
            self._on_tree(kept, None, keep_view=True)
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

    def _on_tree(self, item, _prev, keep_view: bool = False):
        if not item:
            return
        year, month = item.data(0, Qt.ItemDataRole.UserRole)
        months = self._grouped.get(year, {})
        if month is None:
            items = [e for m in months.values() for e in m]
        else:
            items = months.get(month, [])
        if keep_view:
            self.date_grid.update_items(items)
        elif self.date_grid.model_.items != items:
            self.date_grid.set_items(items)

    # --- Tags ------------------------------------------------------------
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
        none_item = QListWidgetItem(QIcon(blank), tr("Untagged   ({n})", n=untagged))
        none_item.setData(Qt.ItemDataRole.UserRole, "")
        self.tag_list.addItem(none_item)
        persons = self._persons()
        for name in sorted(counts, key=lambda n: (n != FAVORITE, n.casefold())):
            icon = heart_icon() if name == FAVORITE else people_icon() if name.casefold() in persons else tag_icon()
            it = QListWidgetItem(icon, f"{tag_label(name)}   ({counts[name]})")
            it.setData(Qt.ItemDataRole.UserRole, name)
            self.tag_list.addItem(it)
            it.setSelected(name in selected)
        none_item.setSelected("" in selected)
        self.tag_list.blockSignals(False)
        self._on_tag_selection(keep_view=bool(selected) and selected == set(self._selected_tags()))

    def _selected_tags(self) -> list[str]:
        return [i.data(Qt.ItemDataRole.UserRole) for i in self.tag_list.selectedItems()]

    def _on_tag_selection(self, keep_view: bool = False):
        names = self._selected_tags()
        if not names:
            self.tag_header.setText(tr("Choose a tag on the left"))
            if self.tag_grid.model_.rowCount():   # set_items empties the thumbnail queue of all the grids
                self.tag_grid.set_items([])
            return
        if "" in names:
            items = [e for e in self.public if not self.tags.tags_of(e.path)]
            self.tag_header.setText(tr("Untagged photos · {n}", n=len(items)))
        else:
            keys = self.tags.paths_with(names)
            items = [e for e in self.public if self.tags.key(e.path) in keys]
            self.tag_header.setText(f"{' + '.join(map(tag_label, names))} · {photo_count(len(items))}")
        if keep_view:
            self.tag_grid.update_items(items)
        elif self.tag_grid.model_.items != items:
            self.tag_grid.set_items(items)

    def _tag_list_menu(self, pos):
        it = self.tag_list.itemAt(pos)
        if not it or not it.data(Qt.ItemDataRole.UserRole):
            return
        if not it.isSelected():
            self.tag_list.clearSelection()
            it.setSelected(True)
        menu = QMenu(self)
        menu.addAction(tr("Rename…"), self._rename_tag).setEnabled(it.data(Qt.ItemDataRole.UserRole) != FAVORITE)
        menu.addAction(tr("Delete…"), self._delete_tag)
        menu.exec(self.tag_list.viewport().mapToGlobal(pos))

    def _one_selected_tag(self) -> str | None:
        names = [n for n in self._selected_tags() if n]
        if len(names) != 1:
            QMessageBox.information(self, tr("Tags"), tr("Select only one tag."))
            return None
        return names[0]

    def _person_of_tag(self, name: str):
        """The person (in People) who uses this tag, if any."""
        return self.faces.store.person_by_label(name) if self.faces is not None else None

    def _rename_tag(self):
        old = self._one_selected_tag()
        if not old:
            return
        if old == FAVORITE:
            QMessageBox.information(self, tr("Tags"), tr("Favorites can't be renamed."))
            return
        person = self._person_of_tag(old)
        title = tr("Rename person") if person else tr("Rename tag")
        new, ok = QInputDialog.getText(self, title, tr("New name:"), text=tag_label(old))
        new = typed_name(new)
        if not ok or not new or new == old:
            return
        if person:
            # it's the tag of a person: rename the person, which updates the tag
            from .people_page import rename_person
            rename_person(self.faces, person.id, new, self)
            return
        existing = next((n for n in self.tags.all_names() if n.casefold() == new.casefold()), None)
        if existing and existing.casefold() != old.casefold():
            if QMessageBox.question(self, tr("Merge the tags?"),
                                    tr("The tag “{existing}” already exists.\nDo you want to merge “{old}” into it?",
                                       existing=tag_label(existing), old=tag_label(old))) \
                    != QMessageBox.StandardButton.Yes:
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
                    self, tr("Delete the person?"),
                    tr("“{name}” is the tag of a person recognized in People.\nDeleting it also deletes the "
                       "person: their faces go back to be identified and the tag is removed from the photos "
                       "({n}). The photos are not touched.", name=name, n=n)) \
                    == QMessageBox.StandardButton.Yes:
                self.faces.delete_person(person.id)
            return
        if QMessageBox.question(self, tr("Delete the tag?"),
                                tr("Delete “{name}” from the photos ({n})?\nThe photos are not touched.",
                                   name=tag_label(name), n=n)) \
                == QMessageBox.StandardButton.Yes:
            self.tags.delete(name)

    def show_favorites(self):
        self.mode_group.button(3).setChecked(True)
        self.set_mode(3)
        for i in range(self.tag_list.count()):
            it = self.tag_list.item(i)
            it.setSelected(it.data(Qt.ItemDataRole.UserRole) == FAVORITE)

    # --- Albums ----------------------------------------------------------
    def _make_albums_view(self) -> QWidget:
        self.album_list = QListWidget()
        self.album_list.setObjectName("tagList")
        self.album_list.setIconSize(QSize(16, 16))
        self.album_list.currentItemChanged.connect(lambda *_: self._show_album())
        self.album_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.album_list.customContextMenuRequested.connect(self._album_list_menu)
        new_b, rename_b, delete_b = (QPushButton(t) for t in (tr("New album…"), tr("Rename…"), tr("Delete…")))
        new_b.clicked.connect(lambda: self.new_album())
        rename_b.clicked.connect(self._rename_album)
        delete_b.clicked.connect(self._delete_album)
        btns = QHBoxLayout()
        btns.addWidget(rename_b)
        btns.addWidget(delete_b)
        hint = QLabel(tr("An album is a list of photos: the files stay in their folders. To add photos, select them "
                         "anywhere in the Library and choose “Album…”. Drag them to change their order."))
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        left = QWidget()
        left.setObjectName("tagSide")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(8, 8, 8, 8)
        ll.addWidget(new_b)
        ll.addWidget(self.album_list, 1)
        ll.addLayout(btns)
        ll.addWidget(hint)

        self.album_header = ElidedLabel(mode=Qt.TextElideMode.ElideRight)
        self.album_header.setObjectName("tagHeader")
        self.album_remove_b = QPushButton(tr("Remove from the album"))
        self.album_remove_b.setToolTip(tr("The photos stay in the library"))
        self.album_remove_b.clicked.connect(self._remove_from_album)
        self.album_sort_b = QPushButton(tr("Sort by date"))
        self.album_sort_b.clicked.connect(self._sort_album)
        self.album_export_b = QPushButton(tr("Export album…"))
        self.album_export_b.clicked.connect(self._export_album)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 16, 0)
        top.setSpacing(8)
        top.addWidget(self.album_header, 1)
        for b in (self.album_remove_b, self.album_sort_b, self.album_export_b):
            b.setProperty("compact", True)
            top.addWidget(b)
        self.album_grid = self._make_grid(False)
        self.album_grid.enable_reorder()
        self.album_grid.dropped.connect(self._drop_in_album)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        rl.addLayout(top)
        rl.addWidget(self.album_grid, 1)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([240, 900])
        return split

    def current_album(self) -> int | None:
        it = self.album_list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def album_entries(self, album: int) -> list[Entry]:
        """Photos of the album in its order; the private ones and those of other libraries are not shown."""
        if self._by_key is None:
            self._by_key = {self.tags.key(e.path): e for e in self.public}
        return [self._by_key[k] for k in self.tags.album_keys(album) if k in self._by_key]

    def _fill_albums(self, select: int | None = None):
        select = self.current_album() if select is None else select
        self.album_list.blockSignals(True)
        self.album_list.clear()
        for album, name in self.tags.albums():
            it = QListWidgetItem(album_icon(), f"{name}   ({len(self.album_entries(album))})")
            it.setData(Qt.ItemDataRole.UserRole, album)
            self.album_list.addItem(it)
            if album == select:
                self.album_list.setCurrentItem(it)
        if self.album_list.currentItem() is None and self.album_list.count():
            self.album_list.setCurrentRow(0)
        self.album_list.blockSignals(False)
        self._show_album()

    def _show_album(self):
        album = self.current_album()
        items = self.album_entries(album) if album is not None else []
        if album is None:
            self.album_header.setText(tr("No albums yet"))
        else:
            text = f"{dict(self.tags.albums())[album]} · {photo_count(len(items))}"
            away = len(self.tags.album_keys(album)) - len(items)
            if away:
                text += "   —   " + trn(away, "1 is not in this library, or is private",
                                        "{n} are not in this library, or are private")
            self.album_header.setText(text)
        self.album_sort_b.setEnabled(len(items) > 1)
        self.album_export_b.setEnabled(bool(items))
        grid = self.album_grid
        old = grid.model_.entries()
        if old == items:
            return
        if album == getattr(self, "_album_shown", None):  # same album with other photos: the view doesn't move
            pos = grid.verticalScrollBar().value()
            grid.model_.set_items(items)
            grid.doItemsLayout()
            grid.verticalScrollBar().setValue(pos)
        else:
            grid.set_items(items)
        self._album_shown = album

    def _ask_album_name(self, title: str, text: str = "") -> str:
        name, ok = QInputDialog.getText(self, title, tr("Name of the album:"), text=text)
        return " ".join(name.split()) if ok else ""

    def _album_exists(self, name: str):
        QMessageBox.information(self, tr("Albums"), tr("There is already an album called “{name}”.", name=name))

    def new_album(self, entries: list[Entry] = ()):
        name = self._ask_album_name(tr("New album"))
        if not name:
            return
        album = self.tags.create_album(name)
        if album is None:
            self._album_exists(name)
            return
        if entries:
            self.add_to_album(album, entries)
        self._fill_albums(select=album)

    def add_to_album(self, album: int, entries: list[Entry]):
        # in chronological order: grids show the most recent first
        paths = [e.path for e in sorted(entries, key=lambda e: (e.date, e.name))]
        n, name = self.tags.add_to_album(album, paths), dict(self.tags.albums())[album]
        self.status.emit(trn(n, "1 photo added to “{name}”", "{n} photos added to “{name}”", name=name) if n else
                         tr("The photos were already in “{name}”", name=name))

    def _album_menu(self, grid: MediaGrid, title: str = "") -> QMenu:
        entries = [e for e in grid.selected_entries()]
        menu = QMenu(title, self)
        for album, name in self.tags.albums():
            menu.addAction(album_icon(), name.replace("&", "&&"),
                           lambda album=album: self.add_to_album(album, entries))
        if self.tags.albums():
            menu.addSeparator()
        menu.addAction(tr("New album…"), lambda: self.new_album(entries))
        return menu

    def _album_list_menu(self, pos):
        it = self.album_list.itemAt(pos)
        if it is None:
            return
        self.album_list.setCurrentItem(it)
        menu = QMenu(self)
        export_a = menu.addAction(tr("Export album…"), self._export_album)
        export_a.setEnabled(self.album_export_b.isEnabled())
        menu.addAction(tr("Rename…"), self._rename_album)
        menu.addAction(tr("Delete…"), self._delete_album)
        menu.exec(self.album_list.viewport().mapToGlobal(pos))

    def _rename_album(self):
        album = self.current_album()
        if album is None:
            return
        name = self._ask_album_name(tr("Rename album"), dict(self.tags.albums())[album])
        if name and not self.tags.rename_album(album, name):
            self._album_exists(name)

    def _delete_album(self):
        album = self.current_album()
        if album is None:
            return
        if QMessageBox.question(self, tr("Delete the album?"),
                                tr("Delete the album “{name}”?\nThe photos are not touched.",
                                   name=dict(self.tags.albums())[album])) == QMessageBox.StandardButton.Yes:
            self.tags.delete_album(album)

    def _remove_from_album(self):
        album, sel = self.current_album(), self.album_grid.selected_entries()
        if album is not None and sel:
            self.tags.remove_from_album(album, [e.path for e in sel])
            self.status.emit(trn(len(sel), "1 photo removed from the album", "{n} photos removed from the album"))

    def _sort_album(self):
        album = self.current_album()
        if album is not None:
            entries = sorted(self.album_entries(album), key=lambda e: (e.date, e.name))
            self.tags.order_album(album, [e.path for e in entries])

    def _drop_in_album(self, row: int):
        """The selected photos go before the one in position `row`."""
        album = self.current_album()
        moved = {e.path for e in self.album_grid.selected_entries()}
        if album is None or not moved:
            return
        items = self.album_grid.model_.entries()
        order = [e for e in items[:row] if e.path not in moved] + [e for e in items if e.path in moved] + \
            [e for e in items[row:] if e.path not in moved]
        self.tags.order_album(album, [e.path for e in order])

    def _export_album(self):
        album = self.current_album()
        if album is not None:
            self.exporter.start(self.album_entries(album), album=dict(self.tags.albums())[album])

    # --- export ----------------------------------------------------------
    def export_selected(self, grid: MediaGrid | None = None):
        sel = {e.path for e in (grid or self.current_grid()).selected_entries()}
        # in the order in which they are seen, not in the one in which they were selected
        self.exporter.start([e for e in (grid or self.current_grid()).model_.entries() if e.path in sel])

    def _exported(self, path: str):
        if self.root and inside(path, self.root):  # copies made by HPM: not reported as new
            self.load(self.root, quiet=True)

    # --- opening and menus -----------------------------------------------
    def _activate(self, grid: MediaGrid, it):
        if isinstance(it, FolderItem):
            self.open_folder(it.path)
            return
        entries = grid.model_.entries()
        try:
            i = entries.index(it)
        except ValueError:
            return
        crashlog.note("viewer open")
        run_modal(Viewer(entries, i, self.provider, self.window(), tags=self.tags))
        crashlog.note("viewer closed")

    def _context_menu(self, grid: MediaGrid, pos):
        idx = grid.indexAt(pos)
        if not idx.isValid():
            return
        from .grid import ItemRole
        it = idx.data(ItemRole)
        if isinstance(it, Entry) and not grid.selectionModel().isSelected(idx):
            from PySide6.QtCore import QItemSelectionModel
            grid.selectionModel().select(idx, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self._photo_menu(grid, it).exec(grid.viewport().mapToGlobal(pos))

    def _photo_menu(self, grid: MediaGrid, it) -> QMenu:
        """What can be done with the selected photos (`it` is the one clicked) or with a folder."""
        path = it.path
        menu = QMenu(self)
        if isinstance(it, Entry):
            n = len(grid.selected_entries())
            menu.addAction(tr("Open"), lambda: self._activate(grid, it))
            fav = all(self.tags.is_favorite(e.path) for e in grid.selected_entries())
            menu.addAction(heart_icon(not fav), (tr("Remove from Favorites") if fav else tr("Add to Favorites")) + "  (.)",
                           lambda: self.toggle_favorite(grid))
            menu.addAction(tr("Tags…  (T)") if n == 1 else tr("Tags of {n} photos…  (T)", n=n),
                           lambda: self.edit_selected_tags(grid))
            menu.addMenu(self._album_menu(grid, tr("Add to album")))
            if grid is self.album_grid:
                menu.addAction(tr("Remove from the album"), self._remove_from_album)
            menu.addAction(tr("Export…"), lambda: self.export_selected(grid))
            menu.addSeparator()
            menu.addAction(tr("Open with the default app"), lambda: open_with_default_app(path))
            back = all(is_private(e.path, self.root) for e in grid.selected_entries())
            menu.addAction(tr("Remove from private") if back else tr("Move to private"),
                           lambda: self.toggle_private(grid))
            menu.addAction(tr("Move to the trash…  ({key})", key=del_key()) if n == 1 else tr("Move {n} items to the trash…  ({key})",
                                                                                 n=n, key=del_key()),
                           lambda: self.delete_selected(grid))
        else:
            menu.addAction(tr("Open folder"), lambda: self.open_folder(path))
        menu.addAction(tr("Show in folder"), lambda: reveal_in_file_manager(path))
        if isinstance(it, Entry) and (
                grid is self.map_view.grid or self.searching or self.mode_group.checkedId() != 0):
            act = QAction(tr("Go to the folder in HPM"), menu)
            act.triggered.connect(lambda: (self.mode_group.button(0).setChecked(True), self.set_mode(0),
                                           self.open_folder(it.folder), self.page_requested.emit()))
            menu.addAction(act)
        return menu

    def keyPressEvent(self, e):
        # Backspace (alone) goes to the parent folder in Folders; the trash needs ⌘⌫ or Del, so a key
        # pressed by mistake never moves photos to the trash
        if (e.key() == Qt.Key.Key_Backspace and e.modifiers() == Qt.KeyboardModifier.NoModifier
                and self.stack.currentIndex() == 0 and self.folder != self.root):
            self.open_folder(os.path.dirname(self.folder))
        else:
            super().keyPressEvent(e)

    def shutdown(self):
        if self.task:
            self.task.cancel()
        self.dates.close()
