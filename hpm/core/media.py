"""Riconoscimento dei file multimediali e lettura della data di scatto."""
from __future__ import annotations

import os
import re
import struct
from datetime import datetime, timedelta, timezone

from PIL import Image, ImageOps

try:  # supporto HEIC/HEIF (foto iPhone)
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover - libreria opzionale
    pass

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".3gp", ".webm"}
MEDIA_EXT = IMAGE_EXT | VIDEO_EXT

MONTH_NAMES = {
    1: "Gennaio", 2: "Febbraio", 3: "Marzo", 4: "Aprile",
    5: "Maggio", 6: "Giugno", 7: "Luglio", 8: "Agosto",
    9: "Settembre", 10: "Ottobre", 11: "Novembre", 12: "Dicembre",
}

_EXIF_IFD = 0x8769
_TAG_DATETIME_ORIGINAL = 36867
_TAG_DATETIME_DIGITIZED = 36868
_TAG_DATETIME = 306

_MIN_YEAR = 1971           # metadati (EXIF, video): prima di così è un orologio non impostato
_MIN_FILENAME_YEAR = 1990  # nei nomi dei file 19xx è più spesso un numero qualsiasi che una data
_FILENAME_DATE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
    # ora facoltativa, con i millisecondi che alcuni telefoni aggiungono (PXL_20230512_101530123)
    r"(?:[-_ T.]?([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d)(?:\d{3})?)?(?!\d)"
)


def plausible(dt: datetime | None, min_year: int = _MIN_YEAR) -> datetime | None:
    """`dt` se è una data di scatto credibile: non prima di `min_year` e non nel futuro (con un
    giorno di margine per i fusi orari). Altrimenti None."""
    if dt is None or dt.year < min_year or dt > datetime.now() + timedelta(days=1):
        return None
    return dt


def ext_of(path: str | os.PathLike) -> str:
    return os.path.splitext(str(path))[1].lower()


def is_media(path: str | os.PathLike) -> bool:
    name = os.path.basename(str(path))
    return not name.startswith("._") and ext_of(path) in MEDIA_EXT


def is_video(path: str | os.PathLike) -> bool:
    return ext_of(path) in VIDEO_EXT


def is_image(path: str | os.PathLike) -> bool:
    return ext_of(path) in IMAGE_EXT


def _parse_exif_date(value) -> datetime | None:
    if isinstance(value, bytes):
        value = value.decode("ascii", "ignore")
    if not isinstance(value, str):
        return None
    value = value.strip().replace("\x00", "")
    for fmt, n in (("%Y:%m:%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M:%S", 19), ("%Y:%m:%d %H:%M", 16),
                   ("%Y:%m:%d", 10)):
        try:
            dt = datetime.strptime(value[:n], fmt)
        except ValueError:
            continue
        return plausible(dt)
    return None


def exif_date(path: str | os.PathLike) -> datetime | None:
    """Data di scatto dai metadati EXIF (JPEG, HEIC, PNG, TIFF, WEBP)."""
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            if not exif:
                return None
            sub = exif.get_ifd(_EXIF_IFD)
            for value in (sub.get(_TAG_DATETIME_ORIGINAL), sub.get(_TAG_DATETIME_DIGITIZED),
                          exif.get(_TAG_DATETIME)):
                dt = _parse_exif_date(value)
                if dt:
                    return dt
    except Exception:
        return None
    return None


_QT_EPOCH = datetime(1904, 1, 1)
_APPLE_DATE_KEY = b"com.apple.quicktime.creationdate"
_ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})")


def _atoms(f, start: int, end: int):
    """Atomi figli tra start ed end: (tipo, inizio dati, fine)."""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        header = f.read(8)
        if len(header) < 8:
            return
        size, kind = struct.unpack(">I4s", header)
        hl = 8
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
            hl = 16
        elif size == 0:
            size = end - pos
        if size < hl or pos + size > end:
            return
        yield kind, pos + hl, pos + size
        pos += size


def _apple_creation_date(f, meta_start: int, meta_end: int) -> datetime | None:
    # 'meta' in stile MP4 ha 4 byte di versione/flag prima dei figli, in stile QuickTime no
    f.seek(meta_start + 4)
    if f.read(4) == b"hdlr":
        children = (meta_start, meta_end)
    else:
        children = (meta_start + 4, meta_end)
    keys, ilst = [], None
    for kind, s, e in _atoms(f, *children):
        if kind == b"keys":
            f.seek(s + 4)
            count = struct.unpack(">I", f.read(4))[0]
            for _ in range(min(count, 256)):
                ksize = struct.unpack(">I", f.read(4))[0]
                f.read(4)  # namespace, es. 'mdta'
                keys.append(f.read(max(0, ksize - 8)))
        elif kind == b"ilst":
            ilst = (s, e)
    if _APPLE_DATE_KEY not in keys or not ilst:
        return None
    wanted = keys.index(_APPLE_DATE_KEY) + 1
    for kind, s, e in _atoms(f, *ilst):
        if struct.unpack(">I", kind)[0] != wanted:
            continue
        for dkind, ds, de in _atoms(f, s, e):
            if dkind == b"data":
                f.seek(ds + 8)  # tipo + lingua
                m = _ISO_DATE.search(f.read(min(64, de - ds - 8)).decode("utf-8", "ignore"))
                if m:
                    try:
                        dt = datetime(*map(int, m.groups()))  # ora locale dello scatto
                    except ValueError:
                        return None
                    return plausible(dt)
    return None


def _mvhd_date(f, s: int) -> datetime | None:
    f.seek(s)
    version = f.read(1)[0]
    f.read(3)
    secs = struct.unpack(">Q" if version == 1 else ">I", f.read(8 if version == 1 else 4))[0]
    if secs == 0:
        return None
    dt = _QT_EPOCH + timedelta(seconds=secs)
    if dt.year < _MIN_YEAR:
        return None
    return plausible(dt.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None))  # mvhd è in UTC


def video_date(path: str | os.PathLike) -> datetime | None:
    """Data di ripresa dei file MP4/MOV: prima 'com.apple.quicktime.creationdate' (iPhone,
    resta corretta anche dopo esportazioni e copie), poi l'atomo 'mvhd'."""
    if ext_of(path) not in {".mov", ".mp4", ".m4v", ".3gp"}:
        return None
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            moov = next(((s, e) for k, s, e in _atoms(f, 0, size) if k == b"moov"), None)
            if not moov:
                return None
            mvhd = None
            for kind, s, e in list(_atoms(f, *moov)):
                metas = []
                if kind == b"meta":
                    metas.append((s, e))
                elif kind == b"udta":
                    metas += [(us, ue) for uk, us, ue in _atoms(f, s, e) if uk == b"meta"]
                elif kind == b"mvhd":
                    mvhd = _mvhd_date(f, s)
                for ms, me in metas:
                    dt = _apple_creation_date(f, ms, me)
                    if dt:
                        return dt
            return mvhd
    except (OSError, struct.error, IndexError):
        return None


def filename_date(path: str | os.PathLike) -> datetime | None:
    """Data nel nome file, es. IMG_20230512_101530.jpg o IMG-20230512-WA0001.jpg."""
    m = _FILENAME_DATE.search(os.path.basename(str(path)))
    if not m:
        return None
    y, mo, d, h, mi, s = m.groups()
    try:
        dt = datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(s or 0))
    except ValueError:
        return None
    return plausible(dt, _MIN_FILENAME_YEAR)


def file_date(path: str | os.PathLike) -> datetime:
    """Data più vecchia tra modifica e creazione del file."""
    st = os.stat(path)
    candidates = [st.st_mtime]
    birth = getattr(st, "st_birthtime", None)
    if birth:
        candidates.append(birth)
    elif os.name == "nt":
        candidates.append(st.st_ctime)  # su Windows ctime è la data di creazione
    return datetime.fromtimestamp(min(candidates))


def media_date(path: str | os.PathLike) -> datetime:
    """Miglior stima della data di scatto: EXIF, metadati video, nome file, data del file."""
    if is_image(path):
        dt = exif_date(path)
        if dt:
            return dt
    elif is_video(path):
        dt = video_date(path)
        if dt:
            return dt
    return filename_date(path) or file_date(path)


def month_label(dt: datetime) -> str:
    return f"{MONTH_NAMES[dt.month]} {dt.year}"


def iter_media(root: str | os.PathLike, recursive: bool = True, errors: list | None = None):
    """Percorre la cartella restituendo i percorsi dei file multimediali (salta le cartelle nascoste).
    Le cartelle che non si possono leggere (permessi) finiscono in `errors`, se indicato."""
    root = str(root)
    if not recursive:
        try:
            with os.scandir(root) as it:
                for e in sorted(it, key=lambda e: e.name.lower()):
                    if e.is_file() and is_media(e.name):
                        yield e.path
        except OSError as e:
            if errors is not None:
                errors.append(e)
            return
        return
    for dirpath, dirnames, filenames in os.walk(root, onerror=errors.append if errors is not None else None):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames, key=str.lower):
            if is_media(name):
                yield os.path.join(dirpath, name)


def load_oriented(path: str | os.PathLike, draft_mode: str | None = None,
                  draft_size: tuple[int, int] | None = None) -> Image.Image:
    """Apre l'immagine, la raddrizza secondo l'orientamento EXIF e la carica in memoria (il file
    viene chiuso). Con `draft_*` i JPEG vengono decodificati già ridotti, molto più in fretta."""
    with Image.open(path) as img:
        if draft_mode:
            img.draft(draft_mode, draft_size)
        out = ImageOps.exif_transpose(img)
        out.load()
    return out


def image_size(path: str | os.PathLike) -> tuple[int, int] | None:
    if not is_image(path):
        return None
    try:
        with Image.open(path) as img:
            w, h = img.size
            orientation = img.getexif().get(0x0112, 1)
            return (h, w) if orientation in (5, 6, 7, 8) else (w, h)
    except Exception:
        return None

