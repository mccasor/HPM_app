"""Organize page: source, destination, names, duplicates and start."""
from __future__ import annotations

import os
from datetime import datetime

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QPushButton, QRadioButton, QScrollArea, QToolButton, QVBoxLayout,
                               QWidget)

from ..i18n import tr, trn
from ..core import duplicates, naming, organizer, undo_organize
from ..core.media import format_date
from .duplicates_dialog import DuplicatesDialog, human_size
from .tags_ui import TagPhotosDialog, Tags
from .tasks import Saver, Task
from .thumbnails import ThumbnailProvider
from .widgets import ProgressBar, photo_count, run_modal

def sensitivity_labels() -> list[tuple[str, int]]:
    return [
        (tr("Identical only"), duplicates.SENSITIVITY["identical"]),
        (tr("Very similar (recommended)"), duplicates.SENSITIVITY["very similar"]),
        (tr("Similar (light crops/edits too)"), duplicates.SENSITIVITY["similar"]),
    ]


def confirm_text(opts: organizer.Options, summary: organizer.Summary, rejected: list[str]) -> tuple[str, str]:
    """Question and details to show before touching the files."""
    n, folder = summary.photos + summary.videos, opts.destination
    text = trn(n, "1 file will be copied to:\n{folder}", "{n} files will be copied to:\n{folder}", folder=folder) \
        if opts.copy else \
        trn(n, "1 file will be moved to:\n{folder}", "{n} files will be moved to:\n{folder}", folder=folder)
    parts = [photo_count(summary.photos)] if summary.photos else []
    if summary.videos:
        parts.append(trn(summary.videos, "1 video", "{n} videos"))
    details = [" · ".join(parts + [human_size(summary.size)])]
    new = summary.new_folders
    if new:
        shown = ", ".join(new[:3])
        details.append(tr("New folders: {folders}", folders=shown) if len(new) <= 3 else
                       tr("New folders ({n}): {folders}…", n=len(new), folders=shown))
    if summary.needed and summary.free is not None:
        values = {"needed": human_size(summary.needed), "free": human_size(summary.free)}
        details.append(tr("Space needed: {needed} · free in the destination: {free}", **values)
                       if summary.enough_space else
                       tr("Warning: there isn't enough space in the destination. {needed} are needed, {free} are "
                          "free: some files would not be organized.", **values))
    if rejected:
        n, size = len(rejected), human_size(organizer.total_size(rejected))
        details.append(
            trn(n, "1 duplicate not kept ({size}) will be moved to the trash.",
                "{n} duplicates not kept ({size}) will be moved to the trash.", size=size) if opts.trash_rejected else
            trn(n, "1 duplicate not kept ({size}) will be left where it is.",
                "{n} duplicates not kept ({size}) will be left where they are.", size=size))
    return text, "\n\n".join(details)


def undo_text(rec: undo_organize.Record, check: undo_organize.Check) -> tuple[str, str]:
    """Question and details to show before undoing an organization."""
    n = check.files
    if rec.copy:
        details = [trn(n, "1 copy will be moved to the trash. The original stays where it is.",
                       "{n} copies will be moved to the trash. The originals stay where they are.")]
    else:
        details = [trn(n, "1 file will go back to where it was, with its previous name.",
                       "{n} files will go back to where they were, with their previous names.")]
    details.append(tr("The folders created are removed only if they are left empty."))
    if check.skipped:
        details.append(trn(len(check.skipped), "1 file will not be touched: you will find the reason in the report.",
                           "{n} files will not be touched: you will find the reasons in the report."))
    if rec.trashed:
        details.append(trn(rec.trashed, "1 duplicate moved to the trash doesn't come back by itself: if you want it, "
                                        "restore it from the trash.",
                           "{n} duplicates moved to the trash don't come back by themselves: if you want them, "
                           "restore them from the trash."))
    return tr("Undo the organization of {date}?", date=format_date(rec.date)), "\n\n".join(details)


def disclosure(text: str, target: QWidget) -> QToolButton:
    """“▸ text” link that shows or hides `target` (long explanations closed by default)."""
    b = QToolButton()
    b.setObjectName("disclosure")
    b.setCheckable(True)
    b.setCursor(Qt.CursorShape.PointingHandCursor)

    def sync(on: bool):
        b.setText(("▾  " if on else "▸  ") + text)
        target.setVisible(on)

    b.toggled.connect(sync)
    sync(False)
    return b


class FolderField(QWidget):
    changed = Signal(str)

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.title = title
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(tr("No folder"))
        self.edit.textChanged.connect(self.changed)
        b = QPushButton(tr("Browse…"))
        b.clicked.connect(self.browse)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.edit, 1)
        lay.addWidget(b)

    def browse(self):
        d = QFileDialog.getExistingDirectory(self, self.title, self.text() or os.path.expanduser("~"))
        if d:
            self.edit.setText(os.path.normpath(d))

    def text(self) -> str:
        return self.edit.text().strip()

    def setText(self, t: str):
        self.edit.setText(t)


class LibraryFolderField(FolderField):
    """Proposes the open library, unless the user has chosen another folder."""
    _suggested = ""  # put in the field by the app, not typed by the user

    def suggest(self, root: str):
        if root and self.text() in ("", self._suggested):
            self.setText(root)
            self._suggested = root


class OrganizePage(QWidget):
    status = Signal(str)
    organized = Signal(str, str)  # source and destination folders, when the work is done

    def __init__(self, provider: ThumbnailProvider, settings: QSettings, tags: Tags, faces=None, parent=None,
                 journal_path: str = ""):
        super().__init__(parent)
        self.provider = provider
        self.journal_path = journal_path  # record of the last organization
        self.tags = tags
        self.faces = faces
        self.settings = settings
        self.task: Task | None = None
        self.analysis: organizer.Analysis | None = None
        self.saver = Saver()

        # folders
        self.source = FolderField(tr("Folder with the photos to organize"))
        self.dest = FolderField(tr("Destination folder"))
        self.recursive = QCheckBox(tr("Include subfolders"))
        folders = QGroupBox(tr("1 · Folders"))
        fl = QFormLayout(folders)
        fl.addRow(tr("Take the photos from"), self.source)
        fl.addRow("", self.recursive)
        fl.addRow(tr("Save them in"), self.dest)

        # names
        self.folder_tpl = QComboBox()
        self.folder_tpl.setEditable(True)
        self.folder_tpl.addItems([naming.localize(t) for t in (
            "{year}/{month_name}", "{year}/{tag}", "{year}/{month_name}/{tag}",
            "{year}/{month}-{month_name}", "{year}/{month}", "{year}", "{year}-{month}", "")])
        self.name_tpl = QComboBox()
        self.name_tpl.setEditable(True)
        self.name_tpl.addItems([naming.localize(t) for t in (
            "{month_name}_{year}", "{year}-{month}-{day}_{hour}{minute}{second}",
            "{year}{month}{day}_{n}", "{name}", "{month_name}_{year}_{name}")])
        tokens = "  ".join(f"<code>{{{k}}}</code> {v}" for k, v in naming.tokens().items())
        help_l = QLabel(tr("Placeholders: {tokens}<br>If <code>{{n}}</code> is missing from the name, files with "
                           "the same name get _1, _2… An empty folder template saves everything in the "
                           "destination.", tokens=tokens))
        help_l.setWordWrap(True)
        help_l.setObjectName("hint")
        help_l.hide()
        help_toggle = disclosure(tr("Available placeholders"), help_l)
        self.preview = QLabel()
        self.preview.setObjectName("preview")
        self.preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        names = QGroupBox(tr("2 · Names of the new files"))
        names_l = QVBoxLayout(names)
        nl = QFormLayout()
        nl.addRow(tr("Subfolders"), self.folder_tpl)
        nl.addRow(tr("File name"), self.name_tpl)
        nl.addRow(tr("Example"), self.preview)
        names_l.addLayout(nl)
        names_l.addWidget(help_toggle)
        names_l.addWidget(help_l)

        # tags
        self.untagged = QLineEdit()
        self.untagged.setPlaceholderText(tr("Untagged"))
        self.tag_btn = QPushButton(tr("Tag the photos to organize…"))
        self.tag_btn.clicked.connect(self.tag_source)
        tag_hint = QLabel(tr("Use <code>{tag}</code> in the template (e.g. <code>{year}/{tag}</code>) to "
                             "organize by tag. A photo with several tags only goes in the folder of the <b>first "
                             "tag added</b> (no copies), but in the Library it appears under all its tags. Tags "
                             "are assigned here or in the Library."))
        tag_hint.setObjectName("hint")
        tag_hint.setWordWrap(True)
        tag_hint.hide()
        tag_toggle = disclosure(tr("How it works"), tag_hint)
        self.tags_box = QGroupBox(tr("Tags"))
        box_l = QVBoxLayout(self.tags_box)
        tl = QFormLayout()
        tl.addRow(tr("Untagged photos in"), self.untagged)
        btn_row = QHBoxLayout()
        btn_row.addWidget(self.tag_btn)
        btn_row.addStretch(1)
        tl.addRow("", btn_row)
        box_l.addLayout(tl)
        box_l.addWidget(tag_toggle)
        box_l.addWidget(tag_hint)

        # operation and duplicates
        self.move_rb = QRadioButton(tr("Move the files"))
        self.copy_rb = QRadioButton(tr("Copy the files (the originals stay)"))
        mode = QButtonGroup(self)
        mode.addButton(self.move_rb)
        mode.addButton(self.copy_rb)
        self.find_dups = QCheckBox(tr("Look for duplicate or similar photos and let me choose which to keep"))
        self.sensitivity = QComboBox()
        for text, _ in sensitivity_labels():
            self.sensitivity.addItem(text)
        self.compare_dest = QCheckBox(tr("Also compare with the photos already in the destination"))
        self.find_faces = QCheckBox(tr("Recognize faces: known people become tags, new ones appear in People, to "
                                       "be identified"))
        self.find_faces.setEnabled(bool(faces and faces.available()))
        self.rejected_action = QComboBox()
        self.rejected_action.addItems([tr("Leave them where they are (they are not touched)"), tr("Move them to the trash")])
        actions = QGroupBox(tr("3 · Operation and duplicates"))
        al = QFormLayout(actions)
        row = QHBoxLayout()
        row.addWidget(self.move_rb)
        row.addWidget(self.copy_rb)
        row.addStretch(1)
        al.addRow(tr("Operation"), row)
        al.addRow("", self.find_faces)
        al.addRow("", self.find_dups)
        al.addRow(tr("Similarity"), self.sensitivity)
        al.addRow("", self.compare_dest)
        al.addRow(tr("Files not kept"), self.rejected_action)

        # start
        self.go = QPushButton(tr("Analyze and organize"))
        self.go.setObjectName("primary")
        self.go.setMinimumWidth(220)
        self.go.clicked.connect(self.start)
        self.cancel_btn = QPushButton(tr("Cancel"))
        self.cancel_btn.clicked.connect(self.cancel)
        self.cancel_btn.hide()
        self.undo_btn = QPushButton(tr("Undo the last organization…"))
        self.undo_btn.clicked.connect(self.undo_last)
        self.progress = ProgressBar()
        self.progress.hide()
        self.phase = QLabel()
        self.phase.setObjectName("hint")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText(tr("The report of the operations will appear here."))
        self.log.setMinimumHeight(140)
        run_row = QHBoxLayout()
        run_row.setSpacing(8)
        run_row.addWidget(self.go)
        run_row.addWidget(self.cancel_btn)
        run_row.addWidget(self.progress, 3)
        run_row.addStretch(1)
        run_row.addWidget(self.undo_btn)

        title = QLabel(tr("Organize the photos"))
        title.setObjectName("pageTitle")
        sub = QLabel(tr("Finds the shooting date (EXIF, video metadata, file name or file date), creates the "
                        "folders and renames the files without ever overwriting anything."))
        sub.setObjectName("hint")
        sub.setWordWrap(True)

        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(24, 18, 24, 18)
        il.setSpacing(14)
        il.addWidget(title)
        il.addWidget(sub)
        for w in (folders, names, self.tags_box, actions):
            il.addWidget(w)
        il.addWidget(self.log, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)

        # bar at the bottom, always visible: summary, start and progress
        self.summary = QLabel()
        self.summary.setObjectName("hint")
        run_bar = QWidget()
        run_bar.setObjectName("runBar")
        run_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        rb = QVBoxLayout(run_bar)
        rb.setContentsMargins(24, 10, 24, 10)
        rb.setSpacing(6)
        rb.addWidget(self.summary)
        rb.addLayout(run_row)
        rb.addWidget(self.phase)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(scroll, 1)
        lay.addWidget(run_bar)

        self._load_settings()
        for sig in (self.folder_tpl.currentTextChanged, self.name_tpl.currentTextChanged):
            sig.connect(self._update_preview)
        self.find_dups.toggled.connect(self._sync_enabled)
        for sig in (self.source.changed, self.dest.changed, self.move_rb.toggled, self.find_dups.toggled,
                    self.find_faces.toggled, self.recursive.toggled):
            sig.connect(self._update_summary)
        self._sync_enabled()
        self._update_preview()
        self._update_summary()
        self._sync_undo()

    # ------------------------------------------------------------------
    def _load_settings(self):
        s = self.settings
        self.source.setText(s.value("org/source", ""))
        self.dest.setText(s.value("org/dest", ""))
        self.recursive.setChecked(s.value("org/recursive", True, type=bool))
        # shown in the current language, whatever the one they were saved in
        self.folder_tpl.setCurrentText(naming.localize(s.value("org/folder_tpl", naming.DEFAULT_FOLDER_TEMPLATE)))
        self.name_tpl.setCurrentText(naming.localize(s.value("org/name_tpl", naming.DEFAULT_NAME_TEMPLATE)))
        (self.copy_rb if s.value("org/copy", False, type=bool) else self.move_rb).setChecked(True)
        self.find_dups.setChecked(s.value("org/find_dups", True, type=bool))
        self.sensitivity.setCurrentIndex(int(s.value("org/sensitivity", 1)))
        self.compare_dest.setChecked(s.value("org/compare_dest", True, type=bool))
        self.rejected_action.setCurrentIndex(int(s.value("org/rejected", 0)))
        untagged = s.value("org/untagged", "")
        # the default name, in either language, follows the language of the interface
        self.untagged.setText(tr("Untagged") if untagged in ("", "Untagged", "Senza etichetta") else untagged)
        self.find_faces.setChecked(s.value("org/faces", False, type=bool) and self.find_faces.isEnabled())

    def _save_settings(self):
        s = self.settings
        s.setValue("org/source", self.source.text())
        s.setValue("org/dest", self.dest.text())
        s.setValue("org/recursive", self.recursive.isChecked())
        s.setValue("org/folder_tpl", self.folder_tpl.currentText())
        s.setValue("org/name_tpl", self.name_tpl.currentText())
        s.setValue("org/copy", self.copy_rb.isChecked())
        s.setValue("org/find_dups", self.find_dups.isChecked())
        s.setValue("org/sensitivity", self.sensitivity.currentIndex())
        s.setValue("org/compare_dest", self.compare_dest.isChecked())
        s.setValue("org/rejected", self.rejected_action.currentIndex())
        s.setValue("org/untagged", self.untagged.text())
        s.setValue("org/faces", self.find_faces.isChecked())

    def _sync_enabled(self):
        on = self.find_dups.isChecked()
        for w in (self.sensitivity, self.compare_dest, self.rejected_action):
            w.setEnabled(on)

    def _update_summary(self):
        src, dst = self.source.text(), self.dest.text()
        if not src or not dst:
            self.summary.setText(tr("To start, choose the source folder in section 1.") if not src else
                                 tr("To start, choose the destination folder in section 1."))
            return
        dups, find_faces = self.find_dups.isChecked(), self.find_faces.isChecked()
        extra = tr(", looks for duplicates and recognizes faces") if dups and find_faces else \
            tr(", looks for duplicates") if dups else tr(", recognizes faces") if find_faces else ""
        names = {
            "source": os.path.basename(src) or src,
            "sub": tr(" (with subfolders)") if self.recursive.isChecked() else "",
            "dest": os.path.basename(dst) or dst,
            "extra": extra,
        }
        self.summary.setText(
            tr("Copies the photos from “{source}”{sub} to “{dest}”{extra}. "
               "It asks for confirmation before touching the files.", **names) if self.copy_rb.isChecked() else
            tr("Moves the photos from “{source}”{sub} to “{dest}”{extra}. "
               "It asks for confirmation before touching the files.", **names))

    def _uses_tag(self) -> bool:
        return naming.uses_tag(self.folder_tpl.currentText(), self.name_tpl.currentText())

    def _update_preview(self):
        dt = datetime(2024, 3, 9, 14, 5, 59)
        ftpl, ntpl = self.folder_tpl.currentText(), self.name_tpl.currentText()
        uses_tag = naming.uses_tag(ftpl, ntpl)
        self.untagged.setEnabled(uses_tag)
        try:
            if ftpl.strip():
                naming.validate(ftpl, allow_slash=True)
            naming.validate(ntpl, allow_slash=False)
        except naming.TemplateError as e:
            self.preview.setText(f"<span style='color:#ff8a80'>{e}</span>")
            return False
        tag = tr("Sea")
        folder = naming.folder_for(ftpl, dt, "IMG_4821.HEIC", tag)
        first = naming.file_name(ntpl, dt, "IMG_4821.HEIC", 1 if naming.uses_counter(ntpl) else None, tag)
        second = naming.file_name(ntpl, dt, "IMG_4822.HEIC", 2 if naming.uses_counter(ntpl) else 1, tag)
        prefix = f"{folder}/" if folder else ""
        extra = tr(" &nbsp;(with the tag “Sea”)") if uses_tag else ""
        self.preview.setText(tr("<b>{prefix}{first}</b> &nbsp;·&nbsp; then {prefix}{second}{extra}",
                                prefix=prefix, first=first, second=second, extra=extra))
        return True

    def options(self) -> organizer.Options:
        return organizer.Options(
            source=self.source.text(),
            destination=self.dest.text(),
            folder_template=self.folder_tpl.currentText(),
            name_template=self.name_tpl.currentText(),
            recursive=self.recursive.isChecked(),
            copy=self.copy_rb.isChecked(),
            find_duplicates=self.find_dups.isChecked(),
            threshold=sensitivity_labels()[self.sensitivity.currentIndex()][1],
            compare_destination=self.compare_dest.isChecked(),
            trash_rejected=self.rejected_action.currentIndex() == 1,
            tag_lookup=self.tags.tags_of,
            untagged_folder=self.untagged.text().strip() or tr("Untagged"),
            exclude=self._private_dirs(),
        )

    def _private_dirs(self) -> tuple[str, ...]:
        """The library's “private” folder must not be reorganized nor shown among the duplicates."""
        from ..core.private import private_dir
        root = self.settings.value("library_root", "")
        return (private_dir(root),) if root else ()

    # --- flow ----------------------------------------------------------------
    def _busy(self, on: bool):
        # while a job is running another can't be started: Cancel must reach the running one
        self.go.setEnabled(not on)
        self.tag_btn.setEnabled(not on)
        self.cancel_btn.setVisible(on)
        self.progress.setVisible(on)
        self._sync_undo(busy=on)
        if on:
            self.progress.setRange(0, 0)

    def _on_progress(self, phase, done, total):
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        self.phase.setText(f"{phase}… {done}/{total}{self.task.time_left(this_step=True)}")

    def cancel(self):
        if self.task:
            self.task.cancel()
            self.phase.setText(tr("Cancelling…"))

    def start(self):
        opts = self.options()
        if not os.path.isdir(opts.source):
            QMessageBox.warning(self, "Home Photo Manager", tr("Choose a valid source folder."))
            return
        if not opts.destination:
            QMessageBox.warning(self, "Home Photo Manager", tr("Choose the destination folder."))
            return
        if not self._update_preview():
            QMessageBox.warning(self, "Home Photo Manager", tr("Fix the name template."))
            return
        self._save_settings()
        self.log.clear()
        self._busy(True)
        self.phase.setText(tr("Analyzing…"))
        self.task = Task(lambda task: organizer.analyze(opts, task.report, task.is_cancelled))
        self.task.progress.connect(self._on_progress)
        self.task.finished.connect(lambda an: self._analyzed(opts, an))
        self.task.failed.connect(self._failed)
        self.task.cancelled_sig.connect(self._cancelled)
        self.task.start()

    def _failed(self, msg: str):
        self._busy(False)
        self.phase.setText("")
        QMessageBox.critical(self, "Home Photo Manager", tr("An error occurred:\n{error}", error=msg))

    def _cancelled(self):
        self._busy(False)
        self.phase.setText(tr("Operation cancelled."))

    def _analyzed(self, opts: organizer.Options, an: organizer.Analysis):
        self._busy(False)
        if not an.items:
            self.phase.setText(tr("No photos or videos found in the source folder."))
            return
        rejected: list[str] = []
        if an.groups:
            self.phase.setText(tr("Groups of duplicates found: {n}. Choose what to keep.", n=len(an.groups)))
            dlg = DuplicatesDialog(an.groups, self.provider, self.window())
            ok = dlg.exec() == DuplicatesDialog.DialogCode.Accepted
            rejected = dlg.rejected_paths() if ok else []
            dlg.deleteLater()
            if not ok:
                self.phase.setText(tr("Operation cancelled."))
                return
        rejected_set = set(rejected)
        to_import = [it for it in an.items if it.path not in rejected_set]
        face_task = self.faces.analyze_task([it.path for it in to_import]) \
            if self.find_faces.isChecked() and self.faces else None
        if self.find_faces.isChecked() and self.faces and face_task is None:
            box = QMessageBox(QMessageBox.Icon.Warning, "Home Photo Manager",
                              tr("A face analysis is running in People."), parent=self.window())
            box.setInformativeText(tr("You can continue without recognizing faces in this operation, or cancel "
                                      "and try again when the analysis has finished."))
            go = box.addButton(tr("Continue without faces"), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is not go:
                self.phase.setText(tr("Operation cancelled."))
                return
        if face_task is not None:
            # faces first: recognized people become tags that {tag} can use
            self._busy(True)
            self.phase.setText(tr("Recognizing faces…"))
            self.task = face_task
            self.task.always_finish = True
            self.task.progress.connect(self._on_progress)
            self.task.finished.connect(lambda matched, t=self.task: self._faces_done(t, matched, opts, to_import,
                                                                                    rejected, an.groups))
            self.task.failed.connect(self._failed)
            self.task.start()
            return
        self._continue(opts, to_import, rejected, an.groups)

    def _faces_done(self, task, matched, opts, to_import, rejected, groups):
        self._busy(False)
        self.faces.apply_matches(matched)   # the faces already recognized stay, even if cancelled
        if task.is_cancelled():
            self._cancelled()
            return
        self._continue(opts, to_import, rejected, groups)

    def _continue(self, opts: organizer.Options, to_import, rejected: list[str], groups):
        # after “Tag them now” it asks again: whoever closes the dialog can still cancel
        while self._uses_tag():
            untagged = sum(1 for it in to_import if not self.tags.tags_of(it.path))
            if not untagged:
                break
            box = QMessageBox(QMessageBox.Icon.Question, tr("Untagged photos"),
                              tr("{untagged} photos out of {total} have no tags and will end up in “{folder}”.\n"
                                 "Do you want to tag them now?",
                                 untagged=untagged, total=len(to_import), folder=opts.untagged_folder), parent=self)
            now = box.addButton(tr("Tag them now"), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(tr("Continue as is"), QMessageBox.ButtonRole.DestructiveRole)
            cancel = box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is cancel:
                self.phase.setText(tr("Operation cancelled."))
                return
            if box.clickedButton() is not now:
                break
            self._tag_items(to_import)
        opts.reserved = frozenset(self.tags.known_keys() | (self.faces.store.known_keys() if self.faces else set()))
        try:
            assignments = organizer.plan(opts, to_import)
        except naming.TemplateError as e:
            QMessageBox.warning(self, "Home Photo Manager", str(e))
            return

        if not self._confirm(opts, assignments, rejected):
            self.phase.setText(tr("Operation cancelled."))
            return

        self._busy(True)
        self.task = Task(lambda task: organizer.execute(opts, assignments, rejected, task.report,
                                                        task.is_cancelled, self.journal_path, groups))
        self.task.always_finish = True  # if interrupted, still shows what was done
        self.saver.expect(self.task, lambda res: self._update_tags_after(opts, res, groups))
        self.task.progress.connect(self._on_progress)
        self.task.finished.connect(lambda res: self._done(opts, res))
        self.task.failed.connect(self._failed)
        self.task.cancelled_sig.connect(self._cancelled)
        self.task.start()

    def _confirm(self, opts: organizer.Options, assignments, rejected: list[str]) -> bool:
        summary = organizer.summarize(opts, assignments)
        text, details = confirm_text(opts, summary, rejected)
        yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
        box = QMessageBox(QMessageBox.Icon.Question if summary.enough_space else QMessageBox.Icon.Warning,
                          tr("Do you confirm?"), text, yes | no, self.window())
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setInformativeText(details)
        box.setDefaultButton(yes if summary.enough_space else no)
        return box.exec() == yes

    def _tag_items(self, items):
        from ..core.library import Entry
        entries = []
        for it in sorted(items, key=lambda i: i.date, reverse=True):
            try:
                entries.append(Entry(it.path, it.date, os.path.getmtime(it.path)))
            except OSError:
                pass
        run_modal(TagPhotosDialog(self.tags, self.provider, entries, tr("Tag the photos to organize"), self.window()))

    def tag_source(self):
        src = self.source.text()
        if not os.path.isdir(src):
            QMessageBox.warning(self, "Home Photo Manager", tr("First choose the source folder."))
            return
        recursive = self.recursive.isChecked()
        exclude = self._private_dirs()

        def work(task):
            return organizer.scan(src, recursive, False, None, task.report, task.is_cancelled,
                                  tr("Reading the photos"), tuple(exclude))

        self._busy(True)
        self.task = Task(work)
        self.task.progress.connect(self._on_progress)
        self.task.finished.connect(lambda items: (self._busy(False), self.phase.setText(""),
                                                  self._tag_items(items)))
        self.task.failed.connect(self._failed)
        self.task.cancelled_sig.connect(self._cancelled)
        self.task.start()

    def _update_tags_after(self, opts: organizer.Options, res: organizer.Result, groups=()):
        """The tags (all of them, not only the one used for the folder) follow the files."""
        pairs = [(a.item.path, a.target) for a in res.done]
        trashed = {p for p in res.rejected if not os.path.exists(p)} if opts.trash_rejected else set()
        if trashed:  # first the photos kept get the tags of their discarded duplicates, then they are followed
            left = organizer.heirs(groups, res.rejected, trashed, [s for s, _ in pairs])
            self.tags.copy_tags([(p, k) for p, kept in left for k in kept])
            self.tags.replace_in_albums([(p, kept[0]) for p, kept in left])
        if pairs:
            self.tags.copy_tags(pairs)
        gone = {src for src, _ in pairs if not os.path.exists(src)}
        self.tags.replace_in_albums([(s, t) for s, t in pairs if s in gone])  # copies don't enter the albums
        if self.faces:  # faces follow the files too
            self.faces.store.move_keys([(s, t) for s, t in pairs if s in gone])
            self.faces.store.copy_keys([(s, t) for s, t in pairs if s not in gone])
            self.faces.store.redated([t for _, t in pairs])
        if trashed:
            gone |= trashed
            if self.faces:
                self.faces.store.forget(trashed)
        if gone:
            self.tags.forget(gone)
        if self.faces:
            self.faces.changed.emit()

    def _done(self, opts: organizer.Options, res: organizer.Result):
        self._busy(False)
        self.saver.save(res)
        lines = [f"{os.path.basename(a.item.path)}  →  {os.path.relpath(a.target, opts.destination)}"
                 for a in res.done]
        if res.rejected:
            lines.append("")
            lines.append(tr("Duplicates in the trash:") if opts.trash_rejected else tr("Duplicates not touched:"))
            lines += [f"  {p}" for p in res.rejected]
        if res.errors:
            lines.append("")
            lines.append(tr("Errors:"))
            lines += [f"  {p}: {e}" for p, e in res.errors]
        self.log.setPlainText("\n".join(lines))
        summary = trn(len(res.done), "Done: 1 file organized", "Done: {n} files organized")
        if res.errors:
            summary += ", " + trn(len(res.errors), "1 error", "{n} errors")
        self.phase.setText(summary + ".")
        self.status.emit(summary)
        self.organized.emit(opts.source, opts.destination)

    # --- undoing the last organization -----------------------------------------
    def _sync_undo(self, busy: bool = False):
        self.undo_btn.setVisible(not busy and bool(self.journal_path) and os.path.exists(self.journal_path))

    def undo_last(self):
        rec = undo_organize.load(self.journal_path)
        if rec is None:
            self._nothing_to_undo()
            return
        self._busy(True)
        self.phase.setText(tr("Checking the files…"))
        self.task = Task(lambda task: undo_organize.check(rec, task.is_cancelled))
        self.task.finished.connect(lambda check: self._undo_checked(rec, check))
        self.task.failed.connect(self._failed)
        self.task.cancelled_sig.connect(self._cancelled)
        self.task.start()

    def _nothing_to_undo(self):
        undo_organize.discard(self.journal_path)
        self._sync_undo()
        self.phase.setText(tr("There is nothing left to undo."))

    def _undo_checked(self, rec: undo_organize.Record, check: undo_organize.Check):
        self._busy(False)
        self.phase.setText("")
        if not check.ready:
            if check.skipped:
                self._show_not_undone([], check.skipped)
                QMessageBox.information(self.window(), "Home Photo Manager",
                                        tr("No file can be put back. You will find the reasons in the report."))
            if not check.retry:
                self._nothing_to_undo()
            return
        text, details = undo_text(rec, check)
        box = QMessageBox(QMessageBox.Icon.Question, tr("Do you confirm?"), text, parent=self.window())
        box.setInformativeText(details)
        # not “Cancel”: in Italian it would be the same word as “Undo”
        go = box.addButton(tr("Put it back as it was"), QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(tr("Leave it as it is"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is not go:
            return
        self._busy(True)
        self.task = Task(lambda task: undo_organize.undo(self.journal_path, rec, task.report, task.is_cancelled))
        self.task.always_finish = True  # if interrupted, still shows what was put back
        self.saver.expect(self.task, lambda res: self._save_undone(rec, res))
        self.task.progress.connect(self._on_progress)
        self.task.finished.connect(lambda res: self._undone(rec, res))
        self.task.failed.connect(self._failed)
        self.task.start()

    def _save_undone(self, rec: undo_organize.Record, res: undo_organize.Undone):
        # tags and faces follow the files, with the changes made after the organization
        self.tags.move_tags(res.pairs)
        if self.faces:
            store = self.faces.store
            # the original of a copy has faces of its own: those with more names given win
            keep = {dst for dst, src in res.pairs
                    if rec.copy and store.count_faces([src])[1] > store.count_faces([dst])[1]}
            store.forget(keep)
            store.move_keys([(dst, src) for dst, src in res.pairs if dst not in keep])
            store.redated([src for _, src in res.pairs])
            self.faces.changed.emit()

    def _undone(self, rec: undo_organize.Record, res: undo_organize.Undone):
        self._busy(False)
        self.saver.save(res)
        n = len(res.pairs)
        summary = trn(n, "Undone: 1 copy moved to the trash", "Undone: {n} copies moved to the trash") if rec.copy \
            else trn(n, "Undone: 1 file put back", "Undone: {n} files put back")
        if res.skipped:
            summary += ", " + trn(len(res.skipped), "1 not touched", "{n} not touched")
        self._show_not_undone([] if rec.copy else
                              [f"{os.path.basename(dst)}  →  {src}" for dst, src in res.pairs], res.skipped)
        self.phase.setText(summary + ".")
        self.status.emit(summary)
        self.organized.emit(rec.destination, rec.source)

    def _show_not_undone(self, lines: list[str], skipped: list[tuple[str, str]]):
        if skipped:
            lines = lines + ([""] if lines else []) + [tr("Not touched:")] + [f"  {p}: {why}" for p, why in skipped]
        self.log.setPlainText("\n".join(lines))
