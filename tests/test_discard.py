"""Photos to discard: blurry photos and screenshots (the trash is always a fake one)."""
import os
import shutil
import time
from datetime import datetime

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter
from PySide6.QtCore import QSettings

from hpm.core import discard, organizer
from hpm.core.discard import find, is_screenshot, sharpness
from hpm.core.tags import FAVORITE, KEPT


def picture(size=(1200, 900), seed=1):
    """Shapes of every direction and color: sharp edges everywhere."""
    rng = np.random.default_rng(seed)
    img = Image.new("RGB", size, (120, 120, 120))
    d = ImageDraw.Draw(img)
    for _ in range(500):
        x, y, r = rng.integers(0, size[0]), rng.integers(0, size[1]), rng.integers(10, 60)
        d.regular_polygon((int(x), int(y), int(r)), int(rng.integers(3, 7)), int(rng.integers(0, 90)),
                          fill=tuple(int(v) for v in rng.integers(0, 255, 3)))
    return img


def save(img, path, camera=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    exif = Image.Exif()
    if camera:
        exif[271] = "Canon"
    img.save(path, quality=92, exif=exif)
    return str(path)


def shaken(img, n=14):
    a = np.asarray(img, np.float32)
    c = np.cumsum(np.pad(a, ((0, 0), (n, 0), (0, 0)), mode="edge"), axis=1)
    return Image.fromarray(((c[:, n:] - c[:, :-n]) / n).clip(0, 255).astype(np.uint8))


@pytest.fixture
def photos(tmp_path):
    src = tmp_path / "src"
    img = picture()
    soft = img.filter(ImageFilter.GaussianBlur(5))
    background = soft.copy()
    background.paste(img.crop((400, 300, 800, 700)), (400, 300))  # sharp subject, background out of focus
    return {
        "sharp": save(img, src / "sharp.jpg"),
        "portrait": save(background, src / "portrait.jpg"),
        "sky": save(Image.linear_gradient("L").resize((1200, 900)).point(lambda v: 90 + v // 12).convert("RGB"),
                    src / "sky.jpg"),
        "blurry": save(soft, src / "sub" / "blurry.jpg"),
        "shaken": save(shaken(img), src / "shaken.jpg"),
        "shot": save(picture((1080, 2340)), src / "a.png", camera=False),
        "private": save(soft, src / "private" / "p.jpg"),
    }


def names(items):
    return {os.path.basename(m.path) for m in items}


def test_only_really_blurry_photos(photos, tmp_path):
    seen = []
    cache = {}
    found = find(str(tmp_path / "src"), exclude=[str(tmp_path / "src" / "private")], cache=cache,
                 progress=lambda *a: seen.append(a[1:3]))
    assert names(found.blurry) == {"blurry.jpg", "shaken.jpg"} and names(found.screenshots) == {"a.png"}
    assert found.checked == 6 and seen[-1] == (6, 6)
    assert sharpness(photos["sky"]) is None and sharpness("missing.jpg") is None


def test_measures_are_kept_and_skip_is_respected(photos, tmp_path, monkeypatch):
    src, cache = str(tmp_path / "src"), {}
    find(src, cache=cache)
    monkeypatch.setattr(discard, "sharpness", lambda p: pytest.fail("measured again"))
    found = find(src, threshold=0.01, cache=cache)
    assert not found.blurry
    found = find(src, cache=cache, recursive=False, screenshots=False, skip=lambda p: p == photos["shaken"])
    assert not found.blurry and not found.screenshots


def test_cancel_and_missing_folder(photos, tmp_path):
    with pytest.raises(organizer.Cancelled):
        find(str(tmp_path / "src"), cancelled=lambda: True)
    with pytest.raises(ValueError):
        find(str(tmp_path / "nothing"))


@pytest.mark.parametrize("name, size, camera, expected", [
    ("Screenshot_20240101-101010.jpg", (300, 200), False, True),
    ("Schermata 2024-01-01 alle 10.10.10.png", (300, 200), False, True),
    ("IMG_1.png", (1170, 2532), False, True),       # iPhone
    ("IMG_2.png", (1920, 1080), False, True),
    ("IMG-20240101-WA0001.jpg", (1920, 1080), False, False),  # photo received by chat
    ("IMG-20240101-WA0002.jpg", (1536, 2048), False, False),
    ("IMG_3.jpg", (1080, 2340), True, False),       # taken with a camera
    ("IMG_4.png", (1000, 800), False, False),
])
def test_screenshots(tmp_path, name, size, camera, expected):
    assert is_screenshot(save(Image.new("RGB", size, (9, 9, 9)), tmp_path / name, camera)) is expected


@pytest.fixture
def page(qapp, photos, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from hpm.ui import discard_page
    from hpm.ui.tags_ui import Tags
    from hpm.ui.thumbnails import ThumbnailProvider

    trashed = []
    monkeypatch.setattr(organizer, "trash", lambda p: (os.remove(p), trashed.append(p)))
    for name in ("warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda *a: pytest.fail(str(a[-1])))
    s = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    s.setValue("library_root", str(tmp_path / "src"))
    tags = Tags(str(tmp_path / "t.sqlite"))
    w = discard_page.DiscardPage(ThumbnailProvider(str(tmp_path / "thumbs")), s, tags)
    w.suggest_folder(str(tmp_path / "src"))
    w.gone = trashed
    yield w
    if w.task:
        w.task.wait(10)
    tags.store.close()


def run(qapp, page):
    page.start()
    end = time.time() + 20
    while time.time() < end and (page.task.running() or not page.go.isEnabled()):
        qapp.processEvents()
        time.sleep(0.005)
    assert page.go.isEnabled()


def pick(dlg, *paths):
    for g in dlg.grids:
        for row, e in enumerate(g.model_.entries()):
            if e.path in paths:
                g.selectionModel().select(g.model_.index(row), g.selectionModel().SelectionFlag.Select)


def answer(monkeypatch, act, confirm=True):
    """`act(dlg)` in place of the user; returns what each dialog showed."""
    from hpm.ui import discard_page as dp
    shown = []

    def run_modal(dlg):
        shown.append({e.path for g in dlg.grids for e in g.model_.entries()})
        assert dlg.chosen() == [] and not dlg.ok.isEnabled()  # nothing is selected by itself
        accept = act(dlg)
        return dlg.DialogCode.Accepted if accept is not False else dlg.DialogCode.Rejected

    monkeypatch.setattr(dp, "run_modal", run_modal)
    monkeypatch.setattr(dp.DiscardPage, "_confirm", lambda *a: confirm)
    return shown


def test_trashes_only_the_chosen_ones(qapp, page, photos, monkeypatch):
    page.tags.add([photos["shaken"]], FAVORITE)
    page.tags.add([photos["blurry"]], "Sea")
    shown = answer(monkeypatch, lambda dlg: pick(dlg, photos["blurry"]))
    signals = []
    page.trashed.connect(signals.append)
    run(qapp, page)
    assert shown == [{photos["blurry"], photos["shot"]}]  # not the favorite, not the private one
    assert page.gone == [photos["blurry"]] and signals == [page.gone]
    assert page.tags.tags_of(photos["blurry"]) == [] and photos["blurry"] in page.log.toPlainText()


@pytest.mark.parametrize("accept, confirm", [(False, True), (True, False)])
def test_nothing_moves_without_confirmation(qapp, page, photos, monkeypatch, accept, confirm):
    answer(monkeypatch, lambda dlg: (pick(dlg, photos["blurry"]), accept)[1], confirm)
    run(qapp, page)
    assert not page.gone and all(map(os.path.exists, photos.values()))


def test_kept_photos_are_not_suggested_again(qapp, page, photos, monkeypatch):
    def keep(dlg):
        pick(dlg, photos["blurry"])
        dlg.show_section(0)
        assert dlg.keep.isEnabled()
        dlg.keep.click()
        assert dlg.chosen() == [] and dlg.tabs[0].text() == "Blurry (1)"
        return False

    shown = answer(monkeypatch, keep)
    run(qapp, page)
    assert len(page.tags.remembered(KEPT)) == 1
    moved = os.path.join(os.path.dirname(photos["sharp"]), "renamed.jpg")
    shutil.move(photos["blurry"], moved)  # recognized by its content
    run(qapp, page)
    assert shown == [{photos["blurry"], photos["shaken"], photos["shot"]}, {photos["shaken"], photos["shot"]}]


def test_click_toggles_and_double_click_only_opens(qapp, page, photos, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from hpm.core.organizer import MediaItem
    from hpm.ui import pick_dialog

    opened = []
    monkeypatch.setattr(pick_dialog, "run_modal", lambda v: opened.append(v.entries[v.index].path))
    item = MediaItem(photos["sharp"], datetime(2024, 1, 1), 2048)
    dlg = pick_dialog.PickDialog("t", "i", [("A", [item])], page.provider)
    dlg.show()
    qapp.processEvents()
    grid = dlg.grid()
    pos = grid.visualRect(grid.model_.index(0)).center()
    left = Qt.MouseButton.LeftButton
    QTest.mouseClick(grid.viewport(), left, pos=pos)
    qapp.processEvents()
    assert dlg.chosen() == [photos["sharp"]] and dlg.count.text() == "Selected: 1 file of 1 · 2.0 KB"
    QTest.mouseClick(grid.viewport(), left, pos=pos)
    assert dlg.chosen() == []
    QTest.mouseClick(grid.viewport(), left, pos=pos)
    QTest.mouseDClick(grid.viewport(), left, pos=pos)
    for _ in range(5):
        qapp.processEvents()
    assert opened == [photos["sharp"]] and dlg.chosen() == []
    dlg.close()
    dlg.deleteLater()
