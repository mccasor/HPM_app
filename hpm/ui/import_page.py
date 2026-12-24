"""Import page: copies into the library the new photos of an SD card or a USB stick."""
from __future__ import annotations

import os
from datetime import datetime

from PySide6.QtCore import QSettings, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPushButton

from ..i18n import tr, trn
from ..core import importer, naming, organizer
from ..core.fsutil import inside
from ..core.tags import IMPORTED
from .organize_page import FolderField, confirm_text
from .pick_dialog import PickDialog
from .tags_ui import Tags
from .task_page import TaskPage
from .tasks import Task
from .thumbnails import ThumbnailProvider
from .widgets import ElidedLabel, run_modal

CHECK_EVERY = 4000  # ms between two looks at the connected cards


def unsupported_text(found: importer.Found) -> str:
    """Files left on the card that the user could believe imported."""
    n = sum(found.unsupported.values())
    if not n:
        return ""
    kinds = ", ".join(f"{count} {ext[1:].upper()}" for ext, count in found.unsupported.most_common(5))
    return trn(n, "Warning: 1 file will not be imported because HPM can't open it ({kinds}). Don't erase the card "
                  "before copying it by hand.",
               "Warning: {n} files will not be imported because HPM can't open them ({kinds}). Don't erase the card "
               "before copying them by hand.", kinds=kinds)


class ImportDialog(PickDialog):
    def __init__(self, found: importer.Found, provider: ThumbnailProvider, parent=None):
        intro = tr("New photos and videos: <b>{n}</b>, all selected. <b>Click</b> the ones you don't want, double "
                   "click to see them large. Nothing is deleted from the card.", n=len(found.new))
        if found.already:
            intro += "<br>" + trn(found.already, "1 file was already imported and is not shown.",
                                  "{n} files were already imported and are not shown.")
        warning = unsupported_text(found)
        if warning:
            intro += f"<br><span style='color:#ff9f0a'>{warning}</span>"
        super().__init__(tr("Import the photos"), intro, [("", found.new)], provider, parent, months=True)
        self.ok.setText(tr("Import the selected ones…"))
        self.grid().selectAll()
        self._sync()


class ImportPage(TaskPage):
    imported = Signal(str)       # library where the files were copied
    organize_requested = Signal()
    card_found = Signal(str)     # name of a camera card just connected, "" when there is none (or already seen)

    def __init__(self, provider: ThumbnailProvider, settings: QSettings, tags: Tags, faces=None, parent=None):
        super().__init__(provider, settings, tags, faces, parent)
        self.volumes: list[importer.Volume] = []
        self._seen: set[str] = set()   # cards the user already knows about
        self._look: Task | None = None
        self.device = QComboBox()
        self.folder = FolderField(tr("Folder with the photos to import"))
        self.device.currentIndexChanged.connect(self._sync_device)
        self.library = ElidedLabel()
        self.example = QLabel()
        self.example.setObjectName("preview")
        change = QPushButton(tr("Change in Organize…"))
        change.setToolTip(tr("Folders and names of the new files are those of the Organize page"))
        change.clicked.connect(self.organize_requested)
        row = QHBoxLayout()
        row.addWidget(self.example, 1)
        row.addWidget(change)
        box = QGroupBox(tr("From the card to the library"))
        self.form = QFormLayout(box)
        self.form.addRow(tr("Import from"), self.device)
        self.form.addRow("", self.folder)
        self.form.addRow(tr("Copy to the library"), self.library)
        self.form.addRow(tr("Example"), row)
        self._build(tr("Import the photos"),
                    tr("Connect an SD card or a USB stick: only the photos and videos not imported yet are copied to "
                       "the library. The card is never modified. To import from a phone, copy its photos to a folder "
                       "first."),
                    box, tr("Look for new photos"))
        self._set_volumes([])
        self.timer = QTimer(self, interval=CHECK_EVERY)
        self.timer.timeout.connect(self.check_cards)
        self.timer.start()

    # --- connected cards -----------------------------------------------------
    def check_cards(self):
        if self.running() or (self._look and self._look.running()):
            return
        self._look = Task(lambda task: importer.volumes())
        self._look.finished.connect(self._set_volumes)
        self._look.start(detached=True)  # a card may be slow to answer

    def stop(self):
        """The window is closing."""
        self.timer.stop()
        if self._look:
            self._look.blockSignals(True)

    def _set_volumes(self, found: list[importer.Volume]):
        root = self.settings.value("library_root", "")
        found = [v for v in found if not (root and inside(root, v.path))]  # the library may be on a stick
        if found == self.volumes and self.device.count():
            return
        old, chosen = {v.path for v in self.volumes}, self.device.currentData()
        self.volumes = found
        self._seen &= {v.path for v in found}  # taken out: if it comes back it is new
        self.device.blockSignals(True)
        self.device.clear()
        for v in found:
            self.device.addItem(v.name, v.path)
        self.device.addItem(tr("Another folder…"), "")
        # a card just connected is chosen by itself, unless the user has typed a folder
        new = next((v.path for v in found if v.path not in old), None)
        if chosen == "" and self.folder.text():
            new = ""
        want = chosen if new is None else new
        self.device.setCurrentIndex(max(0, self.device.findData(want)))
        self.device.blockSignals(False)
        self._sync_device()
        if self.isVisible():
            self._seen |= {v.path for v in found}
        self._announce()

    def _announce(self):
        self.card_found.emit(next((v.name for v in self.volumes if v.camera and v.path not in self._seen), ""))

    def _sync_device(self):
        self.form.setRowVisible(self.folder, self.device.currentData() == "")

    def showEvent(self, e):
        super().showEvent(e)
        self._seen = {v.path for v in self.volumes}
        self._announce()
        self.sync()
        self.check_cards()

    def sync(self):
        """The library and the rules of Organize may have changed in the other pages."""
        self.library.setText(self.settings.value("library_root", "") or tr("No library chosen yet"))
        opts = self.options()
        when = datetime(2024, 3, 9, 14, 5, 59)
        try:
            folder = naming.folder_for(opts.folder_template, when, "IMG_4821.JPG", opts.untagged_folder)
            name = naming.file_name(opts.name_template, when, "IMG_4821.JPG",
                                    1 if naming.uses_counter(opts.name_template) else None, opts.untagged_folder)
            self.example.setText(f"{folder}/{name}" if folder else name)
        except naming.TemplateError as e:
            self.example.setText(str(e))

    # --- import --------------------------------------------------------------
    def source(self) -> str:
        return self.device.currentData() or self.folder.text()

    def options(self) -> organizer.Options:
        s = self.settings
        untagged = s.value("org/untagged", "")
        return organizer.Options(
            source=self.source(), destination=s.value("library_root", ""), copy=True, find_duplicates=False,
            folder_template=s.value("org/folder_tpl", naming.DEFAULT_FOLDER_TEMPLATE),
            name_template=s.value("org/name_tpl", naming.DEFAULT_NAME_TEMPLATE),
            untagged_folder=tr("Untagged") if untagged in ("", "Untagged", "Senza etichetta") else untagged)

    def start(self):
        opts = self.options()
        problem = ""
        if not os.path.isdir(opts.destination):
            problem = tr("First choose the library folder, from File → Choose the library folder.")
        elif not os.path.isdir(opts.source):
            problem = tr("Connect a card or choose a valid folder.")
        elif inside(opts.source, opts.destination):
            problem = tr("This folder is already in the library: there is nothing to import.")
        if problem:
            QMessageBox.warning(self, "Home Photo Manager", problem)
            return
        self.log.clear()
        self.phase.setText(tr("Analyzing…"))
        known = self.tags.remembered(IMPORTED)
        self._run(lambda task: importer.look(opts.source, opts.destination, known, task.report, task.is_cancelled),
                  lambda found: self._found(opts, found))

    def _found(self, opts: organizer.Options, found: importer.Found):
        self._busy(False)
        notes = [t for t in (unsupported_text(found),) if t]
        if found.unreadable:
            notes += [tr("Could not be read:")] + [f"  {p}" for p in found.unreadable]
        self.log.setPlainText("\n".join(notes))
        if not found.new:
            self.phase.setText(trn(found.already, "Nothing new to import: 1 file was already in the library.",
                                   "Nothing new to import: {n} files were already in the library.")
                               if found.already else tr("No photos or videos to import found."))
            return
        self.phase.setText(trn(len(found.new), "1 new file. Choose what to import.",
                               "{n} new files. Choose what to import."))
        for m in found.new:  # another card may have had a file with the same path
            self.provider.invalidate(m.path)
        dlg = ImportDialog(found, self.provider, self.window())
        chosen = set(dlg.chosen()) if run_modal(dlg) == ImportDialog.DialogCode.Accepted else set()
        items = [m for m in found.new if m.path in chosen]
        if items:
            self._copy(opts, items)
        else:
            self.phase.setText(tr("Operation cancelled."))

    def _copy(self, opts: organizer.Options, items: list[organizer.MediaItem]):
        opts.reserved = frozenset(self.tags.known_keys() | (self.faces.store.known_keys() if self.faces else set()))
        try:
            assignments = organizer.plan(opts, items)
        except naming.TemplateError as e:
            QMessageBox.warning(self, "Home Photo Manager", str(e))
            return
        if not self._confirm(opts, assignments):
            self.phase.setText(tr("Operation cancelled."))
            return
        # if interrupted, still shows what was done
        self._run(lambda task: importer.copy(opts, assignments, task.report, task.is_cancelled),
                  lambda done: self._done(opts, len(assignments), done), always_finish=True)
        self.saver.expect(self.task, lambda done: self.tags.remember(IMPORTED, done.identities))

    def _confirm(self, opts: organizer.Options, assignments) -> bool:
        summary = organizer.summarize(opts, assignments)
        text, details = confirm_text(opts, summary, [])
        box = QMessageBox(QMessageBox.Icon.Question if summary.enough_space else QMessageBox.Icon.Warning,
                          tr("Import the photos"), text, parent=self.window())
        box.setInformativeText(details)
        ok = box.addButton(tr("Import"), QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(ok if summary.enough_space else cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is ok

    def _done(self, opts: organizer.Options, total: int, done: importer.Imported):
        self._busy(False)
        self.saver.save(done)
        res = done.result
        n = len(res.done)
        lines = [self.log.toPlainText(), ""] if self.log.toPlainText() else []
        lines += [f"{os.path.basename(a.item.path)}  →  {os.path.relpath(a.target, opts.destination)}"
                  for a in res.done]
        if res.errors:
            lines += ["", tr("Errors:")] + [f"  {p}: {e}" for p, e in res.errors]
        self.log.setPlainText("\n".join(lines))
        summary = trn(n, "Done: 1 file imported", "Done: {n} files imported")
        if res.errors:
            summary += ", " + trn(len(res.errors), "1 error", "{n} errors")
        left = total - n
        if done.removed:
            self.phase.setText(summary + ". " + tr("The card was removed before the end: connect it again and press "
                                                   "“Look for new photos” to import the other {left}.", left=left))
        elif left:
            self.phase.setText(summary + ". " + tr("Still to import: {left}. Press “Look for new photos” to go on.",
                                                   left=left))
        else:
            self.phase.setText(summary + ". " + tr("Nothing was deleted from the card."))
        self.status.emit(summary)
        if n:
            self.imported.emit(opts.destination)
