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

    def cancel(self):
        self._cancel.set()

    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def report(self, phase: str, done: int, total: int):
        self.progress.emit(phase, done, total)

    def start(self):
        task = self

        class _Runner(QRunnable):
            def run(self):  # noqa: D401 - eseguito nel thread di lavoro
                try:
                    result = task._fn(*task._args, task=task, **task._kwargs)
                except Exception as e:  # noqa: BLE001
                    from ..core.organizer import Cancelled
                    if isinstance(e, Cancelled) or task.is_cancelled():
                        task.cancelled_sig.emit()
                    else:
                        traceback.print_exc()
                        task.failed.emit(str(e) or e.__class__.__name__)
                    return
                if task.is_cancelled() and not task.always_finish:
                    task.cancelled_sig.emit()
                else:
                    task.finished.emit(result)

        self._runner = _Runner()
        self._runner.setAutoDelete(False)
        QThreadPool.globalInstance().start(self._runner)
        return self
