import os

from hpm.core import organizer
from hpm.core.library import Entry
from hpm.core.private import (ORIGINS_FILE, is_private, load_origins, make_private, make_public,
                              private_dir)


def _touch(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def test_is_private(tmp_path):
    root = str(tmp_path)
    assert is_private(os.path.join(root, "private", "a.jpg"), root)
    assert is_private(os.path.join(root, "private", "sub", "a.jpg"), root)
    assert not is_private(os.path.join(root, "privatezza", "a.jpg"), root)
    assert not is_private(os.path.join(root, "2024", "private", "a.jpg"), root)


def test_round_trip_restores_original_folder(tmp_path):
    root = str(tmp_path)
    src = _touch(os.path.join(root, "2024", "March", "a.jpg"), b"A")
    done, failed = make_private(root, [src])
    assert not failed and len(done) == 1
    target = done[0][1]
    assert target == os.path.join(private_dir(root), "a.jpg")
    assert not os.path.exists(src) and os.path.exists(target)
    assert load_origins(root) == {"private/a.jpg": "2024/March/a.jpg"}

    done, failed = make_public(root, [target])
    assert not failed and done == [(target, src)]
    assert os.path.exists(src) and not os.path.exists(target)
    assert load_origins(root) == {}
    assert not os.path.exists(os.path.join(private_dir(root), ORIGINS_FILE))
    assert not os.path.exists(private_dir(root))  # empty: removed


def test_never_overwrites(tmp_path):
    root = str(tmp_path)
    a = _touch(os.path.join(root, "x", "a.jpg"), b"1")
    b = _touch(os.path.join(root, "y", "a.jpg"), b"2")
    done, _ = make_private(root, [a, b])
    targets = sorted(os.path.basename(t) for _, t in done)
    assert targets == ["a.jpg", "a_1.jpg"]
    # the original place was taken by another file: it goes back next to it, with another name
    _touch(a, b"new")
    back, _ = make_public(root, [t for _, t in done])
    assert sorted(os.path.relpath(t, root) for _, t in back) == sorted(
        [os.path.join("x", "a_1.jpg"), os.path.join("y", "a.jpg")])
    with open(a, "rb") as f:
        assert f.read() == b"new"


def test_unknown_origin_goes_to_root_and_skips(tmp_path):
    root = str(tmp_path)
    manual = _touch(os.path.join(root, "private", "m.jpg"))  # put there by hand, without a note
    public = _touch(os.path.join(root, "p.jpg"))
    done, _ = make_public(root, [manual, public])  # p.jpg isn't private: ignored
    assert done == [(manual, os.path.join(root, "m.jpg"))]
    done, _ = make_private(root, [os.path.join(root, "m.jpg"), os.path.join(root, "private", "zz.jpg")])
    assert len(done) == 1


def test_missing_file_is_reported(tmp_path):
    done, failed = make_private(str(tmp_path), [os.path.join(str(tmp_path), "no.jpg")])
    assert done == [] and failed[0][1] == "file not found"


def test_organizer_skips_excluded_folder(tmp_path, monkeypatch):
    root = str(tmp_path / "lib")
    _touch(os.path.join(root, "2024", "a.jpg"))
    _touch(os.path.join(root, "private", "b.jpg"))
    monkeypatch.setattr(organizer, "media_date", lambda p: __import__("datetime").datetime(2024, 1, 1))
    items = organizer.scan(root, True, False, None, None, None, "", (private_dir(root),))
    assert [os.path.basename(i.path) for i in items] == ["a.jpg"]


def test_private_of_a_library_inside_the_open_folder(tmp_path):
    """The library was tmp/2024; now the folder above is opened."""
    from datetime import datetime
    from hpm.core import discard
    top, lib = str(tmp_path), str(tmp_path / "2024")
    secret = _touch(os.path.join(lib, "March", "s.jpg"))
    (_, hidden), = make_private(lib, [secret])[0]
    plain = _touch(os.path.join(top, "x", "private", "p.jpg"))  # a folder of the user with that name
    assert is_private(hidden, top) and not is_private(plain, top)
    assert [i.path for i in organizer.scan(top, True, False, None, None, None, "")] == [plain]
    assert discard.find(top).checked == 1

    from hpm.ui.library_page import FolderIndex
    index = FolderIndex(top, [Entry(p, datetime(2024, 1, 1), 0) for p in (hidden, plain)])
    folder, = [f for f in index.items_in(top) if f.name == "2024"]  # still reachable, without counting it
    assert (folder.count, folder.cover) == (0, None)
    closed, = index.items_in(lib)
    assert closed.private and closed.count == 1

    done, failed = make_public(top, [hidden])  # back where it was, not in the folder above
    assert done == [(hidden, secret)] and not failed and not os.path.exists(private_dir(lib))


def test_the_marker_stays_while_there_are_private_files(tmp_path):
    lib = str(tmp_path / "2024")
    (_, hidden), = make_private(lib, [_touch(os.path.join(lib, "a.jpg"))])[0]
    by_hand = _touch(os.path.join(private_dir(lib), "b.jpg"))
    make_public(lib, [hidden])
    assert is_private(by_hand, str(tmp_path))
