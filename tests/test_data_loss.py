"""Issues 48-57: cases in which photos, tags, albums, people or dates were lost."""
import os
import shutil
import threading
import time
from datetime import datetime

import numpy as np
import pytest

from hpm.core import faces as fc
from hpm.core import media, organizer, undo_organize
from hpm.core.organizer import Options
from hpm.core.rotate import rotate
from hpm.core.tags import TagStore

from test_undo_organize import name_face, trashed, window  # noqa: F401 - fixtures

DT = datetime(2024, 3, 9, 7, 5, 1)


def set_date(path, dt):
    os.utime(path, (dt.timestamp(),) * 2)


def names(groups):
    return [sorted(os.path.basename(m.path) for m in g) for g in groups]


# 48
def test_a_photo_is_not_its_own_duplicate(make_photo, tmp_path):
    dest = tmp_path / "Photos"
    make_photo("a.jpg", DT, folder=dest / "Import", pattern=True)
    opts = Options(str(dest / "Import"), str(dest), compare_destination=True)
    assert organizer.analyze(opts).groups == []
    make_photo("b.jpg", DT, folder=dest / "2024", pattern=True)
    assert names(organizer.analyze(opts).groups) == [["a.jpg", "b.jpg"]]


def test_duplicate_stays_if_the_kept_photo_disappears(make_photo, tmp_path, trashed):
    a, b = make_photo("a.jpg", DT, pattern=True), make_photo("b.jpg", DT, pattern=True)
    opts = Options(str(tmp_path / "src"), str(tmp_path / "out"), trash_rejected=True)
    an = organizer.analyze(opts)
    plan = organizer.plan(opts, [i for i in an.items if i.path == a])
    os.remove(a)
    res = organizer.execute(opts, plan, [b], groups=an.groups)
    assert os.path.exists(b) and not trashed and [p for p, _ in res.errors] == [a, b]


# 49
@pytest.mark.parametrize("other", ["photo", "date"])
def test_undoing_a_copy_checks_the_original(make_photo, tmp_path, trashed, other):
    a, journal = make_photo("a.jpg", DT), str(tmp_path / "j")
    opts = Options(str(tmp_path / "src"), str(tmp_path / "out"), copy=True, find_duplicates=False)
    res = organizer.execute(opts, organizer.plan(opts, organizer.analyze(opts).items), [], journal_path=journal)
    if other == "photo":
        make_photo("a.jpg", DT, size=(300, 200), color=(1, 2, 3))
    else:
        os.utime(a, (1e9, 1e9))
    undone = undo_organize.undo(journal, undo_organize.load(journal))
    assert not trashed and os.path.exists(res.done[0].target)
    assert undone.skipped[0][1] == "the original has changed: the copy stays"


# 50
def test_unreadable_photo_keeps_its_faces(make_photo, tmp_path, monkeypatch):
    store = fc.FaceStore(str(tmp_path / "f.sqlite"), str(tmp_path / "crops"))
    a, b, broken = make_photo("a.jpg"), make_photo("b.jpg"), str(tmp_path / "src" / "c.jpg")
    open(broken, "wb").write(b"not an image")
    emb = np.zeros(fc.EMB_DIM, np.float32)
    emb[0] = 1
    store.assign(store.add_detections(a, 1, 1, [fc.Detection((0, 0, 1, 1), 0.9, emb, None)]),
                 store.create_person("Anna").id)

    engine = object.__new__(fc.FaceEngine)  # without the models: they are not reached
    real_open = open

    def unplugged(path, *args, **kw):
        if str(path) in (a, b):
            raise OSError("device not ready")
        return real_open(path, *args, **kw)

    monkeypatch.setattr("builtins.open", unplugged)
    fc.analyze_paths(engine, store, [a, b, broken], None)
    monkeypatch.undo()
    assert store.persons()[0].faces == 1
    assert store.not_scanned([a, b, broken]) == [a, b]  # the corrupted one is not tried again every time

    class Moves:  # the photo is moved during the analysis
        def analyze(self, path):
            os.rename(path, path + ".bak")
            return []
    fc.analyze_paths(Moves(), store, [b], None)
    os.rename(b + ".bak", b)
    assert store.not_scanned([b]) == [b]
    store.close()


# 51, 52
def test_undo_leaves_the_tags_added_by_hand(qapp, window, make_photo):
    a, b, c = (make_photo(f"{n}.jpg") for n in "abc")
    name_face(window, a, "Anna")
    window.tags.add([b, c], "Anna")
    assert window.faces.undo()
    assert window.tags.tags_of(a) == [] and len(window.tags.paths_with(["Anna"])) == 2
    name_face(window, a, "Bob")
    assert window.faces.undo() and "Bob" not in window.tags.all_names()


def test_a_person_is_not_merged_with_itself(qapp, window, make_photo):
    from PySide6.QtWidgets import QPushButton

    from hpm.ui.people_page import ChoosePersonDialog
    name_face(window, make_photo("a.jpg"), "Anna")
    name_face(window, make_photo("b.jpg"), "Anna")
    first, second = sorted(window.faces.store.persons(), key=lambda p: p.label)
    dlg = ChoosePersonDialog(window.faces, "Anna", renaming=second.id)
    offered = [b.text() for b in dlg.findChildren(QPushButton) if "Merge" in b.text()]
    assert len(offered) == 1 and "“Anna”" in offered[0]
    window.faces.merge(first.id, first.id)
    assert len(window.faces.store.persons()) == 2


# 53
def test_a_new_photo_does_not_inherit(qapp, window, make_photo, tmp_path):
    out = tmp_path / "out"
    old = make_photo("March_2024.jpg", folder=out / "2024" / "March")
    window.tags.add([old], "Sea")
    os.remove(old)  # outside the app
    a = make_photo("a.jpg", DT)
    opts = Options(str(tmp_path / "src"), str(out), reserved=frozenset(window.tags.known_keys()))
    plan = organizer.plan(opts, organizer.analyze(opts).items)
    assert [os.path.basename(x.target) for x in plan] == ["March_2024_1.jpg"]
    # a photo that is already there with its own tags keeps its name
    window.tags.add([a], "Hills")
    opts = Options(str(tmp_path / "src"), str(tmp_path / "src"), folder_template="", name_template="a",
                   reserved=frozenset(window.tags.known_keys()))
    assert organizer.plan(opts, organizer.analyze(opts).items)[0].target == a


# 54
def test_tags_stay_on_a_disconnected_drive(make_photo, tmp_path, monkeypatch):
    store = TagStore(str(tmp_path / "t.sqlite"))
    a = make_photo("a.jpg")
    copy = str(tmp_path / "copy.jpg")
    shutil.copy2(a, copy)
    store.add([a], "Sea")
    album = store.create_album("X")
    store.add_to_album(album, [a])
    os.remove(a)
    monkeypatch.setattr("hpm.core.tags.volume_present", lambda p: False)
    assert store.relink([copy]) == 0 and store.tags_of(a) == ["Sea"]
    monkeypatch.setattr("hpm.core.tags.volume_present", lambda p: True)
    assert store.relink([copy]) == 1 and store.album_keys(album) == [store.key(copy)]
    store.close()


# 55, 56
@pytest.mark.parametrize("copy", [False, True])
@pytest.mark.parametrize("close", [False, True])
def test_discarded_duplicates_leave_their_tags(qapp, window, make_photo, tmp_path, monkeypatch, trashed, copy, close):
    """Also if the app is closed before the result arrives."""
    from PySide6.QtWidgets import QMessageBox

    from hpm.ui import organize_page
    page = window.organize
    make_photo("a.jpg", DT, pattern=True, size=(128, 96))
    make_photo("b.jpg", DT, pattern=True)
    a, b = (str(tmp_path / "src" / n) for n in ("a.jpg", "b.jpg"))
    window.tags.add([b], "Sea")
    album = window.tags.create_album("X")
    window.tags.add_to_album(album, [b])
    page.source.setText(str(tmp_path / "src"))
    page.dest.setText(str(tmp_path / "out"))
    page.copy_rb.setChecked(copy)
    page.find_dups.setChecked(True)
    page.find_faces.setChecked(False)
    page.rejected_action.setCurrentIndex(1)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: next(
        (b.click() for b in box.buttons() if b.text() == "Interrupt and close"), QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(organize_page.DuplicatesDialog, "exec",
                        lambda d: organize_page.DuplicatesDialog.DialogCode.Accepted)
    monkeypatch.setattr(organize_page.DuplicatesDialog, "rejected_paths", lambda d: [b])
    go = threading.Event()
    real = organizer.execute

    def execute(*args, **kw):
        res = real(*args, **kw)
        go.wait(10)
        return res

    monkeypatch.setattr(organizer, "execute", execute)
    if not close:
        go.set()
    page.start()
    end = time.time() + 15
    while not (trashed if close else page.phase.text().startswith("Done")):
        assert time.time() < end, page.phase.text()
        qapp.processEvents()
        time.sleep(0.01)
    if close:
        threading.Timer(0.3, go.set).start()
        assert window.close()
    store = TagStore(str(tmp_path / "data" / "tags.sqlite")) if close else window.tags
    new = str(next((tmp_path / "out").rglob("*.jpg")))
    assert trashed == [b] and store.tags_of(new) == ["Sea"] and store.tags_of(b) == []
    assert store.album_keys(album) == [store.key(a if copy else new)]
    if close:
        store.close()


def test_closing_during_the_face_analysis_keeps_the_tags(qapp, window, make_photo, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox
    a, b, c = (make_photo(f"{n}.jpg") for n in "abc")
    name_face(window, a, "Anna")
    emb = np.zeros(fc.EMB_DIM, np.float32)
    emb[0] = 1
    seen, go = threading.Event(), threading.Event()

    class Engine:
        def analyze(self, path):
            if path == c:
                seen.set()
                go.wait(10)
            return [fc.Detection((0, 0, 9, 9), 0.9, emb, None)]

    monkeypatch.setattr(fc, "FaceEngine", Engine)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: next(
        (b.click() for b in box.buttons() if b.text() == "Interrupt and close"), None))
    window.people.task = window.faces.analyze_task([b, c]).start()
    assert seen.wait(10)
    threading.Timer(0.3, go.set).start()
    assert window.close()
    store = TagStore(str(tmp_path / "data" / "tags.sqlite"))
    assert store.tags_of(b) == ["Anna"]
    store.close()


# 57
@pytest.mark.parametrize("copy", [False, True])
def test_the_date_in_the_name_is_kept(make_photo, tmp_path, trashed, copy):
    p, journal = make_photo("IMG-20190312-WA0001.jpg"), str(tmp_path / "j")
    before = os.stat(p).st_mtime
    opts = Options(str(tmp_path / "src"), str(tmp_path / "out"), copy=copy)
    res = organizer.execute(opts, organizer.plan(opts, organizer.analyze(opts).items), [], journal_path=journal)
    assert media.media_date(res.done[0].target) == datetime(2019, 3, 12)
    undone = undo_organize.undo(journal, undo_organize.load(journal))
    assert not undone.skipped and os.listdir(tmp_path / "src") == ["IMG-20190312-WA0001.jpg"]
    assert abs(os.stat(p).st_mtime - before) < 0.01


@pytest.mark.parametrize("name", ["a.png", "a.jpg"])
def test_rotating_keeps_the_file_date(make_photo, name):
    p = make_photo(name)
    set_date(p, datetime(2011, 3, 13, 10))
    for _ in range(4):
        old = os.stat(p).st_mtime
        rotate(p)
        assert media.media_date(p).date() == datetime(2011, 3, 13).date() and os.stat(p).st_mtime != old


def test_rotating_a_dated_photo(make_photo):
    p = make_photo("a.jpg", DT)
    set_date(p, datetime(2011, 3, 13, 10))
    rotate(p)
    assert media.media_date(p) == DT
