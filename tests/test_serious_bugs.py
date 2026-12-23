"""Issues 58-65: lost clicks, wrong dates, system folders, read-only files, slowness, photos that come back."""
import os
import shutil
import stat
import struct
import threading
import time
import zipfile
from datetime import datetime

import pytest

from hpm.core import export, fsutil, media, organizer
from hpm.core.library import Entry, scan_library, subfolders
from hpm.core.organizer import MediaItem, Options
from hpm.core.tags import TagStore, fingerprint

from test_undo_organize import trashed, window  # noqa: F401 - fixtures

DT = datetime(2024, 3, 9, 7, 5, 1)


def wait(qapp, pred, timeout=10.0):
    end = time.time() + timeout
    while not pred():
        assert time.time() < end, "timed out"
        qapp.processEvents()
        time.sleep(0.01)


@pytest.fixture
def library(qapp, window, make_photo, tmp_path):
    for i in range(60):
        make_photo(f"p{i:02d}.jpg", datetime(2024, 3, 1, 10, i))
    lib = window.library
    window.show_page(lib)
    lib.mode_group.button(1).setChecked(True)
    lib.load(str(tmp_path / "src"))
    wait(qapp, lambda: lib.task is None and len(lib.entries) == 60)
    lib.set_mode(1)
    qapp.processEvents()
    return lib


# 58
def test_a_double_click_does_not_fall_on_the_selection_bar(qapp, library, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    # QTest leaves the button pressed after a double click
    monkeypatch.setattr(QApplication, "mouseButtons", lambda: Qt.MouseButton.NoButton)
    lib, grid = library, library.all_grid
    opened = []
    grid.activatedItem.disconnect()
    grid.activatedItem.connect(opened.append)
    for scrolled in (0, 50):
        grid.verticalScrollBar().setValue(scrolled)
        spot = grid.visualRect(grid.model_.index(1)).center()
        photo, on_screen = grid.indexAt(spot), grid.viewport().mapTo(lib, spot)
        QTest.mouseClick(grid.viewport(), Qt.MouseButton.LeftButton, pos=spot)
        qapp.processEvents()
        assert lib.sel_bar.isHidden() and grid.indexAt(grid.viewport().mapFrom(lib, on_screen)) == photo
        QTest.mouseDClick(grid.viewport(), Qt.MouseButton.LeftButton, pos=spot)
        wait(qapp, lambda: opened)
        assert opened.pop().path == grid.model_.items[1].path
        wait(qapp, lambda: not lib.sel_bar.isHidden())
        qapp.processEvents()
        # the photos have not moved on the screen
        assert grid.indexAt(grid.viewport().mapFrom(lib, on_screen)) == photo
        assert not grid.popup.isVisible() or scrolled
        grid.clearSelection()
        qapp.processEvents()
        assert lib.sel_bar.isHidden() and grid.verticalScrollBar().value() == scrolled
    grid.selectAll()  # from the keyboard: at once
    assert not lib.sel_bar.isHidden()


# 59
@pytest.mark.parametrize("dialog", ["organize", "library"])
def test_enter_only_adds_the_tag(qapp, window, make_photo, dialog):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from hpm.ui.tags_ui import TagDialog, TagPhotosDialog
    entries = [Entry(make_photo(n), DT, 0) for n in ("a.jpg", "b.jpg")]
    window.tags.add([entries[0].path], "Hills")
    if dialog == "organize":
        dlg = TagPhotosDialog(window.tags, window.library.provider, entries, "x")
    else:
        dlg = TagDialog(window.tags, [entries[0].path])
    dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    dlg.show()
    if dialog == "organize":
        dlg.grid.setCurrentIndex(dlg.grid.model_.index(0))
    for name in ("Sea", "Sun"):
        dlg.panel.edit.setFocus()
        dlg.panel.edit.setText(name)
        QTest.keyClick(dlg.panel.edit, Qt.Key.Key_Return)
        qapp.processEvents()
    assert window.tags.tags_of(entries[0].path) == ["Hills", "Sea", "Sun"]
    assert window.tags.tags_of(entries[1].path) == [] and dlg.isVisible()
    dlg.close()


# 60
def test_a_wrong_date_does_not_stop_the_reading(make_photo, tmp_path):
    good = make_photo("a.jpg", DT)
    old = make_photo("b.jpg")
    os.utime(old, (-5e8, -5e8))
    video = tmp_path / "src" / "c.mp4"
    mvhd = struct.pack(">I4sB3xQQIQ", 44, b"mvhd", 1, 2 ** 63, 0, 1, 1) + b"\0" * 4
    video.write_bytes(struct.pack(">I4s", len(mvhd) + 8, b"moov") + mvhd)
    assert {e.path for e in scan_library(str(tmp_path / "src"))} == {good, old, str(video)}
    assert len(organizer.analyze(Options(str(tmp_path / "src"), str(tmp_path / "out"))).items) == 3
    assert media._from_timestamp(-86400 * 366).year in (1968, 1969)
    assert media._from_timestamp(1e20) == datetime(1970, 1, 1)


# 61
def test_windows_system_folders_are_skipped(make_photo, tmp_path):
    a = make_photo("a.jpg")
    for name in ("$RECYCLE.BIN", "System Volume Information"):
        make_photo("deleted.jpg", folder=tmp_path / "src" / name / "S-1-5")
    (tmp_path / "src" / "$mine").mkdir()
    assert list(media.iter_media(tmp_path / "src")) == [a]
    assert subfolders(str(tmp_path / "src")) == [str(tmp_path / "src" / "$mine")]


# 62
@pytest.mark.parametrize("zipped", [True, False])
def test_export_of_read_only_files(make_photo, tmp_path, zipped):
    a, b = make_photo("a.jpg", DT), str(tmp_path / "src" / "v.mp4")
    open(b, "wb").write(b"video")
    for p in (a, b):
        os.chmod(p, stat.S_IREAD)
    out = tmp_path / "out"
    out.mkdir()
    res = export.export([a, b], str(out / "x.zip" if zipped else out), export.Options(format="png"))
    for p in (a, b):
        assert not os.stat(p).st_mode & stat.S_IWRITE
        os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
    assert res.files == ["a.png", "v.mp4"] and not res.errors
    assert sorted(os.listdir(out)) == (["x.zip"] if zipped else res.files)
    if zipped:
        assert zipfile.ZipFile(out / "x.zip").testzip() is None


# 64
def test_read_only_file_moved_to_another_drive(make_photo, tmp_path, monkeypatch):
    def other_drive(src, dst):
        raise OSError(18, "cross-device link")

    monkeypatch.setattr(fsutil.os, "rename", other_drive)
    monkeypatch.setattr(fsutil.errno, "EXDEV", 18)
    a, b = make_photo("a.jpg"), str(tmp_path / "b.jpg")
    os.chmod(a, stat.S_IREAD)
    fsutil.transfer(a, b, False)
    assert not os.path.exists(a) and os.path.exists(b)

    real = os.remove

    def in_use(path):
        if path == b:
            raise PermissionError("in use")
        real(path)

    monkeypatch.setattr(fsutil.os, "remove", in_use)
    c = str(tmp_path / "c.jpg")
    with pytest.raises(PermissionError):
        fsutil.transfer(b, c, False)
    assert os.path.exists(b) and not os.path.exists(c)
    assert not os.stat(b).st_mode & stat.S_IWRITE  # as it was
    monkeypatch.undo()
    os.chmod(b, stat.S_IWRITE | stat.S_IREAD)


# 63
def test_plan_of_many_photos_with_the_same_name(tmp_path):
    items = [MediaItem(str(tmp_path / "src" / f"x{i}.jpg"), DT, 1) for i in range(3000)]
    opts = Options(str(tmp_path / "src"), str(tmp_path / "out"))
    start = time.perf_counter()
    plan = organizer.plan(opts, items)
    assert time.perf_counter() - start < 10  # it was about a minute
    names = [os.path.basename(a.target) for a in plan]
    assert names[:3] == ["March_2024.jpg", "March_2024_1.jpg", "March_2024_2.jpg"] and names[-1] == "March_2024_2999.jpg"


@pytest.mark.parametrize("template", ["{month_name}_{year}", "{year}{n}", "{n}_{year}", "{year}-{month}_{n}"])
def test_organized_files_keep_their_name(make_photo, tmp_path, template):
    """Also the numbers after a gap, in whatever order the photos come."""
    src = tmp_path / "src"
    for i in range(14):
        make_photo(f"z{i}.jpg", datetime(2024, 3, 9, 7, i))
    opts = Options(str(src), str(src), folder_template="", name_template=template, find_duplicates=False)
    first = organizer.plan(opts, organizer.analyze(opts).items)
    organizer.execute(opts, first, [])
    os.remove(first[4].target)
    make_photo("a.jpg", datetime(2024, 3, 9, 6))  # older: it takes the free place
    again = {os.path.basename(a.item.path): a.target for a in organizer.plan(opts, organizer.analyze(opts).items)}
    assert again.pop("a.jpg") == first[4].target
    assert all(target == str(src / name) for name, target in again.items())


def test_many_photos_are_tagged_at_once(make_photo, tmp_path, monkeypatch):
    a = make_photo("a.jpg")
    paths = [str(tmp_path / "src" / f"{i}.jpg") for i in range(60)]
    for i, p in enumerate(paths):
        shutil.copy(a, p)
        with open(p, "ab") as f:
            f.write(bytes([i]))
    go = threading.Event()
    monkeypatch.setattr("hpm.core.tags.fingerprint", lambda p: go.wait(10) and fingerprint(p))
    db = str(tmp_path / "t.sqlite")
    store = TagStore(db)
    store.add(paths, "Sea")
    album = store.create_album("X")
    store.add_to_album(album, paths)
    assert len(store.paths_with(["Sea"])) == 60 and not go.is_set()  # without waiting for the files
    store.close()
    go.set()
    # closed before the fingerprints were ready: they are computed at the next opening
    store = TagStore(db)
    store.relink([])
    end = time.time() + 10
    while store._db.execute("SELECT COUNT(*) FROM photos, album_photos USING (key) WHERE photos.fp IS NULL "
                            "OR album_photos.fp IS NULL").fetchone()[0]:
        assert time.time() < end
        time.sleep(0.01)
    moved = str(tmp_path / "moved.jpg")
    os.rename(paths[7], moved)
    assert store.relink([moved]) == 1 and store.tags_of(moved) == ["Sea"]
    store.close()


def test_deleting_many_photos(qapp, library, trashed, monkeypatch):
    lib = library
    counts = []
    real = lib.view_count.setText
    monkeypatch.setattr(lib.view_count, "setText", lambda t: (counts.append(t), real(t)))
    gone = [e.path for e in lib.public[::2]]
    kept = [e.path for e in lib.public[1::2]]
    lib._remove_entries(gone)
    assert [e.path for e in lib.all_grid.model_.items] == kept and counts == ["30 photos"]


# 65
@pytest.mark.parametrize("action", ["delete", "private"])
def test_changes_made_while_reading_are_not_lost(qapp, library, monkeypatch, tmp_path, trashed, action):
    from hpm.ui import library_page
    lib = library
    read, go = threading.Event(), threading.Event()
    real = library_page.scan_library

    def slow(*args, **kw):
        out = real(*args, **kw)
        read.set()
        go.wait(10)
        return out

    monkeypatch.setattr(library_page, "scan_library", slow)
    lib.load(lib.root)
    assert read.wait(10)
    path = lib.public[0].path
    if action == "delete":
        fsutil.trash(path)
        lib.dates.update_seen(lib.root, removed=[path])
        lib._remove_entries([path])
    else:
        lib.all_grid.setCurrentIndex(lib.all_grid.model_.index(0))
        lib.toggle_private()
    go.set()
    wait(qapp, lambda: lib.task is None)
    assert path not in {e.path for e in lib.entries} and len(lib.public) == 59
    assert len(lib.entries) == (59 if action == "delete" else 60)
    assert lib.changes_bar.isHidden()
