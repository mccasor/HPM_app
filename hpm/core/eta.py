"""Estimate of the time left in a long task, from its recent speed."""
from __future__ import annotations

import time
from collections import deque

from ..i18n import tr, trn

WARM_UP = 5.0   # seconds before the first estimate: the first files say little about the speed
WINDOW = 30.0   # the speed is that of the last seconds
SAMPLE = 0.25   # seconds between two measurements
REFRESH = 3.0   # seconds between two updates of the estimate


def _step(minutes: float) -> int:
    """The longer the time, the coarser the rounding."""
    return 1 if minutes <= 10 else 5 if minutes <= 60 else 10


class Eta:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._phase = None
        self.minutes: int | None = None  # rounded estimate: None = not known yet, 0 = less than a minute

    def update(self, phase: str, done: int, total: int):
        """`done` of `total` in any unit (files, bytes). A new phase or total starts again from scratch."""
        now = self._clock()
        if (phase, total) != self._phase or done < self._samples[-1][1]:
            self._phase = (phase, total)
            self._start = now
            self._samples = deque([(now, done)])
            self._refreshed = now - REFRESH
            self.minutes = None
            return
        if now - self._samples[-1][0] < SAMPLE:
            return
        self._samples.append((now, done))
        # one measurement older than the window is kept: a single file can take longer than that
        while len(self._samples) > 2 and self._samples[1][0] <= now - WINDOW:
            self._samples.popleft()
        if now - self._start < WARM_UP or now - self._refreshed < REFRESH:
            return
        t0, d0 = self._samples[0]
        if done <= d0:
            return
        self._refreshed = now
        self._show((total - done) * (now - t0) / (done - d0) / 60)

    def _show(self, left: float):
        old = self.minutes
        if old is not None and abs(left - old) < 0.75 * _step(old):
            return  # small variations: the number shown doesn't jump back and forth
        step = _step(left)
        self.minutes = 0 if left < 0.9 else max(1, round(left / step) * step)

    def text(self, this_step: bool = False) -> str:
        """E.g. “about 4 minutes left”; empty if not known. `this_step`: other phases will follow."""
        m = self.minutes
        if m is None:
            return ""
        if m == 0:
            t = tr("less than a minute")
        elif m < 60:
            t = trn(m, "about 1 minute", "about {n} minutes")
        else:
            t = tr("about {h} h {m} min", h=m // 60, m=m % 60) if m % 60 else trn(m // 60, "about 1 hour",
                                                                                  "about {n} hours")
        return tr("{time} left for this step", time=t) if this_step else tr("{time} left", time=t)
