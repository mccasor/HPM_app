"""Duplicates page: looks for identical or similar photos in a folder, without organizing anything."""
from __future__ import annotations

import os

from PySide6.QtCore import QSettings, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QGroupBox, QMessageBox

from ..i18n import tr, trn
from ..core import organizer
from .duplicates_dialog import DuplicatesDialog, human_size
from .organize_page import LibraryFolderField, sensitivity_labels
from .tags_ui import Tags
from .task_page import TaskPage
from .thumbnails import ThumbnailProvider


class DuplicatesPage(TaskPage):
    trashed = Signal(list)  # files moved to the trash

    def __init__(self, provider: ThumbnailProvider, settings: QSettings, tags: Tags, faces=None, parent=None):
        super().__init__(provider, settings, tags, faces, parent)
        self.source = LibraryFolderField(tr("Folder to check"))
        self.suggest_folder = self.source.suggest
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
        self._build(tr("Duplicate check"),
                    tr("Looks for identical or similar photos in a folder and lets you choose which to keep. The "
                       "others go to the trash; nothing else is moved or renamed."),
                    box, tr("Look for duplicates"))

    def options(self) -> organizer.Options:
        folder = self.source.text()
        return organizer.Options(
            source=folder, destination=folder,  # nothing is moved: there is no destination to skip or compare
            recursive=self.recursive.isChecked(),
            threshold=sensitivity_labels()[self.sensitivity.currentIndex()][1],
            trash_rejected=True,
            exclude=self._private(folder))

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
            self._forget(gone)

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
