"""To discard page: suggests blurry photos and screenshots. Nothing is selected or deleted by itself."""
from __future__ import annotations

import os

from PySide6.QtCore import QSettings, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QGroupBox, QMessageBox, QPushButton

from ..i18n import tr, trn
from ..core import discard, organizer
from ..core.tags import FAVORITE, KEPT, fingerprint
from .duplicates_dialog import human_size
from .organize_page import LibraryFolderField
from .pick_dialog import PickDialog
from .tags_ui import Tags
from .task_page import TaskPage
from .thumbnails import ThumbnailProvider
from .widgets import run_modal


def threshold_labels() -> list[tuple[str, float]]:
    return [
        (tr("Only the very blurry ones"), discard.THRESHOLDS["very blurry"]),
        (tr("Blurry (recommended)"), discard.THRESHOLDS["blurry"]),
        (tr("Slightly blurry too"), discard.THRESHOLDS["slightly blurry"]),
    ]


class DiscardDialog(PickDialog):
    def __init__(self, found: discard.Found, tags: Tags, provider: ThumbnailProvider, parent=None):
        sections = [(t, items) for t, items in ((tr("Blurry"), found.blurry),
                                                (tr("Screenshots"), found.screenshots)) if items]
        super().__init__(
            tr("Photos to discard"),
            tr("These are only suggestions: a photo can be blurry on purpose. <b>Click</b> the ones to throw away, "
               "double click to see them large. The ones you <b>keep</b> will not be suggested again."),
            sections, provider, parent, tags=tags)
        self.tags = tags
        self.keep = QPushButton(tr("Keep the selected ones"))
        self.keep.setToolTip(tr("They leave this list and will not be suggested again"))
        self.keep.setAutoDefault(False)
        self.keep.clicked.connect(self.keep_selected)
        self.bottom.insertWidget(0, self.keep)
        self.ok.setText(tr("Move to the trash…"))
        self.close_btn.setText(tr("Close"))
        self._sync()

    def _sync(self):
        super()._sync()
        if hasattr(self, "keep"):
            self.keep.setEnabled(bool(self.grid().selected_entries()))

    def keep_selected(self):
        """Only those on screen: the ones selected in the other section may be there to be thrown away."""
        paths = self._picked([self.grid()])
        self.tags.remember(KEPT, map(fingerprint, paths))
        self.grid().model_.remove_paths(set(paths))
        self._sync()
        if not any(g.model_.rowCount() for g in self.grids):
            self.reject()


class DiscardPage(TaskPage):
    trashed = Signal(list)  # files moved to the trash

    def __init__(self, provider: ThumbnailProvider, settings: QSettings, tags: Tags, faces=None, parent=None):
        super().__init__(provider, settings, tags, faces, parent)
        self._measured: dict = {}  # kept while the app is open: with another sensitivity it's immediate
        self.source = LibraryFolderField(tr("Folder to check"))
        self.suggest_folder = self.source.suggest
        self.recursive = QCheckBox(tr("Include subfolders"))
        self.recursive.setChecked(settings.value("discard/recursive", True, type=bool))
        self.blurry = QCheckBox(tr("Blurry or shaken photos"))
        self.blurry.setChecked(settings.value("discard/blurry", True, type=bool))
        self.sensitivity = QComboBox()
        for text, _ in threshold_labels():
            self.sensitivity.addItem(text)
        self.sensitivity.setCurrentIndex(int(settings.value("discard/sensitivity", 1)))
        self.sensitivity.setEnabled(self.blurry.isChecked())
        self.blurry.toggled.connect(self.sensitivity.setEnabled)
        self.screenshots = QCheckBox(tr("Screenshots"))
        self.screenshots.setChecked(settings.value("discard/screenshots", True, type=bool))
        box = QGroupBox(tr("What to look for"))
        form = QFormLayout(box)
        form.addRow(tr("Folder to check"), self.source)
        form.addRow("", self.recursive)
        form.addRow(tr("Look for"), self.blurry)
        form.addRow(tr("How blurry"), self.sensitivity)
        form.addRow("", self.screenshots)
        self._build(tr("Photos to discard"),
                    tr("Looks for blurry photos and screenshots in a folder. You decide which ones to throw away: "
                       "nothing goes to the trash without your confirmation. Favorites and private photos are "
                       "left out."),
                    box, tr("Look for photos to discard"))

    def start(self):
        folder = self.source.text()
        blurry, shots = self.blurry.isChecked(), self.screenshots.isChecked()
        if not os.path.isdir(folder):
            QMessageBox.warning(self, "Home Photo Manager", tr("Choose a valid folder to check."))
            return
        if not blurry and not shots:
            QMessageBox.warning(self, "Home Photo Manager", tr("Choose what to look for: blurry photos, "
                                                               "screenshots or both."))
            return
        for key, value in (("recursive", self.recursive.isChecked()), ("blurry", blurry), ("screenshots", shots),
                           ("sensitivity", self.sensitivity.currentIndex())):
            self.settings.setValue(f"discard/{key}", value)
        threshold = threshold_labels()[self.sensitivity.currentIndex()][1]
        recursive, exclude, kept = self.recursive.isChecked(), self._private(folder), self.tags.remembered(KEPT)

        def skip(path: str) -> bool:
            return FAVORITE in self.tags.tags_of(path) or bool(kept) and fingerprint(path) in kept

        self.log.clear()
        self.phase.setText(tr("Analyzing…"))
        self._run(lambda task: discard.find(folder, recursive, blurry, shots, threshold, exclude, skip, task.report,
                                            task.is_cancelled, self._measured), self._found)

    def _found(self, found: discard.Found):
        self._busy(False)
        if not found.checked:
            self.phase.setText(tr("No photos found in this folder."))
            return
        if not found.blurry and not found.screenshots:
            self.phase.setText(trn(found.checked, "Nothing to discard (1 photo checked).",
                                   "Nothing to discard ({n} photos checked)."))
            return
        self.phase.setText(tr("Blurry: {blurry} · screenshots: {shots}. Choose what to throw away.",
                              blurry=len(found.blurry), shots=len(found.screenshots)))
        dlg = DiscardDialog(found, self.tags, self.provider, self.window())
        paths = dlg.chosen() if run_modal(dlg) == DiscardDialog.DialogCode.Accepted else []
        if not paths or not self._confirm(paths, sum(dlg.size_of[p] for p in paths)):
            self.phase.setText(tr("Nothing was moved to the trash."))
            return
        # if interrupted, still shows what was done
        self._run(lambda task: organizer.trash_duplicates([], paths, task.report, task.is_cancelled), self._done,
                  always_finish=True)
        self.saver.expect(self.task, lambda res: self._forget(set(res.rejected)))

    def _confirm(self, paths: list[str], size: int) -> bool:
        box = QMessageBox(QMessageBox.Icon.Question, tr("Move to the trash?"),
                          trn(len(paths), "Move 1 photo ({size}) to the trash?",
                              "Move {n} photos ({size}) to the trash?", size=human_size(size)), parent=self.window())
        box.setInformativeText(tr("You can get them back from the system trash. Their tags and recognized faces "
                                  "will be removed from HPM."))
        ok = box.addButton(tr("Move to the trash"), QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is ok

    def _done(self, res: organizer.Result):
        self._busy(False)
        self.saver.save(res)
        n = len(res.rejected)
        lines = [tr("Photos in the trash:")] + [f"  {p}" for p in res.rejected] if n else []
        if res.errors:
            lines += ([""] if lines else []) + [tr("Errors:")] + [f"  {p}: {e}" for p, e in res.errors]
        self.log.setPlainText("\n".join(lines))
        summary = trn(n, "Done: 1 photo moved to the trash", "Done: {n} photos moved to the trash")
        if res.errors:
            summary += ", " + trn(len(res.errors), "1 error", "{n} errors")
        self.phase.setText(summary + ".")
        self.status.emit(summary)
        if n:
            self.trashed.emit(res.rejected)
