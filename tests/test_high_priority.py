"""Test delle correzioni ad alta priorità: #3 (Private con maiuscole), #4 (immagini uniformi
nei doppioni), #6 (cache delle miniature in byte)."""

import os
import shutil
import sys
import unicodedata

import pytest
from PIL import Image

from hpm.core import duplicates, organizer
from hpm.core.fsutil import inside, same_path
from hpm.core.library import scan_library
from hpm.core.private import is_private, make_private

mac_or_win = pytest.mark.skipif(
    sys.platform not in ("darwin", "win32"),
    reason="file system che non distingue le maiuscole",
)


@mac_or_win
def test_paths_ignore_case_and_unicode_form(tmp_path):
    root = str(tmp_path)
    assert same_path(os.path.join(root, "Private"), os.path.join(root, "private"))
    assert inside(os.path.join(root, "PRIVATE", "a.jpg"), os.path.join(root, "private"))
    nfc = unicodedata.normalize("NFC", "Città")
    nfd = unicodedata.normalize("NFD", "Città")
    assert same_path(os.path.join(root, nfc), os.path.join(root, nfd))
    assert not inside(
        os.path.join(root, "private2", "a.jpg"), os.path.join(root, "private")
    )


@mac_or_win
def test_existing_capitalized_private_folder_stays_private(tmp_path):
    root = tmp_path / "lib"
    (root / "Private").mkdir(parents=True)
    photo = root / "2024" / "x.jpg"
    photo.parent.mkdir()
    Image.new("RGB", (8, 8), (1, 2, 3)).save(photo)
    done, failed = make_private(str(root), [str(photo)])
    assert not failed and len(done) == 1
    found = [e.path for e in scan_library(str(root))]
    assert len(found) == 1
    assert is_private(found[0], str(root))
    # Organizza (origine = libreria) la esclude come fa l'app
    items = organizer.scan(
        str(root),
        True,
        False,
        None,
        None,
        None,
        "",
        (os.path.join(str(root), "private"),),
    )
    assert items == []


def _flat(path, color, size=(240, 180), noise=0):
    img = Image.new("RGB", size, color)
    if noise:  # un leggero rumore: la foto resta quasi uniforme
        import random

        rnd = random.Random(color[0])
        for _ in range(200):
            img.putpixel(
                (rnd.randrange(size[0]), rnd.randrange(size[1])),
                tuple(min(255, c + noise) for c in color),
            )
    img.save(path, "JPEG", quality=90)
    return str(path)


def test_uniform_images_are_not_duplicates(tmp_path):
    paths = [
        _flat(tmp_path / "cielo.jpg", (110, 160, 230), noise=3),
        _flat(tmp_path / "muro.jpg", (245, 245, 240)),
        _flat(tmp_path / "nera.jpg", (0, 0, 0)),
        _flat(tmp_path / "prato.jpg", (60, 140, 50), noise=4),
    ]
    assert all(duplicates.dhash(p) is None for p in paths)
    for sensitivity in duplicates.SENSITIVITY.values():
        assert duplicates.group_similar(paths, sensitivity) == []


def test_identical_means_byte_identical(make_photo, tmp_path):
    a = make_photo("a.jpg", color=(10, 120, 200), size=(200, 150), pattern=True)
    b = str(tmp_path / "src" / "b.jpg")
    shutil.copy(a, b)
    c = str(tmp_path / "src" / "c.jpg")
    Image.open(a).save(c, quality=80)  # stessa immagine, file diverso
    groups = duplicates.group_similar([a, b, c], duplicates.SENSITIVITY["identiche"])
    assert [sorted(g) for g in groups] == [[0, 1]]
    groups = duplicates.group_similar([a, b, c], duplicates.SENSITIVITY["molto simili"])
    assert [sorted(g) for g in groups] == [[0, 1, 2]]


def test_uniform_copies_still_found_as_identical(tmp_path):
    a = _flat(tmp_path / "nera.jpg", (0, 0, 0))
    b = str(tmp_path / "nera copia.jpg")
    shutil.copy(a, b)
    assert duplicates.group_similar([a, b], duplicates.SENSITIVITY["simili"]) == [
        [0, 1]
    ]


def test_thumbnail_cache_is_capped_in_bytes(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication, QPixmap

    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841
    from hpm.ui import thumbnails

    monkeypatch.setattr(thumbnails, "_MEM_BYTES", 5 * 1024 * 1024)
    provider = thumbnails.ThumbnailProvider(str(tmp_path / "thumbs"))
    pm = QPixmap(360, 270)
    pm.fill()
    for i in range(200):
        provider._remember(f"/x/{i}.jpg", QPixmap(pm))
    assert provider.memory_bytes() <= 5 * 1024 * 1024
    assert provider.memory_bytes() == sum(
        thumbnails._pixmap_bytes(p) for p in provider._mem.values()
    )
    assert "/x/199.jpg" in provider._mem and "/x/0.jpg" not in provider._mem
    provider.invalidate("/x/199.jpg")
    assert provider.memory_bytes() == sum(
        thumbnails._pixmap_bytes(p) for p in provider._mem.values()
    )
