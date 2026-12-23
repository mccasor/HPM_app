"""Tests of the fixes #13 (path keys), #15 (only one face analysis), #16 (speed of duplicates),
#17 (chained groups) and #18 (viewer title)."""

import os
import random
import sqlite3
import sys
import time
import unicodedata
from datetime import datetime

import numpy as np
import pytest

from hpm.core import duplicates
from hpm.core.faces import Detection, FaceStore
from hpm.core.fsutil import path_key, real_path
from hpm.core.tags import TagStore

mac_or_win = pytest.mark.skipif(
    sys.platform not in ("darwin", "win32"),
    reason="file system that ignores case and Unicode forms",
)


def nfc(s):
    return unicodedata.normalize("NFC", s)


def nfd(s):
    return unicodedata.normalize("NFD", s)


# --- #13 ------------------------------------------------------------------------------------------
@mac_or_win
def test_tags_found_with_any_unicode_form_or_case(tmp_path):
    folder = tmp_path / nfc("Città")
    folder.mkdir()
    photo = folder / "Photo.JPG"
    photo.write_bytes(b"x")
    store = TagStore(str(tmp_path / "tags.sqlite"))
    store.add([str(photo)], "Sea")
    variants = [
        str(tmp_path / nfd("Città") / "Photo.JPG"),
        str(tmp_path / nfc("CITTÀ") / "photo.jpg"),
    ]
    for v in variants:
        assert store.tags_of(v) == ["Sea"]
    store.close()


@mac_or_win
def test_real_path_restores_names_from_key(tmp_path):
    folder = tmp_path / nfc("Città")
    folder.mkdir()
    photo = folder / "Photo.JPG"
    photo.write_bytes(b"x")
    key = path_key(str(photo))
    assert key.endswith(nfc("città/photo.jpg").replace("/", os.sep))
    shown = real_path(key)
    assert nfc(shown).endswith(nfc(os.path.join("Città", "Photo.JPG")))
    assert path_key(shown) == key
    missing = str(tmp_path / "missing.jpg")
    assert real_path(missing) == missing


def _old_key(path):  # how versions up to 1.1.0 saved the keys
    return os.path.normcase(os.path.abspath(path))


@mac_or_win
def test_old_tag_database_is_migrated(tmp_path):
    db = str(tmp_path / "tags.sqlite")
    TagStore(db).close()  # creates the schema...
    con = sqlite3.connect(db)
    con.execute(
        "PRAGMA user_version = 0"
    )  # ...as if it were from a previous version
    a = _old_key(str(tmp_path / nfd("Città") / "A.jpg"))
    a_bis = _old_key(
        str(tmp_path / nfc("città") / "a.jpg")
    )  # same file, written differently
    con.executemany(
        "INSERT INTO tags(id, name) VALUES (?, ?)", [(1, "Sea"), (2, "Summer")]
    )
    con.executemany(
        "INSERT INTO photos(key, fp) VALUES (?, ?)", [(a, "1:x"), (a_bis, "1:x")]
    )
    con.executemany(
        "INSERT INTO photo_tags VALUES (?, ?, ?)",
        [(a, 1, 1), (a_bis, 1, 2), (a_bis, 2, 3)],
    )
    con.commit()
    con.close()

    store = TagStore(db)
    assert sorted(store.tags_of(str(tmp_path / nfc("Città") / "A.jpg"))) == [
        "Sea",
        "Summer",
    ]
    assert store.tags() == [("Sea", 1), ("Summer", 1)]
    store.close()
    assert os.path.exists(db + ".before-keys-v1")
    con = sqlite3.connect(db)
    assert con.execute("PRAGMA user_version").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM photos").fetchone()[0] == 1
    con.close()
    # the backup copy has the earlier data
    old = sqlite3.connect(db + ".before-keys-v1")
    assert old.execute("SELECT COUNT(*) FROM photos").fetchone()[0] == 2
    old.close()


@mac_or_win
def test_old_face_database_is_migrated(tmp_path):
    db = str(tmp_path / "faces.sqlite")
    FaceStore(db, str(tmp_path / "crops")).close()
    con = sqlite3.connect(db)
    con.execute("PRAGMA user_version = 0")
    old = _old_key(str(tmp_path / "Photos" / nfd("Così.JPG")))
    con.execute(
        "INSERT INTO faces(key, x, y, w, h, score, emb) VALUES (?, 0, 0, 1, 1, 1, ?)",
        (old, np.zeros(4, np.float32).tobytes()),
    )
    con.execute("INSERT INTO scanned VALUES (?, 5.0, 10)", (old,))
    con.commit()
    con.close()
    store = FaceStore(db, str(tmp_path / "crops"))
    new_path = str(tmp_path / "photos" / nfc("così.jpg"))
    assert store.is_scanned(new_path, 5.0, 10)
    assert store.face(1).key == path_key(new_path)
    store.close()


def test_migration_runs_once_and_keeps_new_data(tmp_path):
    db = str(tmp_path / "tags.sqlite")
    store = TagStore(db)
    store.add([str(tmp_path / "x.jpg")], "Sea")
    store.close()
    store = TagStore(db)
    assert store.tags() == [("Sea", 1)]
    store.close()
    assert not os.path.exists(
        db + ".before-keys-v1"
    )  # nothing to migrate, no copy


# --- #15 ------------------------------------------------------------------------------------------
@pytest.fixture
def service(qapp, tmp_path):
    from PySide6.QtCore import QSettings
    from hpm.ui.people_page import FaceService
    from hpm.ui.tags_ui import Tags

    s = FaceService(
        str(tmp_path / "data"),
        Tags(str(tmp_path / "tags.sqlite")),
        QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat),
    )
    yield s
    s.close()


def test_only_one_face_analysis_at_a_time(service):
    events = []
    service.busy_changed.connect(events.append)
    first = service.analyze_task(["/x/a.jpg"])
    assert first is not None and service.is_busy()
    assert (
        service.analyze_task(["/x/b.jpg"]) is None
    )  # Organize and People can't overlap
    first.cancelled_sig.emit()
    assert not service.is_busy() and events == [True, False]
    assert service.analyze_task(["/x/b.jpg"]) is not None


def test_clear_waits_for_running_analysis(service, tmp_path):
    calls = []

    class FakeTask:  # the running analysis: writes one more face before noticing the cancellation
        def cancel(self):
            calls.append("cancel")

        def wait(self, timeout=None):
            service.store.add_detections(
                str(tmp_path / "tardiva.jpg"),
                1.0,
                1,
                [Detection((0, 0, 1, 1), 1.0, np.ones(512, np.float32), None)],
            )
            calls.append("wait")
            return True

    service.analysis = FakeTask()
    service.clear_all()
    assert calls == ["cancel", "wait"]
    assert service.store.stats()[1] == 0  # no face survives the deletion


# --- #16 ------------------------------------------------------------------------------------------
def test_content_read_only_for_files_with_same_size(make_photo, tmp_path, monkeypatch):
    a = make_photo(
        "a.jpg", datetime(2024, 1, 1), color=(10, 20, 30), size=(64, 48), pattern=True
    )
    b = make_photo(
        "b.jpg", datetime(2024, 1, 1), color=(200, 10, 90), size=(90, 70), pattern=True
    )
    c = str(tmp_path / "src" / "c.jpg")
    with open(a, "rb") as f, open(c, "wb") as g:
        g.write(f.read())
    read = []
    real = duplicates.content_hash
    monkeypatch.setattr(
        duplicates, "content_hash", lambda p, *k: read.append(p) or real(p, *k)
    )
    groups = duplicates.group_similar([a, b, c], duplicates.SENSITIVITY["identical"])
    assert groups == [[0, 2]]
    assert sorted(read) == sorted(
        [a, c]
    )  # b has a unique size: no need to read it all


def test_similarity_search_is_fast_on_large_libraries():
    rnd = random.Random(3)
    hashes = [rnd.getrandbits(64) for _ in range(20000)]
    t0 = time.perf_counter()
    duplicates.cluster(
        duplicates.similar_pairs(hashes, duplicates.SENSITIVITY["similar"])
    )
    assert time.perf_counter() - t0 < 5  # before: 27.6 s


# --- #17 ------------------------------------------------------------------------------------------
def test_chain_of_small_changes_does_not_join_distant_photos():
    rnd = random.Random(5)
    bits = list(range(64))
    rnd.shuffle(bits)
    h = rnd.getrandbits(64)
    chain = [h]
    for k in range(
        20
    ):  # each step changes 3 bits: neighbors are similar, the ends are 60 bits apart
        for b in bits[k * 3 : (k + 1) * 3]:
            h ^= 1 << b
        chain.append(h)
    threshold = duplicates.SENSITIVITY["very similar"]
    groups = duplicates.cluster(duplicates.similar_pairs(chain, threshold))
    assert len(groups) > 1
    for g in groups:
        assert (
            max(duplicates.hamming(chain[a], chain[b]) for a in g for b in g)
            <= 2 * threshold
        )


# --- #18 ------------------------------------------------------------------------------------------
def test_viewer_title_does_not_widen_the_window(qapp, make_photo, tmp_path):
    from hpm.core.library import Entry
    from hpm.ui.viewer import Viewer

    path = make_photo(
        "A really very long file name " * 4 + ".jpg", datetime(2024, 1, 1)
    )
    v = Viewer([Entry(path, datetime(2024, 1, 1), os.path.getmtime(path))], 0)
    v.title.setText(
        os.path.basename(path)
        + "   ·   Tags: "
        + ", ".join(f"Person {i}" for i in range(80))
    )
    assert v.minimumSizeHint().width() < 1000  # before: 2568 px
    assert v.title.toolTip().startswith("A really")  # the full text stays in the tooltip
    v.deleteLater()
