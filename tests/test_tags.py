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
    store.add([a, b], "Mare")
    store.add([a], "Famiglia")
    store.add([a], "mare")  # stessa etichetta, maiuscole ignorate
    assert store.tags_of(a) == ["Mare", "Famiglia"]  # ordine di assegnazione
    assert store.tags() == [("Famiglia", 1), ("Mare", 2)]
    store.remove([a], "MARE")
    assert store.tags_of(a) == ["Famiglia"]
    assert store.paths_with(["Mare"]) == {store.key(b)}


def test_intersection(store, make_photo):
    a, b = make_photo("a.jpg"), make_photo("b.jpg", color=(1, 2, 3))
    store.add([a, b], "Mare")
    store.add([b], "Estate")
    assert store.paths_with(["mare", "estate"]) == {store.key(b)}


def test_rename_merges_and_delete(store, make_photo):
    a, b = make_photo("a.jpg"), make_photo("b.jpg", color=(1, 2, 3))
    store.add([a], "Vacanze")
    store.add([a, b], "Viaggi")
    store.rename("Vacanze", "Viaggi")  # unione: niente doppioni
    assert store.tags() == [("Viaggi", 2)]
    assert store.tags_of(a) == ["Viaggi"]
    store.rename("Viaggi", "Viaggi 2024")
    assert store.tags_of(b) == ["Viaggi 2024"]
    store.delete("viaggi 2024")
    assert store.tags() == [] and store.tags_of(a) == []


def test_persistence_and_move_copy(tmp_path, make_photo):
    a = make_photo("a.jpg")
    s = TagStore(str(tmp_path / "t.sqlite"))
    s.add([a], "Mare")
    s.close()
    s = TagStore(str(tmp_path / "t.sqlite"))
    assert s.tags_of(a) == ["Mare"]
    b = str(tmp_path / "copia.jpg")
    s.copy_tags([(a, b)])
    s.move_tags([(a, str(tmp_path / "spostata.jpg"))])
    assert s.tags_of(b) == ["Mare"] and s.tags_of(a) == []
    assert s.tags_of(str(tmp_path / "spostata.jpg")) == ["Mare"]
    s.close()


def test_relink_after_external_move(store, make_photo, tmp_path):
    a = make_photo("a.jpg", pattern=True)
    store.add([a], "Mare")
    dest = tmp_path / "altrove"
    dest.mkdir()
    moved = str(dest / "rinominata.jpg")
    shutil.move(a, moved)
    other = make_photo("other.jpg", color=(9, 9, 9))
    assert store.relink([moved, other]) == 1
    assert store.tags_of(moved) == ["Mare"]
    assert not os.path.exists(a)
