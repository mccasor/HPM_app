"""Exporting photos and albums: options, progress and result."""
from __future__ import annotations

import os

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QProgressDialog, QPushButton, QRadioButton, QSlider, QVBoxLayout,
                               QWidget)

from ..core import export
from ..core.library import Entry
from ..core.naming import safe_name
from ..i18n import tr, trn
from .organize_page import FolderField
from .tasks import Task
from .viewer import reveal_in_file_manager
from .widgets import photo_count, run_modal


class ExportDialog(QDialog):
    """`album`: its name, when a whole album is exported to a new folder or a .zip."""

    def __init__(self, settings: QSettings, photos: int, videos: int, album: str = "", parent=None):
        super().__init__(parent)
        self.settings = settings
        self.album = album
        self.setWindowTitle(tr("Export album") if album else tr("Export"))
        self.setMinimumWidth(560)

        parts = [photo_count(photos)] if photos else []
        if videos:
            parts.append(trn(videos, "1 video", "{n} videos"))
        intro = QLabel(tr("{count}: copies are created, the originals are not touched.", count=" · ".join(parts)))
        intro.setWordWrap(True)

        self.folder = FolderField(tr("Folder for the copies"))
        self.folder.setText(str(settings.value("export/folder", "") or ""))
        self.format = QComboBox()
        for name, key in ((tr("Same as the original"), export.ORIGINAL), ("JPEG", "jpeg"), ("PNG", "png"),
                          ("WebP", "webp"), ("TIFF", "tiff"), ("HEIC", "heic")):
            self.format.addItem(name, key)
        self.format.setCurrentIndex(max(0, self.format.findData(settings.value("export/format", export.ORIGINAL))))
        self.size = QComboBox()
        self.size.addItem(tr("Original size"), 0)
        for px in export.SIZES:
            self.size.addItem(tr("{px} px on the longest side", px=px), px)
        self.size.setCurrentIndex(max(0, self.size.findData(int(settings.value("export/max_side", 0)))))
        self.quality = QSlider(Qt.Orientation.Horizontal)
        self.quality.setRange(50, 100)
        self.quality.setValue(int(settings.value("export/quality", export.DEFAULT_QUALITY)))
        self.quality_label = QLabel()
        self.quality_label.setFixedWidth(40)
        self.quality.valueChanged.connect(lambda v: self.quality_label.setText(f"{v}%"))
        self.quality_label.setText(f"{self.quality.value()}%")
        self.quality_row = QWidget()
        ql = QHBoxLayout(self.quality_row)
        ql.setContentsMargins(0, 0, 0, 0)
        ql.addWidget(self.quality, 1)
        ql.addWidget(self.quality_label)
        self.gps = QCheckBox(tr("Remove the GPS position from the photos"))
        self.gps.setChecked(settings.value("export/remove_gps", False, type=bool))

        self.form = form = QFormLayout()
        if album:
            self.name = QLineEdit(safe_name(album))
            self.as_folder, self.as_zip = QRadioButton(tr("New folder")), QRadioButton(tr(".zip file"))
            (self.as_zip if settings.value("export/zip", False, type=bool) else self.as_folder).setChecked(True)
            kind = QHBoxLayout()
            kind.addWidget(self.as_folder)
            kind.addWidget(self.as_zip)
            kind.addStretch(1)
            self.numbered = QCheckBox(tr("Number the files, to keep the order of the album"))
            self.numbered.setChecked(settings.value("export/numbered", True, type=bool))
            form.addRow(tr("Create a"), kind)
            form.addRow(tr("Name"), self.name)
        form.addRow(tr("Save in"), self.folder)
        form.addRow(tr("Format"), self.format)
        form.addRow(tr("Size"), self.size)
        form.addRow(tr("Quality"), self.quality_row)
        form.addRow("", self.gps)
        if album:
            form.addRow("", self.numbered)

        self.note = QLabel()
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        self.warning = QLabel(tr("Videos are copied as they are: if they contain the position, it stays."))
        self.warning.setObjectName("warn")
        self.warning.setWordWrap(True)
        self.videos = videos

        self.go = QPushButton(tr("Export"))
        self.go.setObjectName("primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self._accept)
        cancel = QPushButton(tr("Cancel"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(self.go)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(14)
        lay.addWidget(intro)
        lay.addLayout(form)
        lay.addWidget(self.note)
        lay.addWidget(self.warning)
        lay.addStretch(1)
        lay.addLayout(row)

        for sig in (self.format.currentIndexChanged, self.size.currentIndexChanged, self.gps.toggled,
                    self.folder.changed):
            sig.connect(self._sync)
        if album:
            self.name.textChanged.connect(self._sync)
        self._sync()

    def _sync(self, *_):
        fmt = self.format.currentData()
        # with the same format the quality only matters if the photo has to be compressed again
        self.form.setRowVisible(self.quality_row, fmt in export.LOSSY or (
            fmt == export.ORIGINAL and (self.size.currentData() > 0 or self.gps.isChecked())))
        notes = [tr("Smaller photos are not enlarged. The shooting date and the orientation are kept.")]
        if fmt == "tiff":
            notes.append(tr("TIFF files take up a lot of space (about 36 MB for a 12-megapixel photo)."))
        elif fmt == "heic":
            notes.append(tr("Not every device opens HEIC files: to share the photos, JPEG is safer."))
        if fmt != export.ORIGINAL:
            notes.append(tr("Videos and animated images are not converted."))
        elif self.size.currentData():
            notes.append(tr("BMP and GIF images are not made smaller: to do it, choose a format."))
        self.note.setText(" ".join(notes))
        self.warning.setVisible(self.gps.isChecked() and self.videos > 0)
        self.go.setEnabled(bool(self.folder.text()) and (not self.album or bool(safe_name(self.name.text()))))

    def options(self) -> export.Options:
        return export.Options(format=self.format.currentData(), quality=self.quality.value(),
                              max_side=self.size.currentData(), remove_gps=self.gps.isChecked(),
                              numbered=bool(self.album) and self.numbered.isChecked())

    def target(self) -> str:
        if not self.album:
            return self.folder.text()
        name = safe_name(self.name.text())
        if self.zipped() and not name.lower().endswith(".zip"):
            name += ".zip"
        return os.path.join(self.folder.text(), name)

    def zipped(self) -> bool:
        return bool(self.album) and self.as_zip.isChecked()

    def _accept(self):
        if not os.path.isdir(self.folder.text()):
            QMessageBox.warning(self, self.windowTitle(), tr("Choose an existing folder for the copies."))
            return
        s = self.settings
        s.setValue("export/folder", self.folder.text())
        s.setValue("export/format", self.format.currentData())
        s.setValue("export/max_side", self.size.currentData())
        s.setValue("export/quality", self.quality.value())
        s.setValue("export/remove_gps", self.gps.isChecked())
        if self.album:
            s.setValue("export/zip", self.as_zip.isChecked())
            s.setValue("export/numbered", self.numbered.isChecked())
        self.accept()


class Exporter(QObject):
    """Asks for the options and exports, one operation at a time."""

    status = Signal(str)
    done = Signal(str)  # folder or .zip created

    def __init__(self, settings: QSettings, page: QWidget):
        super().__init__(page)
        self.settings = settings
        self.page = page
        self.task: Task | None = None

    def start(self, entries: list[Entry], album: str = ""):
        if not entries or (self.task and self.task.running()):
            return
        videos = sum(e.is_video for e in entries)
        dlg = ExportDialog(self.settings, len(entries) - videos, videos, album, self.page.window())
        if run_modal(dlg) == QDialog.DialogCode.Accepted:
            self.run([e.path for e in entries], dlg.target(), dlg.options(), bool(album), dlg.zipped())

    def run(self, paths: list[str], target: str, opts: export.Options, album: bool = False,
            zipped: bool = False):
        title = tr("Export")
        dlg = QProgressDialog(tr("Preparing the export…"), tr("Cancel"), 0, len(paths), self.page.window())
        dlg.setWindowTitle(title)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumWidth(420)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        task = Task(lambda task: export.export(paths, target, opts, new_folder=album and not zipped,
                                               zipped=zipped, progress=task.report,
                                               cancelled=task.is_cancelled))
        task.always_finish = True  # if interrupted, still tells what was exported

        def on_progress(phase, done, total):
            if not task.is_cancelled():
                dlg.setValue(done)
                dlg.setLabelText(f"{phase}… {done}/{total}{task.time_left()}")

        def cancel():
            task.cancel()
            dlg.setLabelText(tr("Cancelling…"))

        def close():
            dlg.canceled.disconnect(cancel)
            dlg.close()
            dlg.deleteLater()

        def finished(res):
            close()
            self._show_result(res)

        def failed(msg):
            close()
            QMessageBox.critical(self.page.window(), title, tr("An error occurred:\n{error}", error=msg))

        dlg.canceled.connect(cancel)
        task.progress.connect(on_progress)
        task.finished.connect(finished)
        task.failed.connect(failed)
        self.task = task
        task.start()
        dlg.show()

    def _show_result(self, res: export.Result):
        n = len(res.files)
        text = trn(n, "1 file exported", "{n} files exported") if n or not res.cancelled else tr("Export cancelled")
        self.status.emit(text)
        if res.path and n:
            self.done.emit(res.path)
        if res.cancelled and not res.errors and not n:
            return
        box = QMessageBox(QMessageBox.Icon.Warning if res.errors or res.cancelled else QMessageBox.Icon.Information,
                          tr("Export"), text, parent=self.page.window())
        details = [res.path] if res.path and n else []
        if res.cancelled and n:
            details.append(tr("The export was interrupted: the other files were not exported."))
        if res.errors:
            lines = [trn(len(res.errors), "1 file was not exported:", "{n} files were not exported:")]
            lines += [f"• {os.path.basename(p)}: {why}" for p, why in res.errors[:10]]
            if len(res.errors) > 10:
                lines.append(tr("… and {n} more", n=len(res.errors) - 10))
            details.append("\n".join(lines))
        box.setInformativeText("\n\n".join(details))
        show = None
        if res.path and n:
            show = box.addButton(tr("Show in folder"), QMessageBox.ButtonRole.ActionRole)
        close = box.addButton(tr("Close"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(close)
        box.setEscapeButton(close)
        box.exec()
        if show is not None and box.clickedButton() is show:
            first = os.path.join(res.path, res.files[0]) if os.path.isdir(res.path) else res.path
            reveal_in_file_manager(first)
