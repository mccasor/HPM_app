import os
from datetime import datetime

from hpm.core import library, thumbs


def test_scan_uses_cache(make_photo, tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    make_photo("a.jpg", datetime(2021, 5, 1), folder=lib / "2021")
    make_photo("b.jpg", datetime(2023, 2, 1), folder=lib / "2023")
    cache = library.DateCache(str(tmp_path / "cache.sqlite"))
    entries = library.scan_library(str(lib), cache)
    assert [e.name for e in entries] == ["b.jpg", "a.jpg"]
    calls = []
    monkeypatch.setattr(library, "media_date", lambda p: calls.append(p))
    again = library.scan_library(str(lib), cache)
    assert calls == [] and [e.date for e in again] == [e.date for e in entries]
    grouped = library.group_by_month(entries)
    assert list(grouped) == [2023, 2021] and list(grouped[2021]) == [5]
    assert [os.path.basename(p) for p in library.subfolders(str(lib))] == ["2021", "2023"]


def test_thumbnail(make_photo, tmp_path):
    p = make_photo("big.jpg", size=(1200, 800))
    out = thumbs.make_thumbnail(p, str(tmp_path / "thumbs"))
    from PIL import Image
    assert out and max(Image.open(out).size) == thumbs.THUMB_SIZE
    assert thumbs.make_thumbnail(p, str(tmp_path / "thumbs")) == out


def test_move_to_trash_reports_failures(tmp_path, monkeypatch):
    a, b = tmp_path / "a.jpg", tmp_path / "b.jpg"
    a.write_bytes(b"x")
    b.write_bytes(b"y")
    sent = []

    def fake_trash(p):
        if p.endswith("b.jpg"):
            raise OSError("bloccato")
        sent.append(p)
        os.remove(p)

    from hpm.core import fsutil
    monkeypatch.setattr(fsutil, "_send2trash", fake_trash)
    done, failed = fsutil.move_to_trash([str(a), str(b), str(tmp_path / "manca.jpg")])
    assert done == [str(a)] and not a.exists() and b.exists()
    assert [os.path.basename(p) for p, _ in failed] == ["b.jpg", "manca.jpg"]
