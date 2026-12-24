"""Import from a card: only new files, by content; the card is never touched."""
import os
import shutil
import time
from datetime import datetime

import pytest
from PIL import Image
from PySide6.QtCore import QSettings

from hpm.core import fsutil, importer, organizer
from hpm.core.importer import Volume, copy, look
from hpm.core.tags import IMPORTED

DAY = datetime(2024, 5, 12, 10, 0, 0)


@pytest.fixture
def card(tmp_path, make_photo):
    """card/DCIM with three photos; the first is already in the library with another name."""
    dcim = tmp_path / "card" / "DCIM" / "100CANON"
    out = [make_photo(f"IMG_{i}.jpg", DAY.replace(hour=10 + i), (i * 60, 20, 90), folder=dcim) for i in range(3)]
    lib = tmp_path / "lib" / "2024"
    lib.mkdir(parents=True)
    shutil.copy(out[0], lib / "renamed.jpg")
    return out


def listing(root):
    return {os.path.join(d, f): (os.stat(os.path.join(d, f)).st_mtime, os.path.getsize(os.path.join(d, f)))
            for d, _, fs in os.walk(root) for f in fs}


def opts(tmp_path, **kw):
    return organizer.Options(str(tmp_path / "card"), str(tmp_path / "lib"), folder_template="{year}",
                             name_template="{name}", **kw)


def test_only_new_files_by_content(card, tmp_path, make_photo):
    make_photo("IMG_1.jpg", DAY, (1, 1, 1), folder=tmp_path / "lib")  # same name, another photo
    shutil.copy(card[2], tmp_path / "card" / "copy.jpg")              # twice on the card
    (tmp_path / "card" / "DCIM" / "IMG_9.CR2").write_bytes(b"raw")
    (tmp_path / "card" / "DCIM" / "._IMG_9.CR2").write_bytes(b"mac")
    seen = []
    found = look(str(tmp_path / "card"), str(tmp_path / "lib"), progress=lambda *a: seen.append(a[1:]))
    assert found.already == 2 and len(found.new) == 2 and card[1] in {m.path for m in found.new}
    assert dict(found.unsupported) == {".cr2": 1} and seen[-1] == (4, 4)
    assert [m.date for m in found.new] == sorted((m.date for m in found.new), reverse=True)


def test_uncompressed_images_are_read_whole(tmp_path):
    for i, folder in enumerate(("card", "lib")):
        img = Image.new("RGB", (600, 600), (5, 5, 5))
        img.putpixel((300, 300), (i, 0, 0))  # different only in the middle
        (tmp_path / folder).mkdir()
        img.save(tmp_path / folder / "scan.bmp")
    assert len(look(str(tmp_path / "card"), str(tmp_path / "lib")).new) == 1


def test_copies_are_remembered_even_if_deleted(card, tmp_path):
    before = listing(tmp_path / "card")
    o = opts(tmp_path)  # copy=False: it is copied anyway
    found = look(o.source, o.destination)
    done = copy(o, organizer.plan(o, found.new))
    assert len(done.result.done) == 2 and not done.removed and len(done.identities) == 2
    assert listing(tmp_path / "card") == before
    assert not look(o.source, o.destination).new
    for a in done.result.done:
        os.remove(a.target)
    assert not look(o.source, o.destination, done.identities).new
    assert len(look(o.source, o.destination).new) == 2


def test_card_removed_halfway_can_be_resumed(card, tmp_path, monkeypatch):
    o = opts(tmp_path)
    plan = organizer.plan(o, look(o.source, o.destination).new)
    real, away = shutil.copy2, tmp_path / "away"
    calls = []

    def copy2(src, dst):
        calls.append(src)
        if len(calls) == 2:  # part of the file is written, then the card is gone
            with open(dst, "wb") as f:
                f.write(b"half")
            os.rename(tmp_path / "card", away)
            raise OSError("device not ready")
        return real(src, dst)

    monkeypatch.setattr(fsutil.shutil, "copy2", copy2)
    done = copy(o, plan)
    assert done.removed and len(done.result.done) == 1 and not done.result.errors
    files = listing(tmp_path / "lib")
    assert len(files) == 2 and not any("hpm-part" in f for f in files)
    os.rename(away, tmp_path / "card")
    assert [m.path for m in look(o.source, o.destination).new] == [calls[1]]


def test_incomplete_copy_is_an_error(card, tmp_path, monkeypatch):
    monkeypatch.setattr(fsutil.shutil, "copy2", lambda s, d: open(d, "wb").close())
    with pytest.raises(OSError):
        fsutil.transfer(card[0], str(tmp_path / "x.jpg"), copy=True)
    assert not (tmp_path / "x.jpg").exists() and os.path.exists(card[0])


def test_library_on_the_card_is_not_imported(card, tmp_path):
    lib = tmp_path / "card" / "photos"
    shutil.copytree(tmp_path / "lib", lib)
    found = look(str(tmp_path / "card"), str(lib))
    assert found.already == 1 and len(found.new) == 2


def test_volumes(tmp_path, monkeypatch):
    assert all(isinstance(v, Volume) for v in importer.volumes())
    for d in ("CANON/DCIM", "STICK", "Macintosh HD"):
        (tmp_path / d).mkdir(parents=True)
    monkeypatch.setattr(os.path, "ismount", lambda p: "Macintosh" not in p)
    assert [(v.name, v.camera) for v in importer._mac_volumes(str(tmp_path))] == [("CANON", True), ("STICK", False)]


# --- page ---------------------------------------------------------------------
@pytest.fixture
def page(qapp, card, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from hpm.ui import import_page
    from hpm.ui.tags_ui import Tags
    from hpm.ui.thumbnails import ThumbnailProvider

    for name in ("warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda *a: pytest.fail(str(a[-1])))
    monkeypatch.setattr(importer, "volumes", lambda: [])
    s = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    s.setValue("library_root", str(tmp_path / "lib"))
    s.setValue("org/folder_tpl", "{anno}/{mese}")  # saved in Italian: valid in both languages
    s.setValue("org/name_tpl", "{name}")
    tags = Tags(str(tmp_path / "t.sqlite"))
    w = import_page.ImportPage(ThumbnailProvider(str(tmp_path / "thumbs")), s, tags)
    w._set_volumes([Volume(str(tmp_path / "card"), "CANON", True)])
    yield w
    w.stop()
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


def answer(monkeypatch, act=lambda dlg: None, accept=True, confirm=True):
    from hpm.ui import import_page as ip
    shown = []

    def run_modal(dlg):
        shown.append(set(dlg.chosen()))
        act(dlg)
        return dlg.DialogCode.Accepted if accept else dlg.DialogCode.Rejected

    monkeypatch.setattr(ip, "run_modal", run_modal)
    monkeypatch.setattr(ip.ImportPage, "_confirm", lambda *a: confirm)
    return shown


def test_all_selected_and_some_left_out(qapp, page, card, tmp_path, monkeypatch):
    def leave_out(dlg):
        g = dlg.grid()
        row = next(i for i, e in enumerate(g.model_.entries()) if e.path == card[1])
        g.selectionModel().select(g.model_.index(row), g.selectionModel().SelectionFlag.Toggle)

    shown = answer(monkeypatch, leave_out)
    signals = []
    page.imported.connect(signals.append)
    page.sync()
    assert page.example.text() == "2024/03/IMG_4821.jpg"
    run(qapp, page)
    assert shown == [{card[1], card[2]}] and signals == [str(tmp_path / "lib")]
    assert (tmp_path / "lib" / "2024" / "05" / "IMG_2.jpg").exists()
    assert "1 file imported" in page.phase.text() and len(page.tags.remembered(IMPORTED)) == 1
    run(qapp, page)
    assert shown[1] == {card[1]}  # the one left out is still new


@pytest.mark.parametrize("how", [{"accept": False}, {"confirm": False}])
def test_nothing_copied_without_confirmation(qapp, page, tmp_path, monkeypatch, how):
    answer(monkeypatch, **how)
    before = listing(tmp_path / "lib")
    run(qapp, page)
    assert listing(tmp_path / "lib") == before and not page.tags.remembered(IMPORTED)


def test_dialog_warns_about_files_left_on_the_card(qapp, page, card, tmp_path):
    from PySide6.QtWidgets import QLabel
    from hpm.ui.import_page import ImportDialog
    (tmp_path / "card" / "a.NEF").write_bytes(b"x")
    dlg = ImportDialog(look(str(tmp_path / "card"), str(tmp_path / "lib")), page.provider)
    text = dlg.findChild(QLabel, "dupHead").text()
    assert "1 NEF" in text and "1 file was already imported" in text
    dlg.deleteLater()


def test_cards_are_announced_once(qapp, page, tmp_path):
    seen = []
    page.card_found.connect(seen.append)
    canon, stick = page.volumes[0], Volume(str(tmp_path / "stick"), "STICK", False)
    assert page.device.currentData() == canon.path and page.source() == canon.path
    page._set_volumes([canon, stick])
    assert seen[-1] == "CANON" and page.device.currentData() == stick.path
    page.show()
    assert seen[-1] == ""
    page.hide()
    page._set_volumes([stick])
    page._set_volumes([canon, stick])  # connected again
    assert seen[-1] == "CANON"
    page._set_volumes([])
    assert seen[-1] == "" and page.device.currentData() == ""
    page.folder.setText("typed")
    page._set_volumes([canon])
    assert page.source() == "typed"  # the choice of the user stays


def test_wrong_folders(qapp, page, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    said = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: said.append(a[-1]))
    page._set_volumes([])
    page.start()
    page.folder.setText(str(tmp_path / "lib" / "2024"))
    page.start()
    page.settings.setValue("library_root", "")
    page.start()
    assert [s.split()[0] for s in said] == ["Connect", "This", "First"] and page.task is None


def test_pages_in_the_window(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QStandardPaths
    from hpm import app
    s = QSettings(str(tmp_path / "w.ini"), QSettings.Format.IniFormat)
    s.setValue("updates/auto", False)
    monkeypatch.setattr(app, "QSettings", lambda: s)
    monkeypatch.setattr(QStandardPaths, "writableLocation", lambda *_: str(tmp_path / "data"))
    monkeypatch.setattr(importer, "volumes", lambda: [])
    w = app.MainWindow()
    try:
        assert [w.nav.item(i).text() for i in (6, 7)] == ["To discard", "Import"]
        assert w.pages.widget(6) is w.discard and w.pages.widget(7) is w.importer
        w.importer._set_volumes([Volume(str(tmp_path), "CANON", True)])
        assert w.card_notice.isVisibleTo(w) and "CANON" in w.card_notice.text()
        w.show()
        w.card_notice.click()
        assert w.pages.currentWidget() is w.importer and not w.card_notice.isVisibleTo(w)
    finally:
        w.close()
        w.deleteLater()
