"""Helper condivisi (fsutil), rotazione, aggiornamenti, Preferiti ed etichette delle persone."""

import os

import numpy as np
import pytest
from PIL import Image, ImageOps

from hpm.core import fsutil, rotate, updates
from hpm.core.faces import FaceStore
from hpm.core.tags import FAVORITE, TagStore


# --- fsutil -------------------------------------------------------------------
def test_inside_needs_a_separator(tmp_path):
    lib = str(tmp_path / "org_lib")
    assert fsutil.inside(os.path.join(lib, "a", "b.jpg"), lib)
    assert fsutil.inside(lib, lib)
    assert not fsutil.inside(str(tmp_path / "org_lib2"), lib)


def test_free_name_never_overwrites(tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"x")
    (tmp_path / "a_1.jpg").write_bytes(b"x")
    assert fsutil.free_name(str(tmp_path), "a.jpg") == str(tmp_path / "a_2.jpg")
    assert fsutil.free_name(str(tmp_path), "b.jpg") == str(tmp_path / "b.jpg")


def test_free_path_respects_taken_and_reuse(tmp_path):
    (tmp_path / "x.jpg").write_bytes(b"x")
    name = lambda n: "x.jpg" if n is None else f"x_{n}.jpg"  # noqa: E731
    # il file stesso può restare dov'è
    assert fsutil.free_path(str(tmp_path), name, reuse=str(tmp_path / "x.jpg")) == str(
        tmp_path / "x.jpg"
    )
    taken = {fsutil.compare_key(str(tmp_path / "x_1.jpg"))}
    assert fsutil.free_path(str(tmp_path), name, taken=taken) == str(
        tmp_path / "x_2.jpg"
    )


# --- rotazione ------------------------------------------------------------------
def _asym(path, fmt="JPEG", orientation=None):
    arr = np.zeros((40, 80, 3), np.uint8)
    arr[:, :20] = (255, 0, 0)  # striscia rossa a sinistra
    img = Image.fromarray(arr)
    kw = {}
    if orientation:
        ex = Image.Exif()
        ex[0x0112] = orientation
        kw["exif"] = ex.tobytes()
    img.save(path, fmt, **kw)
    return path


def _shown(path):
    with Image.open(path) as im:
        return np.asarray(ImageOps.exif_transpose(im).convert("RGB"))


@pytest.mark.parametrize("clockwise", [True, False])
def test_rotate_jpeg_lossless_via_exif(tmp_path, clockwise):
    p = _asym(str(tmp_path / "a.jpg"), orientation=1)
    before = open(p, "rb").read()
    rotate.rotate(p, clockwise)
    after = open(p, "rb").read()
    assert len(after) == len(before)  # solo il valore EXIF cambia
    assert sum(a != b for a, b in zip(before, after)) <= 2
    shown = _shown(p)
    assert shown.shape[:2] == (80, 40)
    # oraria: la striscia rossa (sinistra) va in alto; antioraria: in basso
    red_rows = np.where(shown[:, :, 0].mean(axis=1) > 128)[0]
    assert (red_rows.max() < 40) if clockwise else (red_rows.min() >= 40)


def test_rotate_four_times_is_identity(tmp_path):
    p = _asym(str(tmp_path / "a.jpg"), orientation=6)
    first = _shown(p)
    for _ in range(4):
        rotate.rotate(p, True)
    assert (_shown(p) == first).all()


def test_rotate_resaves_png_and_jpeg_without_exif(tmp_path):
    for name, fmt in (("a.png", "PNG"), ("b.jpg", "JPEG")):
        p = _asym(str(tmp_path / name), fmt)
        rotate.rotate(p, True)
        assert _shown(p).shape[:2] == (80, 40)
        assert not os.path.exists(p + ".hpm-rotate.tmp")


def test_rotate_refuses_videos_and_heic(tmp_path):
    for name in ("v.mov", "x.heic"):
        p = tmp_path / name
        p.write_bytes(b"0000")
        assert not rotate.can_rotate(str(p))
        with pytest.raises(rotate.RotateError):
            rotate.rotate(str(p), True)


# --- aggiornamenti --------------------------------------------------------------------
def test_version_compare():
    assert updates.is_newer("v1.2.0", "1.1.9")
    assert updates.is_newer("1.10", "1.9.9")
    assert not updates.is_newer("1.0", "1.0.0")
    assert not updates.is_newer("v1.0.0", "1.0.1")
    assert not updates.is_newer("nightly", "1.0.0")


# --- Preferiti ed etichette delle persone -------------------------------------------------
def test_favorite_is_a_tag(tmp_path):
    s = TagStore(str(tmp_path / "t.sqlite"))
    p = str(tmp_path / "a.jpg")
    open(p, "wb").write(b"x")
    s.add([p], FAVORITE)
    assert s.tags_of(p) == [FAVORITE]
    s.refresh_fingerprints([p])  # non deve fallire
    s.close()


def test_person_label_never_takes_a_manual_tag_name(tmp_path):
    store = FaceStore(str(tmp_path / "f.sqlite"), str(tmp_path / "crops"))
    p = store.create_person("Mare", reserved={"mare", "Montagna"})
    assert p.name == "Mare" and p.label == "Mare_1"
    assert store.person_by_label("mare_1").id == p.id
    old, new = store.rename_person(p.id, "Montagna", reserved={"Montagna"})
    assert (old, new) == ("Mare_1", "Montagna_1")
    store.close()
