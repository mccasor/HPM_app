"""When to make the backups, and in which folder: used by the main window and by Settings."""
from __future__ import annotations

import os
import time
from datetime import datetime

from PySide6.QtCore import QObject, QSettings, Signal

from .. import __version__
from ..core import backup
from ..core.media import format_date
from ..i18n import tr
from .tasks import Task


class BackupService(QObject):
    changed = Signal()       # started, finished, failed or folder changed
    message = Signal(str)

    def __init__(self, data_dir: str, settings: QSettings, tags, faces, parent=None):
        super().__init__(parent)
        self.data_dir = data_dir
        self.settings = settings
        self.tags = tags      # Tags
        self.faces = faces    # FaceService
        self.task: Task | None = None
        self.error = ""       # why the last attempt failed

    @property
    def folder(self) -> str:
        """Where the backups go; empty = they are off."""
        return str(self.settings.value("backup/folder", "") or "")

    def set_folder(self, folder: str):
        self.settings.setValue("backup/folder", folder)
        self.settings.remove("backup/last")  # in the new folder there is none yet
        self.error = ""
        self.changed.emit()

    @property
    def last(self) -> float:
        return float(self.settings.value("backup/last", 0) or 0)

    def running(self) -> bool:
        return self.task is not None

    def status_text(self) -> str:
        if self.running():
            return tr("Backup in progress…")
        if not self.folder:
            return tr("The backup is off: choose a folder to turn it on.")
        last = tr("Last backup: {date}", date=format_date(datetime.fromtimestamp(self.last))) if self.last else \
            tr("No backup made yet.")
        return last

    def is_empty(self) -> bool:
        return not self.tags.has_tags() and not self.tags.albums() and not self.faces.store.stats()[0]

    def due(self) -> bool:
        # with nothing to save (e.g. data lost) an automatic backup would only push out the good ones
        return bool(self.folder) and not self.running() and not 0 <= time.time() - self.last < backup.EVERY \
            and not self.is_empty()

    def run_if_due(self):
        if self.due():
            self.run()

    def all_settings(self) -> dict:
        return {k: self.settings.value(k) for k in self.settings.allKeys()}

    def run(self):
        if self.running() or not self.folder:
            return
        folder, settings = self.folder, self.all_settings()
        task = Task(lambda task: backup.create(folder, self.tags.store, self.faces.store, settings, __version__,
                                               cancelled=task.is_cancelled))
        task.finished.connect(lambda path: self._finished(""))
        task.failed.connect(self._finished)
        self.task = task
        self.changed.emit()
        task.start()

    def _finished(self, error: str):
        self.task = None
        self.error = error
        if not error:
            self.settings.setValue("backup/last", time.time())
        self.message.emit(tr("Backup failed: {error}", error=error) if error else tr("Backup done"))
        self.changed.emit()

    def prepare_restore(self, info: backup.Info, root: str) -> dict:
        """In a worker thread: prepares the data of the backup and keeps a copy of the current ones.
        Returns the settings to restore."""
        # first the backup: it may be the oldest safety copy, which the new one pushes out
        settings = backup.stage(info, self.data_dir, root)
        try:
            safety = os.path.join(self.data_dir, backup.SAFETY_DIR)
            os.makedirs(safety, exist_ok=True)
            backup.create(safety, self.tags.store, self.faces.store, self.all_settings(), __version__, keep=3)
        except BaseException:
            backup.discard(self.data_dir)
            raise
        return settings
