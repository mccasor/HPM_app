"""Backup and restore of tags, people, faces and settings; Settings window."""
import json
import os
import shutil
import time
import zipfile

import numpy as np
import pytest
from PIL import Image

from hpm.core import backup
from hpm.core.faces import EMB_DIM, Detection, FaceStore
from hpm.core.fsutil import path_key
from hpm.core.tags import FAVORITE, TagStore


def photo(path, color=(200, 90, 20)):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGB", (40, 30), color).save(path)
    return str(path)


def fill(tags, faces, path):
    tags.add([path], FAVORITE)
    tags.add([path], "Mare")
    st = os.stat(path)
    emb = np.zeros(EMB_DIM, np.float32)
    emb[0] = 1
    ids = faces.add_detections(path, st.st_mtime, st.st_size,
                               [Detection((0, 0, 10, 10), 0.9, emb, Image.new("RGB", (8, 8)))])
    p = faces.create_person("Anna")
    faces.assign(ids, p.id)
    tags.add([path], "Anna")
    return ids[0]


@pytest.fixture
def data(tmp_path):
    lib = tmp_path / "Foto"
    path = photo(lib / "2024" / "a.jpg")
    d = tmp_path / "data"
    tags, faces = TagStore(str(d / "tags.sqlite")), FaceStore(str(d / "faces.sqlite"), str(d / "faces"))
    fid = fill(tags, faces, path)
    out = tmp_path / "backups"
    out.mkdir()
    settings = {"library_root": str(lib), "library_folder": str(lib / "2024"), "thumb_size": 200,
                "org/dest": str(tmp_path / "gone"), "geometry": b"x", "language": "it", "backup/folder": str(out),
                "AppleLanguages": "it"}
    yield d, lib, path, fid, tags, faces, out, settings
    for s in (tags, faces):
        try:
            s.close()
        except Exception:
            pass


def test_backup_and_restore_in_another_folder(data, tmp_path):
    _, lib, path, fid, tags, faces, out, settings = data
    f = backup.create(str(out), tags, faces, settings, "1.2.0")
    assert os.listdir(out) == [os.path.basename(f)]
    info = backup.read_info(f)
    assert (info.app_version, info.tagged, info.persons) == ("1.2.0", 1, 1)
    assert set(info.settings) == {"library_root", "library_folder", "thumb_size", "org/dest"}

    new_lib = tmp_path / "Other computer" / "Pictures"
    shutil.copytree(lib, new_lib)
    d2 = tmp_path / "data2"
    d2.mkdir()
    for s in (TagStore(str(d2 / "tags.sqlite")), FaceStore(str(d2 / "faces.sqlite"), str(d2 / "faces"))):
        s.close()
    restored = backup.stage(info, str(d2), str(new_lib))
    assert restored == {"library_root": str(new_lib), "library_folder": str(new_lib / "2024"), "thumb_size": 200}
    backup.apply(str(d2))
    assert sorted(os.listdir(d2)) == ["faces", "faces.sqlite", "tags.sqlite"]
    t, fs = TagStore(str(d2 / "tags.sqlite")), FaceStore(str(d2 / "faces.sqlite"), str(d2 / "faces"))
    moved = str(new_lib / "2024" / "a.jpg")
    assert t.tags_of(moved) == [FAVORITE, "Mare", "Anna"] and t.tags_of(path) == []
    assert fs.labels_of_key(moved) == ["Anna"] and os.path.exists(fs.crop_path(fid))
    assert fs.not_scanned([moved]) == []
    t.close()
    fs.close()


def test_keys_of_another_system_are_moved(data, tmp_path):
    """Backup made on a Mac, library on this computer."""
    d, lib, path, fid, tags, faces, out, settings = data
    f = backup.create(str(out), tags, faces, settings, "1")
    info = backup.read_info(f)
    info.library_root, info.library_key, info.sep = "/Users/Anna/Foto", "/users/anna/foto", "/"
    info.settings = {"library_folder": "/Users/Anna/Foto/2024", "org/source": "/Users/Anna/Fotografie"}
    folder = tmp_path / "w"
    folder.mkdir()
    for name in ("tags.sqlite", "faces.sqlite"):
        shutil.copy(d / name, folder / name)
    t = TagStore(str(folder / "tags.sqlite"))
    t._db.execute("UPDATE photos SET key = '/users/anna/foto/2024/a.jpg'")
    t._db.commit()
    t.close()
    backup._remap(str(folder), info, str(lib))
    t = TagStore(str(folder / "tags.sqlite"))
    assert t.tags_of(path) == [FAVORITE, "Mare", "Anna"]
    t.close()
    assert backup._moved_path("/Users/Anna/Foto/2024", info, str(lib)) == str(lib / "2024")
    assert backup._moved_path("/Users/Anna/Fotografie", info, str(lib)) == "/Users/Anna/Fotografie"


def test_only_the_last_ones_of_this_computer_are_kept(data):
    *_, tags, faces, out, settings = data
    others = [out / "HPM-backup-another-pc-2020-01-01_000000.hpmbackup", out / "photo.jpg"]
    for o in others:
        o.write_bytes(b"")
    old = [out / f"HPM-backup-{backup._host()}-2020-01-0{i}_000000.hpmbackup" for i in range(1, 7)]
    for o in old:
        o.write_bytes(b"")
    f = backup.create(str(out), tags, faces, settings, "1")
    assert backup.existing(str(out)) == [*map(str, old[2:]), f]
    assert all(o.exists() for o in others)


def test_failed_backup_leaves_the_good_ones(data, tmp_path, monkeypatch):
    *_, tags, faces, out, settings = data
    with pytest.raises(backup.BackupError):
        backup.create(str(tmp_path / "disconnected"), tags, faces, settings, "1")
    f = backup.create(str(out), tags, faces, settings, "1")
    with pytest.raises(backup.Cancelled):
        backup.create(str(out), tags, faces, settings, "1", keep=1, cancelled=lambda: True)
    assert [str(p) for p in out.iterdir()] == [f]


def test_refused_files(data, tmp_path):
    d, lib, *_, tags, faces, out, settings = data
    f = backup.create(str(out), tags, faces, settings, "1")

    def variant(name, change):
        p = tmp_path / name
        with zipfile.ZipFile(f) as a, zipfile.ZipFile(p, "w") as b:
            for n in a.namelist():
                content = change(n, a.read(n))
                if content is not None:
                    b.writestr(n, content)
        return str(p)

    def newer(n, c):
        return json.dumps({**json.loads(c), "format": backup.FORMAT + 1, "version": "9.0"}) if n == "manifest.json" else c

    with pytest.raises(backup.BackupError, match="9.0"):
        backup.read_info(variant("newer", newer))
    text = tmp_path / "text"
    text.write_text("hello")
    with pytest.raises(backup.BackupError, match="isn't an HPM backup"):
        backup.read_info(str(text))
    for name, change in (("no-db", lambda n, c: None if n == "faces.sqlite" else c),
                         ("bad-db", lambda n, c: b"x" * 5000 if n == "tags.sqlite" else c)):
        with pytest.raises(backup.BackupError):
            backup.stage(backup.read_info(variant(name, change)), str(d), str(lib))
        assert not (d / backup._STAGE).exists()
    # names that try to leave the folder are not extracted
    p = variant("slip", lambda n, c: c)
    with zipfile.ZipFile(p, "a") as z:
        z.writestr("../evil.txt", "x")
        z.writestr("faces/../../evil.txt", "x")
    backup.stage(backup.read_info(p), str(d), str(lib))
    assert not list(tmp_path.rglob("evil.txt"))


def test_interrupted_restore_is_undone(data):
    d, lib, path, fid, tags, faces, out, settings = data
    info = backup.read_info(backup.create(str(out), tags, faces, settings, "1"))
    tags.add([path], "After")
    tags.close()
    faces.close()
    backup.stage(info, str(d), str(lib))
    # as if the power went off after the first file
    (d / backup._JOURNAL).write_text("x")
    os.replace(d / "tags.sqlite", d / "tags.sqlite.old")
    os.replace(d / backup._STAGE / "tags.sqlite", d / "tags.sqlite")
    backup.recover(str(d))
    assert sorted(os.listdir(d)) == ["faces", "faces.sqlite", "tags.sqlite"]
    t = TagStore(str(d / "tags.sqlite"))
    assert "After" in t.tags_of(path)
    t.close()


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
    opened = []

    def make():
        w = app.MainWindow()
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.show()
        opened.append(w)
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


def test_weekly_backup(qapp, window, tmp_path):
    w = window()
    b = w.backups
    out = tmp_path / "out"
    b.run_if_due()
    assert not b.running() and not b.folder  # off until a folder is chosen
    b.set_folder(str(out))
    assert not b.due()  # nothing to save yet
    w.tags.add([photo(tmp_path / "lib" / "a.jpg")], "Mare")
    assert b.due()
    b.run_if_due()  # the drive is disconnected
    wait(qapp, lambda: not b.running())
    assert "can't be reached" in b.error and w.backup_notice.isVisible() and b.due()
    out.mkdir()
    b.run_if_due()
    wait(qapp, lambda: not b.running())
    assert not b.error and not w.backup_notice.isVisible() and not b.due()
    assert len(backup.existing(str(out))) == 1 and b.status_text().startswith("Last backup: ")
    w.settings.setValue("backup/last", time.time() - backup.EVERY - 1)
    assert b.due()


def test_settings_window(qapp, window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from hpm.ui.settings_dialog import SettingsDialog
    w = window()
    dlg = SettingsDialog(w.settings, w.backups, SettingsDialog.BACKUP, w)
    assert dlg.pages.currentIndex() == SettingsDialog.BACKUP and not dlg.now_btn.isEnabled()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path / "data"))
    dlg.choose_btn.click()  # turned on, and the first backup is made at once
    wait(qapp, lambda: not w.backups.running())
    assert dlg.now_btn.isEnabled() and "Last backup" in dlg.state.text()
    dlg.off_btn.click()
    assert not w.backups.folder and not dlg.now_btn.isEnabled()
    dlg.auto.click()
    assert w.settings.value("updates/auto", type=bool)
    dlg.restore_btn.click()
    assert dlg.restore and dlg.result() == dlg.DialogCode.Accepted


def test_restore_from_the_window(qapp, window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    w = window()
    path = photo(tmp_path / "lib" / "a.jpg")
    fill(w.tags, w.faces.store, path)
    w.settings.setValue("library_root", str(tmp_path / "lib"))
    # the oldest of the safety copies: it must be read before a new one pushes it out
    safety = tmp_path / "data" / backup.SAFETY_DIR
    safety.mkdir()
    f = backup.create(str(safety), w.tags.store, w.faces.store, w.backups.all_settings(), "1")
    oldest = str(safety / f"HPM-backup-{backup._host()}-2020-01-01_000000.hpmbackup")
    os.replace(f, oldest)
    for i in (2, 3):
        shutil.copy(oldest, oldest.replace("01-01", f"01-0{i}"))
    w.tags.delete("Mare")

    # the library has moved in the meantime
    os.rename(tmp_path / "lib", tmp_path / "moved")
    moved = str(tmp_path / "moved" / "a.jpg")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (oldest, ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path / "moved"))
    asked = []

    def click(box):
        asked.append(box.text())
        next(b for b in box.buttons() if b.text() in ("Choose folder…", "Restore")).click()

    monkeypatch.setattr(QMessageBox, "exec", click)
    reopen = []
    w.language_changed.connect(reopen.append)
    w.choose_restore()
    wait(qapp, lambda: reopen)
    assert len(asked) == 2 and reopen == ["en"] and not w.isVisible()
    assert not os.path.exists(oldest) and len(backup.existing(str(safety))) == 3
    w2 = window()
    assert w2.tags.tags_of(moved) == [FAVORITE, "Mare", "Anna"]
    assert w2.faces.store.labels_of_key(moved) == ["Anna"]
    assert path_key(w2.settings.value("library_root")) == path_key(str(tmp_path / "moved"))
