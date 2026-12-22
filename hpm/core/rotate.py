"""Rotazione delle foto di 90°.

JPEG con orientamento EXIF: si cambia solo quel valore nel file, senza ricomprimere l'immagine
(nessuna perdita di qualità). Negli altri casi l'immagine viene raddrizzata e salvata di nuovo
nello stesso formato: il nuovo file viene scritto a parte e sostituito all'originale solo
alla fine, così un errore a metà non rovina la foto."""

from __future__ import annotations

import io
import os
import shutil
import struct

from PIL import Image, ImageOps

from .media import ext_of, is_image

_ORIENTATION = 0x0112
# nuovo valore EXIF di orientamento dopo una rotazione di 90° (oraria / antioraria)
_CW = {1: 6, 2: 7, 3: 8, 4: 5, 5: 2, 6: 3, 7: 4, 8: 1}
_CCW = {1: 8, 2: 5, 3: 6, 4: 7, 5: 4, 6: 1, 7: 2, 8: 3}

_JPEG = {".jpg", ".jpeg"}
_RESAVE = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".gif"}


class RotateError(Exception):
    pass


def can_rotate(path: str) -> bool:
    return is_image(path) and ext_of(path) in _RESAVE


def _jpeg_orientation_offset(data: bytes) -> tuple[int, str] | None:
    """Posizione (nel file) del valore di orientamento EXIF di un JPEG e ordine dei byte."""
    if data[:2] != b"\xff\xd8":
        return None
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            return None
        marker = data[pos + 1]
        if marker in (0xD9, 0xDA):  # fine immagine / inizio dei dati compressi
            return None
        size = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
        seg = pos + 4
        if marker == 0xE1 and data[seg : seg + 6] == b"Exif\x00\x00":
            tiff = seg + 6
            order = {b"II": "<", b"MM": ">"}.get(data[tiff : tiff + 2])
            if order is None:
                return None
            ifd = tiff + struct.unpack(order + "I", data[tiff + 4 : tiff + 8])[0]
            if ifd + 2 > len(data):
                return None
            count = struct.unpack(order + "H", data[ifd : ifd + 2])[0]
            for i in range(count):
                entry = ifd + 2 + i * 12
                if entry + 12 > len(data):
                    return None
                tag, kind, n = struct.unpack(order + "HHI", data[entry : entry + 8])
                if tag == _ORIENTATION and kind == 3 and n == 1:  # SHORT, un valore
                    return entry + 8, order
            return None
        pos = seg + size - 2
    return None


def _patch(path: str, offset: int, value: bytes):
    """Cambia pochi byte sul posto: il file resta lo stesso e la sua dimensione non cambia."""
    with open(path, "r+b") as f:
        f.seek(offset)
        f.write(value)
        f.flush()
        os.fsync(f.fileno())


def _replace(path: str, data: bytes):
    """Scrive in un file temporaneo e poi lo sostituisce all'originale: se qualcosa va storto
    a metà, la foto originale resta intatta."""
    tmp = path + ".hpm-rotate.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        shutil.copymode(path, tmp)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def rotate(path: str, clockwise: bool = True):
    """Ruota la foto di 90°. Solleva RotateError se il formato non si può ruotare."""
    if not can_rotate(path):
        raise RotateError("La rotazione non è disponibile per questo tipo di file.")
    table = _CW if clockwise else _CCW
    with open(path, "rb") as f:
        data = f.read()

    if ext_of(path) in _JPEG:
        found = _jpeg_orientation_offset(data)
        if found:
            off, order = found
            current = struct.unpack(order + "H", data[off : off + 2])[0]
            new = table.get(current, table[1])
            _patch(path, off, struct.pack(order + "H", new))
            return

    with Image.open(io.BytesIO(data)) as img:
        if getattr(img, "n_frames", 1) > 1:
            raise RotateError("Le immagini animate non si possono ruotare.")
        fmt = img.format
        exif = img.getexif()
        icc = img.info.get("icc_profile")
        out = ImageOps.exif_transpose(img).transpose(
            Image.Transpose.ROTATE_270 if clockwise else Image.Transpose.ROTATE_90
        )
    if _ORIENTATION in exif:
        exif[_ORIENTATION] = 1  # l'immagine ora è già dritta
    opts: dict = {}
    if fmt == "JPEG":
        opts = {"quality": 95, "subsampling": 0}
    elif fmt == "WEBP":
        opts = {"quality": 95}
    if fmt in ("JPEG", "WEBP", "PNG", "TIFF") and exif:
        opts["exif"] = exif.tobytes()
    if icc:
        opts["icc_profile"] = icc
    if fmt == "JPEG" and out.mode not in ("RGB", "L", "CMYK"):
        out = out.convert("RGB")
    buf = io.BytesIO()
    out.save(buf, fmt, **opts)
    _replace(path, buf.getvalue())
