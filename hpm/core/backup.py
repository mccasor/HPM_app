"""Backup of what the user has done by hand: tags, people, faces and settings (not the photos).

A backup is a zip with a manifest, a copy of the two databases and the face crops. Restoring happens in
two steps: `stage` prepares and checks the new data next to those in use, `apply` puts them in place when
the databases are closed. If the app stops halfway, `recover` puts everything back at the next start."""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import sqlite3
import tempfile
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from ..i18n import tr
from .fsutil import path_key

FORMAT = 1            # to increase only if older versions can't read the new backups
SUFFIX = ".hpmbackup"
KEEP = 5
EVERY = 7 * 24 * 3600  # seconds between two automatic backups
SAFETY_DIR = "before-restore"

DATA = ("tags.sqlite", "faces.sqlite", "faces")  # what a restore replaces in the data folder
_TABLES = {"tags.sqlite": {"tags", "photos", "photo_tags"}, "faces.sqlite": {"persons", "faces", "scanned"}}
_STAGE = "restore-new"
_JOURNAL = "restore.journal"
_CROP = re.compile(r"faces/(\d+\.jpg)")

# settings worth saving. Not the others: some only make sense on their computer (window position, backup
# folder), and on macOS QSettings also lists the preferences of the system
_SETTINGS = ("org/", "dup/", "discard/", "export/", "faces/", "library_", "thumb_size", "updates/auto", "start_page")
_PATH_SETTINGS = ("library_folder", "org/source", "org/dest", "export/folder")


class BackupError(Exception):
    """The message is for the user."""


class Cancelled(Exception):
    pass


@dataclass
class Info:
    path: str
    created: datetime
    app_version: str
    library_root: str
    library_key: str
    sep: str
    tagged: int
    persons: int
    settings: dict = field(default_factory=dict)


# --- backup -----------------------------------------------------------------------
def _host() -> str:
    return re.sub(r"[^\w-]+", "-", platform.node()).strip("-") or "computer"


def _name(now: datetime) -> str:
    return f"HPM-backup-{_host()}-{now:%Y-%m-%d_%H%M%S}{SUFFIX}"


def existing(folder: str) -> list[str]:
    """Backups of this computer in the folder, from the oldest. Those of other computers are not listed:
    a shared folder must not lose them."""
    mine = re.compile(rf"HPM-backup-{re.escape(_host())}-\d{{4}}-\d\d-\d\d_\d{{6}}{re.escape(SUFFIX)}")
    return sorted(os.path.join(folder, n) for n in os.listdir(folder) if mine.fullmatch(n))


def portable_settings(settings: dict) -> dict:
    return {k: v for k, v in settings.items()
            if k.startswith(_SETTINGS) and isinstance(v, (str, int, float, bool))}


def create(folder: str, tags, faces, settings: dict, version: str, keep: int = KEEP,
           cancelled: Callable[[], bool] | None = None) -> str:
    """Writes a backup in `folder` and deletes the oldest ones, leaving `keep`. Returns its path.
    `tags` and `faces` are the open archives (TagStore, FaceStore)."""
    if not os.path.isdir(folder):
        raise BackupError(tr("The backup folder can't be reached: {folder}", folder=folder))
    now = datetime.now()
    target = os.path.join(folder, _name(now))
    part = target + ".part"
    root = str(settings.get("library_root", "") or "")
    work = tempfile.mkdtemp(prefix="hpm-backup-")
    try:
        copies = {"tags.sqlite": tags, "faces.sqlite": faces}
        for name, store in copies.items():
            store.copy_to(os.path.join(work, name))
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps({
                "format": FORMAT, "version": version, "created": now.isoformat(timespec="seconds"),
                "library_root": root, "library_key": path_key(root) if root else "", "sep": os.sep,
                "tagged": _count(os.path.join(work, "tags.sqlite"), "SELECT COUNT(DISTINCT key) FROM photo_tags"),
                "persons": _count(os.path.join(work, "faces.sqlite"), "SELECT COUNT(*) FROM persons"),
                "settings": portable_settings(settings)}, ensure_ascii=False, indent=1))
            for name in copies:
                z.write(os.path.join(work, name), name)
            for fid in _ids(os.path.join(work, "faces.sqlite")):
                if cancelled and cancelled():
                    raise Cancelled()
                try:
                    z.write(faces.crop_path(fid), f"faces/{fid}.jpg", zipfile.ZIP_STORED)
                except FileNotFoundError:
                    pass  # crop never made, or face removed in the meantime
        with zipfile.ZipFile(part) as z:  # read again: a damaged backup must not replace a good one
            if z.testzip():
                raise BackupError(tr("The backup was not written correctly."))
        os.replace(part, target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if os.path.exists(part):
            os.remove(part)
    for old in existing(folder)[:-keep]:
        os.remove(old)
    return target


def _query(db_path: str, sql: str) -> list:
    db = sqlite3.connect(db_path)
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


def _count(db_path: str, sql: str) -> int:
    return _query(db_path, sql)[0][0]


def _ids(db_path: str) -> list[int]:
    return [r[0] for r in _query(db_path, "SELECT id FROM faces")]


# --- restore ----------------------------------------------------------------------
def read_info(path: str) -> Info:
    """Reads and checks the manifest."""
    try:
        with zipfile.ZipFile(path) as z:
            m = json.loads(z.read("manifest.json"))
        if int(m["format"]) > FORMAT:
            raise BackupError(tr("This backup was made by a more recent version of HPM ({version}): update the "
                                 "app, then try again.", version=m.get("version", "?")))
        return Info(path, datetime.fromisoformat(m["created"]), str(m["version"]), str(m["library_root"]),
                    str(m["library_key"]), str(m["sep"]), int(m["tagged"]), int(m["persons"]), dict(m["settings"]))
    except OSError as e:
        raise BackupError(tr("The file can't be read: {error}", error=e)) from e
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError) as e:
        raise BackupError(tr("This file isn't an HPM backup, or it is damaged.")) from e


def stage(info: Info, data_dir: str, root: str) -> dict:
    """Prepares the data of the backup next to those in use, with the photos of its library under `root`.
    Returns the settings to restore."""
    folder = os.path.join(data_dir, _STAGE)
    discard(data_dir)
    os.makedirs(os.path.join(folder, "faces"))
    try:
        with zipfile.ZipFile(info.path) as z:
            for name in z.namelist():  # only the expected names: nothing can end up outside the folder
                crop = _CROP.fullmatch(name)
                if name in _TABLES or crop:
                    out = os.path.join(folder, *(("faces", crop[1]) if crop else (name,)))
                    with z.open(name) as src, open(out, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        for name in _TABLES:
            _check(os.path.join(folder, name), _TABLES[name])
        if info.library_key and root and path_key(root) != info.library_key:
            _remap(folder, info, root)
    except (zipfile.BadZipFile, sqlite3.DatabaseError, EOFError) as e:
        discard(data_dir)
        raise BackupError(tr("This file isn't an HPM backup, or it is damaged.")) from e
    except BaseException:
        discard(data_dir)
        raise
    settings = portable_settings(info.settings)
    if root:
        settings["library_root"] = root
    for k in _PATH_SETTINGS:
        if settings.get(k):
            moved = _moved_path(str(settings[k]), info, root)
            if os.path.isdir(moved):
                settings[k] = moved
            else:
                del settings[k]  # folder of another computer
    return settings


def _check(db_path: str, tables: set[str]):
    if not os.path.exists(db_path):
        raise sqlite3.DatabaseError("missing")
    if _query(db_path, "PRAGMA quick_check")[0][0] != "ok" or \
            not tables <= {r[0] for r in _query(db_path, "SELECT name FROM sqlite_master WHERE type = 'table'")}:
        raise sqlite3.DatabaseError("damaged")


def _remap(folder: str, info: Info, root: str):
    """The library is in another folder (or computer): the photos are the same, the start of the path changes."""
    prefix = info.library_key.rstrip(info.sep) + info.sep

    def pairs(keys: set[str]):
        for k in sorted(keys):
            if k.startswith(prefix):
                new = path_key(os.path.join(root, *k[len(prefix):].split(info.sep)))
                if new not in keys:  # otherwise the backup already has data for the new path: they stay
                    yield new, k

    for name, tables in (("tags.sqlite", ("photos", "album_photos")), ("faces.sqlite", ("faces", "scanned"))):
        db = sqlite3.connect(os.path.join(folder, name))
        try:
            db.execute("PRAGMA foreign_keys = ON")  # photo_tags follows photos
            present = {t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            tables = [t for t in tables if t in present]  # albums came later than the first backups
            keys = {k for t in tables for (k,) in db.execute(f"SELECT key FROM {t}")}
            changes = list(pairs(keys))
            for t in tables:
                db.executemany(f"UPDATE {t} SET key = ? WHERE key = ?", changes)
            db.commit()
        finally:
            db.close()


def _moved_path(path: str, info: Info, root: str) -> str:
    """`path` of a setting, moved together with the library if it was inside it."""
    def fold(p: str) -> str:
        return unicodedata.normalize("NFC", p).casefold()

    old = info.library_root.rstrip(info.sep)
    if old and len(path) >= len(old) and fold(path[:len(old)]) == fold(old) and path[len(old):][:1] in ("", info.sep):
        return os.path.normpath(os.path.join(root, *path[len(old):].split(info.sep)))
    return path


def discard(data_dir: str):
    shutil.rmtree(os.path.join(data_dir, _STAGE), ignore_errors=True)


def apply(data_dir: str):
    """Puts the prepared data in place of those in use. The databases must be closed."""
    journal = os.path.join(data_dir, _JOURNAL)
    with open(journal, "w", encoding="utf-8") as f:
        f.write("restoring\n")
    try:
        for name in DATA:
            cur = os.path.join(data_dir, name)
            if os.path.exists(cur):
                os.replace(cur, cur + ".old")
            os.replace(os.path.join(data_dir, _STAGE, name), cur)
    except OSError:
        recover(data_dir)
        raise
    os.remove(journal)
    recover(data_dir)


def recover(data_dir: str):
    """Undoes a restore that stopped halfway, or cleans up after a finished one."""
    journal = os.path.join(data_dir, _JOURNAL)
    halfway = os.path.exists(journal)
    for name in DATA:
        cur = os.path.join(data_dir, name)
        old = cur + ".old"
        if not os.path.exists(old):
            continue
        if halfway:
            _remove(cur)
            os.replace(old, cur)
        else:
            _remove(old)
    if halfway:
        os.remove(journal)
    discard(data_dir)


def _remove(path: str):
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.exists(path):
        os.remove(path)
