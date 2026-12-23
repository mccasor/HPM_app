"""Duplicates page: duplicate check without organizing (the trash is always a fake one)."""
import os
import shutil
import time

import pytest
from PySide6.QtCore import QSettings

from hpm.core import organizer
from hpm.core.organizer import MediaItem, Options, analyze, trash_duplicates


@pytest.fixture
def trashed(monkeypatch):
    paths = []

    def fake(path):
        os.remove(path)
        paths.append(path)

    monkeypatch.setattr(organizer, "trash", fake)
    return paths


@pytest.fixture
def copies(make_photo, tmp_path):
    """src/a.jpg, two identical copies (one in a subfolder), one in “private” and a different photo."""
    a = make_photo("a.jpg", color=(10, 120, 200), size=(200, 150), pattern=True)
    make_photo("other.jpg", color=(250, 250, 10), size=(200, 150))
    out = [a]
    for rel in ("b.jpg", "sub/c.jpg", "private/p.jpg"):
        p = tmp_path / "src" / rel
        p.parent.mkdir(exist_ok=True)
        shutil.copy(a, p)
        out.append(str(p))
    return out


@pytest.fixture
def page(qapp, tmp_path, copies, trashed, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from hpm.ui import duplicates_page
    from hpm.ui.tags_ui import Tags
    from hpm.ui.thumbnails import ThumbnailProvider

    s = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    s.setValue("library_root", str(tmp_path / "src"))
    for name in ("warning", "critical"):  # an unexpected message must fail, not wait for a click
        monkeypatch.setattr(QMessageBox, name, lambda *a: pytest.fail(str(a[-1])))
    tags = Tags(str(tmp_path / "t.sqlite"))
    w = duplicates_page.DuplicatesPage(ThumbnailProvider(str(tmp_path / "thumbs")), s, tags)
    w.suggest_folder(str(tmp_path / "src"))
    yield w
    if w.task:
        w.task.wait(10)
    tags.store.close()


def _run(qapp, page):
    page.start()
    end = time.time() + 20
    while time.time() < end and (page.task.running() or not page.go.isEnabled()):
        qapp.processEvents()
        time.sleep(0.005)
    assert page.go.isEnabled()


def _answer(monkeypatch, accept=True, confirm=True, choose=None):
    from hpm.ui import duplicates_page as dp
    seen = []

    def run(dlg):
        seen.append([[m.path for m in g] for g in dlg.groups])
        if choose:
            choose(dlg)
        return dlg.DialogCode.Accepted if accept else dlg.DialogCode.Rejected

    monkeypatch.setattr(dp.DuplicatesDialog, "exec", run)
    monkeypatch.setattr(dp.DuplicatesPage, "_confirm", lambda *a: confirm)
    return seen


def test_moves_only_the_discarded_and_keeps_their_tags(qapp, page, copies, trashed, monkeypatch):
    a, b, c, private = copies
    for p, tag in ((a, "Sea"), (b, "Anna"), (c, "Trip")):
        page.tags.add([p], tag)
    seen = _answer(monkeypatch)
    signals = []
    page.trashed.connect(signals.append)
    _run(qapp, page)
    assert [sorted(g) for g in seen[0]] == [sorted([a, b, c])]  # the private copy isn't shown
    assert len(trashed) == 2 and signals == [trashed] and os.path.exists(private)
    kept = next(p for p in (a, b, c) if os.path.exists(p))
    assert set(page.tags.tags_of(kept)) == {"Sea", "Anna", "Trip"}
    assert not any(page.tags.tags_of(p) for p in trashed)
    assert all(p in page.log.toPlainText() for p in trashed)


@pytest.mark.parametrize("answer", [{"accept": False}, {"confirm": False},
                                    {"choose": lambda dlg: dlg._set_all("all")}])
def test_nothing_moves_without_choice_and_confirmation(qapp, page, copies, trashed, monkeypatch, answer):
    assert len(_answer(monkeypatch, **answer)) == 0
    _run(qapp, page)
    assert not trashed and all(map(os.path.exists, copies))


def test_private_folder_and_no_duplicates(qapp, page, copies, monkeypatch):
    seen = _answer(monkeypatch)
    page.source.setText(os.path.dirname(copies[3]))
    assert page.options().exclude == ()
    _run(qapp, page)
    assert not seen and "1 file checked" in page.phase.text()
    page.suggest_folder("elsewhere")  # the folder chosen by the user stays
    assert page.source.text() == os.path.dirname(copies[3])


def test_working_folder_inside_the_source_is_checked(copies, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path / "src" / "sub")
    src = str(tmp_path / "src")
    assert len(analyze(Options(src, src, threshold=-1)).groups[0]) == 4


def test_group_untouched_if_the_kept_photo_disappeared(copies, trashed):
    from datetime import datetime
    a, b, c, p = (MediaItem(x, datetime(2024, 1, 1), 1) for x in copies)
    os.remove(a.path)
    res = trash_duplicates([[a, b], [c, p]], [b.path, p.path])
    assert res.rejected == trashed == [p.path]
    assert [e[0] for e in res.errors] == [b.path] and os.path.exists(b.path)


def test_space_shown_follows_the_choices(qapp, page, copies):
    from datetime import datetime
    from hpm.ui.duplicates_dialog import DuplicatesDialog
    group = [MediaItem(x, datetime(2024, 1, 1), 1024) for x in copies[:3]]
    dlg = DuplicatesDialog([group], page.provider, show_space=True)
    assert "2 files · 2.0 KB" in dlg.space.text()
    dlg._set_all("all")
    qapp.processEvents()
    assert "0 files" in dlg.space.text()
    dlg.deleteLater()
