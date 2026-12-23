"""Time left in long tasks (#38) and summary before organizing (#37)."""
import os
from collections import namedtuple
from datetime import datetime

import pytest

from hpm import i18n
from hpm.core import organizer
from hpm.core.eta import Eta
from hpm.core.organizer import Options

DT = datetime(2024, 3, 9, 7, 5, 1)
MB = 1 << 20


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def eta():
    clock = Clock()
    e = Eta(clock)
    e.clock = clock
    return e


def _run(eta, total, speed, start=0, seconds=10, phase="a"):
    """`speed` units per second for `seconds`; returns the last value."""
    done = start
    for _ in range(seconds):
        eta.update(phase, int(done), total)
        eta.clock.now += 1
        done += speed
    return done


def test_estimate_appears_after_a_while_and_is_rounded(eta):
    _run(eta, 1000, 4, seconds=5)
    assert eta.text() == ""
    _run(eta, 1000, 4, start=20)
    assert eta.text() == "about 4 minutes left"
    assert eta.text(this_step=True) == "about 4 minutes left for this step"


def test_estimate_follows_the_recent_speed(eta):
    done = _run(eta, 100_000, 10, seconds=20)
    assert eta.minutes == 170
    done = _run(eta, 100_000, 100, start=done, seconds=60)
    assert eta.minutes == 15
    _run(eta, 100_000, 100, start=99_000, seconds=9)
    assert eta.text() == "less than a minute left"


def test_new_phase_starts_again(eta):
    _run(eta, 1000, 4)
    assert eta.text()
    eta.update("b", 1, 1000)
    assert eta.text() == ""


def test_small_variations_do_not_change_the_text(eta):
    eta._show(4.4)
    seen = set()
    for left in (4.6, 4.4, 4.55, 3.5, 4.6):
        eta._show(left)
        seen.add(eta.minutes)
    assert seen == {4}


def test_slow_steps_longer_than_the_window(eta):
    for done in range(4):  # one big file every 60 seconds
        eta.update("a", done, 10)
        eta.clock.now += 60
    assert eta.minutes == 7


@pytest.mark.parametrize("minutes, text", [(0, "meno di un minuto"), (1, "circa 1 minuto"), (60, "circa 1 ora"),
                                           (80, "circa 1 h 20 min"), (120, "circa 2 ore")])
def test_italian_text(eta, minutes, text):
    eta.minutes = minutes
    i18n.set_language("it")
    try:
        assert eta.text() == f"ancora {text}"
    finally:
        i18n.set_language("en")


# --- summary --------------------------------------------------------------------
@pytest.fixture
def plan(make_photo, tmp_path):
    def make(**kw):
        make_photo("a.jpg", DT)
        make_photo("b.jpg", datetime(2023, 8, 1))
        (tmp_path / "src" / "a.aae").write_bytes(b"x" * 1000)
        (tmp_path / "src" / "v.mp4").write_bytes(b"x" * 5000)
        os.utime(tmp_path / "src" / "v.mp4", (DT.timestamp(),) * 2)
        opts = Options(str(tmp_path / "src"), str(tmp_path / "out" / "deep"), find_duplicates=False, **kw)
        return opts, organizer.plan(opts, organizer.analyze(opts).items)
    return make


def _bytes(folder):
    return sum(os.path.getsize(folder / f) for f in os.listdir(folder))


def test_summary_of_a_move_on_the_same_drive(plan, tmp_path):
    opts, assignments = plan()
    os.makedirs(tmp_path / "out" / "deep" / "2024" / "March")
    s = organizer.summarize(opts, assignments)
    assert (s.photos, s.videos, s.size) == (2, 1, _bytes(tmp_path / "src"))
    assert s.needed == 0 and s.enough_space  # only the path changes
    assert s.new_folders == ["2023/August"]


def test_copy_or_other_drive_needs_space(plan, tmp_path, monkeypatch):
    opts, assignments = plan(copy=True)
    s = organizer.summarize(opts, assignments)
    assert s.needed == s.size and s.free > 0
    opts.copy = False
    monkeypatch.setattr(organizer._Volumes, "_device", staticmethod(lambda p: 1 if p.endswith("src") else 2))
    assert organizer.summarize(opts, assignments).needed == s.size


def test_confirm_text(plan, tmp_path, monkeypatch):
    from hpm.ui.organize_page import confirm_text
    opts, assignments = plan(copy=True, trash_rejected=True)
    s = organizer.summarize(opts, assignments)
    s.size = s.needed = 3 * MB
    s.free = 10 * MB
    dup = tmp_path / "dup.jpg"
    dup.write_bytes(b"x" * 2048)
    text, details = confirm_text(opts, s, [str(dup)])
    assert text.startswith("3 files will be copied to:")
    for piece in ("2 photos · 1 video · 3.0 MB", "New folders: 2023/August, 2024/March",
                  "Space needed: 3.0 MB · free in the destination: 10.0 MB", "1 duplicate not kept (2.0 KB)"):
        assert piece in details
    s.free = MB
    assert not s.enough_space and "isn't enough space" in confirm_text(opts, s, [])[1]
    s.new_folders = ["1", "2", "3", "4", "5"]
    assert "New folders (5): 1, 2, 3…" in confirm_text(opts, s, [])[1]


def test_progress_counts_bytes_only_when_copying(plan):
    for copy in (True, False):
        opts, assignments = plan(copy=copy)
        opts.destination += str(copy)
        assignments = organizer.plan(opts, [a.item for a in assignments])
        calls = []
        res = organizer.execute(opts, assignments, [], lambda *a: calls.append(a))
        assert not res.errors and [c[1:3] for c in calls] == [(1, 3), (2, 3), (3, 3)]
        work = [c[3] for c in calls]
        assert work[-1][0] == work[-1][1] and (work[-1][1] > sum(a.item.size for a in assignments)) == copy
        assert copy or work == [(1, 3), (2, 3), (3, 3)]


def test_low_space_defaults_to_no(qapp, plan, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from hpm.ui.organize_page import OrganizePage

    seen = []
    monkeypatch.setattr(QMessageBox, "exec", lambda b: (seen.append((b.icon(), b.standardButton(b.defaultButton()))),
                                                        QMessageBox.StandardButton.No)[1])
    opts, assignments = plan(copy=True)
    from PySide6.QtWidgets import QWidget
    w = QWidget()
    assert not OrganizePage._confirm(w, opts, assignments, [])
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(organizer.shutil, "disk_usage", lambda p: usage(10, 10, 0))
    assert not OrganizePage._confirm(w, opts, assignments, [])
    B, I = QMessageBox.StandardButton, QMessageBox.Icon
    assert seen == [(I.Question, B.Yes), (I.Warning, B.No)]
