"""Photos probably to discard: blurry ones and screenshots. They are only suggestions, the user decides."""
from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Iterable

import numpy as np
from PIL import Image, ImageFilter

from ..i18n import tr
from .fsutil import inside
from .media import ext_of, is_image, iter_media, load_oriented, media_date
from .organizer import Cancelled, MediaItem, Progress

# Below this value of `sharpness` a photo is blurry. Tuned on 200 real photos: none of them is below the highest
# value; blurring them on purpose, 96% go below the middle one, and 63% if they are shaken.
THRESHOLDS = {"very blurry": 0.12, "blurry": 0.15, "slightly blurry": 0.18}

_SIDE = 1024        # photos are measured at this size, that of a screen: not every pixel counts
_TILE = 64
_MIN_CONTRAST = 30  # gray levels: a tile with less than this (sky, wall, dark) says nothing about sharpness
_MIN_TILES = 4
WORKERS = max(1, min(6, (os.cpu_count() or 2) - 1))


def sharpness(path: str) -> float | None:
    """How steep the edges are in the sharpest area of the photo, compared with its contrast (about 0.05-0.4).
    None if it can't be said: unreadable, or almost without details (sky, wall, night).

    Only the sharpest tiles count, so a background out of focus on purpose doesn't matter. In each tile the
    worst of the two directions counts: a shaken photo is blurry in only one of them."""
    try:
        img = load_oriented(path, "L", (_SIDE, _SIDE)).convert("L")  # reduced JPEG decoding: faster
        img.thumbnail((_SIDE, _SIDE), Image.LANCZOS)
        a = np.asarray(img.filter(ImageFilter.GaussianBlur(0.7)), np.float32)  # less noise
    except Exception:  # noqa: BLE001 - damaged image: nothing to say about it
        return None
    h, w = a.shape[0] // _TILE, a.shape[1] // _TILE
    if not h or not w:
        return None
    dx, dy = np.zeros_like(a), np.zeros_like(a)
    dx[:, 1:-1] = np.abs(a[:, 2:] - a[:, :-2]) / 2
    dy[1:-1] = np.abs(a[2:] - a[:-2]) / 2

    def tiles(x):
        return x[:h * _TILE, :w * _TILE].reshape(h, _TILE, w, _TILE).swapaxes(1, 2).reshape(h * w, -1)

    low, high = np.percentile(tiles(a), (2, 98), axis=1)
    good = high - low > _MIN_CONTRAST
    if good.sum() < _MIN_TILES:
        return None
    edges = np.minimum(np.percentile(tiles(dx)[good], 99, axis=1), np.percentile(tiles(dy)[good], 99, axis=1))
    values = np.sort(edges / (high - low)[good])
    return float(values[-max(3, len(values) // 20)])  # not the very first: it may be a date written on the photo


_NAME = re.compile(
    r"screen[ _-]?shot|screen[ _-]?capture|schermat[ae]|istantanea[ _-]schermo|bildschirmfoto|"
    r"captura[ _-]de[ _-]pantalla|capture[ _-]d.[ée]cran", re.IGNORECASE)
_PHONES = {(640, 1136), (750, 1334), (828, 1792), (1080, 1920), (1125, 2436), (1170, 2532), (1179, 2556),
           (1206, 2622), (1242, 2208), (1242, 2688), (1260, 2736), (1284, 2778), (1290, 2796), (1320, 2868)}
_OTHERS = {(1488, 2266), (1536, 2048), (1620, 2160), (1640, 2360), (1668, 2224), (1668, 2388), (2048, 2732),
           (720, 1280), (768, 1366), (900, 1440), (864, 1536), (900, 1600), (1050, 1680), (1200, 1920),
           (1080, 2560), (1440, 2560), (1600, 2560), (1664, 2560), (1440, 3440), (1800, 2880), (1964, 3024),
           (2234, 3456), (2160, 3840), (982, 1512), (1117, 1728)}
_MAKE, _MODEL, _EXIF_IFD, _COMMENT = 271, 272, 0x8769, 37510


def is_screenshot(path: str) -> bool:
    """From the name of the file, what the phone wrote in it, or the size of a screen without a camera."""
    if ext_of(path) == ".gif":
        return False
    if _NAME.search(os.path.basename(path)):
        return True
    try:
        with Image.open(path) as img:
            size, lossless = tuple(sorted(img.size)), img.format == "PNG"
            exif = img.getexif()
            if exif.get(_MAKE) or exif.get(_MODEL):
                return False
            comment = exif.get_ifd(_EXIF_IFD).get(_COMMENT, b"")
    except Exception:  # noqa: BLE001
        return False
    if b"screenshot" in (comment.encode("utf-8", "ignore") if isinstance(comment, str) else bytes(comment)).lower():
        return True  # iPhone
    short, long = size
    android = short in (720, 1080, 1440) and 1.9 <= long / short <= 2.4
    # photos received by chat have no camera either, and often the size of a TV or a tablet: for these sizes
    # only PNG files count
    return android or (size in _PHONES and long / short > 1.9) or (lossless and size in _PHONES | _OTHERS)


@dataclass
class Found:
    checked: int = 0
    blurry: list[MediaItem] = field(default_factory=list)       # from the most blurry
    screenshots: list[MediaItem] = field(default_factory=list)  # from the most recent


def find(root: str, recursive: bool = True, blurry: bool = True, screenshots: bool = True,
         threshold: float = THRESHOLDS["blurry"], exclude: Iterable[str] = (),
         skip: Callable[[str], bool] | None = None, progress: Progress | None = None,
         cancelled: Callable[[], bool] | None = None, cache: dict | None = None) -> Found:
    """`skip`: photos not to suggest (favorites, those already kept); it is asked only for those found.
    `cache` keeps what was measured: with another threshold the photos aren't read again."""
    if not os.path.isdir(root):
        raise ValueError(tr("The source folder doesn't exist"))
    cache = cache if cache is not None else {}
    exclude = tuple(exclude)
    paths = [p for p in iter_media(root, recursive) if is_image(p) and not any(inside(p, x) for x in exclude)]

    def check(path: str):
        """(path, size, is it a screenshot, sharpness)"""
        if cancelled and cancelled():
            return None
        try:
            st = os.stat(path)
        except OSError:
            return None  # gone in the meantime
        key = (path, st.st_mtime, st.st_size)
        shot, value = cache.get(key, (None, "?"))
        if shot is None:
            shot = is_screenshot(path)
        if blurry and not shot and value == "?" and ext_of(path) != ".gif":
            value = sharpness(path)
        cache[key] = (shot, value)
        return path, st.st_size, shot, value

    res = Found()
    values = {}
    with ThreadPoolExecutor(WORKERS) as pool:
        try:
            for i, one in enumerate(pool.map(check, paths)):
                if cancelled and cancelled():
                    raise Cancelled()
                if progress:
                    progress(tr("Checking the photos"), i + 1, len(paths))
                if one is None:
                    continue
                path, size, shot, value = one
                res.checked += 1
                is_blurry = blurry and not shot and isinstance(value, float) and value < threshold
                if not (is_blurry or (shot and screenshots)) or (skip and skip(path)):
                    continue
                try:
                    item = MediaItem(path, media_date(path), size)
                except OSError:
                    continue
                values[path] = value
                (res.screenshots if shot else res.blurry).append(item)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
    res.blurry.sort(key=lambda m: values[m.path])
    res.screenshots.sort(key=lambda m: (m.date, m.name), reverse=True)
    return res
