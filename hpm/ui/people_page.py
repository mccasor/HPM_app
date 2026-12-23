"""Sezione Persone: volti riconosciuti, volti da identificare, nomi e correzioni."""
from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass

from PySide6.QtCore import QObject, QSettings, QSize, QStringListModel, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QComboBox, QCompleter, QDialog, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from ..core import faces as fc
from ..core.fsutil import real_path
from ..core.tags import clean_name
from .tags_ui import Tags
from .tasks import Task
from .widgets import ProgressBar, run_modal, segmented


REFRESH_DELAY_MS = 150  # attesa per raccogliere più modifiche in un solo aggiornamento
FILL_BATCH = 200        # gruppi aggiunti alla lista «Da identificare» per volta


def count_faces(n: int, one: str, many: str) -> str:
    return f"1 volto {one}" if n == 1 else f"{n} volti {many}"


@dataclass
class UndoStep:
    """Che cosa ha cambiato l'ultima azione sui volti (solo le differenze)."""
    text: str
    files_version: int
    persons: dict      # id: (nome, etichetta, copertina) di prima, None se la persona è nuova
    faces: dict        # id: (prima, dopo)
    renamed: list      # [(etichetta nuova, etichetta vecchia)]
    created: list      # etichette delle persone nuove
    restored: list     # etichette che l'azione ha tolto e che l'annullamento fa tornare
    links_removed: dict
    links_added: list


class FaceService(QObject):
    """Volti + etichette: ogni modifica alle persone aggiorna le etichette delle foto."""

    changed = Signal()
    busy_changed = Signal(bool)  # un'analisi dei volti (da Persone o da Organizza) è iniziata/finita

    def __init__(self, data_dir: str, tags: Tags, settings: QSettings, parent=None):
        super().__init__(parent)
        self.tags = tags
        self.settings = settings
        # prima si salvava il valore della soglia: con quelli nuovi conta il nome scelto
        old = settings.value("faces/threshold")
        if old is not None:
            names = {0.45: "Rigorosa", 0.38: "Normale", 0.32: "Permissiva"}
            settings.setValue("faces/similarity", names.get(round(float(old), 2), "Normale"))
            settings.remove("faces/threshold")
        self.store = fc.FaceStore(os.path.join(data_dir, "faces.sqlite"), os.path.join(data_dir, "faces"))
        self.analysis: Task | None = None  # una sola analisi alla volta, chiunque l'abbia avviata
        self._undo: UndoStep | None = None
        self._in_action = False
        self.missing: list[str] = []  # foto analizzate che nella libreria aperta non ci sono più

    def is_busy(self) -> bool:
        return self.analysis is not None

    @property
    def threshold(self) -> float:
        return fc.THRESHOLDS.get(self.settings.value("faces/similarity", ""), fc.DEFAULT_THRESHOLD)

    def available(self) -> bool:
        return fc.models_available()

    # --- annullamento dell'ultima azione ---
    @contextmanager
    def _action(self, text: str):
        """Quello che cambia qui dentro è una sola azione, annullabile finché non se ne fa un'altra."""
        if self._in_action:  # azione composta (es. sposta = togli + assegna)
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
        """Descrizione dell'azione che si può annullare, "" se non ce n'è."""
        s = self._undo
        if s is None:
            return ""
        if s.files_version != self.store.files_version:  # foto spostate, eliminate o rianalizzate nel frattempo
            self._undo = None
            return ""
        used = {n.casefold() for n in self.tags.all_names()}
        if any(label.casefold() in used for label in s.restored):  # il nome ora è di un'altra etichetta
            return ""
        return s.text

    def undo(self) -> str:
        """Annulla l'ultima azione (solo quella). Restituisce che cosa ha annullato, "" se niente."""
        with self.store.lock():
            text, s = self.undo_text(), self._undo
            if not text:
                return ""
            self._undo = None
            self.store.restore(s.persons, s.faces)
            for new, old in s.renamed:
                self.tags.rename(new, old)
            self.tags.restore_links(s.links_removed, s.links_added)
            for label in s.created:  # altrimenti il nome resterebbe occupato da un'etichetta vuota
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
        with self._action(count_faces(len(face_ids), "assegnato", "assegnati") + f" a «{label}»"):
            self.tags.add(self.store.assign(face_ids, pid), label)
        self.changed.emit()

    def reserved_names(self) -> set[str]:
        """Nomi delle etichette normali (non di persone): una persona non li prende mai, così
        eliminare o rinominare una persona non tocca le etichette messe a mano."""
        persons = {p.label.casefold() for p in self.store.persons()}
        return {n for n in self.tags.all_names() if n.casefold() not in persons}

    def assign_new(self, face_ids, name: str) -> fc.Person:
        face_ids, reserved = list(face_ids), self.reserved_names()
        label = self.store.next_label(name, reserved)
        with self._action(count_faces(len(face_ids), "assegnato", "assegnati") + f" a «{label}»"):
            p = self.store.create_person(name, reserved)
            self.assign(face_ids, p.id)
        return p

    def unassign(self, face_ids):
        face_ids = list(face_ids)
        with self._action(count_faces(len(face_ids), "rimesso", "rimessi") + " tra quelli da identificare"):
            self._drop_labels(self.store.unassign(face_ids))
        self.changed.emit()

    def ignore(self, face_ids):
        face_ids = list(face_ids)
        with self._action(count_faces(len(face_ids), "ignorato", "ignorati")):
            self._drop_labels(self.store.ignore(face_ids))
        self.changed.emit()

    def move(self, face_ids, pid: int):
        face_ids = list(face_ids)
        with self._action(count_faces(len(face_ids), "spostato", "spostati") + f" in «{self._label(pid)}»"):
            self._drop_labels(self.store.unassign(face_ids))
            self.assign(face_ids, pid)

    def set_cover(self, pid: int, face_id: int):
        with self._action(f"Copertina di «{self._label(pid)}» cambiata"):
            self.store.set_cover(pid, face_id)
        self.changed.emit()

    def rename(self, pid: int, name: str):
        with self._action(f"Persona «{self._label(pid)}» rinominata in «{clean_name(name)}»"):
            old, new = self.store.rename_person(pid, name, self.reserved_names())
            if old != new:
                self.tags.rename(old, new)
        self.changed.emit()

    def merge(self, src: int, dst: int):
        a, b = self.store.person(src).label, self.store.person(dst).label
        with self._action(f"Persona «{a}» unita a «{b}»"):
            self.store.merge_persons(src, dst)
            self.tags.rename(a, b)
        self.changed.emit()

    def delete_person(self, pid: int):
        with self._action(f"Persona «{self._label(pid)}» eliminata"):
            self.tags.delete(self.store.delete_person(pid))
        self.changed.emit()

    def set_missing(self, keys: list[str]):
        self.missing = list(keys)
        self.changed.emit()

    def forget_missing(self):
        """Toglie i volti delle foto che non esistono più (si ricontrolla: possono essere tornate)."""
        self.store.forget([k for k in self.missing if not os.path.exists(k)])
        self.set_missing([])

    def clear_all(self):
        # un'analisi in corso riempirebbe di nuovo il database: prima la si ferma e la si aspetta
        if self.analysis:
            self.analysis.cancel()
            self.analysis.wait(60)
        for label in self.store.clear_all():
            self.tags.delete(label)
        self.set_missing([])

    def analyze_task(self, paths, auto: bool = True) -> Task | None:
        """Il task che analizza `paths` (da avviare con start()), o None se un'altra analisi è in corso.
        Con `auto` i volti che somigliano a persone note vengono associati da soli."""
        if self.analysis is not None:
            return None
        paths = list(paths)
        threshold = self.threshold if auto else None

        def work(task):
            engine = fc.FaceEngine()  # creato nel thread di lavoro
            return fc.analyze_paths(engine, self.store, paths, threshold,
                                    progress=lambda d, t: task.report("Riconoscimento dei volti", d, t),
                                    cancelled=task.is_cancelled)
        task = Task(work)
        self.analysis = task
        # collegati per primi: quando gli altri ricevono il risultato l'analisi risulta già finita
        for sig in (task.finished, task.failed, task.cancelled_sig):
            sig.connect(lambda *_, t=task: self._analysis_over(t))
        self.busy_changed.emit(True)
        return task

    def _analysis_over(self, task: Task):
        if self.analysis is task:
            self.analysis = None
            self.busy_changed.emit(False)

    def close(self):
        self.store.close()


def face_icon(store: fc.FaceStore, face_id: int | None, size: int = 120) -> QIcon:
    pm = QPixmap(store.crop_path(face_id)) if face_id else QPixmap()
    if pm.isNull():
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.darkGray)
    return QIcon(pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                           Qt.TransformationMode.SmoothTransformation).copy(0, 0, size, size))


def face_list(size: int = 120, checkable: bool = False) -> QListWidget:
    lw = QListWidget()
    lw.setObjectName("faceList")
    lw.setViewMode(QListView.ViewMode.IconMode)
    lw.setIconSize(QSize(size, size))
    lw.setGridSize(QSize(size + 26, size + (44 if not checkable else 30)))
    lw.setResizeMode(QListView.ResizeMode.Adjust)
    lw.setMovement(QListView.Movement.Static)
    lw.setUniformItemSizes(True)
    lw.setWordWrap(True)
    lw.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    return lw


def open_photo_of_face(store: fc.FaceStore, face_ids: list[int], current: int, provider, tags, parent):
    from ..core.library import Entry
    from ..core.media import media_date
    from .viewer import Viewer
    entries, idx = [], 0
    seen = set()
    for fid in face_ids:
        f = store.face(fid)
        if not f or f.key in seen or not os.path.exists(f.key):
            continue
        seen.add(f.key)
        if fid == current:
            idx = len(entries)
        path = real_path(f.key)  # la chiave non ha le maiuscole e gli accenti veri del nome
        entries.append(Entry(path, media_date(path), os.path.getmtime(path)))
    if entries:
        run_modal(Viewer(entries, idx, provider, parent, tags=tags))


def undo_button(fn) -> QPushButton:
    b = QPushButton("Annulla ultima azione")
    b.setShortcut(QKeySequence(QKeySequence.StandardKey.Undo))
    b.clicked.connect(fn)
    return b


def sync_undo_button(b: QPushButton, text: str):
    b.setEnabled(bool(text))
    b.setToolTip(f"Annulla: {text}" if text else "Nessuna azione da annullare")


class ChoosePersonDialog(QDialog):
    """Il nome esiste già: unire a una persona esistente o crearne una nuova (nome_1, nome_2…)."""

    def __init__(self, service: FaceService, name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Nome già presente")
        self.choice: int | None = None   # id persona con cui unire
        self.create_new = False
        store = service.store
        existing = store.persons_named(name)
        lay = QVBoxLayout(self)
        intro = QLabel(f"Esiste già {'una persona' if len(existing) == 1 else str(len(existing)) + ' persone'} "
                       f"chiamata «{name}». Vuoi unire questi volti oppure creare una nuova persona con lo "
                       f"stesso nome?")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        for p in existing:
            b = QPushButton(f"  Unisci a «{p.label}»  ·  {p.photos} foto")
            b.setIcon(face_icon(store, p.cover, 56))
            b.setIconSize(QSize(56, 56))
            b.setObjectName("choice")
            b.clicked.connect(lambda _=False, pid=p.id: self._pick(pid))
            lay.addWidget(b)
        new_b = QPushButton(f"  Crea una nuova persona «{store.next_label(name, service.reserved_names())}»")
        new_b.setObjectName("choice")
        new_b.clicked.connect(self._new)
        lay.addWidget(new_b)
        cancel = QPushButton("Annulla")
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
    """Assegna i volti a `name` chiedendo cosa fare se il nome esiste già."""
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


def name_completer(service: FaceService, parent) -> QCompleter:
    names = sorted({p.name for p in service.store.persons()}, key=str.casefold)
    c = QCompleter(QStringListModel(names, parent), parent)
    c.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    c.setFilterMode(Qt.MatchFlag.MatchContains)
    return c


class NameFacesDialog(QDialog):
    """Gruppo di volti sconosciuti: dare un nome o ignorare (si possono togliere quelli sbagliati)."""

    def __init__(self, service: FaceService, face_ids: list[int], provider, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Chi è?")
        self.resize(820, 600)
        self.service, self.provider = service, provider
        self.face_ids = face_ids
        store = service.store
        head = QLabel(f"<b>{len(face_ids)} volti</b> che sembrano della stessa persona. Togli la spunta a "
                      "quelli che non c'entrano, poi scrivi il nome oppure ignorali. Doppio clic per vedere la foto.")
        head.setWordWrap(True)
        self.list = face_list(110, checkable=True)
        for fid in face_ids:
            it = QListWidgetItem(face_icon(store, fid, 110), "")
            it.setData(Qt.ItemDataRole.UserRole, fid)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked)
            self.list.addItem(it)
        self.list.itemDoubleClicked.connect(
            lambda it: open_photo_of_face(store, self.face_ids, it.data(Qt.ItemDataRole.UserRole),
                                          provider, service.tags, self))
        self.name = QLineEdit()
        self.name.setPlaceholderText("Nome della persona")
        self.name.setCompleter(name_completer(service, self))
        self.name.returnPressed.connect(self._assign)
        assign = QPushButton("Assegna il nome")
        assign.setObjectName("primary")
        assign.clicked.connect(self._assign)
        ignore = QPushButton("Ignora questi volti")
        ignore.setToolTip("Non verranno più proposti (es. sconosciuti sullo sfondo)")
        ignore.clicked.connect(self._ignore)
        cancel = QPushButton("Chiudi")
        cancel.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(self.name, 1)
        row.addWidget(assign)
        bottom = QHBoxLayout()
        bottom.addWidget(ignore)
        bottom.addStretch(1)
        bottom.addWidget(cancel)
        lay = QVBoxLayout(self)
        lay.addWidget(head)
        lay.addWidget(self.list, 1)
        lay.addLayout(row)
        lay.addLayout(bottom)
        self.name.setFocus()

    def checked(self) -> list[int]:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.CheckState.Checked]

    def _assign(self):
        ids = self.checked()
        if not ids:
            QMessageBox.information(self, "Persone", "Nessun volto selezionato.")
            return
        if ask_and_assign(self.service, ids, self.name.text(), self):
            self.accept()

    def _ignore(self):
        ids = self.checked()
        if ids:
            self.service.ignore(ids)
            self.accept()


class PersonDialog(QDialog):
    """Una persona: i suoi volti, rinomina, unione, correzioni."""

    def __init__(self, service: FaceService, pid: int, provider, parent=None):
        super().__init__(parent)
        self.service, self.pid, self.provider = service, pid, provider
        self._merged_from: int | None = None  # la persona aperta prima di unirla a un'altra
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
        for text, fn in (("Rinomina…", self._rename), ("Unisci a…", self._merge), ("Elimina persona…", self._delete)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            top.addWidget(b)
        top.addStretch(1)
        self.undo_btn = undo_button(self._undo)
        top.addWidget(self.undo_btn)
        actions = QHBoxLayout()
        sel_t = QLabel("Volti selezionati:")
        sel_t.setObjectName("hint")
        actions.addWidget(sel_t)
        for text, fn, tip in (("Non è questa persona", self._unassign, "Il volto torna tra quelli da identificare"),
                              ("Sposta a…", self._move, "Assegna il volto a un'altra persona"),
                              ("Ignora", self._ignore, "Il volto non verrà più proposto"),
                              ("Usa come copertina", self._cover, "")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            actions.addWidget(b)
        actions.addStretch(1)
        close = QPushButton("Chiudi")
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
        self.sub.setText(f"{p.photos} foto · {p.faces} volti · etichetta «{p.label}»")
        self.list.clear()
        for f in self.service.store.faces_of(self.pid):
            it = QListWidgetItem(face_icon(self.service.store, f.id, 110), "")
            it.setData(Qt.ItemDataRole.UserRole, f.id)
            self.list.addItem(it)

    def _selected(self) -> list[int]:
        ids = [i.data(Qt.ItemDataRole.UserRole) for i in self.list.selectedItems()]
        if not ids:
            QMessageBox.information(self, "Persone", "Seleziona prima uno o più volti.")
        return ids

    def _pick_other(self, title: str) -> int | None:
        others = [p for p in self.service.store.persons() if p.id != self.pid]
        if not others:
            QMessageBox.information(self, "Persone", "Non ci sono altre persone.")
            return None
        labels = [f"{p.label}  ({p.photos} foto)" for p in others]
        choice, ok = QInputDialog.getItem(self, title, "Persona:", labels, 0, False)
        return others[labels.index(choice)].id if ok else None

    def _undo(self):
        self.service.undo()
        if self._merged_from is not None and self.service.store.person(self._merged_from):
            self.pid, self._merged_from = self._merged_from, None  # unione annullata: si torna alla persona di prima
        self.refresh()

    def _rename(self):
        p = self.service.store.person(self.pid)
        name, ok = QInputDialog.getText(self, "Rinomina", "Nuovo nome:", text=p.name)
        name = clean_name(name)
        if not ok or not name or name == p.name:
            return
        same = [q for q in self.service.store.persons_named(name) if q.id != self.pid]
        if same:
            dlg = ChoosePersonDialog(self.service, name, self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            if not dlg.create_new:
                self.service.merge(self.pid, dlg.choice)
                self._merged_from, self.pid = self.pid, dlg.choice
                self.refresh()
                return
        self.service.rename(self.pid, name)
        self.refresh()

    def _merge(self):
        dst = self._pick_other("Unisci a")
        if dst is not None:
            self.service.merge(self.pid, dst)
            self._merged_from, self.pid = self.pid, dst
            self.refresh()

    def _delete(self):
        p = self.service.store.person(self.pid)
        if QMessageBox.question(self, "Eliminare la persona?",
                                f"Eliminare «{p.label}»? I suoi {p.faces} volti tornano da identificare e "
                                f"l'etichetta viene tolta dalle foto.\nLe foto non vengono toccate.") \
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
            dst = self._pick_other("Sposta a")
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

        title = QLabel("Persone")
        title.setObjectName("pageTitle")
        self.stats = QLabel()
        self.stats.setObjectName("hint")
        self.analyze_btn = QPushButton("Analizza la libreria")
        self.analyze_btn.setObjectName("primary")
        self.analyze_btn.setToolTip("Cerca i volti nelle foto della Libreria (solo quelle nuove o modificate)")
        self.analyze_btn.clicked.connect(self.analyze_library)
        self.cancel_btn = QPushButton("Interrompi")
        self.cancel_btn.clicked.connect(lambda: self.task and self.task.cancel())
        self.cancel_btn.hide()
        self.progress = ProgressBar()
        self.progress.setFixedWidth(240)
        self.progress.hide()
        self.threshold = QComboBox()
        for name, value in fc.THRESHOLDS.items():
            self.threshold.addItem(f"Somiglianza: {name}", value)
        cur = service.threshold
        self.threshold.setCurrentIndex(min(range(self.threshold.count()),
                                           key=lambda i: abs(self.threshold.itemData(i) - cur)))
        self.threshold.setToolTip("Quanto devono somigliarsi due volti per essere considerati la stessa persona")
        self.threshold.currentIndexChanged.connect(self._on_threshold)
        clear = QPushButton("Cancella dati dei volti…")
        clear.setObjectName("danger")
        clear.setToolTip("Elimina volti, impronte e persone salvati da HPM (le foto non vengono toccate)")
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
        for i, text in enumerate(("Persone", "Da identificare")):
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
        self.stack = QStackedWidget()
        self.stack.addWidget(self.people)
        self.stack.addWidget(self.unknown)
        self.stack.addWidget(self._make_empty_state())
        self.tabs.idClicked.connect(lambda _i: self._sync_stack())

        self.missing = QLabel("I modelli per il riconoscimento dei volti non sono disponibili in questa installazione.")
        self.missing.setObjectName("warn")
        self.missing.setVisible(not service.available())
        privacy = QLabel("Tutto avviene sul tuo computer: nessuna foto o dato viene inviato in rete. "
                         "Doppio clic su una persona per vederne i volti, su un gruppo per dargli un nome.")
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
        # più modifiche ravvicinate (es. una cancellazione multipla) producono un solo aggiornamento
        self._refresh_timer = QTimer(self, singleShot=True, interval=REFRESH_DELAY_MS)
        self._refresh_timer.timeout.connect(self.refresh)
        service.changed.connect(self._refresh_timer.start)
        service.busy_changed.connect(self._on_busy)
        self._groups: list[list[int]] = []
        self._groups_key = None  # (archivio, soglia, impronta dei volti da identificare) dei gruppi mostrati
        self._fill_pos = 0       # quanti gruppi sono già nella lista «Da identificare»
        self._fill_timer = QTimer(self, singleShot=True, interval=0)
        self._fill_timer.timeout.connect(self._fill_unknown)
        self.refresh()

    def _make_gone_bar(self) -> QWidget:
        """Avviso con i volti di foto che non esistono più."""
        self.gone_bar = QWidget()
        self.gone_bar.setObjectName("changesBar")
        self.gone_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.gone_label = QLabel()
        self.gone_btn = QPushButton("Togli i loro volti…")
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
        self.gone_label.setText(("1 foto analizzata non è più nella libreria" if n == 1 else
                                 f"{n} foto analizzate non sono più nella libreria")
                                + f" · {faces} volt{'o' if faces == 1 else 'i'}")
        self.gone_bar.setVisible(faces > 0)

    def forget_missing(self):
        faces, named = self.service.store.count_faces(self.service.missing)
        n = len(self.service.missing)
        if QMessageBox.question(
                self, "Togliere i volti?",
                f"Togliere da Persone {'il volto' if faces == 1 else f'i {faces} volti'} di "
                f"{'una foto che non esiste' if n == 1 else f'{n} foto che non esistono'} più?"
                + (f"\nVolti con un nome: {named}." if named else "")
                + "\n\nSe pensi di rimettere le foto al loro posto, lasciali: li ritroverai con i nomi "
                "già dati. Le persone restano nell'elenco. L'operazione non si può annullare.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.service.forget_missing()
            self.refresh()
            self.status.emit("Volti delle foto mancanti tolti")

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
        self.empty_btn = QPushButton("Analizza la libreria")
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
            title, body = "Riconoscimento dei volti non disponibile", "Mancano i modelli in questa installazione."
        elif scanned == 0:
            title = "Nessuna foto analizzata"
            body = ("Analizza la libreria per trovare i volti nelle foto. Compaiono in «Da identificare»: "
                    "il nome che dai a ogni persona diventa un'etichetta delle sue foto.")
        elif tab == 0:
            title = "Nessuna persona ancora"
            body = "Apri «Da identificare» e dai un nome ai gruppi di volti trovati."
        else:
            title = "Nessun volto da identificare"
            body = "Tutti i volti trovati hanno un nome o sono stati ignorati."
        self.empty_title.setText(title)
        self.empty_body.setText(body)
        self.empty_body.setFixedHeight(self.empty_body.heightForWidth(self.empty_body.width()))
        self.empty_btn.setVisible(scanned == 0 and self.service.available())
        self.empty_btn.setEnabled(not self.service.is_busy())
        self.analyze_btn.setVisible(self.empty_btn.isHidden())  # un solo pulsante «Analizza» per volta
        self.stack.setCurrentIndex(2)

    def _on_threshold(self):
        name = next(n for n, v in fc.THRESHOLDS.items() if v == self.threshold.currentData())
        self.service.settings.setValue("faces/similarity", name)
        self.refresh()

    def refresh(self):
        self._refresh_timer.stop()
        store = self.service.store
        scanned, total, unknown = store.stats()
        persons = store.persons()
        self.stats.setText(f"{scanned} foto analizzate · {total} volti · {len(persons)} persone · "
                           f"{unknown} volti da identificare")
        self.people.clear()
        for p in persons:
            it = QListWidgetItem(face_icon(store, p.cover, 130), f"{p.label}\n{p.photos} foto")
            it.setData(Qt.ItemDataRole.UserRole, p.id)
            self.people.addItem(it)
        # i gruppi si ricalcolano solo se i volti da identificare (o la soglia) sono cambiati
        key = (id(store), self.service.threshold, store.unknown_signature())
        if key != self._groups_key:
            self._groups_key = key
            self._groups = store.unknown_groups(self.service.threshold)
            self.unknown.clear()
            self._fill_pos = 0
            self._fill_unknown()
        self.clear_btn.setEnabled(bool(scanned or total or persons) or self.service.is_busy())
        self.tab_btns[0].setText(f"Persone ({len(persons)})")
        self.tab_btns[1].setText(f"Da identificare ({len(self._groups)})")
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
        self.status.emit(f"Annullato: {text}" if text else "Non c'è più nessuna azione da annullare")

    def _fill_unknown(self):
        """Aggiunge i gruppi alla lista a blocchi: tutti raggiungibili, senza bloccare l'interfaccia."""
        store = self.service.store
        end = min(len(self._groups), self._fill_pos + FILL_BATCH)
        for i in range(self._fill_pos, end):
            g = self._groups[i]
            it = QListWidgetItem(face_icon(store, g[0], 130), f"{len(g)} volt{'o' if len(g) == 1 else 'i'}")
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

    def _on_busy(self, busy: bool):
        """Un'analisi alla volta: anche quella avviata da Organizza blocca «Analizza»."""
        self.analyze_btn.setEnabled(not busy and self.service.available())
        self.empty_btn.setEnabled(not busy)
        self.clear_btn.setEnabled(busy or any(self.service.store.stats()) or bool(self.service.store.persons()))
        if busy and self.task is None:
            self.status.emit("Riconoscimento dei volti in corso in Organizza…")

    def run_analysis(self, paths, on_done=None):
        if self.task:
            return
        task = self.service.analyze_task(paths, auto=False)  # qui i nomi li dà sempre l'utente
        if task is None:
            QMessageBox.information(self, "Persone", "È già in corso un'analisi dei volti (in Organizza). "
                                    "Aspetta che finisca, poi riprova.")
            return
        self.analyze_btn.setEnabled(False)
        self.cancel_btn.show()
        self.progress.show()
        self.progress.setRange(0, 0)

        def progress(_phase, d, t):
            self.progress.setRange(0, max(1, t))
            self.progress.setValue(d)
            self.status.emit(f"Riconoscimento dei volti… {d}/{t}")

        def finish(matched):
            self.task = None
            self.cancel_btn.hide()
            self.progress.hide()
            self.service.apply_matches(matched or [])
            n = self.service.store.stats()[2]
            self.status.emit(f"Analisi dei volti completata: {n} volt{'o' if n == 1 else 'i'} da identificare")
            if on_done:
                on_done()

        task.progress.connect(progress)
        task.finished.connect(finish)
        task.failed.connect(lambda msg: (finish([]), QMessageBox.critical(self, "Persone", msg)))
        task.always_finish = True  # interrotta: si tengono i risultati parziali
        self.task = task.start()
        self._sync_stack()

    def analyze_new(self, paths):
        """Solo le foto indicate (dall'avviso della Libreria): i volti compaiono in «Da identificare»."""
        self.tab_btns[1].setChecked(True)
        self._sync_stack()
        self.run_analysis(paths)

    def analyze_library(self):
        if not self.library.public:
            QMessageBox.information(self, "Persone", "Apri prima una cartella nella Libreria.")
            return
        # le foto private non vengono analizzate
        self.run_analysis([e.path for e in self.library.public])

    def clear_all(self):
        running = "\n\nL'analisi dei volti in corso verrà interrotta." if self.service.is_busy() else ""
        if QMessageBox.question(
                self, "Cancellare i dati dei volti?",
                "Verranno cancellati tutti i volti trovati, le loro impronte, le persone e le etichette "
                "delle persone sulle foto.\nLe foto non vengono toccate. L'operazione non si può annullare."
                + running) == QMessageBox.StandardButton.Yes:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                self.service.clear_all()
            finally:
                QApplication.restoreOverrideCursor()
            self.status.emit("Dati dei volti cancellati")
