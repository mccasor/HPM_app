"""Tags in the interface: archive with a change signal, panel and editing window."""
from __future__ import annotations

from PySide6.QtCore import QObject, QPoint, QRect, QSize, QStringListModel, Qt, Signal
from PySide6.QtWidgets import (QCompleter, QDialog, QHBoxLayout, QLabel, QLayout, QLineEdit, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from ..i18n import tr
from ..core.tags import FAVORITE, TagStore, tag_label, typed_name


class Tags(QObject):
    """Archive shared between the pages: whoever changes it calls the methods here, which notify all."""

    changed = Signal()

    def __init__(self, db_path: str, parent=None):
        super().__init__(parent)
        self.store = TagStore(db_path)

    def __getattr__(self, name):  # reads forwarded to the archive (tags_of, tags, paths_with, ...)
        return getattr(self.store, name)

    def _do(self, fn, *args):
        result = fn(*args)
        self.changed.emit()
        return result

    def add(self, paths, name):
        self._do(self.store.add, list(paths), name)

    def is_favorite(self, path: str) -> bool:
        return FAVORITE in self.store.tags_of(path)

    def toggle_favorite(self, paths) -> bool:
        """Adds the photos to Favorites, or removes them if they all are already. True if they now are."""
        paths = list(paths)
        if not paths:
            return False
        if all(self.is_favorite(p) for p in paths):
            self.remove(paths, FAVORITE)
            return False
        self.add(paths, FAVORITE)
        return True

    def remove(self, paths, name):
        self._do(self.store.remove, list(paths), name)

    def rename(self, old, new):
        self._do(self.store.rename, old, new)

    def delete(self, name):
        self._do(self.store.delete, name)

    def copy_tags(self, pairs):
        self._do(self.store.copy_tags, list(pairs))

    def forget(self, paths):
        self._do(self.store.forget, list(paths))

    # albums
    def create_album(self, name):
        return self._do(self.store.create_album, name)

    def rename_album(self, album, name):
        return self._do(self.store.rename_album, album, name)

    def delete_album(self, album):
        self._do(self.store.delete_album, album)

    def add_to_album(self, album, paths):
        return self._do(self.store.add_to_album, album, list(paths))

    def remove_from_album(self, album, paths):
        self._do(self.store.remove_from_album, album, list(paths))

    def order_album(self, album, paths):
        self._do(self.store.order_album, album, list(paths))

    def replace_in_albums(self, pairs):
        self._do(self.store.replace_in_albums, list(pairs))

    def restore_links(self, removed, added):
        self._do(self.store.restore_links, removed, added)

    def move_tags(self, pairs):
        self._do(self.store.move_tags, list(pairs))


class FlowLayout(QLayout):
    """Lays out the widgets in rows that wrap."""

    def __init__(self, parent=None, spacing=8):
        super().__init__(parent)
        self._items = []
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._layout(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _layout(self, rect, test):
        x, y, line = rect.x(), rect.y(), 0
        sp = self.spacing()
        for it in self._items:
            hint = it.sizeHint()
            if x + hint.width() > rect.right() and line > 0:
                x, y, line = rect.x(), y + line + sp, 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + sp
            line = max(line, hint.height())
        return y + line - rect.y()


def _clear(layout):
    while layout.count():
        it = layout.takeAt(0)
        if it.widget():
            it.widget().deleteLater()


class TagPanel(QWidget):
    """Shows and edits the tags of the photos given with set_paths()."""

    def __init__(self, tags: Tags, parent=None):
        super().__init__(parent)
        self.tags = tags
        self.paths: list[str] = []

        self.title = QLabel()
        self.title.setObjectName("tagTitle")
        self.current = QWidget()
        self.current_l = FlowLayout(self.current)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(tr("New tag, then Enter"))
        self.edit.returnPressed.connect(self._add_typed)
        self.names_model = QStringListModel(self)
        self.completer = QCompleter(self.names_model, self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.edit.setCompleter(self.completer)
        add_b = QPushButton(tr("Add"))
        add_b.clicked.connect(self._add_typed)
        self.sugg_t = sugg_t = QLabel(tr("Recently used tags"))
        sugg_t.setObjectName("hint")
        self.sugg = QWidget()
        self.sugg_l = FlowLayout(self.sugg)

        row = QHBoxLayout()
        row.addWidget(self.edit, 1)
        row.addWidget(add_b)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.title)
        lay.addWidget(self.current)
        lay.addLayout(row)
        lay.addSpacing(8)
        lay.addWidget(sugg_t)
        lay.addWidget(self.sugg)
        lay.addStretch(1)
        tags.changed.connect(self.refresh)
        self.refresh()

    def set_paths(self, paths: list[str]):
        self.paths = list(paths)
        self.refresh()

    def keyPressEvent(self, e):
        # Enter only adds the tag: it doesn't press the buttons of the window too
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            e.accept()
        else:
            super().keyPressEvent(e)

    def _add_typed(self):
        name = typed_name(self.edit.text())
        if name and self.paths:
            self.tags.add(self.paths, name)
        self.edit.clear()

    def refresh(self):
        n = len(self.paths)
        self.title.setText(tr("No photo selected") if n == 0 else
                           (tr("Tags of this photo") if n == 1 else tr("Tags of {n} photos", n=n)))
        self.edit.setEnabled(n > 0)
        counts: dict[str, int] = {}
        for p in self.paths:
            for t in self.tags.tags_of(p):
                counts[t] = counts.get(t, 0) + 1
        _clear(self.current_l)
        if n and not counts:
            empty = QLabel(tr("No tags"))
            empty.setObjectName("hint")
            self.current_l.addWidget(empty)
        for name in sorted(counts, key=str.casefold):
            partial = counts[name] < n
            chip = QWidget()
            chip.setObjectName("chipPartial" if partial else "chip")
            chip.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            chip.setFixedHeight(24)
            cl = QHBoxLayout(chip)
            cl.setContentsMargins(10, 0, 4, 0)
            cl.setSpacing(4)
            label = tag_label(name)
            lbl = QLabel(f"{label}  {counts[name]}/{n}" if partial else label)
            cl.addWidget(lbl)
            if partial:
                plus = QPushButton("+")
                plus.setObjectName("chipBtn")
                plus.setToolTip(tr("Add to all the selected photos"))
                plus.clicked.connect(lambda _=False, t=name: self.tags.add(self.paths, t))
                cl.addWidget(plus)
            x = QPushButton("✕")
            x.setObjectName("chipBtn")
            x.setToolTip(tr("Remove the tag"))
            x.clicked.connect(lambda _=False, t=name: self.tags.remove(self.paths, t))
            cl.addWidget(x)
            self.current_l.addWidget(chip)
        self.names_model.setStringList([tag_label(name) for name in self.tags.all_names()])
        _clear(self.sugg_l)
        used = sorted(self.tags.tags(), key=lambda x: -x[1])
        for name, _ in [u for u in used if counts.get(u[0], 0) < n][:16]:
            b = QPushButton(tag_label(name))
            b.setObjectName("suggestion")
            b.setEnabled(n > 0)
            b.clicked.connect(lambda _=False, t=name: self.tags.add(self.paths, t))
            self.sugg_l.addWidget(b)
        has_sugg = self.sugg_l.count() > 0
        self.sugg_t.setVisible(has_sugg)
        self.sugg.setVisible(has_sugg)
        self.current.updateGeometry()
        self.sugg.updateGeometry()


class TagDialog(QDialog):
    def __init__(self, tags: Tags, paths: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Tags"))
        self.resize(460, 300)
        self.panel = TagPanel(tags)
        self.panel.set_paths(paths)
        close = QPushButton(tr("Close"))
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.panel)
        lay = QVBoxLayout(self)
        lay.addWidget(scroll, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)
        self.panel.edit.setFocus()


def tag_summary(names: list[str]) -> str:
    if not names:
        return ""
    return names[0] if len(names) == 1 else f"{names[0]} +{len(names) - 1}"



class TagPhotosDialog(QDialog):
    """Photo grid with the tag panel beside it: select and tag."""

    def __init__(self, tags: Tags, provider, entries, title: str, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QSplitter
        from .grid import MediaGrid
        self.setWindowTitle(title)
        self.resize(1200, 780)
        self.tags = tags
        self.grid = MediaGrid(provider, tags=tags)
        self.grid.set_target_size(150)
        self.grid.set_items(entries)
        self.panel = TagPanel(tags)
        self.grid.selectionModel().selectionChanged.connect(
            lambda *_: self.panel.set_paths([e.path for e in self.grid.selected_entries()]))
        hint = QLabel(tr("Select one or more photos (Ctrl/⌘ or Shift + click, Ctrl/⌘+A for all) and add the tags "
                         "in the panel on the right."))
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        all_b = QPushButton(tr("Select all"))
        all_b.clicked.connect(self.grid.selectAll)
        untagged_b = QPushButton(tr("Select the untagged ones"))
        untagged_b.clicked.connect(self._select_untagged)
        ok = QPushButton(tr("Done"))
        ok.setObjectName("primary")
        ok.clicked.connect(self.accept)
        for b in (all_b, untagged_b, ok):
            b.setAutoDefault(False)
        side = QWidget()
        side.setObjectName("tagSide")
        sl = QVBoxLayout(side)
        sl.addWidget(self.panel)
        split = QSplitter()
        split.addWidget(self.grid)
        split.addWidget(side)
        split.setStretchFactor(0, 1)
        split.setSizes([850, 330])
        top = QHBoxLayout()
        top.addWidget(hint, 1)
        top.addWidget(all_b)
        top.addWidget(untagged_b)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(ok)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        lay.addLayout(bottom)

    def _select_untagged(self):
        from PySide6.QtCore import QItemSelection, QItemSelectionModel
        model = self.grid.model_
        sel = QItemSelection()
        for row, e in enumerate(model.items):
            if not self.tags.tags_of(e.path):
                idx = model.index(row)
                sel.select(idx, idx)
        self.grid.selectionModel().select(sel, QItemSelectionModel.SelectionFlag.ClearAndSelect)
