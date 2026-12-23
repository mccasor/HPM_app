"""Rotating photos by 90°.

JPEG with EXIF orientation: only that value is changed in the file, without recompressing the image (no
loss of quality). In the other cases the image is straightened and saved again in the same format: the
new file is written separately and replaces the original only at the end, so an error halfway doesn't
ruin the photo."""

from __future__ import annotations

import io
import os
import shutil
import struct

from PIL import Image, ImageOps

from ..i18n import tr
from .media import ext_of, is_image, media_date

_ORIENTATION = 0x0112
# new EXIF orientation value after a 90° rotation (clockwise / counterclockwise)
_CW = {1: 6, 2: 7, 3: 8, 4: 5, 5: 2, 6: 3, 7: 4, 8: 1}
_CCW = {1: 8, 2: 5, 3: 6, 4: 7, 5: 4, 6: 1, 7: 2, 8: 3}

_JPEG = {".jpg", ".jpeg"}
_RESAVE = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".gif"}


class RotateError(Exception):
    pass


def can_rotate(path: str) -> bool:
    return is_image(path) and ext_of(path) in _RESAVE


def _jpeg_orientation_offset(data: bytes) -> tuple[int, str] | None:
    """Position (in the file) of the EXIF orientation value of a JPEG, and byte order."""
    if data[:2] != b"\xff\xd8":
        return None
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            return None
        marker = data[pos + 1]
        if marker in (0xD9, 0xDA):  # end of image / start of the compressed data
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
                if tag == _ORIENTATION and kind == 3 and n == 1:  # SHORT, one value
                    return entry + 8, order
            return None
        pos = seg + size - 2
    return None


def _patch(path: str, offset: int, value: bytes):
    """Changes a few bytes in place: the file stays the same and its size doesn't change."""
    with open(path, "r+b") as f:
        f.seek(offset)
        f.write(value)
        f.flush()
        os.fsync(f.fileno())


def _replace(path: str, data: bytes):
    """Writes to a temporary file and then replaces the original with it: if something goes wrong
    halfway, the original photo stays intact."""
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
    """Rotates the photo by 90°. Raises RotateError if the format can't be rotated. A photo dated only by
    its file date keeps it (one second later: the thumbnails notice the change)."""
    try:
        before, modified = media_date(path), os.stat(path).st_mtime
    except (OSError, ValueError, OverflowError):
        before = None
    _rotate(path, clockwise)
    if before is None:
        return
    try:
        if media_date(path) != before:
            os.utime(path, (before.timestamp() + 1,) * 2)
        if os.stat(path).st_mtime == modified:  # the clock of the files has steps of some milliseconds
            os.utime(path, (modified + 1,) * 2)
    except (OSError, ValueError, OverflowError):
        pass


def _rotate(path: str, clockwise: bool):
    if not can_rotate(path):
        raise RotateError(tr("Rotation is not available for this type of file."))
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
            raise RotateError(tr("Animated images can't be rotated."))
        fmt = img.format
        exif = img.getexif()
        icc = img.info.get("icc_profile")
        out = ImageOps.exif_transpose(img).transpose(
            Image.Transpose.ROTATE_270 if clockwise else Image.Transpose.ROTATE_90
        )
    if _ORIENTATION in exif:
        exif[_ORIENTATION] = 1  # the image is already straight now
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
