"""Running long functions in a thread, with progress and cancellation."""
from __future__ import annotations

import threading
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from ..core.eta import Eta


class Saver:
    """Records in the databases the outcome of a task that touches the files. It is done once only: when the
    result arrives or, if the app closes first, before the databases are closed."""

    def __init__(self):
        self._task: Task | None = None
        self._save: Callable[[Any], None] | None = None

    def expect(self, task: "Task", save: Callable[[Any], None]):
        self._task, self._save = task, save

    def save(self, result: Any):
        save, self._save = self._save, None
        if save and result is not None:
            save(result)

    def save_interrupted(self):
        if self._task:
            self.save(self._task.result)


class Task(QObject):
    progress = Signal(str, int, int)   # phase, done, total
    finished = Signal(object)          # result
    failed = Signal(str)               # error message
    cancelled_sig = Signal()

    def __init__(self, fn: Callable[..., Any], *args, **kwargs):
        super().__init__()
        self._fn, self._args, self._kwargs = fn, args, kwargs
        self._cancel = threading.Event()
        self.always_finish = False  # True: delivers the partial result even if cancelled
        self._done = threading.Event()
        self._started = False
        self._eta = Eta()
        self.result: Any = None  # what the function returned, partial if cancelled

    def cancel(self):
        self._cancel.set()

    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def running(self) -> bool:
        """Started and not finished yet (the work in the thread is still going on)."""
        return self._started and not self._done.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        """Waits for the end of the work in the thread; False if the time runs out."""
        return self._done.wait(timeout) if self._started else True

    def report(self, phase: str, done: int, total: int, work: tuple[int, int] | None = None):
        """`work` (done, total) measures the time left better than the number of files, e.g. the bytes copied."""
        self._eta.update(phase, *(work or (done, total)))
        self.progress.emit(phase, done, total)

    def time_left(self, this_step: bool = False) -> str:
        """“ · about 4 minutes left”, to put after the progress; empty if not known."""
        text = self._eta.text(this_step)
        return f" · {text}" if text else ""

    def start(self, detached: bool = False):
        """`detached`: the app can close without waiting for the end of the work (e.g. a request to a slow
        site)."""
        task = self

        class _Runner(QRunnable):
            def run(self):  # noqa: D401 - executed in the worker thread
                try:
                    task._run()
                finally:
                    task._done.set()

        self._started = True
        if detached:
            threading.Thread(target=lambda: _Runner.run(None), daemon=True).start()
            return self
        self._runner = _Runner()
        self._runner.setAutoDelete(False)
        QThreadPool.globalInstance().start(self._runner)
        return self

    def _run(self):
        try:
            result = self.result = self._fn(*self._args, task=self, **self._kwargs)
        except Exception as e:  # noqa: BLE001
            from ..core.organizer import Cancelled
            if isinstance(e, Cancelled) or self.is_cancelled():
                self.cancelled_sig.emit()
            else:
                traceback.print_exc()
                self.failed.emit(str(e) or e.__class__.__name__)
            return
        if self.is_cancelled() and not self.always_finish:
            self.cancelled_sig.emit()
        else:
            self.finished.emit(result)
