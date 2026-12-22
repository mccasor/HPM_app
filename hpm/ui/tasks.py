"""Esecuzione di funzioni lunghe in un thread, con avanzamento e annullamento."""
from __future__ import annotations

import threading
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class Task(QObject):
    progress = Signal(str, int, int)   # fase, fatti, totale
    finished = Signal(object)          # risultato
    failed = Signal(str)               # messaggio d'errore
    cancelled_sig = Signal()

    def __init__(self, fn: Callable[..., Any], *args, **kwargs):
        super().__init__()
        self._fn, self._args, self._kwargs = fn, args, kwargs
        self._cancel = threading.Event()
        self.always_finish = False  # True: consegna il risultato parziale anche se annullato
        self._done = threading.Event()
        self._started = False

    def cancel(self):
        self._cancel.set()

    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def running(self) -> bool:
        """Avviato e non ancora terminato (il lavoro nel thread e' ancora in corso)."""
        return self._started and not self._done.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        """Aspetta la fine del lavoro nel thread; False se scade il tempo."""
        return self._done.wait(timeout) if self._started else True

    def report(self, phase: str, done: int, total: int):
        self.progress.emit(phase, done, total)

    def start(self):
        task = self

        class _Runner(QRunnable):
            def run(self):  # noqa: D401 - eseguito nel thread di lavoro
                try:
                    task._run()
                finally:
                    task._done.set()

        self._started = True
        self._runner = _Runner()
        self._runner.setAutoDelete(False)
        QThreadPool.globalInstance().start(self._runner)
        return self

    def _run(self):
        try:
            result = self._fn(*self._args, task=self, **self._kwargs)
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
