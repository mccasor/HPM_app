"""Issues 66-69: views that jump, slideshow, names of people, updates and closing."""
import os
import threading
import time
from datetime import datetime

import numpy as np
import pytest
from PIL import Image

from hpm.core import export, selfupdate
from hpm.core import faces as fc
from hpm.core.library import Entry
from hpm.core.tags import FAVORITE

from test_serious_bugs import library, wait  # noqa: F401 - fixtures
from test_undo_organize import name_face, trashed, window  # noqa: F401 - fixtures

DT = datetime(2024, 3, 9, 7, 5, 1)


# --- 66: library ---
@pytest.mark.parametrize("mode", ["all", "month", "untagged"])
def test_the_view_stays_where_it_was(qapp, library, mode):
    lib = library
    if mode == "all":
        grid = lib.all_grid
    elif mode == "month":
        lib.set_mode(2)
        grid = lib.date_grid
    else:
        lib.mode_group.button(3).setChecked(True)
        lib.set_mode(3)
        lib.tag_list.item(0).setSelected(True)
        grid = lib.tag_grid
    lib.mode_group.button({"all": 1, "month": 2, "untagged": 3}[mode]).setChecked(True)
    lib.zoom.setValue(lib.zoom.maximum())
    qapp.processEvents()
    bar = grid.verticalScrollBar()
    assert len(grid.model_.items) == 60 and bar.maximum() > 300
    bar.setValue(300)
    grid.setCurrentIndex(grid.model_.index(40))
    pos = bar.value()
    if mode == "untagged":
        lib.tags.add([grid.model_.items[40].path], "Sea")
    else:
        lib.toggle_private(grid)
    qapp.processEvents()
    assert len(grid.model_.items) == 59 and abs(bar.value() - pos) <= 80 and bar.value() > 200
    lib.load(lib.root)  # reading it again doesn't move it either
    pos = bar.value()
    wait(qapp, lambda: lib.task is None)
    qapp.processEvents()
    assert bar.value() == pos


def test_no_selection_bar_on_an_empty_view(qapp, library):
    lib = library
    lib.mode_group.button(3).setChecked(True)
    lib.tags.add([lib.public[0].path], "Sea")
    lib.set_mode(3)
    lib.tag_list.item(1).setSelected(True)
    lib.tag_grid.selectAll()
    assert not lib.sel_bar.isHidden()
    lib.tag_list.clearSelection()
    assert not lib.tag_grid.model_.items and lib.sel_bar.isHidden()


def test_thumbnail_of_a_photo_rotated_quickly(qapp, make_photo, tmp_path, monkeypatch):
    from hpm.core import thumbs
    from hpm.core.rotate import rotate
    from hpm.ui.thumbnails import ThumbnailProvider
    path = make_photo("a.jpg", size=(200, 100))
    provider = ThumbnailProvider(str(tmp_path / "cache"))
    real, started, go = thumbs.make_thumbnail, threading.Event(), threading.Event()
    results = []

    def slow_first(*args):
        first = not started.is_set()
        out = real(*args)
        started.set()
        if first:
            go.wait(10)
        results.append(out)
        return out

    monkeypatch.setattr(thumbs, "make_thumbnail", slow_first)
    assert provider.get(path) is None and started.wait(10)
    rotate(path)
    provider.invalidate(path)
    assert provider.get(path) is None
    wait(qapp, lambda: results)
    go.set()
    wait(qapp, lambda: len(results) == 2)
    for _ in range(20):
        qapp.processEvents()
        time.sleep(0.005)
    pm = provider.get(path)
    assert pm.height() > pm.width()


def test_rotating_always_changes_the_date_of_the_file(make_photo):
    from hpm.core.rotate import rotate
    for i, dt in enumerate([None, DT] * 25):  # just created: within one step of the clock
        path = make_photo(f"{i}.jpg", dt)
        before = os.stat(path).st_mtime
        rotate(path)
        assert os.stat(path).st_mtime != before


def test_favorites_are_not_renamed(qapp, library, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    lib, said = library, []
    lib.tags.toggle_favorite([lib.public[0].path])
    lib.show_favorites()
    monkeypatch.setattr(QMessageBox, "information", lambda *a: said.append(a[2]))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: pytest.fail("asked"))
    lib._rename_tag()
    assert said == ["Favorites can't be renamed."] and FAVORITE in lib.tags.all_names()


# --- 67: slideshow, albums, export ---
@pytest.fixture
def show(qapp, window, make_photo):
    from hpm.ui.viewer import Viewer
    from PySide6.QtCore import Qt
    video = os.path.join(os.path.dirname(make_photo("a.jpg", DT)), "v.mp4")
    open(video, "wb").write(b"video")
    entries = [Entry(make_photo("a.jpg", DT), DT, 0), Entry(video, DT, 0)]
    made = []

    def make(slideshow=True):
        v = Viewer(entries, 0, window.library.provider, tags=window.tags, slideshow=slideshow)
        v.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        v.show()
        made.append(v)
        return v

    yield make
    for v in made:
        v.close()


def test_slideshow_waits_for_the_tags(qapp, show, monkeypatch):
    from hpm.ui import viewer
    v, seen = show(), []
    assert v._next_slide.isActive()
    monkeypatch.setattr(viewer, "run_modal", lambda dlg: seen.append((v._next_slide.isActive(), v._paused)))
    v.edit_tags()
    assert seen == [(False, True)] and v._next_slide.isActive() and not v._paused
    v._space()
    v.edit_tags()  # it was already paused: it stays so
    assert v._paused and not v._next_slide.isActive()


def test_pause_stays_when_a_video_comes(qapp, show, monkeypatch):
    from hpm.ui import viewer
    played = []
    monkeypatch.setattr(viewer.VideoPanel, "play", lambda self, path, paused=False: played.append(paused))
    v = show()
    v._space()
    v.step(1)
    assert played == [True] and v._paused and v.caption.text().endswith("Paused")
    v.step(-1)
    v._space()
    v.step(1)
    assert played == [True, False]
    v._only_slides = False
    v._space()
    v.stop_slideshow()
    v.step(-1)
    v.step(1)
    assert played[-1] is False  # the pause was that of the slideshow


@pytest.mark.parametrize("only_slides", [True, False])
def test_f_ends_the_slideshow(qapp, show, only_slides):
    v = show(only_slides)
    if not only_slides:
        v.start_slideshow()
    v._toggle_full()
    assert not v.isVisible() if only_slides else (not v.bar.isHidden() and not v.slideshow)


def test_album_with_zip_in_its_name(qapp, window, make_photo, tmp_path):
    from hpm.ui.export_dialog import ExportDialog
    a = make_photo("a.jpg", DT)
    dlg = ExportDialog(window.settings, 1, 0, "Trip.zip")
    dlg.folder.setText(str(tmp_path))
    dlg.as_folder.setChecked(True)
    assert not dlg.zipped()
    res = export.export([a], dlg.target(), dlg.options(), new_folder=True, zipped=False)
    assert res.path == str(tmp_path / "Trip.zip") and os.listdir(res.path) == ["001_a.jpg"]
    dlg.as_zip.setChecked(True)
    assert dlg.zipped() and dlg.target() == str(tmp_path / "Trip.zip")
    res = export.export([a], dlg.target(), dlg.options(), zipped=True)
    assert res.path == str(tmp_path / "Trip_1.zip") and os.path.isfile(res.path)
    # a folder of the user that ends in .zip is still a folder
    res = export.export([a], str(tmp_path / "Trip.zip"), export.Options(), zipped=False)
    assert res.files == ["a.jpg"] and len(os.listdir(tmp_path / "Trip.zip")) == 2


def test_it_is_said_that_bmp_and_gif_are_not_resized(qapp, window):
    from hpm.ui.export_dialog import ExportDialog
    dlg = ExportDialog(window.settings, 1, 0)
    assert "BMP" not in dlg.note.text()
    dlg.size.setCurrentIndex(1)
    assert "BMP" in dlg.note.text()
    dlg.format.setCurrentIndex(1)
    assert "BMP" not in dlg.note.text()


# --- 68: people ---
def add_faces(window, path, n):
    embs = np.eye(n, fc.EMB_DIM, dtype=np.float32)
    st = os.stat(path)
    return window.faces.store.add_detections(path, st.st_mtime, st.st_size, [
        fc.Detection((i, 0, 9, 9), 0.9, e, None) for i, e in enumerate(embs)])


def test_double_click_opens_the_photo_of_that_face(qapp, window, make_photo, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from hpm.ui import people_page, viewer
    a, b = make_photo("a.jpg"), make_photo("b.jpg")
    first, second = add_faces(window, a, 1), add_faces(window, b, 2)
    opened, said = [], []
    monkeypatch.setattr(people_page, "run_modal", lambda v: opened.append(v.current.name))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: said.append(args[2]))
    people_page.open_photo_of_face(window.faces.store, first + second, second[1], None, window.tags, window)
    assert opened == ["b.jpg"]

    def removed():  # an antivirus may keep a new file open for a moment
        try:
            os.remove(b)
        except PermissionError:
            return False
        return True

    wait(qapp, removed, 5)
    people_page.open_photo_of_face(window.faces.store, first + second, second[0], None, window.tags, window)
    assert opened == ["b.jpg"] and len(said) == 1 and "b.jpg" in said[0]


def test_only_the_case_of_a_name_changes(qapp, window, make_photo):
    a, b = make_photo("a.jpg"), make_photo("b.jpg")
    name_face(window, a, "anna")
    name_face(window, b, "anna")
    first, second = sorted(window.faces.store.persons(), key=lambda p: p.label)
    window.faces.rename(first.id, "Anna")
    assert window.tags.tags_of(a) == ["Anna"]
    window.faces.rename(second.id, "Anna")
    assert window.tags.tags_of(b) == ["Anna_1"]
    assert window.faces.undo() and window.tags.tags_of(b) == ["anna_1"]


@pytest.mark.parametrize("answer", ["merge", "cancel", "new"])
def test_renaming_the_tag_of_a_person_asks(qapp, library, monkeypatch, answer):
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    from hpm.ui import people_page
    lib, w = library, library.window()
    a, b = lib.public[0].path, lib.public[1].path
    name_face(w, a, "Anna")
    name_face(w, b, "Bob")
    anna = w.faces.store.person_by_label("Anna")

    def choose(dlg):
        if answer == "merge":
            dlg._pick(anna.id)
        elif answer == "new":
            dlg._new()
        return dlg.result()

    monkeypatch.setattr(people_page.ChoosePersonDialog, "exec", choose)
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kw: ("Anna", True))
    monkeypatch.setattr(lib, "_one_selected_tag", lambda: "Bob")
    lib._rename_tag()
    assert w.tags.tags_of(b) == {"merge": ["Anna"], "cancel": ["Bob"], "new": ["Anna_1"]}[answer]
    assert len(w.faces.store.persons()) == (1 if answer == "merge" else 2)
    # also when the name is that of a normal tag
    w.tags.add([lib.public[5].path], "Sea")
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: asked.append(args[2]) or QMessageBox.StandardButton.No)
    people_page.rename_person(w.faces, anna.id, "Sea", w)
    assert "Sea_1" in asked[0] and w.tags.tags_of(a) == ["Anna"]


def test_groups_to_identify_stay_in_place(qapp, window, make_photo):
    from hpm.ui import people_page
    page = window.people
    window.show_page(page)
    n = 2 * people_page.FILL_BATCH + 50
    ids = []
    embs = np.random.default_rng(1).normal(size=(n, fc.EMB_DIM)).astype(np.float32)
    embs /= np.linalg.norm(embs, axis=1, keepdims=True)
    path = make_photo("a.jpg")
    ids = window.faces.store.add_detections(path, 1, 1, [fc.Detection((0, 0, 9, 9), 0.9, e, None) for e in embs])
    page.tab_btns[1].setChecked(True)
    page.refresh()
    wait(qapp, lambda: page.unknown.count() == len(page._groups))
    assert page.unknown.count() > 2 * people_page.FILL_BATCH
    qapp.processEvents()
    bar = page.unknown.verticalScrollBar()
    bar.setValue(int(bar.maximum() * 0.9))
    pos = bar.value()
    window.faces.ignore(ids[:1])
    page.refresh()
    assert bar.value() == pos > 0
    wait(qapp, lambda: page.unknown.count() == len(page._groups))
    qapp.processEvents()
    assert bar.value() == pos


# --- 69: updates and closing ---
def test_continue_after_restart_now(qapp, window, monkeypatch, tmp_path):
    """The update is installed on exit, but the app doesn't open again by itself."""
    from PySide6.QtWidgets import QMessageBox

    from hpm.core import updates
    monkeypatch.setattr(selfupdate, "_pending", None)
    monkeypatch.setattr(updates, "download", lambda *a, **k: "x")
    monkeypatch.setattr(selfupdate, "stage", lambda *a: "staged")
    monkeypatch.setattr(QMessageBox, "exec", lambda box: next(
        b.click() for b in box.buttons() if b.text() in ("Restart now", "Continue")))
    monkeypatch.setattr(window, "_running_work", lambda: ["something"])
    rel = updates.Release("9.9.9", "")
    window.install_update(rel, updates.Asset("x", "", 1, "0"), "app")
    wait(qapp, lambda: selfupdate._pending and "9.9.9" in window.statusBar().currentMessage())
    assert window.isVisible() and selfupdate._pending == ("app", "staged", False)
    monkeypatch.setattr(window, "_running_work", lambda: [])
    window.install_update(rel, updates.Asset("x", "", 1, "0"), "app")
    wait(qapp, lambda: not window.isVisible())
    assert selfupdate._pending == ("app", "staged", True)


def test_two_updates_on_macos_start_a_single_script(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(selfupdate, "_pending", None)
    monkeypatch.setattr(selfupdate.sys, "platform", "darwin")
    monkeypatch.setattr(selfupdate, "_replace_after_exit", lambda *a: started.append(a))
    selfupdate.apply_on_exit("app", "one", relaunch=False)
    with pytest.raises(Exception):  # the second one can't be prepared: the first, overwritten, isn't installed
        selfupdate.stage(str(tmp_path / "missing.dmg"), str(tmp_path / "app"), "2")
    assert not selfupdate.apply_pending()
    selfupdate.apply_on_exit("app", "two", relaunch=False)
    selfupdate.apply_on_exit("app", "two", relaunch=True)
    assert selfupdate.apply_pending() and not selfupdate.apply_pending()
    assert started == [("app", "two", True, os.getpid())]


def test_closing_does_not_wait_for_the_update_check(qapp, window, monkeypatch):
    from hpm.core import updates
    asked, go = threading.Event(), threading.Event()
    monkeypatch.setattr(updates, "latest_release", lambda v: asked.set() or go.wait(8))
    window.check_updates(manual=False)
    assert asked.wait(5)
    start = time.time()
    assert window.close() and time.time() - start < 3
    go.set()


@pytest.mark.parametrize("started", [True, False])
def test_language_chosen_before_cancelling_a_restore(qapp, window, monkeypatch, started):
    from PySide6.QtWidgets import QDialog

    from hpm import app
    changed = []

    class Settings(QDialog):
        GENERAL, language, restore = 0, "it", True

        def __init__(self, *args):
            super().__init__()

        def exec(self):
            return 1

    monkeypatch.setattr(app, "SettingsDialog", Settings)
    monkeypatch.setattr(window, "choose_restore", lambda: started)
    monkeypatch.setattr(window, "change_language", changed.append)
    window.show_settings(0)
    assert changed == ([] if started else ["it"])
    if started:  # and it failed afterwards
        window._keep_chosen_language()
        assert changed == ["it"]
