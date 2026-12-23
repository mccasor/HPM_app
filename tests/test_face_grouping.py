"""Grouping faces: no “chained” groups, and careful automatic linking."""

import numpy as np
import pytest

from hpm.core import faces
from hpm.core.faces import Detection, FaceStore, similarity_groups


def arc(*degrees):
    """Embeddings on a plane: the similarity of two is the cosine of the angle between them."""
    e = np.zeros((len(degrees), faces.EMB_DIM), np.float32)
    e[:, 0], e[:, 1] = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    return e


@pytest.fixture
def store(tmp_path):
    s = FaceStore(str(tmp_path / "faces.sqlite"), str(tmp_path / "crops"))
    yield s
    s.close()


def add(store, tmp_path, name, embs):
    return store.add_detections(str(tmp_path / name), 1.0, 10,
                                [Detection((0.1, 0.1, 0.2, 0.2), 0.95, e, None) for e in embs])


def test_chain_is_not_one_group():
    embs = arc(*range(0, 181, 20))  # each one is similar to its neighbor, the ends are opposite
    groups = similarity_groups(embs, 0.45)
    assert len(groups) > 1 and sorted(i for g in groups for i in g) == list(range(len(embs)))
    for g in groups:
        assert not {0, len(embs) - 1} <= set(g)
        assert (embs[g] @ embs[g].T).mean() >= 0.45


def test_identical_faces_terminate():
    assert similarity_groups(np.repeat(arc(0), 50, axis=0), 0.45) == [list(range(50))]


def test_faces_of_one_photo_stay_apart(store, tmp_path):
    a = add(store, tmp_path, "a.jpg", arc(0, 10))
    b = add(store, tmp_path, "b.jpg", arc(1, 11))
    assert store.unknown_groups(0.45) == [[a[0], b[0]], [a[1], b[1]]]


def test_one_wrong_face_does_not_attract_others(store, tmp_path):
    p = store.create_person("Chiara")
    for i, deg in enumerate((0, 2, 4, 6, 90)):  # the last one is a mistake
        store.assign(add(store, tmp_path, f"{i}.jpg", arc(deg)), p.id)
    new = add(store, tmp_path, "new.jpg", arc(95))
    assert store.auto_assign(new, 0.45) == []
    assert store.auto_assign(add(store, tmp_path, "vera.jpg", arc(3)), 0.45)


def test_person_once_per_photo(store, tmp_path):
    p = store.create_person("Chiara")
    store.assign(add(store, tmp_path, "a.jpg", arc(0)), p.id)
    new = add(store, tmp_path, "b.jpg", arc(20, 5))
    assert store.auto_assign(new, 0.45) == [(new[1], p.id)]  # the most similar
    assert store.auto_assign([new[0]], 0.45) == []  # at a later time too


@pytest.mark.parametrize("old,name", [(0.45, "strict"), (0.38, "normal"), (0.32, "loose")])
def test_saved_choice_is_kept(qapp, tmp_path, old, name):
    from PySide6.QtCore import QSettings
    from hpm.ui.people_page import FaceService
    from hpm.ui.tags_ui import Tags

    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    settings.setValue("faces/threshold", old)
    service = FaceService(str(tmp_path), Tags(str(tmp_path / "tags.sqlite")), settings)
    try:
        assert service.threshold == faces.THRESHOLDS[name]
        assert settings.value("faces/threshold") is None
    finally:
        service.store.close()
