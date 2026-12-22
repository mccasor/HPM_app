"""Miniature delle foto con cache su disco."""
from __future__ import annotations

import hashlib
import os
import threading

from PIL import Image

from .media import is_image, load_oriented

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
        img = load_oriented(path, "RGB", (size * 2, size * 2))
        img.thumbnail((size, size), Image.LANCZOS)
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            bg = Image.new("RGB", img.size, (32, 32, 36))
            bg.paste(img, mask=img.getchannel("A"))
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        # nome temporaneo diverso per ogni thread: due lavori sulla stessa miniatura non si pestano
        tmp = f"{out}.{os.getpid()}-{threading.get_ident()}.tmp"
        try:
            img.save(tmp, "JPEG", quality=85)
            os.replace(tmp, out)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return out
    except Exception:
        return None



def prune(cache_dir: str, max_bytes: int = 1500 * 1024 * 1024) -> int:
    """Tiene la cache delle miniature sotto `max_bytes` eliminando quelle usate meno di recente
    (le miniature di file cambiati o spariti restano altrimenti per sempre). Restituisce quante
    ne ha eliminate."""
    files = []
    total = 0
    for dirpath, _dirs, names in os.walk(cache_dir):
        for n in names:
            p = os.path.join(dirpath, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            files.append((max(st.st_atime, st.st_mtime), st.st_size, p))
            total += st.st_size
    removed = 0
    for _t, size, p in sorted(files):
        if total <= max_bytes:
            break
        try:
            os.remove(p)
            total -= size
            removed += 1
        except OSError:
            pass
    return removed
