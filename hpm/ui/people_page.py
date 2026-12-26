"""People section: recognized faces, faces to identify, names and corrections."""
from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass

from PySide6.QtCore import QObject, QSettings, QSize, QStringListModel, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QComboBox, QCompleter, QDialog, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QPushButton, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from ..i18n import tr, trn
from ..core import faces as fc
from ..core.fsutil import real_path
from ..core.tags import clean_name
from .tags_ui import Tags
from .tasks import Task
from .widgets import ProgressBar, face_count, photo_count, run_modal, segmented


REFRESH_DELAY_MS = 150  # wait to gather several changes into a single update
FILL_BATCH = 200        # groups added to the “To identify” list at a time


@dataclass
class UndoStep:
    """What the last action on faces changed (only the differences)."""
    text: str
    files_version: int
    persons: dict      # id: (name, label, cover) as it was, None if the person is new
    faces: dict        # id: (before, after)
    renamed: list      # [(new label, old label)]
    created: list      # labels of the new people
    restored: list     # labels that the action removed and that undoing brings back
    links_removed: dict
    links_added: list


class FaceService(QObject):
    """Faces + tags: every change to people updates the tags of the photos."""

    changed = Signal()
    busy_changed = Signal(bool)  # a face analysis (from People or from Organize) has started/finished

    def __init__(self, data_dir: str, tags: Tags, settings: QSettings, parent=None):
        super().__init__(parent)
        self.tags = tags
        self.settings = settings
        # the value of the threshold used to be saved: with the new ones what counts is the chosen name
        old = settings.value("faces/threshold")
        if old is not None:
            names = {0.45: "strict", 0.38: "normal", 0.32: "loose"}
            settings.setValue("faces/similarity", names.get(round(float(old), 2), "normal"))
            settings.remove("faces/threshold")
        # and the names used to be in Italian
        name = {"Rigorosa": "strict", "Normale": "normal", "Permissiva": "loose"}.get(
            settings.value("faces/similarity", ""))
        if name:
            settings.setValue("faces/similarity", name)
        self.store = fc.FaceStore(os.path.join(data_dir, "faces.sqlite"), os.path.join(data_dir, "faces"))
        self.closed = False
        self.analysis: Task | None = None  # one analysis at a time, whoever started it
        self._undo: UndoStep | None = None
        self._in_action = False
        self.missing: list[str] = []  # analyzed photos that are no longer in the open library

    def is_busy(self) -> bool:
        return self.analysis is not None

    @property
    def threshold(self) -> float:
        return fc.THRESHOLDS.get(self.settings.value("faces/similarity", ""), fc.DEFAULT_THRESHOLD)

    def available(self) -> bool:
        return fc.models_available()

    # --- undoing the last action ---
    @contextmanager
    def _action(self, text: str):
        """What changes in here is a single action, which can be undone until another one is made."""
        if self._in_action:  # compound action (e.g. move = remove + assign)
            yield
            return
        self._in_action = True
        try:
            with self.store.lock():
                before, links = self.store.snapshot(), self.tags.links()
                try:
                    yield
                except BaseException:
                    self._undo = None
                    raise
                step = self._diff(text, before, links)
                if step:
                    self._undo = step
        finally:
            self._in_action = False

    def _diff(self, text, before, links) -> UndoStep | None:
        (persons0, faces0), (persons1, faces1) = before, self.store.snapshot()
        persons = {pid: persons0.get(pid) for pid in persons0.keys() | persons1.keys()
                   if persons0.get(pid) != persons1.get(pid)}
        faces = {fid: (old, faces1[fid]) for fid, old in faces0.items() if fid in faces1 and faces1[fid] != old}
        if not persons and not faces:
            return None
        renamed = [(persons1[pid][1], row[1]) for pid, row in persons.items()
                   if row and pid in persons1 and persons1[pid][1] != row[1]]
        back = dict(renamed)
        links1 = {(k, back.get(name, name)) for k, name in self.tags.links()}
        return UndoStep(text, self.store.files_version, persons, faces, renamed,
                        created=[persons1[pid][1] for pid, row in persons.items() if row is None],
                        restored=[row[1] for pid, row in persons.items() if row and pid not in persons1]
                        + [old for new, old in renamed if new.casefold() != old.casefold()],
                        links_removed={p: v for p, v in links.items() if p not in links1},
                        links_added=[p for p in links1 if p not in links])

    def undo_text(self) -> str:
        """Description of the action that can be undone, "" if there is none."""
        s = self._undo
        if s is None:
            return ""
        if s.files_version != self.store.files_version:  # photos moved, deleted or analyzed again in the meantime
            self._undo = None
            return ""
        used = {n.casefold() for n in self.tags.all_names()}
        if any(label.casefold() in used for label in s.restored):  # the name now belongs to another tag
            return ""
        return s.text

    def undo(self) -> str:
        """Undoes the last action (only that one). Returns what it undid, "" if nothing."""
        with self.store.lock():
            text, s = self.undo_text(), self._undo
            if not text:
                return ""
            self._undo = None
            self.store.restore(s.persons, s.faces)
            for new, old in s.renamed:
                self.tags.rename(new, old)
            self.tags.restore_links(s.links_removed, s.links_added)
            for label in s.created:  # otherwise the name would stay taken by an empty tag
                if not self.tags.paths_with([label]):  # the photos tagged by hand in the meantime keep it
                    self.tags.delete(label)
        self.changed.emit()
        return text

    def _label(self, pid: int) -> str:
        p = self.store.person(pid)
        return p.label if p else ""

    def _drop_labels(self, lost):
        by_label: dict[str, list[str]] = {}
        for key, label in lost:
            by_label.setdefault(label, []).append(key)
        for label, keys in by_label.items():
            self.tags.remove(keys, label)

    def apply_matches(self, matched: list[tuple[str, int]]):
        by_person: dict[int, list[str]] = {}
        for key, pid in matched:
            by_person.setdefault(pid, []).append(key)
        for pid, keys in by_person.items():
            p = self.store.person(pid)
            if p:
                self.tags.add(keys, p.label)
        self.changed.emit()

    def assign(self, face_ids, pid: int):
        face_ids, label = list(face_ids), self._label(pid)
        with self._action(trn(len(face_ids), "1 face assigned to “{name}”", "{n} faces assigned to “{name}”",
                              name=label)):
            self.tags.add(self.store.assign(face_ids, pid), label)
        self.changed.emit()

    def reserved_names(self) -> set[str]:
        """Names of the ordinary tags (not of people): a person never takes them, so deleting or renaming
        a person doesn't touch the tags set by hand."""
        persons = {p.label.casefold() for p in self.store.persons()}
        return {n for n in self.tags.all_names() if n.casefold() not in persons}

    def assign_new(self, face_ids, name: str) -> fc.Person:
        face_ids, reserved = list(face_ids), self.reserved_names()
        label = self.store.next_label(name, reserved)
        with self._action(trn(len(face_ids), "1 face assigned to “{name}”", "{n} faces assigned to “{name}”",
                              name=label)):
            p = self.store.create_person(name, reserved)
            self.assign(face_ids, p.id)
        return p

    def unassign(self, face_ids):
        face_ids = list(face_ids)
        with self._action(trn(len(face_ids), "1 face put back among those to identify",
                              "{n} faces put back among those to identify")):
            self._drop_labels(self.store.unassign(face_ids))
        self.changed.emit()

    def ignore(self, face_ids):
        face_ids = list(face_ids)
        with self._action(trn(len(face_ids), "1 face ignored", "{n} faces ignored")):
            self._drop_labels(self.store.ignore(face_ids))
        self.changed.emit()

    def move(self, face_ids, pid: int):
        face_ids = list(face_ids)
        with self._action(trn(len(face_ids), "1 face moved to “{name}”", "{n} faces moved to “{name}”",
                              name=self._label(pid))):
            self._drop_labels(self.store.unassign(face_ids))
            self.assign(face_ids, pid)

    def set_cover(self, pid: int, face_id: int):
        with self._action(tr("Cover of “{name}” changed", name=self._label(pid))):
            self.store.set_cover(pid, face_id)
        self.changed.emit()

    def rename(self, pid: int, name: str):
        with self._action(tr("Person “{old}” renamed to “{new}”", old=self._label(pid), new=clean_name(name))):
            old, new = self.store.rename_person(pid, name, self.reserved_names())
            if old != new:
                self.tags.rename(old, new)
        self.changed.emit()

    def merge(self, src: int, dst: int):
        if src == dst:
            return
        a, b = self.store.person(src).label, self.store.person(dst).label
        with self._action(tr("Person “{a}” merged with “{b}”", a=a, b=b)):
            self.store.merge_persons(src, dst)
            self.tags.rename(a, b)
        self.changed.emit()

    def delete_person(self, pid: int):
        with self._action(tr("Person “{name}” deleted", name=self._label(pid))):
            self.tags.delete(self.store.delete_person(pid))
        self.changed.emit()

    def set_missing(self, keys: list[str]):
        self.missing = list(keys)
        self.changed.emit()

    def forget_missing(self):
        """Removes the faces of the photos that no longer exist (checked again: they may be back)."""
        self.store.forget([k for k in self.missing if not os.path.exists(k)])
        self.set_missing([])

    def clear_all(self):
        # a running analysis would fill the database again: stop it first and wait for it
        if self.analysis:
            self.analysis.cancel()
            self.analysis.wait(60)
        for label in self.store.clear_all():
            self.tags.delete(label)
        self.set_missing([])

    def analyze_task(self, paths, auto: bool = True) -> Task | None:
        """The task that analyzes `paths` (to start with start()), or None if another analysis is running.
        With `auto` the faces that look like known people are linked by themselves."""
        if self.analysis is not None:
            return None
        paths = list(paths)
        threshold = self.threshold if auto else None

        def work(task):
            engine = fc.FaceEngine()  # created in the worker thread
            return fc.analyze_paths(engine, self.store, paths, threshold,
                                    progress=lambda d, t: task.report(tr("Recognizing faces"), d, t),
                                    cancelled=task.is_cancelled)
        task = Task(work)
        self.analysis = task
        # connected first: when the others get the result the analysis is already marked as finished
        for sig in (task.finished, task.failed, task.cancelled_sig):
            sig.connect(lambda *_, t=task: self._analysis_over(t))
        self.busy_changed.emit(True)
        return task

    def save_interrupted(self):
        """The app is closing during an analysis: the people already recognized become tags."""
        if self.analysis and self.analysis.result:
            self.apply_matches(self.analysis.result)
        self.analysis = None

    def _analysis_over(self, task: Task):
        if self.analysis is task:
            self.analysis = None
            self.busy_changed.emit(False)

    def close(self):
        self.closed = True
        self.store.close()


def face_icon(store: fc.FaceStore, face_id: int | None, size: int = 120) -> QIcon:
    pm = QPixmap(store.crop_path(face_id)) if face_id else QPixmap()
    if pm.isNull():
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.darkGray)
    return QIcon(pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                           Qt.TransformationMode.SmoothTransformation).copy(0, 0, size, size))


def pick_icon(store: fc.FaceStore, face_id: int, size: int) -> QIcon:
    """Icon for the lists where faces are left out: whole when selected, faded when not."""
    whole = face_icon(store, face_id, size).pixmap(size, size)
    faded = QPixmap(whole.size())
    faded.setDevicePixelRatio(whole.devicePixelRatio())
    faded.fill(Qt.GlobalColor.transparent)
    p = QPainter(faded)
    p.setOpacity(0.3)
    p.drawPixmap(0, 0, whole)
    p.end()
    icon = QIcon()
    icon.addPixmap(faded, QIcon.Mode.Normal)
    icon.addPixmap(whole, QIcon.Mode.Selected)
    return icon


def face_list(size: int = 120, labels: bool = True) -> QListWidget:
    lw = QListWidget()
    lw.setObjectName("faceList")
    lw.setViewMode(QListView.ViewMode.IconMode)
    lw.setIconSize(QSize(size, size))
    lw.setGridSize(QSize(size + 26, size + (44 if labels else 26)))
    lw.setResizeMode(QListView.ResizeMode.Adjust)
    lw.setMovement(QListView.Movement.Static)
    lw.setUniformItemSizes(True)
    lw.setWordWrap(True)
    lw.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    return lw


@contextmanager
def same_position(lw: QListWidget):
    """The list is filled again without moving from where it was. Gives how many items come up to the last one
    visible: at least these must be there at the end."""
    pos, last = lw.verticalScrollBar().value(), 0
    if pos:
        cell = lw.gridSize()
        view = lw.viewport()
        last = (pos + view.height()) // cell.height() * max(1, view.width() // cell.width()) + 1
    yield last
    if pos:
        lw.doItemsLayout()
        lw.verticalScrollBar().setValue(pos)


def open_photo_of_face(store: fc.FaceStore, face_ids: list[int], current: int, provider, tags, parent):
    from ..core.library import Entry
    from ..core.media import media_date
    from .viewer import Viewer
    entries: list[Entry] = []
    row: dict[str, int] = {}  # a photo with more than one of these faces appears only once
    for fid in face_ids:
        f = store.face(fid)
        if not f or f.key in row:
            continue
        path = real_path(f.key)  # the key doesn't have the real case and accents of the name
        try:
            entry = Entry(path, media_date(path), os.path.getmtime(path))
        except OSError:
            continue
        row[f.key] = len(entries)
        entries.append(entry)
    face = store.face(current)
    if face and face.key in row:
        run_modal(Viewer(entries, row[face.key], provider, parent, tags=tags))
    elif face:
        QMessageBox.information(parent, tr("People"), tr("The photo can't be found: {file}",
                                                         file=os.path.basename(face.key)))


def undo_button(fn) -> QPushButton:
    b = QPushButton(tr("Undo last action"))
    b.setShortcut(QKeySequence(QKeySequence.StandardKey.Undo))
    b.clicked.connect(fn)
    return b


def sync_undo_button(b: QPushButton, text: str):
    b.setEnabled(bool(text))
    b.setToolTip(tr("Undo: {action}", action=text) if text else tr("No action to undo"))


class ChoosePersonDialog(QDialog):
    """The name already exists: merge with an existing person or create a new one (name_1, name_2…)."""

    def __init__(self, service: FaceService, name: str, parent=None, renaming: int | None = None):
        """`renaming`: the person who is getting the name, not to be proposed."""
        super().__init__(parent)
        self.setWindowTitle(tr("Name already in use"))
        self.choice: int | None = None   # id of the person to merge with
        self.create_new = False
        store = service.store
        existing = [p for p in store.persons_named(name) if p.id != renaming]
        lay = QVBoxLayout(self)
        intro = QLabel(trn(
            len(existing),
            "There is already a person called “{name}”. Do you want to merge these faces with it, or create "
            "a new person with the same name?",
            "There are already {n} people called “{name}”. Do you want to merge these faces with one of them, "
            "or create a new person with the same name?", name=name))
        intro.setWordWrap(True)
        lay.addWidget(intro)
        for p in existing:
            b = QPushButton("  " + tr("Merge with “{name}”", name=p.label) + f"  ·  {photo_count(p.photos)}")
            b.setIcon(face_icon(store, p.cover, 56))
            b.setIconSize(QSize(56, 56))
            b.setObjectName("choice")
            b.clicked.connect(lambda _=False, pid=p.id: self._pick(pid))
            lay.addWidget(b)
        new_b = QPushButton(tr("  Create a new person “{name}”",
                               name=store.next_label(name, service.reserved_names(), of=renaming)))
        new_b.setObjectName("choice")
        new_b.clicked.connect(self._new)
        lay.addWidget(new_b)
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(cancel)
        lay.addLayout(row)

    def _pick(self, pid):
        self.choice = pid
        self.accept()

    def _new(self):
        self.create_new = True
        self.accept()


def ask_and_assign(service: FaceService, face_ids: list[int], name: str, parent) -> bool:
    """Assigns the faces to `name`, asking what to do if the name already exists."""
    name = clean_name(name)
    if not name or not face_ids:
        return False
    if not service.store.persons_named(name):
        service.assign_new(face_ids, name)
        return True
    dlg = ChoosePersonDialog(service, name, parent)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return False
    if dlg.create_new:
        service.assign_new(face_ids, name)
    else:
        service.assign(face_ids, dlg.choice)
    return True


def rename_person(service: FaceService, pid: int, name: str, parent) -> int:
    """Renames a person, asking what to do if the name is already used. Returns the person who has the faces now:
    another one if the two have been merged."""
    store = service.store
    if any(p.id != pid for p in store.persons_named(name)):
        dlg = ChoosePersonDialog(service, name, parent, renaming=pid)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return pid
        if not dlg.create_new:
            service.merge(pid, dlg.choice)
            return dlg.choice
    else:
        label = store.next_label(name, service.reserved_names(), of=pid)
        if label.casefold() != clean_name(name).casefold() and QMessageBox.question(
                parent, tr("Name already in use"),
                tr("“{name}” is already the name of a tag. Do you want to call this person “{label}”?",
                   name=name, label=label)) != QMessageBox.StandardButton.Yes:
            return pid
    service.rename(pid, name)
    return pid


def name_completer(service: FaceService, parent) -> QCompleter:
    names = sorted({p.name for p in service.store.persons()}, key=str.casefold)
    c = QCompleter(QStringListModel(names, parent), parent)
    c.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    c.setFilterMode(Qt.MatchFlag.MatchContains)
    return c


class NameFacesDialog(QDialog):
    """Group of unknown faces: name it or ignore it (the wrong ones can be left out)."""

    def __init__(self, service: FaceService, face_ids: list[int], provider, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Who is this?"))
        self.resize(820, 600)
        self.service, self.provider = service, provider
        self.face_ids = face_ids
        store = service.store
        head = QLabel(tr("<b>{faces}</b> that look like the same person. Click the ones that don't belong to leave "
                         "them out, then type the name or ignore the selected ones. Double click to see the photo.",
                         faces=face_count(len(face_ids))))
        head.setWordWrap(True)
        self.list = face_list(110, labels=False)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)  # each click adds or removes
        for fid in face_ids:
            it = QListWidgetItem(pick_icon(store, fid, 110), "")
            it.setData(Qt.ItemDataRole.UserRole, fid)
            self.list.addItem(it)
        self.list.selectAll()
        self.list.itemDoubleClicked.connect(self._open_photo)
        self.count = QLabel()
        self.count.setObjectName("hint")
        self.list.itemSelectionChanged.connect(self._sync_count)
        self._sync_count()
        self.name = QLineEdit()
        self.name.setPlaceholderText(tr("Name of the person"))
        self.name.setCompleter(name_completer(service, self))
        self.name.returnPressed.connect(self._assign)
        assign = QPushButton(tr("Assign the name"))
        assign.setObjectName("primary")
        assign.clicked.connect(self._assign)
        ignore = QPushButton(tr("Ignore the selected faces"))
        ignore.setToolTip(tr("They won't be suggested again (e.g. strangers in the background)"))
        ignore.clicked.connect(self._ignore)
        cancel = QPushButton(tr("Close"))
        cancel.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(self.name, 1)
        row.addWidget(assign)
        bottom = QHBoxLayout()
        bottom.addWidget(ignore)
        bottom.addWidget(self.count)
        bottom.addStretch(1)
        bottom.addWidget(cancel)
        lay = QVBoxLayout(self)
        lay.addWidget(head)
        lay.addWidget(self.list, 1)
        lay.addLayout(row)
        lay.addLayout(bottom)
        self.name.setFocus()

    def chosen(self) -> list[int]:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                if self.list.item(i).isSelected()]

    def _sync_count(self):
        n = len(self.list.selectedItems())
        self.count.setText(trn(n, "{n} face selected of {total}", "{n} faces selected of {total}",
                               total=self.list.count()))

    def _open_photo(self, it):
        it.setSelected(not it.isSelected())  # the first click of the two had changed it
        open_photo_of_face(self.service.store, self.face_ids, it.data(Qt.ItemDataRole.UserRole), self.provider,
                           self.service.tags, self)

    def _assign(self):
        ids = self.chosen()
        if not ids:
            QMessageBox.information(self, tr("People"), tr("No face selected."))
            return
        if ask_and_assign(self.service, ids, self.name.text(), self):
            self.accept()

    def _ignore(self):
        ids = self.chosen()
        if ids:
            self.service.ignore(ids)
            self.accept()


class PersonDialog(QDialog):
    """A person: their faces, renaming, merging, corrections."""

    def __init__(self, service: FaceService, pid: int, provider, parent=None):
        super().__init__(parent)
        self.service, self.pid, self.provider = service, pid, provider
        self._merged_from: int | None = None  # the person that was open before merging with another
        self.resize(900, 640)
        self.header = QLabel()
        self.header.setObjectName("pageTitle")
        self.sub = QLabel()
        self.sub.setObjectName("hint")
        self.list = face_list(110)
        self.list.itemDoubleClicked.connect(
            lambda it: open_photo_of_face(service.store, self._all_ids(), it.data(Qt.ItemDataRole.UserRole),
                                          provider, service.tags, self))
        top = QHBoxLayout()
        for text, fn in ((tr("Rename…"), self._rename), (tr("Merge with…"), self._merge), (tr("Delete person…"), self._delete)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            top.addWidget(b)
        top.addStretch(1)
        self.undo_btn = undo_button(self._undo)
        top.addWidget(self.undo_btn)
        actions = QHBoxLayout()
        sel_t = QLabel(tr("Selected faces:"))
        sel_t.setObjectName("hint")
        actions.addWidget(sel_t)
        for text, fn, tip in ((tr("Not this person"), self._unassign, tr("The face goes back among those to identify")),
                              (tr("Move to…"), self._move, tr("Assigns the face to another person")),
                              (tr("Ignore"), self._ignore, tr("The face won't be suggested again")),
                              (tr("Use as cover"), self._cover, "")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            actions.addWidget(b)
        actions.addStretch(1)
        close = QPushButton(tr("Close"))
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addWidget(self.header)
        lay.addWidget(self.sub)
        lay.addLayout(top)
        lay.addWidget(self.list, 1)
        lay.addLayout(actions)
        self.refresh()

    def _all_ids(self):
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]

    def refresh(self):
        p = self.service.store.person(self.pid)
        if p is None:
            self.accept()
            return
        sync_undo_button(self.undo_btn, self.service.undo_text())
        self.setWindowTitle(p.label)
        self.header.setText(p.label)
        self.sub.setText(f"{photo_count(p.photos)} · {face_count(p.faces)} · " + tr("tag “{name}”", name=p.label))
        with same_position(self.list):
            self.list.clear()
            for f in self.service.store.faces_of(self.pid):
                it = QListWidgetItem(face_icon(self.service.store, f.id, 110), "")
                it.setData(Qt.ItemDataRole.UserRole, f.id)
                self.list.addItem(it)

    def _selected(self) -> list[int]:
        ids = [i.data(Qt.ItemDataRole.UserRole) for i in self.list.selectedItems()]
        if not ids:
            QMessageBox.information(self, tr("People"), tr("First select one or more faces."))
        return ids

    def _pick_other(self, title: str) -> int | None:
        others = [p for p in self.service.store.persons() if p.id != self.pid]
        if not others:
            QMessageBox.information(self, tr("People"), tr("There are no other people."))
            return None
        labels = [f"{p.label}  ({photo_count(p.photos)})" for p in others]
        choice, ok = QInputDialog.getItem(self, title, tr("Person:"), labels, 0, False)
        return others[labels.index(choice)].id if ok else None

    def _undo(self):
        self.service.undo()
        if self._merged_from is not None and self.service.store.person(self._merged_from):
            self.pid, self._merged_from = self._merged_from, None  # merge undone: back to the previous person
        self.refresh()

    def _rename(self):
        p = self.service.store.person(self.pid)
        name, ok = QInputDialog.getText(self, tr("Rename"), tr("New name:"), text=p.name)
        name = clean_name(name)
        if not ok or not name or name == p.name:
            return
        pid = rename_person(self.service, self.pid, name, self)
        if pid != self.pid:
            self._merged_from, self.pid = self.pid, pid
        self.refresh()

    def _merge(self):
        dst = self._pick_other(tr("Merge with"))
        if dst is not None:
            self.service.merge(self.pid, dst)
            self._merged_from, self.pid = self.pid, dst
            self.refresh()

    def _delete(self):
        p = self.service.store.person(self.pid)
        if QMessageBox.question(self, tr("Delete the person?"),
                                tr("Delete “{name}”? The faces of this person ({n}) go back to be identified and "
                                   "the tag is removed from the photos.\nThe photos are not touched.",
                                   name=p.label, n=p.faces)) \
                == QMessageBox.StandardButton.Yes:
            self.service.delete_person(self.pid)
            self.accept()

    def _unassign(self):
        ids = self._selected()
        if ids:
            self.service.unassign(ids)
            self.refresh()

    def _move(self):
        ids = self._selected()
        if ids:
            dst = self._pick_other(tr("Move to"))
            if dst is not None:
                self.service.move(ids, dst)
                self.refresh()

    def _ignore(self):
        ids = self._selected()
        if ids:
            self.service.ignore(ids)
            self.refresh()

    def _cover(self):
        ids = self._selected()
        if ids:
            self.service.set_cover(self.pid, ids[0])
            sync_undo_button(self.undo_btn, self.service.undo_text())


class PeoplePage(QWidget):
    status = Signal(str)

    def __init__(self, service: FaceService, library, parent=None):
        super().__init__(parent)
        self.service = service
        self.library = library
        self.task: Task | None = None

        title = QLabel(tr("People"))
        title.setObjectName("pageTitle")
        self.stats = QLabel()
        self.stats.setObjectName("hint")
        self.analyze_btn = QPushButton(tr("Analyze the library"))
        self.analyze_btn.setObjectName("primary")
        self.analyze_btn.setToolTip(tr("Looks for faces in the photos of the Library (only the new or modified "
                                       "ones)"))
        self.analyze_btn.clicked.connect(self.analyze_library)
        self.cancel_btn = QPushButton(tr("Interrupt"))
        self.cancel_btn.clicked.connect(lambda: self.task and self.task.cancel())
        self.cancel_btn.hide()
        self.progress = ProgressBar()
        self.progress.setFixedWidth(240)
        self.progress.hide()
        self.threshold = QComboBox()
        for name, text in (("strict", tr("Similarity: strict")), ("normal", tr("Similarity: normal")),
                           ("loose", tr("Similarity: loose"))):
            self.threshold.addItem(text, fc.THRESHOLDS[name])
        cur = service.threshold
        self.threshold.setCurrentIndex(min(range(self.threshold.count()),
                                           key=lambda i: abs(self.threshold.itemData(i) - cur)))
        self.threshold.setToolTip(tr("How similar two faces must be to be considered the same person"))
        self.threshold.currentIndexChanged.connect(self._on_threshold)
        clear = QPushButton(tr("Delete face data…"))
        clear.setObjectName("danger")
        clear.setToolTip(tr("Deletes faces, embeddings and people saved by HPM (the photos are not touched)"))
        clear.clicked.connect(self.clear_all)
        self.clear_btn = clear

        bar = QHBoxLayout()
        bar.addWidget(self.analyze_btn)
        bar.addWidget(self.cancel_btn)
        bar.addWidget(self.progress)
        bar.addStretch(1)
        bar.addWidget(self.threshold)
        bar.addSpacing(8)
        bar.addWidget(clear)

        self.tabs = QButtonGroup(self)
        seg = QHBoxLayout()
        self.tab_btns = []
        for i, text in enumerate((tr("People"), tr("To identify"))):
            b = QToolButton()
            b.setText(text)
            b.setCheckable(True)
            b.setObjectName("segment")
            self.tabs.addButton(b, i)
            self.tab_btns.append(b)
        seg.addWidget(segmented(self.tab_btns))
        seg.addStretch(1)
        self.last_action = QLabel()
        self.last_action.setObjectName("hint")
        self.last_action.setTextFormat(Qt.TextFormat.PlainText)
        self.undo_btn = undo_button(self.undo)
        seg.addWidget(self.last_action)
        seg.addSpacing(8)
        seg.addWidget(self.undo_btn)
        self.tab_btns[0].setChecked(True)

        self.people = face_list(130)
        self.people.itemActivated.connect(self._open_person)
        self.unknown = face_list(130)
        self.unknown.itemActivated.connect(self._open_group)
        self.unknown.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.unknown.customContextMenuRequested.connect(self._unknown_menu)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.people)
        self.stack.addWidget(self.unknown)
        self.stack.addWidget(self._make_empty_state())
        self.tabs.idClicked.connect(lambda _i: self._sync_stack())

        self.missing = QLabel(tr("The face recognition models are not available in this installation."))
        self.missing.setObjectName("warn")
        self.missing.setVisible(not service.available())
        privacy = QLabel(tr("Everything happens on your computer: no photo or data is sent over the network. "
                            "Double click a person to see their faces, a group to name it. To ignore more groups at once "
                            "select them (Ctrl/⌘ or Shift + click) and right click."))
        privacy.setObjectName("hint")
        privacy.setWordWrap(True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 12)
        lay.addWidget(title)
        lay.addWidget(self.stats)
        lay.addWidget(self.missing)
        lay.addWidget(self._make_gone_bar())
        lay.addLayout(bar)
        lay.addLayout(seg)
        lay.addWidget(self.stack, 1)
        lay.addWidget(privacy)
        self.analyze_btn.setEnabled(service.available())
        # several changes close together (e.g. a multiple deletion) produce a single update
        self._refresh_timer = QTimer(self, singleShot=True, interval=REFRESH_DELAY_MS)
        self._refresh_timer.timeout.connect(self.refresh)
        service.changed.connect(self._refresh_timer.start)
        service.busy_changed.connect(self._on_busy)
        self._groups: list[list[int]] = []
        self._groups_key = None  # (archive, threshold, signature of the faces to identify) of the groups shown
        self._fill_pos = 0       # how many groups are already in the “To identify” list
        self._fill_timer = QTimer(self, singleShot=True, interval=0)
        self._fill_timer.timeout.connect(self._fill_unknown)
        self.refresh()

    def _make_gone_bar(self) -> QWidget:
        """Notice with the faces of photos that no longer exist."""
        self.gone_bar = QWidget()
        self.gone_bar.setObjectName("changesBar")
        self.gone_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.gone_label = QLabel()
        self.gone_btn = QPushButton(tr("Remove their faces…"))
        self.gone_btn.setProperty("compact", True)
        self.gone_btn.clicked.connect(self.forget_missing)
        l = QHBoxLayout(self.gone_bar)
        l.setContentsMargins(16, 6, 16, 6)
        l.addWidget(self.gone_label)
        l.addStretch(1)
        l.addWidget(self.gone_btn)
        self.gone_bar.hide()
        return self.gone_bar

    def _sync_gone(self):
        faces, _ = self.service.store.count_faces(self.service.missing)
        n = len(self.service.missing)
        self.gone_label.setText(trn(n, "1 analyzed photo is no longer in the library",
                                    "{n} analyzed photos are no longer in the library")
                                + f" · {face_count(faces)}")
        self.gone_bar.setVisible(faces > 0)

    def forget_missing(self):
        faces, named = self.service.store.count_faces(self.service.missing)
        n = len(self.service.missing)
        if QMessageBox.question(
                self, tr("Remove the faces?"),
                trn(n, "Remove {faces} from People, found in a photo that no longer exists?",
                    "Remove {faces} from People, found in {n} photos that no longer exist?",
                    faces=face_count(faces))
                + ("\n" + tr("Faces with a name: {n}.", n=named) if named else "") + "\n\n"
                + tr("If you plan to put the photos back in place, leave them: you'll find them with the names already "
                     "given. The people stay in the list. This can't be undone."),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.service.forget_missing()
            self.refresh()
            self.status.emit(tr("Faces of the missing photos removed"))

    def _make_empty_state(self) -> QWidget:
        w = QWidget()
        self.empty_title = QLabel()
        self.empty_title.setObjectName("emptyTitle")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_body = QLabel()
        self.empty_body.setObjectName("hint")
        self.empty_body.setWordWrap(True)
        self.empty_body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_body.setFixedWidth(520)
        self.empty_btn = QPushButton(tr("Analyze the library"))
        self.empty_btn.setObjectName("primary")
        self.empty_btn.clicked.connect(self.analyze_library)
        l = QVBoxLayout(w)
        l.addStretch(1)
        l.addWidget(self.empty_title)
        l.addWidget(self.empty_body, 0, Qt.AlignmentFlag.AlignHCenter)
        l.addSpacing(8)
        l.addWidget(self.empty_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        l.addStretch(2)
        return w

    def _sync_stack(self):
        tab = max(0, self.tabs.checkedId())
        lst = (self.people, self.unknown)[tab]
        if lst.count():
            self.analyze_btn.show()
            self.stack.setCurrentIndex(tab)
            return
        scanned = self.service.store.stats()[0]
        if not self.service.available():
            title, body = tr("Face recognition not available"), tr("The models are missing from this "
                                                                         "installation.")
        elif scanned == 0:
            title = tr("No photo analyzed")
            body = (tr("Analyze the library to find the faces in the photos. They appear in “To identify”: the "
                       "name you give to each person becomes a tag of their photos."))
        elif tab == 0:
            title = tr("No people yet")
            body = tr("Open “To identify” and name the groups of faces found.")
        else:
            title = tr("No faces to identify")
            body = tr("All the faces found have a name or were ignored.")
        self.empty_title.setText(title)
        self.empty_body.setText(body)
        self.empty_body.setFixedHeight(self.empty_body.heightForWidth(self.empty_body.width()))
        self.empty_btn.setVisible(scanned == 0 and self.service.available())
        self.empty_btn.setEnabled(not self.service.is_busy())
        self.analyze_btn.setVisible(self.empty_btn.isHidden())  # only one “Analyze” button at a time
        self.stack.setCurrentIndex(2)

    def _on_threshold(self):
        name = next(n for n, v in fc.THRESHOLDS.items() if v == self.threshold.currentData())
        self.service.settings.setValue("faces/similarity", name)
        self.refresh()

    def refresh(self):
        self._refresh_timer.stop()
        if self.service.closed:  # the window is closing: a change arrived at the last moment
            return
        store = self.service.store
        scanned, total, unknown = store.stats()
        persons = store.persons()
        self.stats.setText(tr("Analyzed photos: {photos} · faces: {faces} · people: {people} · faces to "
                              "identify: {unknown}",
                              photos=scanned, faces=total, people=len(persons), unknown=unknown))
        with same_position(self.people):
            self.people.clear()
            for p in persons:
                it = QListWidgetItem(face_icon(store, p.cover, 130), f"{p.label}\n{photo_count(p.photos)}")
                it.setData(Qt.ItemDataRole.UserRole, p.id)
                self.people.addItem(it)
        # groups are computed again only if the faces to identify (or the threshold) have changed
        key = (id(store), self.service.threshold, store.unknown_signature())
        if key != self._groups_key:
            self._groups_key = key
            self._groups = store.unknown_groups(self.service.threshold)
            with same_position(self.unknown) as seen:
                self.unknown.clear()
                self._fill_pos = 0
                self._fill_unknown(seen + FILL_BATCH)
        self.clear_btn.setEnabled(bool(scanned or total or persons) or self.service.is_busy())
        self.tab_btns[0].setText(tr("People ({n})", n=len(persons)))
        self.tab_btns[1].setText(tr("To identify ({n})", n=len(self._groups)))
        self._sync_undo()
        self._sync_gone()
        self._sync_stack()

    def _sync_undo(self):
        text = self.service.undo_text()
        self.last_action.setText(self.last_action.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 380))
        sync_undo_button(self.undo_btn, text)

    def undo(self):
        text = self.service.undo()
        self.refresh()
        self.status.emit(tr("Undone: {action}", action=text) if text else tr("There is no longer any action to undo"))

    def _fill_unknown(self, count: int = FILL_BATCH):
        """Adds the groups to the list in blocks: all reachable, without blocking the interface."""
        store = self.service.store
        end = min(len(self._groups), self._fill_pos + count)
        for i in range(self._fill_pos, end):
            g = self._groups[i]
            it = QListWidgetItem(face_icon(store, g[0], 130), face_count(len(g)))
            it.setData(Qt.ItemDataRole.UserRole, i)
            self.unknown.addItem(it)
        self._fill_pos = end
        if end < len(self._groups):
            self._fill_timer.start()

    def _open_person(self, item):
        run_modal(PersonDialog(self.service, item.data(Qt.ItemDataRole.UserRole), self.library.provider, self.window()))

    def _open_group(self, item):
        g = self._groups[item.data(Qt.ItemDataRole.UserRole)]
        run_modal(NameFacesDialog(self.service, g, self.library.provider, self.window()))

    def _unknown_menu(self, pos):
        """Right click on the groups to identify: it applies to all the selected ones."""
        it = self.unknown.itemAt(pos)
        if it is None:
            return
        if not it.isSelected():
            self.unknown.clearSelection()
            it.setSelected(True)
        ids = [f for s in self.unknown.selectedItems() for f in self._groups[s.data(Qt.ItemDataRole.UserRole)]]
        menu = QMenu(self)
        menu.addAction(trn(len(ids), "Ignore 1 face", "Ignore {n} faces"), lambda: self._ignore_groups(ids))
        menu.exec(self.unknown.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def _ignore_groups(self, ids: list[int]):
        self.service.ignore(ids)
        self.refresh()
        self.status.emit(trn(len(ids), "1 face ignored", "{n} faces ignored"))

    def _on_busy(self, busy: bool):
        """One analysis at a time: the one started by Organize blocks “Analyze” too."""
        self.analyze_btn.setEnabled(not busy and self.service.available())
        self.empty_btn.setEnabled(not busy)
        self.clear_btn.setEnabled(busy or any(self.service.store.stats()) or bool(self.service.store.persons()))
        if busy and self.task is None:
            self.status.emit(tr("Face recognition running in Organize…"))

    def run_analysis(self, paths, on_done=None):
        if self.task:
            return
        task = self.service.analyze_task(paths, auto=False)  # here it's always the user who gives the names
        if task is None:
            QMessageBox.information(self, tr("People"), tr("A face analysis is already running (in Organize). Wait "
                                                        "for it to finish, then try again."))
            return
        self.analyze_btn.setEnabled(False)
        self.cancel_btn.show()
        self.progress.show()
        self.progress.setRange(0, 0)

        def progress(_phase, d, t):
            self.progress.setRange(0, max(1, t))
            self.progress.setValue(d)
            self.status.emit(tr("Recognizing faces… {done}/{total}", done=d, total=t) + task.time_left())

        def finish(matched):
            self.task = None
            self.cancel_btn.hide()
            self.progress.hide()
            self.service.apply_matches(matched or [])
            n = self.service.store.stats()[2]
            self.status.emit(trn(n, "Face analysis finished: 1 face to identify",
                                 "Face analysis finished: {n} faces to identify"))
            if on_done:
                on_done()

        task.progress.connect(progress)
        task.finished.connect(finish)
        task.failed.connect(lambda msg: (finish([]), QMessageBox.critical(self, tr("People"), msg)))
        task.always_finish = True  # interrupted: partial results are kept
        self.task = task.start()
        self._sync_stack()

    def analyze_new(self, paths):
        """Only the given photos (from the Library notice): the faces appear in “To identify”."""
        self.tab_btns[1].setChecked(True)
        self._sync_stack()
        self.run_analysis(paths)

    def analyze_library(self):
        if not self.library.public:
            QMessageBox.information(self, tr("People"), tr("First open a folder in the Library."))
            return
        # private photos are not analyzed
        self.run_analysis([e.path for e in self.library.public])

    def clear_all(self):
        running = tr("\n\nThe face analysis in progress will be interrupted.") if self.service.is_busy() else ""
        if QMessageBox.question(
                self, tr("Delete the face data?"),
                tr("All the faces found, their embeddings, the people and the people's tags on the photos will "
                   "be deleted.\nThe photos are not touched. This can't be undone.")
                + running) == QMessageBox.StandardButton.Yes:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                self.service.clear_all()
            finally:
                QApplication.restoreOverrideCursor()
            self.status.emit(tr("Face data deleted"))
