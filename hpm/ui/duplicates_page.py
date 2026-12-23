"""Duplicates page: looks for identical or similar photos in a folder, without organizing anything."""
from __future__ import annotations

import os

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from ..i18n import tr, trn
from ..core import organizer
from ..core.fsutil import inside
from ..core.private import private_dir
from .duplicates_dialog import DuplicatesDialog, human_size
from .organize_page import FolderField, sensitivity_labels
from .tags_ui import Tags
from .tasks import Saver, Task
from .thumbnails import ThumbnailProvider
from .widgets import ProgressBar


class DuplicatesPage(QWidget):
    status = Signal(str)
    trashed = Signal(list)  # files moved to the trash

    def __init__(self, provider: ThumbnailProvider, settings: QSettings, tags: Tags, faces=None, parent=None):
        super().__init__(parent)
        self.provider = provider
        self.settings = settings
        self.tags = tags
        self.faces = faces
        self.task: Task | None = None
        self.saver = Saver()
        self._suggested = ""  # library folder put in the field by the app, not typed by the user

        title = QLabel(tr("Duplicate check"))
        title.setObjectName("pageTitle")
        sub = QLabel(tr("Looks for identical or similar photos in a folder and lets you choose which to keep. The "
                        "others go to the trash; nothing else is moved or renamed."))
        sub.setObjectName("hint")
        sub.setWordWrap(True)

        self.source = FolderField(tr("Folder to check"))
        self.recursive = QCheckBox(tr("Include subfolders"))
        self.recursive.setChecked(settings.value("dup/recursive", True, type=bool))
        self.sensitivity = QComboBox()
        for text, _ in sensitivity_labels():
            self.sensitivity.addItem(text)
        self.sensitivity.setCurrentIndex(int(settings.value("dup/sensitivity", 1)))
        box = QGroupBox(tr("Where to look"))
        form = QFormLayout(box)
        form.addRow(tr("Folder to check"), self.source)
        form.addRow("", self.recursive)
        form.addRow(tr("Similarity"), self.sensitivity)

        self.go = QPushButton(tr("Look for duplicates"))
        self.go.setObjectName("primary")
        self.go.setMinimumWidth(220)
        self.go.clicked.connect(self.start)
        self.cancel_btn = QPushButton(tr("Cancel"))
        self.cancel_btn.clicked.connect(self.cancel)
        self.cancel_btn.hide()
        self.progress = ProgressBar()
        self.progress.hide()
        self.phase = QLabel()
        self.phase.setObjectName("hint")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText(tr("The report of the operations will appear here."))

        top = QVBoxLayout()
        top.setContentsMargins(24, 18, 24, 18)
        top.setSpacing(14)
        top.addWidget(title)
        top.addWidget(sub)
        top.addWidget(box)
        top.addWidget(self.log, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.go)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.progress, 3)
        row.addStretch(1)
        run_bar = QWidget()
        run_bar.setObjectName("runBar")
        run_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        rb = QVBoxLayout(run_bar)
        rb.setContentsMargins(24, 10, 24, 10)
        rb.setSpacing(6)
        rb.addLayout(row)
        rb.addWidget(self.phase)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(top, 1)
        lay.addWidget(run_bar)

    def suggest_folder(self, root: str):
        """Proposes the open library, unless the user has chosen another folder."""
        if root and self.source.text() in ("", self._suggested):
            self.source.setText(root)
            self._suggested = root

    # --- flow ----------------------------------------------------------------
    def _busy(self, on: bool):
        self.go.setEnabled(not on)
        self.cancel_btn.setVisible(on)
        self.progress.setVisible(on)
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

    def _run(self, work, on_done, always_finish: bool = False):
        self._busy(True)
        self.task = Task(work)
        self.task.always_finish = always_finish
        self.task.progress.connect(self._on_progress)
        self.task.finished.connect(on_done)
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

    def options(self) -> organizer.Options:
        folder = self.source.text()
        root = self.settings.value("library_root", "")
        private = private_dir(root) if root else ""
        return organizer.Options(
            source=folder, destination=folder,  # nothing is moved: there is no destination to skip or compare
            recursive=self.recursive.isChecked(),
            threshold=sensitivity_labels()[self.sensitivity.currentIndex()][1],
            trash_rejected=True,
            # private photos are not shown, unless that is the folder chosen
            exclude=(private,) if private and not inside(folder, private) else ())

    def start(self):
        if not os.path.isdir(self.source.text()):
            QMessageBox.warning(self, "Home Photo Manager", tr("Choose a valid folder to check."))
            return
        self.settings.setValue("dup/recursive", self.recursive.isChecked())
        self.settings.setValue("dup/sensitivity", self.sensitivity.currentIndex())
        opts = self.options()
        self.log.clear()
        self.phase.setText(tr("Analyzing…"))
        self._run(lambda task: organizer.analyze(opts, task.report, task.is_cancelled), self._analyzed)

    def _analyzed(self, an: organizer.Analysis):
        self._busy(False)
        if not an.items:
            self.phase.setText(tr("No photos or videos found in this folder."))
            return
        if not an.groups:
            self.phase.setText(trn(len(an.items), "No duplicates found (1 file checked).",
                                   "No duplicates found ({n} files checked)."))
            return
        self.phase.setText(tr("Groups of duplicates found: {n}. Choose what to keep.", n=len(an.groups)))
        dlg = DuplicatesDialog(an.groups, self.provider, self.window(), show_space=True)
        ok = dlg.exec() == DuplicatesDialog.DialogCode.Accepted
        rejected = dlg.rejected_paths() if ok else []
        dlg.deleteLater()
        if not ok:
            self.phase.setText(tr("Operation cancelled."))
        elif not rejected:
            self.phase.setText(tr("You kept all the photos: nothing was moved to the trash."))
        elif not self._confirm(an.groups, set(rejected)):
            self.phase.setText(tr("Operation cancelled."))
        else:
            # if interrupted, still shows what was done
            self._run(lambda task: organizer.trash_duplicates(an.groups, rejected, task.report, task.is_cancelled),
                      self._done, always_finish=True)
            self.saver.expect(self.task, lambda res: self._save(an.groups, rejected, res))

    def _confirm(self, groups, rejected: set[str]) -> bool:
        n = len(rejected)
        size = human_size(sum(m.size for g in groups for m in g if m.path in rejected))
        box = QMessageBox(QMessageBox.Icon.Question, tr("Move to the trash?"),
                          trn(n, "Move 1 duplicate ({size}) to the trash?",
                              "Move {n} duplicates ({size}) to the trash?", size=size), parent=self.window())
        box.setInformativeText(tr("You can get them back from the system trash. Their tags are added to the photos "
                                  "you keep in the same group."))
        ok = box.addButton(tr("Move to the trash"), QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(ok)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is ok

    def _save(self, groups, rejected: list[str], res: organizer.Result):
        gone = set(res.rejected)
        if gone:
            # the tags of a discarded copy are not lost: the photos kept in its group get them, and the first
            # one takes its place in the albums
            left = organizer.heirs(groups, rejected, gone)
            self.tags.copy_tags([(p, k) for p, kept in left for k in kept])
            self.tags.replace_in_albums([(p, kept[0]) for p, kept in left])
            self.tags.forget(gone)
            if self.faces:
                self.faces.store.forget(gone)
                self.faces.changed.emit()

    def _done(self, res: organizer.Result):
        self._busy(False)
        self.saver.save(res)
        gone = set(res.rejected)
        lines = []
        if res.rejected:
            lines += [tr("Duplicates in the trash:")] + [f"  {p}" for p in res.rejected]
        if res.errors:
            lines += ([""] if lines else []) + [tr("Errors:")] + [f"  {p}: {e}" for p, e in res.errors]
        self.log.setPlainText("\n".join(lines))
        summary = trn(len(gone), "Done: 1 duplicate moved to the trash", "Done: {n} duplicates moved to the trash")
        if res.errors:
            summary += ", " + trn(len(res.errors), "1 error", "{n} errors")
        self.phase.setText(summary + ".")
        self.status.emit(summary)
        if gone:
            self.trashed.emit(res.rejected)
