"""Common path and file functions, used by library, organize, private photos, tags and faces:
comparing paths, choosing a free name and moving to the trash."""

from __future__ import annotations

import errno
import os
import shutil
import stat
import sys
import unicodedata
from typing import Callable, Iterable

from ..i18n import tr
from . import crashlog

# APFS and NTFS usually ignore case and Unicode forms (NFC/NFD)
_CASE_INSENSITIVE = sys.platform in ("darwin", "win32")


def path_key(path: str) -> str:
    """Key used to compare a path and to save it in the app's databases (tags, faces). On macOS and
    Windows it ignores case and Unicode form (NFC/NFD) as the file system does, so a file is found
    again even if its path arrives written in another way.
    It isn't a path to show: for that there is real_path."""
    key = os.path.normcase(os.path.abspath(path))
    if _CASE_INSENSITIVE:
        key = unicodedata.normalize("NFC", key).casefold()
    return key


compare_key = path_key  # to decide whether two paths are the same file


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _disk_path(path: str) -> str | None:
    """Path of the file according to the system (symbolic links resolved), None if it doesn't exist."""
    if sys.platform == "darwin":
        import fcntl
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            return None
        try:
            raw = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024))
            return os.fsdecode(raw.split(b"\0", 1)[0]) or None
        except OSError:
            return None
        finally:
            os.close(fd)
    if sys.platform == "win32" and os.path.exists(path):
        return os.path.realpath(path)
    return None


def real_path(path: str) -> str:
    """The path with the case and accents written on disk, useful to show or open a file of which only
    the key is known. Only names are fixed, not folders reached through symbolic links (the key of the
    result is still that of `path`). If the file doesn't exist it returns `path`."""
    if not _CASE_INSENSITIVE:
        return path
    disk = _disk_path(path)
    if not disk:
        return path
    mine, theirs = os.path.abspath(path).split(os.sep), disk.split(os.sep)
    i = 1
    while i <= min(len(mine), len(theirs)) and _fold(mine[-i]) == _fold(theirs[-i]):
        mine[-i] = theirs[-i]
        i += 1
    return os.sep.join(mine)


KEYS_VERSION = 1  # PRAGMA user_version of the databases with normalized path_key keys


def needs_key_migration(db) -> bool:
    return db.execute("PRAGMA user_version").fetchone()[0] < KEYS_VERSION


def backup_db(db, db_path: str):
    """Copy of the database before a migration (`<name>.before-keys-v1`), only once."""
    backup = f"{db_path}.before-keys-v{KEYS_VERSION}"
    if os.path.exists(backup) or db_path == ":memory:":
        return
    import sqlite3
    dst = sqlite3.connect(backup)
    try:
        db.backup(dst)
    finally:
        dst.close()


def copy_db(db, dst_path: str):
    """Consistent copy of an open database."""
    import sqlite3
    dst = sqlite3.connect(dst_path)
    try:
        db.backup(dst)
    finally:
        dst.close()


def mark_keys_migrated(db):
    db.execute(f"PRAGMA user_version = {KEYS_VERSION}")
    db.commit()


def same_path(a: str, b: str) -> bool:
    return compare_key(a) == compare_key(b)


def inside(child: str, parent: str) -> bool:
    """True if `child` is `parent` or is inside `parent` (at any depth)."""
    child, parent = compare_key(child), compare_key(parent)
    return child == parent or child.startswith(parent.rstrip(os.sep) + os.sep)


def volume_present(path: str) -> bool:
    """False if the drive of `path` is disconnected: its files are missing, but were not removed."""
    path = os.path.abspath(path)
    drive = os.path.splitdrive(path)[0]
    if drive:
        return os.path.exists(drive + os.sep)
    parts = path.split(os.sep)
    if len(parts) > 2 and parts[1].casefold() == "volumes":  # external drives on macOS
        return os.path.ismount(os.sep.join(parts[:3]))
    return True


def free_path(
    folder: str,
    name_for: Callable[[int | None], str],
    start: int | None = None,
    taken: set[str] | None = None,
    reuse: str | None = None,
) -> str:
    """First free path in `folder`, trying name_for(start), then name_for(1), name_for(2)…

    A path is free if it doesn't exist and isn't in `taken` (compare_key keys). `reuse` is a file that
    can stay where it is: if the name matches it, that's fine too."""
    n = start
    while True:
        target = os.path.join(folder, name_for(n))
        if (taken is None or compare_key(target) not in taken) and (
            not os.path.exists(target)
            or (reuse is not None and same_path(target, reuse))
        ):
            return target
        n = 1 if n is None else n + 1


def free_name(folder: str, name: str) -> str:
    """`folder/name`, or `name_1.ext`, `name_2.ext`… if it already exists: nothing is ever overwritten."""
    stem, ext = os.path.splitext(name)
    return free_path(folder, lambda n: name if n is None else f"{stem}_{n}{ext}")


def make_writable(path: str) -> int:
    """Removes the read-only attribute (on Windows it also prevents deleting). Returns the previous mode."""
    mode = os.stat(path).st_mode
    if not mode & stat.S_IWRITE:
        os.chmod(path, mode | stat.S_IWRITE)
    return mode


def _remove(path: str):
    """Deletes the file even if it is read-only; if that isn't possible it stays as it was."""
    try:
        os.remove(path)
    except PermissionError:
        mode = make_writable(path)
        try:
            os.remove(path)
        except OSError:
            os.chmod(path, mode)
            raise


def transfer(src: str, dst: str, copy: bool):
    """Copies or moves without ever leaving a half-written file at `dst`: it writes to a temporary file
    in the same folder and renames it only when the copy is complete. It never overwrites."""
    if os.path.exists(dst):  # appeared in the meantime
        raise FileExistsError(dst)
    if not copy:
        try:
            os.rename(src, dst)  # same volume: instant, no copy
            return
        except OSError as e:
            if e.errno != errno.EXDEV:
                raise
    part = os.path.join(os.path.dirname(dst), f".{os.path.basename(dst)}.hpm-part")
    try:
        shutil.copy2(src, part)
        if os.path.getsize(part) != os.path.getsize(src):  # e.g. a card taken out halfway
            raise OSError(errno.EIO, tr("the copy is not complete"), src)
        if os.path.exists(dst):
            raise FileExistsError(dst)
        os.replace(part, dst)
    except BaseException:
        try:
            _remove(part)
        except OSError:
            pass
        raise
    if not copy:
        try:
            _remove(src)
        except OSError:  # e.g. in use: the file stays where it was, not in both places
            if os.path.exists(src):
                _remove(dst)
            raise


def _send2trash(path: str):
    from send2trash import send2trash

    if sys.platform != "win32":
        send2trash(path)
        return
    # the shell runs the extensions of other programs (cloud drives, antivirus…), which need COM: Qt
    # prepares it only in the main thread
    import ctypes
    ole = ctypes.windll.ole32
    ready = ole.CoInitializeEx(None, 2) >= 0  # COINIT_APARTMENTTHREADED
    try:
        send2trash(path)
    finally:
        if ready:
            ole.CoUninitialize()


def trash(path: str):
    """Moves a file to the system trash (recoverable). Raises an exception if it fails."""
    crashlog.note(f"to the trash: {os.path.splitext(path)[1].lower()}")
    _send2trash(path)


def move_to_trash(paths: Iterable[str], progress: Callable[[int, int], None] | None = None,
                  cancelled: Callable[[], bool] | None = None) -> tuple[list[str], list[tuple[str, str]]]:
    """Moves the files to the trash. Returns (moved, [(file, error)])."""
    paths = list(paths)
    done: list[str] = []
    failed: list[tuple[str, str]] = []
    for i, p in enumerate(paths):
        if cancelled and cancelled():
            break
        if progress:
            progress(i, len(paths))
        if not os.path.exists(p):
            failed.append((p, tr("file not found")))
            continue
        try:
            trash(p)
            done.append(p)
        except Exception as e:  # permissions, file in use, trash not available…
            failed.append((p, str(e) or type(e).__name__))
    return done, failed
