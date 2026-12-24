"""Recognizing media files and reading the shooting date."""
from __future__ import annotations

import os
import re
import struct
from datetime import datetime, timedelta, timezone

from PIL import Image, ImageOps

from ..i18n import language, tr

try:  # HEIC/HEIF support (iPhone photos)
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover - optional library
    pass

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".3gp", ".webm"}
MEDIA_EXT = IMAGE_EXT | VIDEO_EXT


def month_name(month: int) -> str:
    return (tr("January"), tr("February"), tr("March"), tr("April"), tr("May"), tr("June"), tr("July"),
            tr("August"), tr("September"), tr("October"), tr("November"), tr("December"))[month - 1]


_EXIF_IFD = 0x8769
_TAG_DATETIME_ORIGINAL = 36867
_TAG_DATETIME_DIGITIZED = 36868
_TAG_DATETIME = 306

_MIN_YEAR = 1971           # metadata (EXIF, video): earlier than this is a clock that was never set
_MIN_FILENAME_YEAR = 1990  # in file names 19xx is more often any number than a date
_FILENAME_DATE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
    # optional time, with the milliseconds that some phones add (PXL_20230512_101530123)
    r"(?:[-_ T.]?([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d)(?:\d{3})?)?(?!\d)"
)


def plausible(dt: datetime | None, min_year: int = _MIN_YEAR) -> datetime | None:
    """`dt` if it's a believable shooting date: not before `min_year` and not in the future (with a
    day of margin for time zones). Otherwise None."""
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
    """Shooting date from the EXIF metadata (JPEG, HEIC, PNG, TIFF, WEBP)."""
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
_APPLE_PLACE_KEY = b"com.apple.quicktime.location.ISO6709"
_ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})")


def _atoms(f, start: int, end: int):
    """Child atoms between start and end: (type, data start, end)."""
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


def _apple_value(f, meta_start: int, meta_end: int, key: bytes) -> str | None:
    """Text of one of the metadata with a name ('keys' atom) that Apple puts in the videos."""
    # MP4-style 'meta' has 4 version/flag bytes before its children, QuickTime-style doesn't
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
                f.read(4)  # namespace, e.g. 'mdta'
                keys.append(f.read(max(0, ksize - 8)))
        elif kind == b"ilst":
            ilst = (s, e)
    if key not in keys or not ilst:
        return None
    wanted = keys.index(key) + 1
    for kind, s, e in _atoms(f, *ilst):
        if struct.unpack(">I", kind)[0] != wanted:
            continue
        for dkind, ds, de in _atoms(f, s, e):
            if dkind == b"data":
                f.seek(ds + 8)  # type + language
                return f.read(max(0, min(64, de - ds - 8))).decode("utf-8", "ignore")
    return None


def _apple_creation_date(f, meta_start: int, meta_end: int) -> datetime | None:
    m = _ISO_DATE.search(_apple_value(f, meta_start, meta_end, _APPLE_DATE_KEY) or "")
    try:
        return plausible(datetime(*map(int, m.groups()))) if m else None  # local time of the shot
    except ValueError:
        return None


def _mvhd_date(f, s: int) -> datetime | None:
    f.seek(s)
    version = f.read(1)[0]
    f.read(3)
    secs = struct.unpack(">Q" if version == 1 else ">I", f.read(8 if version == 1 else 4))[0]
    if secs == 0:
        return None
    try:
        dt = _QT_EPOCH + timedelta(seconds=secs)
        if plausible(dt) is None:
            return None
        return plausible(dt.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None))  # mvhd is in UTC
    except (OverflowError, OSError, ValueError):  # corrupted date
        return None


def video_date(path: str | os.PathLike) -> datetime | None:
    """Shooting date of MP4/MOV files: first 'com.apple.quicktime.creationdate' (iPhone, stays
    right even after exports and copies), then the 'mvhd' atom."""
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


_GPS_IFD = 0x8825
_ISO_PLACE = re.compile(r"([+-]\d{2}(?:\.\d+)?)([+-]\d{3}(?:\.\d+)?)")


def _valid_place(lat: float, lon: float) -> tuple[float, float] | None:
    """(0, 0) is what some cameras write when they don't know the position; NaN fails the comparisons."""
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
        return None
    return round(lat, 6), round(lon, 6)


def exif_place(path: str | os.PathLike) -> tuple[float, float] | None:
    """(latitude, longitude) from the GPS metadata of a photo."""
    try:
        with Image.open(path) as img:
            gps = img.getexif().get_ifd(_GPS_IFD)

        def degrees(value, ref, negative):
            d, m, s = (list(map(float, value)) + [0.0, 0.0])[:3]
            ref = ref.decode("ascii", "ignore") if isinstance(ref, bytes) else str(ref or "")
            return (d + m / 60 + s / 3600) * (-1 if ref.strip("\x00 ").upper() == negative else 1)

        if 2 not in gps or 4 not in gps:
            return None
        return _valid_place(degrees(gps[2], gps.get(1), "S"), degrees(gps[4], gps.get(3), "W"))
    except Exception:  # noqa: BLE001 - damaged metadata: no position
        return None


def video_place(path: str | os.PathLike) -> tuple[float, float] | None:
    """(latitude, longitude) of MP4/MOV files: Apple metadata, or the '©xyz' atom of the Android phones."""
    if ext_of(path) not in {".mov", ".mp4", ".m4v", ".3gp"}:
        return None
    try:
        with open(path, "rb") as f:
            moov = next(((s, e) for k, s, e in _atoms(f, 0, os.fstat(f.fileno()).st_size) if k == b"moov"), None)
            texts = []
            for kind, s, e in list(_atoms(f, *moov)) if moov else ():
                if kind == b"meta":
                    texts.append(_apple_value(f, s, e, _APPLE_PLACE_KEY))
                elif kind == b"udta":
                    for uk, us, ue in list(_atoms(f, s, e)):
                        if uk == b"meta":
                            texts.append(_apple_value(f, us, ue, _APPLE_PLACE_KEY))
                        elif uk == b"\xa9xyz":
                            f.seek(us + 4)  # length + language
                            texts.append(f.read(max(0, min(64, ue - us - 4))).decode("ascii", "ignore"))
            for text in texts:
                m = _ISO_PLACE.match(text or "")
                if m:
                    return _valid_place(float(m[1]), float(m[2]))
    except (OSError, struct.error, IndexError, ValueError):
        pass
    return None


def media_place(path: str | os.PathLike) -> tuple[float, float] | None:
    """Where the photo or video was taken, if it says so."""
    return video_place(path) if is_video(path) else exif_place(path)


def filename_date(path: str | os.PathLike) -> datetime | None:
    """Date in the file name, e.g. IMG_20230512_101530.jpg or IMG-20230512-WA0001.jpg."""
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
    """The older date between file modification and creation."""
    st = os.stat(path)
    candidates = [st.st_mtime]
    birth = getattr(st, "st_birthtime", None)
    if birth:
        candidates.append(birth)
    elif os.name == "nt":
        candidates.append(st.st_ctime)  # on Windows ctime is the creation date
    dates = [_from_timestamp(t) for t in candidates]
    # a date before the digital cameras is a wrong one: the other, if good, is better
    return min([d for d in dates if d.year >= _MIN_YEAR] or dates)


def _from_timestamp(seconds: float) -> datetime:
    """Like datetime.fromtimestamp, which on Windows fails with dates before 1970."""
    try:
        return datetime.fromtimestamp(seconds)
    except (OSError, OverflowError, ValueError):
        try:
            return datetime(1970, 1, 1) + timedelta(seconds=seconds)
        except OverflowError:
            return datetime(1970, 1, 1)


def media_date(path: str | os.PathLike) -> datetime:
    """Best estimate of the shooting date: EXIF, video metadata, file name, file date."""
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
    return f"{month_name(dt.month)} {dt.year}"


def format_date(dt: datetime) -> str:
    """E.g. "24 December 2025, 11:09"; in Italian months are lowercase."""
    month = month_name(dt.month)
    return f"{dt.day} {month.lower() if language() == 'it' else month} {dt.year}, {dt:%H:%M}"


def skipped_folder(name: str) -> bool:
    """Hidden folders and those of Windows, among which the trash of each drive."""
    return name.startswith(".") or name.casefold() in ("$recycle.bin", "recycler", "system volume information")


def iter_media(root: str | os.PathLike, recursive: bool = True, errors: list | None = None):
    """Walks the folder returning the paths of the media files (skips hidden and system folders). Folders that
    can't be read (permissions) end up in `errors`, if given."""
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
        dirnames[:] = sorted(d for d in dirnames if not skipped_folder(d))
        for name in sorted(filenames, key=str.lower):
            if is_media(name):
                yield os.path.join(dirpath, name)


def load_oriented(path: str | os.PathLike, draft_mode: str | None = None,
                  draft_size: tuple[int, int] | None = None) -> Image.Image:
    """Opens the image, straightens it according to the EXIF orientation and loads it in memory (the
    file is closed). With `draft_*` JPEGs are decoded already scaled down, much faster."""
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

