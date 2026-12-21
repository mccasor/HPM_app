"""Miniature delle foto con cache su disco."""
from __future__ import annotations

import hashlib
import os

from PIL import Image, ImageOps

from .media import is_image

THUMB_SIZE = 360  # lato lungo in pixel: basta per le griglie anche su schermi Retina


def cache_path(cache_dir: str, path: str, mtime: float, size: int = THUMB_SIZE) -> str:
    key = hashlib.sha1(f"{os.path.abspath(path)}|{mtime}|{size}".encode("utf-8")).hexdigest()
    return os.path.join(cache_dir, key[:2], key + ".jpg")


def make_thumbnail(path: str, cache_dir: str, mtime: float | None = None,
                   size: int = THUMB_SIZE) -> str | None:
    """Percorso della miniatura JPEG (creata se manca), None se il file non è un'immagine leggibile."""
    if not is_image(path):
        return None
    if mtime is None:
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return None
    out = cache_path(cache_dir, path, mtime, size)
    if os.path.exists(out):
        return out
    try:
        with Image.open(path) as img:
            img.draft("RGB", (size * 2, size * 2))
            img = ImageOps.exif_transpose(img)
            img.thumbnail((size, size), Image.LANCZOS)
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                bg = Image.new("RGB", img.size, (32, 32, 36))
                bg.paste(img, mask=img.getchannel("A"))
                img = bg
            elif img.mode != "RGB":
                img = img.convert("RGB")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            tmp = out + ".tmp"
            img.save(tmp, "JPEG", quality=85)
            os.replace(tmp, out)
        return out
    except Exception:
        return None

