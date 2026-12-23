"""Undoing the last organization: files, companion files, folders, tags and faces."""
import os
import time
from datetime import datetime

import numpy as np
import pytest

from hpm.core import organizer, undo_organize
from hpm.core.faces import EMB_DIM, Detection
from hpm.core.organizer import Options

DT = datetime(2024, 3, 9, 7, 5, 1)


def tree(root):
    """{relative path: content} of all the files, plus the folders."""
    out = {}
    for d, dirs, files in os.walk(root):
        out.update({os.path.relpath(os.path.join(d, n), root): None for n in dirs})
        for n in files:
            with open(os.path.join(d, n), "rb") as f:
                out[os.path.relpath(os.path.join(d, n), root)] = f.read()
    return out


@pytest.fixture
def trashed(monkeypatch):
    gone = []

    def fake(path):
        os.remove(path)
        gone.append(path)

    monkeypatch.setattr("hpm.core.fsutil._send2trash", fake)
    return gone


@pytest.fixture
def setup(make_photo, tmp_path):
    src, out, journal = tmp_path / "src", tmp_path / "out", str(tmp_path / "data" / undo_organize.FILE_NAME)
    make_photo("IMG_1.JPG", DT)
    make_photo("IMG_2.jpg", datetime(2023, 8, 1), color=(1, 200, 3))
    (src / "sub").mkdir()
    os.replace(src / "IMG_2.jpg", src / "sub" / "IMG_2.jpg")
    (src / "IMG_1.aae").write_bytes(b"edits")
    (src / "IMG_1.mov").write_bytes(b"live")

    def run(cancelled=None, **kw):
        opts = Options(str(src), str(out), find_duplicates=False, **kw)
        return organizer.execute(opts, organizer.plan(opts, organizer.analyze(opts).items), [],
                                 cancelled=cancelled, journal_path=journal)

    return src, out, journal, run


def test_everything_goes_back(setup):
    src, out, journal, run = setup
    before = tree(src)
    res = run()
    assert len(res.done) == 3 and not res.errors and "IMG_1.JPG" not in tree(src)
    rec = undo_organize.load(journal)  # read from disk, as after closing the app
    assert undo_organize.check(rec).files == 3
    os.rmdir(src / "sub")  # even if a source folder, now empty, has been removed
    undone = undo_organize.undo(journal, rec)
    assert not undone.skipped and len(undone.pairs) == 3
    assert tree(src) == before and not out.exists() and not os.path.exists(journal)


def test_copies_go_to_the_trash(setup, trashed):
    src, out, journal, run = setup
    before = tree(src)
    run(copy=True)
    os.remove(src / "sub" / "IMG_2.jpg")  # its copy is now the only one: it must stay
    undone = undo_organize.undo(journal, undo_organize.load(journal))
    assert len(trashed) == 3 and len(undone.pairs) == 2
    assert [why for _, why in undone.skipped] == ["the original is no longer there: the copy stays"]
    left = tree(out)
    assert before[os.path.join("sub", "IMG_2.jpg")] in left.values() and len(left) == 3  # two folders, one photo
    assert not os.path.exists(journal)


def test_changed_files_are_left_alone(setup):
    src, out, journal, run = setup
    run()
    photo = next(p for p in out.rglob("*.jpg") if "2024" in str(p))
    photo.write_bytes(b"modified")
    other = next(p for p in out.rglob("*.jpg") if "2023" in str(p))
    (src / "sub" / "IMG_2.jpg").write_bytes(b"new one")  # the previous place is taken
    before = tree(out)
    rec = undo_organize.load(journal)
    undone = undo_organize.undo(journal, rec)
    assert not undone.pairs and tree(out) == before
    assert (src / "sub" / "IMG_2.jpg").read_bytes() == b"new one"
    why = dict(undone.skipped)
    assert why[str(photo)] == "modified after the organization"
    assert why[str(other)] == "there is another file in its previous place"
    # the video and the edits of the photo keep the same name as the photo
    assert sum(w.startswith("stays together with") for w in why.values()) == 2
    # once the place is free it can be undone: the record is still there
    os.remove(src / "sub" / "IMG_2.jpg")
    undone = undo_organize.undo(journal, undo_organize.load(journal))
    assert [s for _, s in undone.pairs] == [str(src / "sub" / "IMG_2.jpg")]
    assert not os.path.exists(journal)


def test_missing_file_and_folder_with_other_files(setup):
    src, out, journal, run = setup
    run()
    folder = next(p for p in out.rglob("*.mov")).parent
    os.remove(next(folder.glob("*.mov")))
    (folder / "mine.txt").write_text("x")
    undone = undo_organize.undo(journal, undo_organize.load(journal))
    assert [w for _, w in undone.skipped] == ["no longer there: moved or deleted"]
    assert (src / "IMG_1.JPG").exists() and (src / "IMG_1.aae").exists()
    assert (folder / "mine.txt").exists() and len(list(out.iterdir())) == 1


def test_interrupted_organization_and_undo(setup):
    src, out, journal, run = setup
    before = tree(src)
    calls = iter([False, True])
    assert len(run(cancelled=lambda: next(calls, True)).done) == 1
    with open(journal, "a") as f:
        f.write('{"src": "half')  # the app was closed while writing
    run_undo = iter([True])
    rec = undo_organize.load(journal)
    undo_organize.undo(journal, rec, cancelled=lambda: next(run_undo, True))
    assert os.path.exists(journal)  # interrupted: it can be resumed
    undo_organize.undo(journal, undo_organize.load(journal))
    assert tree(src) == before


def test_only_a_real_organization_replaces_the_record(setup, monkeypatch):
    src, out, journal, run = setup
    run(cancelled=lambda: True)
    assert undo_organize.load(journal) is None and os.listdir(os.path.dirname(journal)) == []
    run()
    first = open(journal).read()
    run()  # nothing left to organize
    assert open(journal).read() == first

    def broken(*a):
        raise OSError("in use")

    (src / "new.jpg").write_bytes(b"x")
    monkeypatch.setattr(organizer, "transfer", broken)
    assert run().errors
    assert open(journal).read() == first and os.listdir(os.path.dirname(journal)) == [undo_organize.FILE_NAME]


def test_file_that_failed_is_not_undone(setup, monkeypatch):
    src, out, journal, run = setup
    real = organizer.transfer
    monkeypatch.setattr(organizer, "transfer", lambda s, d, c: real(s, d, c) if s.endswith(("JPG", "mov", "aae"))
                        else (_ for _ in ()).throw(OSError("in use")))
    run()
    assert len(undo_organize.load(journal).moves) == 3


# --- interface ---
@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings, QStandardPaths, Qt
    from hpm import app
    s = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    s.setValue("updates/auto", False)
    s.setValue("language", "en")
    monkeypatch.setattr(app, "QSettings", lambda: s)
    monkeypatch.setattr(QStandardPaths, "writableLocation", lambda _: str(tmp_path / "data"))
    os.makedirs(tmp_path / "data", exist_ok=True)
    w = app.MainWindow()
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.show()
    w.show_page(w.organize)
    yield w
    w.close()


def name_face(w, path, name):
    st, emb = os.stat(path), np.zeros(EMB_DIM, np.float32)
    emb[0] = 1
    ids = w.faces.store.add_detections(path, st.st_mtime, st.st_size, [Detection((0, 0, 9, 9), 0.9, emb, None)])
    if name:
        w.faces.assign_new(ids, name)
    return ids


@pytest.mark.parametrize("copy", [False, True])
def test_undo_from_the_page(qapp, window, make_photo, tmp_path, monkeypatch, trashed, copy):
    from PySide6.QtWidgets import QMessageBox
    page = window.organize
    path = make_photo("a.jpg", DT)
    window.tags.add([path], "Sea")
    name_face(window, path, None)
    assert not page.undo_btn.isVisible()
    page.source.setText(str(tmp_path / "src"))
    page.dest.setText(str(tmp_path / "out"))
    page.copy_rb.setChecked(copy)
    page.find_dups.setChecked(False)
    page.find_faces.setChecked(False)
    asked = []

    def click(box):
        asked.append((box.text(), box.informativeText()))
        b = next((b for b in box.buttons() if b.text() == "Put it back as it was"), None)
        if b is None:
            return QMessageBox.StandardButton.Yes
        b.click()

    monkeypatch.setattr(QMessageBox, "exec", click)

    def wait(text):
        end = time.time() + 15
        while not page.phase.text().startswith(text):
            assert time.time() < end, page.phase.text()
            qapp.processEvents()
            time.sleep(0.01)

    page.start()
    wait("Done")
    assert page.undo_btn.isVisible()
    new = str(next((tmp_path / "out").rglob("*.jpg")))
    # tags and names given after the organization follow the file back
    window.tags.add([new], "Holidays")
    face = window.faces.store._db.execute("SELECT id FROM faces WHERE key = ?", (window.tags.key(new),)).fetchone()[0]
    window.faces.assign_new([face], "Anna")
    page.undo_btn.click()
    wait("Undone")
    assert asked[-1][0].startswith("Undo the organization of ")
    assert ("1 copy will be moved" if copy else "1 file will go back") in asked[-1][1]
    assert os.path.exists(path) and not (tmp_path / "out").exists() and len(trashed) == copy
    assert window.tags.tags_of(path) == ["Sea", "Holidays", "Anna"] and window.tags.tags_of(new) == []
    assert window.faces.store.labels_of_key(path) == ["Anna"] and window.faces.store.count_faces([new]) == (0, 0)
    assert not page.undo_btn.isVisible()
