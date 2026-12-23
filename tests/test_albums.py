"""Albums: contents, order, moved photos, backup."""
import os
import shutil

import pytest

from hpm.core import backup
from hpm.core.faces import FaceStore
from hpm.core.tags import TagStore


@pytest.fixture
def store(tmp_path):
    s = TagStore(str(tmp_path / "data" / "tags.sqlite"))
    yield s
    s.close()


@pytest.fixture
def photos(tmp_path):
    (tmp_path / "lib").mkdir()
    out = []
    for n in "abcd":
        p = tmp_path / "lib" / f"{n}.jpg"
        p.write_bytes(n.encode() * 100)
        out.append(str(p))
    return out


def keys(store, *paths):
    return [store.key(p) for p in paths]


def test_create_rename_delete(store, photos):
    a = store.create_album("  Estate   2024 ")
    assert store.albums() == [(a, "Estate 2024")]
    assert store.create_album("ESTATE 2024") is None and store.create_album(" ") is None
    b = store.create_album("Natale")
    assert not store.rename_album(b, "estate 2024") and store.rename_album(b, "natale")
    assert store.add_to_album(a, photos[:2]) == 2 and store.add_to_album(a, photos) == 2
    store.delete_album(a)
    assert store.albums() == [(b, "natale")] and store.album_keys(a) == []
    assert not store._db.execute("SELECT 1 FROM album_photos").fetchone()


def test_order_is_kept(store, photos, tmp_path):
    a, b, c, d = photos
    album = store.create_album("X")
    store.add_to_album(album, [c, a, b, d])
    store.remove_from_album(album, [a])
    store.order_album(album, [d, c])  # b isn't on screen: it goes last
    assert store.album_keys(album) == keys(store, d, c, b)
    store.add_to_album(album, [a])
    again = TagStore(str(tmp_path / "data" / "tags.sqlite"))
    assert again.album_keys(album) == keys(store, d, c, b, a)
    again.close()


def test_albums_follow_the_photos(store, photos, tmp_path):
    a, b, c, d = photos
    album, other = store.create_album("X"), store.create_album("Y")
    store.add_to_album(album, [a, b, c])
    store.add_to_album(other, [b])
    new = str(tmp_path / "lib" / "moved.jpg")
    os.rename(b, new)
    store.move_tags([(b, new)])
    assert store.album_keys(album) == keys(store, a, new, c) and store.album_keys(other) == keys(store, new)
    store.replace_in_albums([(a, c)])  # c is already there: only once
    assert store.album_keys(album) == keys(store, new, c)
    # moved outside the app, without any tag
    os.rename(c, d + "2")
    assert store.relink([a, new, d, d + "2"]) == 1
    assert store.album_keys(album) == keys(store, new, d + "2")
    store.forget([new])
    assert store.album_keys(album) == keys(store, d + "2") and store.album_keys(other) == []


def test_relink_with_tags_and_albums(store, photos):
    """The same photo has tags and an album, saved with two different fingerprints."""
    a, b, *_ = photos
    album = store.create_album("X")
    store.add_to_album(album, [a])
    store.add([a], "Sea")
    store._db.execute("UPDATE photos SET fp = 'old'")
    os.replace(a, b)
    assert store.relink([b]) == 1
    assert store.tags_of(b) == ["Sea"] and store.album_keys(album) == keys(store, b)


@pytest.mark.parametrize("old_backup", [False, True])
def test_backup(store, photos, tmp_path, old_backup):
    faces = FaceStore(str(tmp_path / "data" / "faces.sqlite"), str(tmp_path / "data" / "faces"))
    album = store.create_album("X")
    store.add_to_album(album, [photos[1], photos[0]])
    store.add([photos[0]], "Sea")
    if old_backup:  # made before albums existed
        store._db.executescript("DROP TABLE album_photos; DROP TABLE albums;")
    out = tmp_path / "out"
    out.mkdir()
    f = backup.create(str(out), store, faces, {"library_root": str(tmp_path / "lib"), "start_page": "library"}, "1")
    faces.close()
    shutil.copytree(tmp_path / "lib", tmp_path / "other")
    settings = backup.stage(backup.read_info(f), str(tmp_path / "data"), str(tmp_path / "other"))
    assert settings["start_page"] == "library"
    s = TagStore(str(tmp_path / "data" / backup._STAGE / "tags.sqlite"))
    assert s.tags_of(str(tmp_path / "other" / "a.jpg")) == ["Sea"]
    if not old_backup:
        assert s.album_keys(album) == keys(s, str(tmp_path / "other" / "b.jpg"), str(tmp_path / "other" / "a.jpg"))
    s.close()
