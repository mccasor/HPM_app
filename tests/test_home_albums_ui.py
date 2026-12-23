"""Home page, slideshow, albums and export in the interface."""
import os
import time
from datetime import date, datetime, timedelta

import pytest
from PIL import Image

from hpm import i18n
from hpm.core import memories
from hpm.core.library import Entry
from hpm.core.tags import FAVORITE


def entry(y, m, d, name="a.jpg", h=10):
    return Entry(f"/{y}-{m}-{d}-{h}-{name}", datetime(y, m, d, h), 0)


# --- memories ---
def test_on_this_day():
    today = date(2026, 12, 23)
    e = [entry(2023, 12, 23, h=18), entry(2023, 12, 23, h=9), entry(2020, 12, 23), entry(2026, 12, 23),
         entry(2023, 12, 22), entry(2023, 11, 23)]
    assert memories.on_this_day(e, today) == [(2023, [e[1], e[0]]), (2020, [e[2]])]


def test_leap_day():
    leap = entry(2024, 2, 29)
    assert memories.on_this_day([leap], date(2026, 2, 28)) == []
    assert memories.nearby([leap], date(2026, 2, 28)) == [[leap]]
    assert memories.on_this_day([leap], date(2028, 2, 29)) == [(2024, [leap])]
    assert memories.on_this_day([entry(2023, 2, 28)], date(2028, 2, 29))


def test_nearby_across_new_year():
    today = date(2026, 1, 2)
    e = [entry(2023, 12, 31), entry(2024, 1, 4), entry(2025, 12, 31), entry(2024, 1, 6), entry(2022, 1, 2)]
    # the end of 2025 belongs to this winter, and 2022 only has photos of the very day
    assert memories.nearby(e, today) == [[e[0], e[1]]]


def test_closest_days_when_there_is_nothing():
    today = date(2026, 6, 15)
    e = [entry(2024, 7, 5), entry(2024, 7, 6), entry(2023, 5, 28), entry(2022, 1, 1)]
    assert memories.nearby(e, today) == [[e[0], e[1]], [e[2]]]
    assert memories.nearby([entry(2026, 6, 14)], today) == [] and memories.nearby([], today) == []


def test_labels():
    a, b = datetime(2023, 12, 20), datetime(2023, 12, 26)
    assert memories.range_label(a, b) == "20–26 December 2023"
    assert memories.range_label(a, a) == "20 December 2023"
    assert memories.range_label(datetime(2022, 12, 30), datetime(2023, 1, 2)) == "30 December 2022 – 2 January 2023"
    i18n.set_language("it")
    try:
        assert memories.range_label(datetime(2023, 11, 29), datetime(2023, 12, 2)) == "29 novembre – 2 dicembre 2023"
    finally:
        i18n.set_language("en")


def test_pick_is_the_same_all_day():
    e = [entry(2020, 1, d) for d in range(1, 29)]
    one = memories.pick(e, 5, date(2026, 5, 1))
    assert one == memories.pick(e, 5, date(2026, 5, 1)) == sorted(one, key=lambda x: x.date) and len(one) == 5
    assert one != memories.pick(e, 5, date(2026, 5, 2))


# --- interface ---
TODAY = date.today()


def past(years, days=0):
    d = memories._anniversary(TODAY, TODAY.year - years) + timedelta(days=days)
    return datetime(d.year, d.month, d.day, 12)


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()

    def make(name, dt, folder=root):
        folder.mkdir(exist_ok=True)
        ex = Image.Exif()
        ex.get_ifd(0x8769)[36867] = dt.strftime("%Y:%m:%d %H:%M:%S")
        Image.new("RGB", (120, 90), (90, 120, 200)).save(folder / name, exif=ex.tobytes())
        return str(folder / name)
    return root, make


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
    opened = []

    def make(root=None, **values):
        if root:
            s.setValue("library_root", str(root))
        for k, v in values.items():
            s.setValue(k, v)
        w = app.MainWindow()
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.show()
        opened.append(w)
        if root:
            wait(qapp, lambda: w.library.index is not None and w.library.task is None)
        return w

    yield make
    for w in opened:
        w.close()


def wait(qapp, cond):
    end = time.time() + 15
    while not cond():
        assert time.time() < end
        qapp.processEvents()
        time.sleep(0.01)


def texts(page):
    from PySide6.QtWidgets import QLabel, QPushButton
    return [w.text() for c in (QLabel, QPushButton) for w in page.scroll.widget().findChildren(c)]


def test_home_without_library(qapp, window):
    from PySide6.QtWidgets import QPushButton
    w = window()
    assert w.pages.currentWidget() is w.home
    assert any(t.startswith("Choose the folder with your photos") for t in texts(w.home))
    b = next(b for b in w.home.scroll.widget().findChildren(QPushButton) if b.text().startswith("Organize"))
    b.click()
    assert w.pages.currentWidget() is w.organize


def test_home(qapp, window, library, monkeypatch):
    from hpm.ui import home_page
    root, make = library
    a, b = make("a.jpg", past(1)), make("b.jpg", past(3))
    c = make("c.jpg", past(3, -2))
    secret = make("secret.jpg", past(2), root / "private")
    w = window(root)
    assert w.pages.currentWidget() is w.home
    strips = w.home.findChildren(home_page.PhotoStrip)
    assert [[e.path for e in s.entries] for s in strips] == [[a], [b]]
    cards = w.home.findChildren(home_page.MemoryCard)
    assert [[e.path for e in x.entries] for x in cards] == [[c, b]]
    assert "See all (1)" not in texts(w.home)
    # favorites appear at once, private photos never do
    w.tags.add([c, secret], FAVORITE)
    assert "See all (1)" in texts(w.home)
    shown = {e.path for s in w.home.scroll.widget().findChildren(home_page.PhotoStrip) for e in s.entries}
    assert shown == {a, b, c}
    opened = []
    monkeypatch.setattr(home_page, "run_modal", opened.append)
    w.home.scroll.widget().findChildren(home_page.PhotoStrip)[1].opened.emit(0)
    assert opened[0].current.path == b and not opened[0].slideshow
    opened[0].done(0)
    w.home.favorites_requested.emit()
    assert w.pages.currentWidget() is w.library
    assert [e.path for e in w.library.current_grid().model_.entries()] == [c]
    # the day changes while the app is open
    w.show_page(w.home)
    w.home.today = lambda: TODAY + timedelta(days=100)
    w.home._check_day()
    assert w.home._shown_day == TODAY + timedelta(days=100)


def test_start_from_the_library(qapp, window, library):
    from hpm.ui.settings_dialog import SettingsDialog
    root, make = library
    make("a.jpg", past(1))
    w = window(root)
    dlg = SettingsDialog(w.settings, w.backups, parent=w)
    dlg.start.setCurrentIndex(1)
    w.close()
    w = window(root)
    assert w.pages.currentWidget() is w.library


def test_slideshow(qapp, tmp_path, library, monkeypatch):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from hpm.ui.viewer import Viewer
    root, make = library
    monkeypatch.setattr(Viewer, "SLIDE_MS", 40)
    entries = [Entry(make(f"{i}.jpg", past(i + 1)), past(i + 1), 0) for i in range(3)]
    v = Viewer(entries, 1, slideshow=True)
    v.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    v.show()
    assert v.isFullScreen() and v.bar.isHidden() and not v.caption.isHidden()
    wait(qapp, lambda: v.index == 2)
    wait(qapp, lambda: v.index == 0)  # it starts again
    v._space()
    i = v.index
    end = time.time() + 0.2
    while time.time() < end:
        qapp.processEvents()
    assert v.index == i and v.caption.text().endswith("Paused")
    v._space()
    wait(qapp, lambda: v.index != i)
    v.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    assert not v.isVisible() and not v._next_slide.isActive()
    # started from the viewer: Esc goes back to it
    v = Viewer(entries, 0)
    v.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    v.show()
    v.start_slideshow()
    v.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    assert v.isVisible() and not v.bar.isHidden() and not v.slideshow
    v.close()


def test_albums(qapp, window, library, tmp_path, monkeypatch):
    from PySide6.QtCore import QItemSelectionModel, QPoint
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    root, make = library
    a, b, c = (make(f"{n}.jpg", past(i + 1)) for i, n in enumerate("abc"))
    secret = make("s.jpg", past(1), root / "private")
    w = window(root, start_page="library")
    lib = w.library
    names = iter(["Summer", "SUMMER"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *x, **k: (next(names), True))
    lib.set_mode(1)
    lib.all_grid.selectAll()
    assert not lib.sel_bar.isHidden()
    menu = lib._album_menu(lib.all_grid)
    next(x for x in menu.actions() if x.text() == "New album…").trigger()
    album = lib.current_album()
    shown = lambda: [e.path for e in lib.album_grid.model_.entries()]
    assert shown() == [c, b, a]  # from the oldest
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *x: told.append(x[-1]))
    lib.new_album()
    assert told == ["There is already an album called “SUMMER”."] and len(w.tags.albums()) == 1

    lib.mode_group.button(4).click()
    qapp.processEvents()
    assert lib.view_count.text() == "3 photos" and lib.current_grid() is lib.album_grid
    grid = lib.album_grid
    # drop: before a photo, after it, in the empty space at the end
    r = grid.visualRect(grid.model_.index(1))
    assert grid.drop_row_at(r.center() - QPoint(9, 0)) == 1 and grid.drop_row_at(r.center() + QPoint(9, 0)) == 2
    assert grid.drop_row_at(QPoint(5, grid.viewport().height() - 2)) == 3
    grid.selectionModel().select(grid.model_.index(0), QItemSelectionModel.SelectionFlag.ClearAndSelect)
    grid.dropped.emit(2)
    assert shown() == [b, c, a]
    lib.album_sort_b.click()
    assert shown() == [c, b, a]
    grid.selectionModel().select(grid.model_.index(0), QItemSelectionModel.SelectionFlag.ClearAndSelect)
    lib.album_remove_b.click()
    assert shown() == [b, a] and os.path.exists(c)
    w.tags.add_to_album(album, [secret])
    assert shown() == [b, a] and "1 is not in this library, or is private" in lib.album_header.text()
    monkeypatch.setattr(QMessageBox, "question", lambda *x: QMessageBox.StandardButton.Yes)
    lib._delete_album()
    assert not w.tags.albums() and shown() == [] and lib.album_header.text() == "No albums yet"


def test_export_from_the_library(qapp, window, library, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog, QMessageBox
    from hpm.ui import export_dialog
    root, make = library
    a, b = make("a.jpg", past(1)), make("b.jpg", past(2))
    w = window(root, start_page="library")
    lib = w.library
    out = tmp_path / "out"
    out.mkdir()
    album = w.tags.create_album("Sea: 2024/25")
    w.tags.add_to_album(album, [b, a])
    seen, boxes = [], []

    def fill(dlg):
        dlg.folder.setText(str(out))
        dlg.format.setCurrentIndex(dlg.format.findData("webp"))
        dlg.size.setCurrentIndex(dlg.size.findData(1280))
        if dlg.album:
            dlg.as_zip.setChecked(True)
        seen.append(dlg.go.isEnabled())
        dlg.go.click()
        return dlg.result()

    monkeypatch.setattr(export_dialog, "run_modal", fill)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: boxes.append((box.text(), box.informativeText())))
    lib.set_mode(1)
    lib.all_grid.selectAll()
    lib.export_selected(lib.all_grid)
    wait(qapp, lambda: boxes)
    assert sorted(os.listdir(out)) == ["a.webp", "b.webp"] and boxes[0][0] == "2 files exported" and seen == [True]
    lib._fill_albums(select=album)
    lib.album_export_b.click()
    wait(qapp, lambda: len(boxes) == 2)
    assert "Sea_ 2024-25.zip" in os.listdir(out)
    assert w.settings.value("export/format") == "webp"
    # with the original format the quality counts only if the photos are compressed again
    dlg = export_dialog.ExportDialog(w.settings, 1, 1)
    dlg.format.setCurrentIndex(0)
    dlg.size.setCurrentIndex(0)
    assert not dlg.form.isRowVisible(dlg.quality_row) and dlg.warning.isHidden()
    dlg.gps.setChecked(True)
    assert dlg.form.isRowVisible(dlg.quality_row) and not dlg.warning.isHidden()
    dlg.reject()
    assert dlg.result() == QDialog.DialogCode.Rejected


def test_home_has_no_empty_space_below(qapp, window, library):
    """The page only scrolls if its contents don't fit, also after the cards wrap."""
    from PySide6.QtWidgets import QLabel
    root, make = library
    for y in range(1, 6):
        make(f"{y}.jpg", past(y, 1))
    w = window(root)
    bar = w.home.scroll.verticalScrollBar()
    for width, height in ((1600, 900), (1100, 500), (1600, 900)):
        w.resize(width, height)
        for _ in range(20):
            qapp.processEvents()
        content = w.home.scroll.widget()
        last = max(x.mapTo(content, x.rect().bottomLeft()).y() for x in content.findChildren(QLabel))
        view = w.home.scroll.viewport().height()
        assert content.height() <= max(view, last + 40), (width, content.height(), last)
        assert (bar.maximum() > 0) == (last + 25 > view)
