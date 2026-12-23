"""Issue #25: «Da identificare» mostra tutti i gruppi e non li ricalcola a ogni modifica."""

import time

import numpy as np
import pytest

from hpm.core import faces
from hpm.core.faces import Detection, FaceStore, similarity_groups


def clustered(n, k, noise, seed):
    """`n` impronte normalizzate attorno a `k` centri (gruppi «piantati») + rumore."""
    rng = np.random.default_rng(seed)
    centers = rng.normal(size=(k, faces.EMB_DIM))
    e = centers[rng.integers(0, k, n)] + rng.normal(size=(n, faces.EMB_DIM)) * noise
    e /= np.linalg.norm(e, axis=1, keepdims=True)
    return e.astype(np.float32)


def reference_groups(embs, threshold, ids, photos=None):
    """Riferimento diretto: si unisce ogni volta la coppia di gruppi con la media più alta."""
    groups = [[i] for i in range(len(embs))]
    m = (embs @ embs.T).astype(np.float64)
    if photos is not None:
        p = np.asarray(photos)
        m[p[:, None] == p[None, :]] = -1e9  # mai insieme (la media resta sotto ogni soglia)
    np.fill_diagonal(m, -np.inf)
    while True:
        a, b = sorted(np.unravel_index(m.argmax(), m.shape))
        if a == b or m[a, b] < threshold:
            break
        na, nb = len(groups[a]), len(groups[b])
        row = (m[a] * na + m[b] * nb) / (na + nb)
        m[a], m[:, a] = row, row
        m[b], m[:, b] = -np.inf, -np.inf
        m[a, a] = -np.inf
        groups[a] += groups[b]
        groups[b] = []
    out = [sorted(ids[i] for i in g) for g in groups if g]
    return sorted(out, key=lambda g: (-len(g), g[0]))


@pytest.mark.parametrize("same_photo", [False, True])
@pytest.mark.parametrize(
    "seed,noise,threshold",
    [(1, 0.9, 0.38), (2, 1.2, 0.32), (3, 0.6, 0.45), (4, 3.0, 0.38)],
)
def test_same_groups_as_reference(seed, noise, threshold, same_photo):
    embs = clustered(400, 12, noise, seed)
    rng = np.random.default_rng(seed)
    ids = sorted(rng.choice(100_000, size=len(embs), replace=False).tolist())
    photos = rng.integers(0, 150, len(embs)).tolist() if same_photo else None
    got = [
        [ids[i] for i in g] for g in similarity_groups(embs, threshold, ids, photos)
    ]
    assert got == reference_groups(embs, threshold, ids, photos)


def test_edge_cases():
    assert similarity_groups(np.zeros((0, faces.EMB_DIM), np.float32), 0.38) == []
    one = clustered(1, 1, 0.1, 0)
    assert similarity_groups(one, 0.38) == [[0]]


def test_speed_5000():
    embs = clustered(5000, 5, 0.9, 5)  # pochi gruppi grandi: milioni di coppie simili
    # il limite è in rapporto alla velocità del computer (i Mac Intel della CI sono molto più lenti):
    # un confronto di ogni volto con tutti gli altri. Di solito il raggruppamento ne costa 3-5
    t = time.perf_counter()
    for e in embs:
        (embs @ e).argmax()
    one_pass = time.perf_counter() - t
    t = time.perf_counter()
    groups = similarity_groups(embs, 0.38)
    assert time.perf_counter() - t < 15 * one_pass
    assert sum(map(len, groups)) == 5000


# --- pagina Persone ---------------------------------------------------------------------------


def _add(store, tmp_path, name, vecs):
    return store.add_detections(
        str(tmp_path / name),
        1.0,
        10,
        [Detection((0.1, 0.1, 0.2, 0.2), 0.95, v, None) for v in vecs],
    )


def _random(n, seed):
    """`n` impronte indipendenti: ognuna è un gruppo a sé."""
    e = np.random.default_rng(seed).normal(size=(n, faces.EMB_DIM))
    return (e / np.linalg.norm(e, axis=1, keepdims=True)).astype(np.float32)


def test_signature_changes_only_with_unknown_set(tmp_path):
    store = FaceStore(str(tmp_path / "faces.sqlite"), str(tmp_path / "crops"))
    try:
        ids = _add(store, tmp_path, "a.jpg", _random(4, 9))
        sig = store.unknown_signature()
        p = store.create_person("Chiara")
        assert (
            store.unknown_signature() == sig
        )  # una persona senza volti non cambia nulla
        store.assign([ids[0]], p.id)
        assert store.unknown_signature() != sig
        store.unassign([ids[0]])
        assert store.unknown_signature() == sig
        store.ignore([ids[1]])
        assert store.unknown_signature() != sig
    finally:
        store.close()


class _Library:
    public = []
    provider = None


@pytest.fixture
def page(qapp, tmp_path):
    from PySide6.QtCore import QSettings

    from hpm.ui.people_page import FaceService, PeoplePage
    from hpm.ui.tags_ui import Tags

    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    service = FaceService(str(tmp_path), Tags(str(tmp_path / "tags.sqlite")), settings)
    pg = PeoplePage(service, _Library())
    yield pg
    service.store.close()


def _wait(pred, timeout=5.0):
    from PySide6.QtWidgets import QApplication

    end = time.monotonic() + timeout
    while not pred() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)
    assert pred()


def test_all_groups_reachable(page, tmp_path):
    from hpm.ui import people_page

    store = page.service.store
    n = 2 * people_page.FILL_BATCH + 120  # più di 500 gruppi da un volto ciascuno
    _add(store, tmp_path, "many.jpg", _random(n, 11))
    page.refresh()
    assert len(page._groups) == n
    assert page.tab_btns[1].text() == f"Da identificare ({n})"
    _wait(
        lambda: page.unknown.count() == n
    )  # la lista si riempie a blocchi, fino all'ultimo gruppo
    last = page.unknown.item(n - 1)
    assert (
        page._groups[last.data(people_page.Qt.ItemDataRole.UserRole)]
        == page._groups[-1]
    )


def test_changes_debounced_and_groups_cached(page, tmp_path, monkeypatch):
    store = page.service.store
    ids = _add(store, tmp_path, "a.jpg", _random(6, 3))
    calls = []
    real = store.unknown_groups
    monkeypatch.setattr(store, "unknown_groups", lambda t: calls.append(t) or real(t))

    for _ in range(5):  # molte modifiche ravvicinate: un solo aggiornamento
        page.service.changed.emit()
    _wait(lambda: len(calls) == 1)
    _wait(lambda: not page._refresh_timer.isActive())
    assert len(calls) == 1 and page.unknown.count() == 6

    p = store.create_person(
        "Chiara"
    )  # cambia solo l'elenco delle persone: gruppi dalla cache
    page.service.changed.emit()
    _wait(lambda: not page._refresh_timer.isActive())
    assert len(calls) == 1 and page.unknown.count() == 6

    page.service.assign(
        [ids[0]], p.id
    )  # un volto esce da «Da identificare»: si ricalcola
    _wait(lambda: len(calls) == 2)
    _wait(lambda: page.unknown.count() == 5)
    assert page.tab_btns[1].text() == "Da identificare (5)"
