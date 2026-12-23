"""Copies of photos and videos for other uses: resized, in another format, without the GPS position.

The originals are only read. Photos keep the shooting date, the orientation and the color profile. Videos
and animated images are copied as they are."""
from __future__ import annotations

import os
import shutil
import struct
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
from PIL import Image, ImageOps

from ..i18n import tr
from .fsutil import compare_key, free_path, make_writable
from .media import exif_date, ext_of, is_image, media_date

ORIGINAL = "original"
# name: (Pillow format, extensions: the first one is used for the new files)
FORMATS = {
    "jpeg": ("JPEG", (".jpg", ".jpeg")),
    "png": ("PNG", (".png",)),
    "webp": ("WEBP", (".webp",)),
    "tiff": ("TIFF", (".tif", ".tiff")),
    "heic": ("HEIF", (".heic", ".heif")),
}
LOSSY = {"jpeg", "webp", "heic"}  # those with an adjustable quality
SIZES = (3840, 2560, 1920, 1280)
DEFAULT_QUALITY = 90
_BY_PIL = {"MPO": "jpeg", **{pil: name for name, (pil, _) in FORMATS.items()}}

_EXIF_IFD, _GPS_IFD = 0x8769, 0x8825
_ORIENTATION, _DATE_ORIGINAL = 0x0112, 0x9003
_WIDTH, _HEIGHT, _INTEROP, _MAKER_NOTE = 0xA002, 0xA003, 0xA005, 0x927C
# descriptive tags of the main directory. Not the others: in a TIFF they describe how its pixels are stored
_KEPT_TAGS = (270, 271, 272, 282, 283, 296, 305, 306, 315, 18246, 33432, 40091, 40092, 40093, 40094, 40095)


class ExportError(Exception):
    """The message is for the user."""


@dataclass
class Options:
    format: str = ORIGINAL
    quality: int = DEFAULT_QUALITY
    max_side: int = 0          # longest side in pixels, 0 = as it is. Photos are never enlarged
    remove_gps: bool = False
    numbered: bool = False     # 001_name…: keeps the given order in a folder sorted by name


@dataclass
class Result:
    path: str = ""                                  # folder or .zip created
    files: list[str] = field(default_factory=list)  # names written
    errors: list[tuple[str, str]] = field(default_factory=list)
    cancelled: bool = False


# --- metadata ---------------------------------------------------------------------
def _new_exif(img: Image.Image, path: str, size: tuple[int, int], remove_gps: bool) -> bytes:
    """EXIF of the new file: upright image, new size, shooting date always present."""
    def build(maker_note: bool, source: bool) -> bytes:
        old = img.getexif() if source else Image.Exif()
        new = Image.Exif()
        for tag in _KEPT_TAGS:
            if tag in old:
                new[tag] = old[tag]
        sub = {t: v for t, v in old.get_ifd(_EXIF_IFD).items() if t != _INTEROP and (maker_note or t != _MAKER_NOTE)}
        if _WIDTH in sub or _HEIGHT in sub:
            sub[_WIDTH], sub[_HEIGHT] = size
        if not exif_date(path):  # known only from the name or the date of the file, which may change
            sub[_DATE_ORIGINAL] = media_date(path).strftime("%Y:%m:%d %H:%M:%S")
        new[_EXIF_IFD] = sub
        gps = dict(old.get_ifd(_GPS_IFD))
        if gps and not remove_gps:
            new[_GPS_IFD] = gps
        new[_ORIENTATION] = 1
        data = new.tobytes()
        if len(data) > 65000:  # it wouldn't fit in a JPEG
            raise ValueError("EXIF too long")
        return data

    for args in ((True, True), (False, True)):
        try:
            return build(*args)
        except Exception:  # noqa: BLE001 - damaged or unusual metadata: less of it is kept
            pass
    return build(False, False)


def _clean_jpeg(data: bytes, exif: bytes) -> bytes:
    """The same JPEG, not compressed again, with the given EXIF. Everything else that may hold the position
    is dropped: XMP, IPTC and what follows the image (second images, video of the motion photos)."""
    if data[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG")
    out = [b"\xff\xd8", b"\xff\xe1", struct.pack(">H", len(exif) + 2), exif]
    pos = 2
    while True:
        while data[pos] == 0xFF and data[pos + 1] == 0xFF:  # padding
            pos += 1
        marker = data[pos + 1]
        if data[pos] != 0xFF:
            raise ValueError("damaged JPEG")
        if marker == 0xD9:
            out.append(b"\xff\xd9")
            return b"".join(out)
        end = pos + 2 + struct.unpack(">H", data[pos + 2:pos + 4])[0]
        body = data[pos + 4:pos + 40]
        if marker == 0xDA:  # compressed data, up to the next real marker
            while True:
                end = data.index(b"\xff", end)
                if data[end + 1] != 0 and not 0xD0 <= data[end + 1] <= 0xD7:
                    break
                end += 2
        if not (marker in (0xE1, 0xED) or (marker == 0xE2 and body.startswith(b"MPF\0"))):
            out.append(data[pos:end])
        pos = end


# --- one photo --------------------------------------------------------------------
def _family(mode: str) -> str:
    return "CMYK" if mode == "CMYK" else "L" if mode.startswith(("L", "1", "I", "F")) else "RGB"


def _to_8bit(img: Image.Image) -> Image.Image:
    if img.mode.startswith("I"):  # 16 bits per pixel
        a = np.asarray(img).astype(np.int64)
        return Image.fromarray((np.clip(a, 0, 65535) // 257).astype(np.uint8))
    return img


def _for_format(img: Image.Image, fmt: str) -> Image.Image:
    """The image in a color mode that the format can hold."""
    if fmt in ("png", "tiff"):
        return img.convert("RGB") if fmt == "png" and img.mode in ("CMYK", "YCbCr", "LAB", "HSV", "F") else img
    img = _to_8bit(img)
    alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
    if fmt == "jpeg":
        if alpha:  # no transparency in JPEGs: white background
            img = img.convert("RGBA")
            white = Image.new("RGB", img.size, "white")
            white.paste(img, mask=img.getchannel("A"))
            return white
        return img if img.mode in ("RGB", "L", "CMYK") else img.convert("RGB")
    return img.convert("RGBA" if alpha else "RGB")


def _fit(size: tuple[int, int], max_side: int) -> tuple[int, int]:
    longest = max(size)
    if not max_side or longest <= max_side:
        return size
    return tuple(max(1, round(s * max_side / longest)) for s in size)


def _kind(path: str) -> tuple[str, bool]:
    """(format name, "" if it isn't one of ours; whether it must be copied as it is)."""
    if not is_image(path):
        return "", True
    with Image.open(path) as img:
        # MPO and HEIC files with several images are normal photos; these are animations or many pages
        many = img.format in ("GIF", "PNG", "WEBP", "TIFF") and getattr(img, "n_frames", 1) > 1
        return _BY_PIL.get(img.format, ""), many


def extension(path: str, opts: Options) -> str:
    """Extension of the copy: the format is that of the content, whatever the name says."""
    ext = os.path.splitext(path)[1]
    try:
        kind, as_is = _kind(path)
    except Exception:  # noqa: BLE001 - unreadable: the error is reported when it is exported
        return ext
    fmt = kind if opts.format == ORIGINAL else opts.format
    if as_is or not fmt or ext.lower() in FORMATS[fmt][1]:
        return ext
    return FORMATS[fmt][1][0]


def _has_gps(img: Image.Image) -> bool:
    return bool(img.getexif().get_ifd(_GPS_IFD))


def export_file(src: str, dst: str, opts: Options):
    """Writes the copy of `src` in `dst` (which must not exist)."""
    kind, as_is = _kind(src)
    fmt = kind if opts.format == ORIGINAL else opts.format
    if as_is or not fmt:
        if is_image(src) and opts.remove_gps:
            with Image.open(src) as img:
                if _has_gps(img):
                    raise ExportError(tr("the GPS position can't be removed from this type of file"))
        shutil.copy2(src, dst)
        return
    with Image.open(src) as img:
        target = _fit(img.size, opts.max_side)
        resized = target != img.size
        if opts.format == ORIGINAL and not resized and not opts.remove_gps:
            img.close()
            shutil.copy2(src, dst)
            return
        upright = target[::-1] if img.getexif().get(_ORIENTATION, 1) in (5, 6, 7, 8) else target
        if opts.format == ORIGINAL and not resized and fmt == "jpeg":
            # only the metadata changes: no loss of quality. The orientation stays as it was
            exif = Image.Exif()
            exif.load(_new_exif(img, src, img.size, True))
            exif[_ORIENTATION] = img.getexif().get(_ORIENTATION, 1)
            with open(src, "rb") as f:
                data = f.read()
            try:
                clean = _clean_jpeg(data, exif.tobytes())
            except (ValueError, IndexError, struct.error):
                clean = None  # unusual file: it is compressed again below
            if clean:
                with open(dst, "wb") as f:
                    f.write(clean)
                shutil.copystat(src, dst)
                return
        exif_bytes = _new_exif(img, src, upright, opts.remove_gps)
        icc, family = img.info.get("icc_profile"), _family(img.mode)
        if resized:
            img.draft(None, target)  # JPEGs are decoded already scaled down, much faster
        out = _for_format(ImageOps.exif_transpose(img), fmt)
        if resized:
            if out.mode in ("P", "1"):
                out = out.convert("RGBA" if "transparency" in out.info else "RGB")
            out = out.resize(upright, Image.Resampling.LANCZOS)
        out.load()
    if _family(out.mode) != family:
        icc = None  # it described other colors
    out.info = {"icc_profile": icc} if icc else {}  # nothing else (XMP, comments…) ends up in the new file
    save: dict = {"exif": exif_bytes}
    if icc:
        save["icc_profile"] = icc
    if fmt in LOSSY:
        save["quality"] = opts.quality
    if fmt == "jpeg":
        save.update(optimize=True, subsampling=0 if opts.quality >= 90 else 2)
    # TIFF files are not compressed: libtiff, which compresses them, can't write the shooting date
    out.save(dst, FORMATS[fmt][0], **save)
    if fmt == kind and not resized and not opts.remove_gps and os.path.getsize(dst) >= os.path.getsize(src):
        shutil.copyfile(src, dst)  # compressing it again would only make it worse
    shutil.copystat(src, dst)


# --- many photos ------------------------------------------------------------------
def _names(paths: list[str], folder: str, opts: Options) -> list[str]:
    """Names of the copies: none is already in the folder nor repeated."""
    taken: set[str] = set()
    digits = max(3, len(str(len(paths))))
    out = []
    for i, p in enumerate(paths, 1):
        stem = os.path.splitext(os.path.basename(p))[0]
        if opts.numbered:
            stem = f"{i:0{digits}d}_{stem}"
        ext = extension(p, opts)
        target = free_path(folder, lambda n: f"{stem}{ext}" if n is None else f"{stem}_{n}{ext}", taken=taken)
        taken.add(compare_key(target))
        out.append(os.path.basename(target))
    return out


def _new_target(path: str) -> str:
    """`path`, or `path_1`, `path_2`… if it already exists: an export never mixes with another one."""
    folder, name = os.path.split(path)
    stem, ext = (name[:-4], name[-4:]) if ext_of(name) == ".zip" else (name, "")
    return free_path(folder, lambda n: name if n is None else f"{stem}_{n}{ext}")


def export(paths: list[str], target: str, opts: Options, new_folder: bool = False, zipped: bool | None = None,
           progress: Callable[..., None] | None = None, cancelled: Callable[[], bool] | None = None) -> Result:
    """Exports to `target`: a .zip file if `zipped` (by default, if it ends in .zip), otherwise a folder. Nothing
    is ever overwritten.
    `new_folder`: if the folder already exists another one is created. If cancelled, the copies already made
    stay in the folder, while an incomplete .zip is deleted."""
    if zipped is None:
        zipped = ext_of(target) == ".zip" and not new_folder
    parent = os.path.dirname(target) if zipped or new_folder else target
    if not os.path.isdir(parent):
        raise ExportError(tr("The folder can't be reached: {folder}", folder=parent))
    if zipped or new_folder:
        target = _new_target(target)
    res = Result(target)
    stop = cancelled or (lambda: False)
    # the copies are written in a hidden folder on the same drive and moved when complete
    work = tempfile.mkdtemp(prefix=".hpm-export-", dir=parent)
    part = os.path.join(work, "archive")
    archive = None
    try:
        if zipped:
            archive = zipfile.ZipFile(part, "w", zipfile.ZIP_STORED, strict_timestamps=False)  # already compressed
        elif new_folder:
            os.mkdir(target)
        names = _names(paths, work if zipped else target, opts)

        def one(i: int) -> str | None:
            if stop():
                return None
            tmp = os.path.join(work, f"{i}{os.path.splitext(names[i])[1]}")
            try:
                export_file(paths[i], tmp, opts)
                make_writable(tmp)  # like the original it may be read-only: it couldn't be deleted
            except BaseException:
                if os.path.exists(tmp):
                    make_writable(tmp)
                    os.remove(tmp)
                raise
            return tmp

        # decoding and compressing use one core each: not all of them, the computer stays usable
        with ThreadPoolExecutor(max(1, min(4, (os.cpu_count() or 2) // 2))) as pool:
            jobs = {pool.submit(one, i): i for i in range(len(paths))}
            for n, job in enumerate(as_completed(jobs), 1):
                i = jobs[job]
                try:
                    tmp = job.result()
                    if tmp is None:
                        res.cancelled = True
                        continue
                    if archive:
                        archive.write(tmp, names[i])
                        os.remove(tmp)
                    else:
                        final = os.path.join(target, names[i])
                        if os.path.exists(final):  # appeared in the meantime
                            raise FileExistsError(tr("a file with the same name already exists"))
                        os.rename(tmp, final)
                    res.files.append(names[i])
                except Exception as e:  # noqa: BLE001 - shown to the user
                    res.errors.append((paths[i], str(e) or type(e).__name__))
                if progress:
                    progress(tr("Exporting"), n, len(paths))
        if archive:
            archive.close()
            if not res.cancelled and res.files:
                os.rename(part, target)
            else:
                res.path = ""
        elif new_folder and not res.files:
            os.rmdir(target)
            res.path = ""
    finally:
        if archive:
            archive.close()
        shutil.rmtree(work, ignore_errors=True)
    if not res.path:
        res.files = []
    res.files.sort()
    return res
