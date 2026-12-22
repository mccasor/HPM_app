"""Test delle correzioni a priorità media #8-#12: lock del TagStore, Live Photo, file accessori,
copie interrotte e Cestino dopo l'annullamento."""

import errno
import os
import shutil
import sys
import threading
from datetime import datetime

import pytest

from hpm.core import organizer
from hpm.core.tags import TagStore


def _opts(tmp_path, **kw):
    kw.setdefault("find_duplicates", False)
    return organizer.Options(str(tmp_path / "src"), str(tmp_path / "dst"), **kw)


def _run(opts):
    plan = organizer.plan(opts, organizer.analyze(opts).items)
    return plan, organizer.execute(opts, plan, [])


# --- #8 -------------------------------------------------------------------------------------------
def test_tag_reads_while_a_thread_moves_tags(tmp_path):
    store = TagStore(str(tmp_path / "tags.sqlite"))
    paths = [str(tmp_path / f"p{i}.jpg") for i in range(300)]
    store.add(paths, "Mare")
    stop = threading.Event()
    errors = []

    def mover():
        try:
            other = [p + ".b" for p in paths]
            while not stop.is_set():
                store.move_tags(zip(paths, other))
                store.move_tags(zip(other, paths))
        except Exception as e:  # pragma: no cover - fallirebbe il test
            errors.append(e)

    old_interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)  # cambi di thread frequentissimi: la gara si vede subito
    t = threading.Thread(target=mover)
    t.start()
    try:
        for _ in range(200):
            store.tags()
            store.paths_with(["Mare"])
            store.has_tags()
            store.tags_of(paths[0])
    finally:
        stop.set()
        t.join()
        sys.setswitchinterval(old_interval)
    assert not errors
    store.close()


# --- #9 -------------------------------------------------------------------------------------------
def test_live_photo_parts_get_the_same_name(make_photo, tmp_path):
    make_photo("IMG_0001.jpg", datetime(2024, 3, 1, 10), color=(1, 2, 3), pattern=True)
    make_photo("IMG_0002.jpg", datetime(2024, 3, 1, 11), color=(90, 2, 3), pattern=True)
    (tmp_path / "src" / "IMG_0002.MOV").write_bytes(b"video")  # data del file: oggi
    plan, res = _run(_opts(tmp_path))
    assert not res.errors
    targets = {a.item.name: a.target for a in plan}
    stem = lambda p: os.path.splitext(p)[0]  # noqa: E731
    assert stem(targets["IMG_0002.jpg"]) == stem(targets["IMG_0002.MOV"])
    assert stem(targets["IMG_0001.jpg"]) != stem(targets["IMG_0002.jpg"])
    marzo = tmp_path / "dst" / "2024" / "Marzo"
    assert sorted(os.listdir(marzo)) == [
        "Marzo_2024.jpg",
        "Marzo_2024_1.jpg",
        "Marzo_2024_1.mov",
    ]


def test_live_photo_counter_skips_names_taken_by_either_part(make_photo, tmp_path):
    make_photo("IMG_0005.jpg", datetime(2024, 3, 1), pattern=True)
    (tmp_path / "src" / "IMG_0005.mov").write_bytes(b"video")
    marzo = tmp_path / "dst" / "2024" / "Marzo"
    marzo.mkdir(parents=True)
    (marzo / "Marzo_2024.mov").write_bytes(
        b"altro video"
    )  # solo il video sarebbe in conflitto
    plan, res = _run(_opts(tmp_path))
    assert not res.errors
    assert sorted(os.path.basename(a.target) for a in plan) == [
        "Marzo_2024_1.jpg",
        "Marzo_2024_1.mov",
    ]
    assert (marzo / "Marzo_2024.mov").read_bytes() == b"altro video"


def test_same_extension_in_two_cases_does_not_loop(make_photo, tmp_path):
    a = make_photo("IMG_1.jpg", datetime(2024, 3, 1), pattern=True)
    items = [
        organizer.MediaItem(a, datetime(2024, 3, 1), 1),
        organizer.MediaItem(a[:-3] + "JPG", datetime(2024, 3, 1), 1),
    ]
    plan = organizer.plan(_opts(tmp_path), items)
    assert len({p.target for p in plan}) == 2


# --- #10 ------------------------------------------------------------------------------------------
def test_sidecars_follow_their_photo(make_photo, tmp_path):
    make_photo("IMG_0007.jpg", datetime(2024, 5, 2), pattern=True)
    src = tmp_path / "src"
    (src / "IMG_0007.AAE").write_bytes(b"modifiche")
    (src / "IMG_0007.jpg.xmp").write_bytes(b"xmp")
    (src / "IMG_0008.AAE").write_bytes(b"di un'altra foto")
    plan, res = _run(_opts(tmp_path))
    assert not res.errors
    maggio = tmp_path / "dst" / "2024" / "Maggio"
    assert sorted(os.listdir(maggio)) == [
        "Maggio_2024.aae",
        "Maggio_2024.jpg",
        "Maggio_2024.jpg.xmp",
    ]
    assert (maggio / "Maggio_2024.aae").read_bytes() == b"modifiche"
    assert sorted(os.listdir(src)) == ["IMG_0008.AAE"]


def test_sidecars_are_copied_when_copying(make_photo, tmp_path):
    make_photo("IMG_0009.jpg", datetime(2024, 5, 2), pattern=True)
    (tmp_path / "src" / "IMG_0009.xmp").write_bytes(b"xmp")
    plan, res = _run(_opts(tmp_path, copy=True))
    assert not res.errors
    assert os.path.exists(tmp_path / "src" / "IMG_0009.xmp")
    assert os.path.exists(tmp_path / "dst" / "2024" / "Maggio" / "Maggio_2024.xmp")


# --- #11 ------------------------------------------------------------------------------------------
def _disk_full(src, dst, *a, **kw):
    with open(dst, "wb") as f:
        f.write(b"x" * 1000)  # metà file
    raise OSError(errno.ENOSPC, "No space left on device")


@pytest.mark.parametrize("copy", [True, False])
def test_failed_copy_leaves_no_partial_file(make_photo, tmp_path, monkeypatch, copy):
    src = make_photo("IMG_0010.jpg", datetime(2024, 6, 1), pattern=True)
    real_rename = os.rename

    def cross_device(a, b):  # spostamento verso un altro disco: niente rinomina
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(organizer.shutil, "copy2", _disk_full)
    monkeypatch.setattr(organizer.os, "rename", cross_device)
    plan, res = _run(_opts(tmp_path, copy=copy))
    monkeypatch.setattr(organizer.os, "rename", real_rename)
    assert len(res.errors) == 1 and not res.done
    assert os.listdir(tmp_path / "dst" / "2024" / "Giugno") == []
    assert os.path.exists(src)  # l'originale non si tocca


def test_move_to_another_disk_copies_then_removes(make_photo, tmp_path, monkeypatch):
    src = make_photo("IMG_0011.jpg", datetime(2024, 6, 1), pattern=True)
    data = open(src, "rb").read()
    monkeypatch.setattr(
        organizer.os,
        "rename",
        lambda a, b: (_ for _ in ()).throw(OSError(errno.EXDEV, "cross-device")),
    )
    plan, res = _run(_opts(tmp_path))
    assert not res.errors and not os.path.exists(src)
    assert open(plan[0].target, "rb").read() == data
    assert os.listdir(os.path.dirname(plan[0].target)) == ["Giugno_2024.jpg"]


# --- #12 ------------------------------------------------------------------------------------------
def test_cancelled_run_reports_no_trashed_duplicates(make_photo, tmp_path, monkeypatch):
    a = make_photo("a.jpg", datetime(2024, 1, 1), pattern=True)
    b = str(tmp_path / "src" / "b.jpg")
    shutil.copy(a, b)
    trashed = []
    monkeypatch.setattr(organizer, "trash", trashed.append)
    opts = _opts(tmp_path, trash_rejected=True)
    res = organizer.execute(opts, [], [b], cancelled=lambda: True)
    assert res.rejected == [] and trashed == []
    res = organizer.execute(opts, [], [b])
    assert res.rejected == [b] and trashed == [b]
    res = organizer.execute(_opts(tmp_path), [], [b], cancelled=lambda: True)
    assert res.rejected == [b]  # lasciati dove sono: vanno comunque elencati
