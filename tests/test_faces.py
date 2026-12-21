import os

import numpy as np
import pytest

from hpm.core import faces
from hpm.core.faces import Detection, FaceStore

RNG = np.random.default_rng(7)


def person_vec():
    v = RNG.normal(size=faces.EMB_DIM).astype(np.float32)
    return v / np.linalg.norm(v)


def near(v, noise=0.25):
    w = v + RNG.normal(scale=noise / np.sqrt(faces.EMB_DIM), size=v.shape).astype(np.float32)
    return w / np.linalg.norm(w)


def det(v):
    return Detection((0.1, 0.1, 0.2, 0.2), 0.95, v, None)


@pytest.fixture
def store(tmp_path):
    s = FaceStore(str(tmp_path / "faces.sqlite"), str(tmp_path / "crops"))
    yield s
    s.close()


def add(store, tmp_path, name, *vecs):
    p = str(tmp_path / name)
    return store.add_detections(p, 1.0, 10, [det(v) for v in vecs])


def test_labels_for_same_name(store):
    assert store.next_label("Chiara") == "Chiara"
    a = store.create_person("Chiara")
    assert a.label == "Chiara"
    b = store.create_person("chiara")
    c = store.create_person("Chiara")
    assert (b.label, c.label) == ("chiara_1", "Chiara_2")
    assert {p.id for p in store.persons_named("CHIARA")} == {a.id, b.id, c.id}


def test_scan_bookkeeping(store, tmp_path):
    p = str(tmp_path / "x.jpg")
    assert not store.is_scanned(p, 1.0, 10)
    store.add_detections(p, 1.0, 10, [])
    assert store.is_scanned(p, 1.0, 10) and not store.is_scanned(p, 2.0, 10)


def test_groups_assign_and_auto_match(store, tmp_path):
    chiara, marco = person_vec(), person_vec()
    ids = add(store, tmp_path, "a.jpg", near(chiara), near(marco))
    ids += add(store, tmp_path, "b.jpg", near(chiara))
    ids += add(store, tmp_path, "c.jpg", near(marco))
    groups = store.unknown_groups(0.38)
    assert sorted(sorted(g) for g in groups) == sorted([sorted([ids[0], ids[2]]), sorted([ids[1], ids[3]])])

    p = store.create_person("Chiara")
    keys = store.assign([ids[0], ids[2]], p.id)
    assert keys == {store.key(str(tmp_path / "a.jpg")), store.key(str(tmp_path / "b.jpg"))}
    new = add(store, tmp_path, "d.jpg", near(chiara), near(marco))
    matched = store.auto_assign(new, 0.38)
    assert matched == [(new[0], p.id)]
    assert store.face(new[0]).person == p.id and store.face(new[1]).person is None
    assert store.persons()[0].photos == 3


def test_ignore_unassign_merge(store, tmp_path):
    v = person_vec()
    ids = add(store, tmp_path, "a.jpg", near(v), near(v))
    store.ignore([ids[1]])
    assert store.unknown_groups(0.38) == [[ids[0]]]
    assert store.auto_assign([ids[1]], 0.38) == []  # gli ignorati non vengono mai proposti
    a, b = store.create_person("Chiara"), store.create_person("Chiara")
    store.assign([ids[0]], b.id)
    store.merge_persons(b.id, a.id)
    assert store.face(ids[0]).person == a.id and [p.id for p in store.persons()] == [a.id]
    left = store.unassign([ids[0]])
    assert left == {(store.key(str(tmp_path / "a.jpg")), "Chiara")}  # la foto perde l'etichetta
    assert store.face(ids[0]).person is None


def test_unassign_keeps_label_if_another_face_of_same_person(store, tmp_path):
    v = person_vec()
    ids = add(store, tmp_path, "a.jpg", near(v), near(v))
    p = store.create_person("Chiara")
    store.assign(ids, p.id)
    assert store.unassign([ids[0]]) == set()


def test_move_and_clear(store, tmp_path):
    v = person_vec()
    ids = add(store, tmp_path, "a.jpg", near(v))
    store.move_keys([(str(tmp_path / "a.jpg"), str(tmp_path / "b.jpg"))])
    assert store.face(ids[0]).key == store.key(str(tmp_path / "b.jpg"))
    assert store.is_scanned(str(tmp_path / "b.jpg"), 1.0, 10)
    store.create_person("Chiara")
    labels = store.clear_all()
    assert labels == ["Chiara"] and store.persons() == [] and store.face(ids[0]) is None


@pytest.mark.skipif(not faces.models_available(), reason="modelli non scaricati")
def test_engine_on_blank_image(tmp_path):
    from PIL import Image
    p = tmp_path / "vuota.jpg"
    Image.new("RGB", (640, 480), (128, 128, 128)).save(p)
    assert faces.FaceEngine().analyze(str(p)) == []


def test_copy_keys(store, tmp_path):
    v = person_vec()
    ids = add(store, tmp_path, "a.jpg", near(v))
    p = store.create_person("Chiara")
    store.assign(ids, p.id)
    store.copy_keys([(str(tmp_path / "a.jpg"), str(tmp_path / "copia.jpg"))])
    assert store.labels_of_key(str(tmp_path / "copia.jpg")) == ["Chiara"]
    assert store.persons()[0].photos == 2
