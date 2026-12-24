"""Base of the pages that work on a folder: options, start, progress and report."""
from __future__ import annotations

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
                               QWidget)

from ..i18n import tr
from ..core.fsutil import inside
from ..core.private import private_dir
from .tags_ui import Tags
from .tasks import Saver, Task
from .thumbnails import ThumbnailProvider
from .widgets import ProgressBar


class TaskPage(QWidget):
    status = Signal(str)

    def __init__(self, provider: ThumbnailProvider, settings: QSettings, tags: Tags, faces=None, parent=None):
        super().__init__(parent)
        self.provider = provider
        self.settings = settings
        self.tags = tags
        self.faces = faces
        self.task: Task | None = None
        self.saver = Saver()

    def _build(self, title: str, intro: str, box: QGroupBox, go: str):
        head = QLabel(title)
        head.setObjectName("pageTitle")
        sub = QLabel(intro)
        sub.setObjectName("hint")
        sub.setWordWrap(True)
        self.go = QPushButton(go)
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
        self.phase.setWordWrap(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText(tr("The report of the operations will appear here."))

        top = QVBoxLayout()
        top.setContentsMargins(24, 18, 24, 18)
        top.setSpacing(14)
        top.addWidget(head)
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

    def start(self):
        raise NotImplementedError

    def running(self) -> bool:
        return bool(self.task and self.task.running())

    def _private(self, folder: str) -> tuple[str, ...]:
        """Private photos are not shown, unless that is the folder chosen."""
        root = self.settings.value("library_root", "")
        private = private_dir(root) if root else ""
        return (private,) if private and not inside(folder, private) else ()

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

    def _forget(self, gone: set[str]):
        """The files in the trash no longer have tags and faces."""
        self.tags.forget(gone)
        if self.faces:
            self.faces.store.forget(gone)
            self.faces.changed.emit()
