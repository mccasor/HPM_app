"""Volti e foto aggiunte, spostate o tolte fuori da HPM; nomi sempre dati a mano in Persone."""
import os
import shutil
import time

import numpy as np
import pytest

from hpm.core import faces as fc
from hpm.core.faces import EMB_DIM, Detection, FaceStore


def emb(*values):
    e = np.zeros(EMB_DIM, np.float32)
    e[:len(values)] = values
    return e / np.linalg.norm(e)


def det(*values):
    return Detection((0, 0, 1, 1), 0.9, emb(*values), None)


def scan(store, path, *detections):
    st = os.stat(path)
    return store.add_detections(path, st.st_mtime, st.st_size, list(detections))


@pytest.fixture
def store(tmp_path):
    s = FaceStore(str(tmp_path / "db" / "faces.sqlite"), str(tmp_path / "db" / "crops"))
    yield s
    s.close()


def test_reanalysis_keeps_names_ignored_and_cover(store, make_photo):
    p = make_photo("a.jpg")
    a, b, c = scan(store, p, det(1), det(0, 1), det(0, 0, 1))
    anna = store.create_person("Anna").id
    store.assign([a], anna)
    store.set_cover(anna, a)
    store.ignore([b])
    # stessa foto ruotata: ordine diverso, impronte quasi uguali, un volto mai visto
    n = scan(store, p, det(0, 0, 0, 1), det(0, 1, 0.1), det(1, 0.1), det(0, 0, 1))
    got = [(f.person, f.ignored) for f in map(store.face, n)]
    assert got == [(None, False), (None, True), (anna, False), (None, False)]
    assert store.person(anna).cover == n[2]
    scan(store, p)  # nessun volto trovato: nessun errore
    assert store.stats()[1] == 0


def test_faces_follow_moved_files(store, make_photo, tmp_path):
    p = make_photo("a.jpg")
    fid, = scan(store, p, det(1))
    anna = store.create_person("Anna").id
    store.assign([fid], anna)
    new = tmp_path / "src" / "2024" / "b.jpg"
    new.parent.mkdir()
    os.rename(p, new)
    assert store.relink([str(new)]) == 1
    assert store.face(fid).key == store.key(str(new)) and store.face(fid).person == anna
    assert store.not_scanned([str(new)]) == []
    assert store.relink([str(new)]) == 0


def test_doubtful_moves_are_left_alone(store, make_photo, tmp_path):
    p = make_photo("a.jpg")
    scan(store, p, det(1))
    st = os.stat(p)
    data = open(p, "rb").read()
    os.remove(p)
    others = []
    for i, end in enumerate((b"x", b"y")):  # stessa data e dimensione, contenuto diverso
        q = tmp_path / "src" / f"o{i}.jpg"
        q.write_bytes(data[:-1] + end)
        os.utime(q, ns=(st.st_atime_ns, st.st_mtime_ns))
        others.append(str(q))
    assert store.relink(others) == 0
    shutil.copy2(others[0], others[1])  # ora sono copie identiche
    assert store.relink(others) == 1


def test_disconnected_disk_is_not_moved(store, make_photo, monkeypatch, tmp_path):
    p = make_photo("a.jpg")
    scan(store, p, det(1))
    new = str(tmp_path / "copia.jpg")
    os.rename(p, new)
    monkeypatch.setattr(fc, "volume_present", lambda _p: False)
    assert store.relink([new]) == 0


def test_missing_photos(store, make_photo, tmp_path):
    a, b, c = (make_photo(n, folder=tmp_path / d) for n, d in (("a.jpg", "lib"), ("b.jpg", "lib/x"), ("c.jpg", "altra")))
    for p in (a, b, c):
        scan(store, p, det(1))
        os.remove(p)
    root = str(tmp_path / "lib")
    assert store.missing_photos(root) == sorted(map(store.key, (a, b)))
    assert store.missing_photos(root, [os.path.dirname(b)]) == [store.key(a)]


@pytest.mark.parametrize("auto", [True, False])
def test_names_by_hand(store, make_photo, auto):
    class Engine:
        def analyze(self, path):
            return [det(1)]

    old, new = make_photo("a.jpg"), make_photo("b.jpg")
    anna = store.create_person("Anna").id
    store.assign(scan(store, old, det(1)), anna)
    matched = fc.analyze_paths(Engine(), store, [old, new], 0.45 if auto else None)
    assert matched == ([(store.key(new), anna)] if auto else [])
    assert store.stats()[2] == (0 if auto else 1)


# --- interfaccia -------------------------------------------------------------------------------


def wait(pred, timeout=10.0):
    from PySide6.QtWidgets import QApplication
    end = time.time() + timeout
    while not pred():
        assert time.time() < end, "tempo scaduto"
        QApplication.processEvents()
        time.sleep(0.01)


@pytest.fixture
def pages(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings

    from hpm.ui.library_page import LibraryPage
    from hpm.ui.people_page import FaceService, PeoplePage
    from hpm.ui.tags_ui import Tags

    class Engine:
        def analyze(self, path):
            return [det(1)]

    monkeypatch.setattr(fc, "FaceEngine", Engine)
    monkeypatch.setattr(fc, "models_available", lambda *a: True)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    tags = Tags(str(tmp_path / "data" / "tags.sqlite"))
    service = FaceService(str(tmp_path / "data"), tags, settings)
    lib = LibraryPage(str(tmp_path / "cache"), settings, tags)
    lib.faces = service
    people = PeoplePage(service, lib)
    lib.analyze_requested.connect(people.analyze_new)
    service.changed.connect(lib.sync_analyze)
    service.busy_changed.connect(lib.sync_analyze)
    yield lib, people, service
    wait(lambda: lib.task is None and people.task is None)
    service.store.close()
    tags.store.close()


def load(lib, root):
    lib.load(str(root))
    wait(lambda: lib.task is None)


def test_whole_flow(pages, make_photo, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    lib, people, service = pages
    root = tmp_path / "lib"
    a = make_photo("a.jpg", folder=root)
    b = make_photo("b.jpg", folder=root, color=(1, 2, 3), size=(80, 60))
    load(lib, root)
    people.analyze_library()
    wait(lambda: people.task is None)
    faces = [f for g in service.store.unknown_groups(0.45) for f in g]
    anna = service.assign_new(faces, "Anna").id

    # una aggiunta, una rinominata, una eliminata
    os.rename(a, root / "rinominata.jpg")
    os.remove(b)
    c = make_photo("c.jpg", folder=root, color=(9, 99, 9), size=(90, 60))
    load(lib, root)
    assert not lib.analyze_b.isHidden() and lib.to_analyze == [c]
    assert lib.analyze_b.text() == "Analizza la nuova (1)"
    assert service.store.labels_of_key(str(root / "rinominata.jpg")) == ["Anna"]
    assert service.tags.tags_of(str(root / "rinominata.jpg")) == ["Anna"]

    lib.analyze_b.click()
    wait(lambda: people.task is None)
    assert lib.analyze_b.isHidden()
    assert service.store.labels_of_key(c) == [] and service.store.stats()[2] == 1  # il nome lo dà l'utente
    assert people.tabs.checkedId() == 1

    people.refresh()
    assert not people.gone_bar.isHidden()
    assert people.gone_label.text() == "1 foto analizzata non è più nella libreria · 1 volto"
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.No)
    people.gone_btn.click()
    assert service.store.stats()[1] == 3
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    people.gone_btn.click()
    assert people.gone_bar.isHidden() and service.store.stats()[:2] == (2, 2)
    assert service.store.person(anna).faces == 1


def test_returned_photo_keeps_its_faces(pages, make_photo, tmp_path):
    lib, people, service = pages
    root = tmp_path / "lib"
    a, _ = make_photo("a.jpg", folder=root), make_photo("b.jpg", folder=root, size=(80, 60))
    scan(service.store, a, det(1))
    shutil.move(a, tmp_path / "via.jpg")
    load(lib, root)
    assert service.missing == [service.store.key(a)]
    shutil.move(tmp_path / "via.jpg", a)
    service.forget_missing()
    assert service.store.stats()[1] == 1
