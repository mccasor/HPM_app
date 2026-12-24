"""Importing from an SD card or a USB stick: copies into the library only what isn't there yet.

Nothing on the card is ever changed. The copy follows the rules of Organize (`organizer.plan` and `execute`);
here are the search for the connected cards and the recognition of the files already imported."""
from __future__ import annotations

import os
import sys
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Iterable

from ..i18n import tr
from . import organizer
from .duplicates import content_hash
from .fsutil import inside
from .media import ext_of, iter_media, media_date, skipped_folder
from .organizer import Cancelled, MediaItem, Progress
from .tags import fingerprint

# photos and videos that HPM can't open: they are not imported, and the user must know it before erasing the card
UNSUPPORTED = {".3fr", ".arw", ".cr2", ".cr3", ".crw", ".dng", ".erf", ".gpr", ".insp", ".insv", ".kdc", ".mef",
               ".mrw", ".nef", ".nrw", ".orf", ".pef", ".raf", ".raw", ".rw2", ".rwl", ".sr2", ".srf", ".srw", ".x3f",
               ".avif", ".jxl", ".m2ts", ".mts", ".mpg", ".mpeg", ".mod", ".tod", ".wmv", ".vob", ".braw", ".r3d"}


@dataclass(frozen=True)
class Volume:
    path: str
    name: str
    camera: bool  # it has the DCIM folder of cameras and phones


def _camera(root: str) -> bool:
    return os.path.isdir(os.path.join(root, "DCIM"))


def _windows_volumes() -> list[Volume]:
    import ctypes
    k = ctypes.windll.kernel32
    old = ctypes.c_uint()
    k.SetThreadErrorMode(1, ctypes.byref(old))  # no system message about card readers without a card
    try:
        out = []
        drives = k.GetLogicalDrives()
        for i in range(26):
            root = f"{chr(65 + i)}:\\"
            if not drives >> i & 1 or k.GetDriveTypeW(ctypes.c_wchar_p(root)) != 2 or not os.path.isdir(root):
                continue  # 2 = removable
            label = ctypes.create_unicode_buffer(261)
            k.GetVolumeInformationW(ctypes.c_wchar_p(root), label, 261, None, None, None, None, 0)
            out.append(Volume(root, f"{label.value} ({root[:2]})" if label.value else root[:2], _camera(root)))
        return out
    finally:
        k.SetThreadErrorMode(old.value, None)


def _mac_volumes(base: str = "/Volumes") -> list[Volume]:
    out = []
    for name in sorted(os.listdir(base)):
        path = os.path.join(base, name)
        if name.startswith(".") or not os.path.ismount(path):  # the system disk is a link
            continue
        camera = _camera(path)
        if camera or os.access(path, os.W_OK):  # disk images are read-only, like cards with the lock on
            out.append(Volume(path, name, camera))
    return out


def volumes() -> list[Volume]:
    """Cards and sticks connected now, first those of cameras and phones."""
    try:
        found = _windows_volumes() if sys.platform == "win32" else \
            _mac_volumes() if sys.platform == "darwin" else []
    except OSError:  # disconnected right now
        return []
    return sorted(found, key=lambda v: not v.camera)


def identity(path: str) -> str | None:
    """Recognizes the content of a file, whatever its name. Uncompressed images may differ only in the
    middle: those are read whole."""
    if ext_of(path) not in (".bmp", ".tif", ".tiff"):
        return fingerprint(path)
    try:
        return f"{os.path.getsize(path)}:{content_hash(path)}"
    except OSError:
        return None


@dataclass
class Found:
    new: list[MediaItem] = field(default_factory=list)          # most recent first
    already: int = 0                                            # imported before, or already in the library
    unsupported: Counter = field(default_factory=Counter)       # {extension: files} that HPM can't open
    unreadable: list[str] = field(default_factory=list)         # folders and files that can't be read


def _unsupported(root: str, exclude: tuple[str, ...]) -> Counter:
    out = Counter()
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not skipped_folder(d) and
                   not any(inside(os.path.join(folder, d), x) for x in exclude)]
        out.update(e for e in map(ext_of, (n for n in names if not n.startswith("."))) if e in UNSUPPORTED)
    return out


def look(source: str, library: str, imported: Iterable[str] = (), progress: Progress | None = None,
         cancelled: Callable[[], bool] | None = None) -> Found:
    """The files in `source` that aren't in the library. `imported`: identities of those imported in the past,
    which are recognized even if in the library they have been modified or thrown away."""
    if not os.path.isdir(source):
        raise ValueError(tr("The source folder doesn't exist"))

    def stop():
        if cancelled and cancelled():
            raise Cancelled()

    exclude = (library,) if inside(library, source) else ()
    errors: list[OSError] = []
    res = Found()
    files: list[tuple[str, int]] = []
    for p in iter_media(source, errors=errors):
        stop()
        if any(inside(p, x) for x in exclude):
            continue
        try:
            files.append((p, os.path.getsize(p)))
        except OSError:
            res.unreadable.append(p)
    res.unreadable += [str(e.filename or e) for e in errors]
    res.unsupported = _unsupported(source, exclude)

    # only files with the same size can be the same: the others in the library aren't even opened
    known = set(imported)
    sizes = {size for _, size in files}
    same_size: dict[int, list[str]] = {}
    for p in iter_media(library):
        stop()
        try:
            size = os.path.getsize(p)
        except OSError:
            continue
        if size in sizes:
            same_size.setdefault(size, []).append(p)
    per_size = Counter(size for _, size in files)
    known_sizes = {int(i.split(":", 1)[0]) for i in known}
    read: set[int] = set()  # sizes whose files in the library have already been read
    for i, (p, size) in enumerate(files):
        stop()
        if size in known_sizes or size in same_size or per_size[size] > 1:
            if size not in read:
                read.add(size)
                known.update(filter(None, map(identity, same_size.get(size, ()))))
            mine = identity(p)
            if mine in known:
                res.already += 1
                mine = None
                p = ""
            elif mine:
                known.add(mine)  # two copies on the same card are imported once
        if p:
            try:
                res.new.append(MediaItem(p, media_date(p), size))
            except OSError:
                res.unreadable.append(p)
        if progress:
            progress(tr("Looking for new photos"), i + 1, len(files))
    if not os.path.isdir(source):
        raise OSError(tr("The card was removed. Connect it again and retry."))
    res.new.sort(key=lambda m: (m.date, m.name), reverse=True)
    return res


@dataclass
class Imported:
    result: organizer.Result
    identities: list[str]
    removed: bool  # the card was taken out before the end


def copy(opts: organizer.Options, assignments: list[organizer.Assignment], progress: Progress | None = None,
         cancelled: Callable[[], bool] | None = None) -> Imported:
    """Copies the files (`opts.copy` is forced: nothing is ever moved from the card). If the card is taken out
    it stops: the files are written with a temporary name first, so none is left halfway."""
    opts.copy = True
    gone = False

    def stop() -> bool:
        nonlocal gone
        gone = gone or not os.path.isdir(opts.source)
        return gone or bool(cancelled and cancelled())

    res = organizer.execute(opts, assignments, [], progress, stop)
    gone = gone or not os.path.isdir(opts.source)
    if gone:  # the file being copied in that moment isn't damaged: it's only still to be imported
        res.errors = res.errors[:-1]
    return Imported(res, [i for i in (identity(a.target) for a in res.done) if i], gone)
