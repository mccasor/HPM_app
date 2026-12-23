import os
import shutil

import pytest

from hpm.core.tags import TagStore


@pytest.fixture
def store(tmp_path):
    s = TagStore(str(tmp_path / "tags.sqlite"))
    yield s
    s.close()


def test_add_remove_and_counts(store, make_photo):
    a, b = make_photo("a.jpg"), make_photo("b.jpg", color=(1, 2, 3))
    store.add([a, b], "Sea")
    store.add([a], "Family")
    store.add([a], "sea")  # same tag, case ignored
    assert store.tags_of(a) == ["Sea", "Family"]  # order of assignment
    assert store.tags() == [("Family", 1), ("Sea", 2)]
    store.remove([a], "SEA")
    assert store.tags_of(a) == ["Family"]
    assert store.paths_with(["Sea"]) == {store.key(b)}


def test_intersection(store, make_photo):
    a, b = make_photo("a.jpg"), make_photo("b.jpg", color=(1, 2, 3))
    store.add([a, b], "Sea")
    store.add([b], "Summer")
    assert store.paths_with(["sea", "summer"]) == {store.key(b)}


def test_rename_merges_and_delete(store, make_photo):
    a, b = make_photo("a.jpg"), make_photo("b.jpg", color=(1, 2, 3))
    store.add([a], "Holidays")
    store.add([a, b], "Trips")
    store.rename("Holidays", "Trips")  # merge: no duplicates
    assert store.tags() == [("Trips", 2)]
    assert store.tags_of(a) == ["Trips"]
    store.rename("Trips", "Trips 2024")
    assert store.tags_of(b) == ["Trips 2024"]
    store.delete("trips 2024")
    assert store.tags() == [] and store.tags_of(a) == []


def test_persistence_and_move_copy(tmp_path, make_photo):
    a = make_photo("a.jpg")
    s = TagStore(str(tmp_path / "t.sqlite"))
    s.add([a], "Sea")
    s.close()
    s = TagStore(str(tmp_path / "t.sqlite"))
    assert s.tags_of(a) == ["Sea"]
    b = str(tmp_path / "copy.jpg")
    s.copy_tags([(a, b)])
    s.move_tags([(a, str(tmp_path / "spostata.jpg"))])
    assert s.tags_of(b) == ["Sea"] and s.tags_of(a) == []
    assert s.tags_of(str(tmp_path / "spostata.jpg")) == ["Sea"]
    s.close()


def test_relink_after_external_move(store, make_photo, tmp_path):
    a = make_photo("a.jpg", pattern=True)
    store.add([a], "Sea")
    dest = tmp_path / "altrove"
    dest.mkdir()
    moved = str(dest / "rinominata.jpg")
    shutil.move(a, moved)
    other = make_photo("other.jpg", color=(9, 9, 9))
    assert store.relink([moved, other]) == 1
    assert store.tags_of(moved) == ["Sea"]
    assert not os.path.exists(a)
