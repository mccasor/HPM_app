"""Indice della libreria: elenca le foto di una cartella con la loro data, usando una cache
SQLite così le aperture successive sono immediate."""
from __future__ import annotations

import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from .media import is_media, is_video, media_date


@dataclass(frozen=True)
class Entry:
    path: str
    date: datetime
    mtime: float

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @property
    def folder(self) -> str:
        return os.path.dirname(self.path)

    @property
    def is_video(self) -> bool:
        return is_video(self.path)


class DateCache:
    def __init__(self, db_path: str):
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS dates (path TEXT PRIMARY KEY, mtime REAL, "
                         "size INTEGER, ts REAL)")
        self._db.commit()

    def load_under(self, root: str) -> dict[str, tuple[float, int, float]]:
        prefix = os.path.join(os.path.abspath(root), "")
        with self._lock:
            rows = self._db.execute(
                "SELECT path, mtime, size, ts FROM dates WHERE substr(path, 1, ?) = ?",
                (len(prefix), prefix)).fetchall()
        return {p: (m, s, t) for p, m, s, t in rows}

    def store(self, rows: list[tuple[str, float, int, float]]):
        if not rows:
            return
        with self._lock:
            self._db.executemany("INSERT OR REPLACE INTO dates VALUES (?, ?, ?, ?)", rows)
            self._db.commit()

    def forget(self, paths: list[str]):
        if not paths:
            return
        with self._lock:
            self._db.executemany("DELETE FROM dates WHERE path = ?", [(p,) for p in paths])
            self._db.commit()

    def close(self):
        with self._lock:
            self._db.close()


def scan_library(root: str, cache: DateCache | None = None,
                 progress: Callable[[int, int], None] | None = None,
                 cancelled: Callable[[], bool] | None = None) -> list[Entry]:
    """Tutte le foto/video sotto `root`, dalla più recente."""
    root = os.path.abspath(root)
    files: list[tuple[str, float, int]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        if cancelled and cancelled():
            return []
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if is_media(name):
                p = os.path.join(dirpath, name)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                files.append((p, st.st_mtime, st.st_size))

    known = cache.load_under(root) if cache else {}
    entries, fresh = [], []
    for i, (p, mtime, size) in enumerate(files):
        if cancelled and cancelled():
            return []
        hit = known.pop(p, None)
        if hit and hit[0] == mtime and hit[1] == size:
            dt = datetime.fromtimestamp(hit[2])
        else:
            dt = media_date(p)
            fresh.append((p, mtime, size, dt.timestamp()))
            if cache and len(fresh) >= 500:
                cache.store(fresh)
                fresh = []
        entries.append(Entry(p, dt, mtime))
        if progress and (i % 50 == 0 or i == len(files) - 1):
            progress(i + 1, len(files))
    if cache:
        cache.store(fresh)
        cache.forget(list(known))  # file spariti
    entries.sort(key=lambda e: (e.date, e.name), reverse=True)
    return entries


def group_by_month(entries: list[Entry]) -> dict[int, dict[int, list[Entry]]]:
    """{anno: {mese: [voci]}} mantenendo l'ordine delle voci."""
    out: dict[int, dict[int, list[Entry]]] = {}
    for e in entries:
        out.setdefault(e.date.year, {}).setdefault(e.date.month, []).append(e)
    return out


def subfolders(folder: str) -> list[str]:
    try:
        with os.scandir(folder) as it:
            dirs = [e.path for e in it if e.is_dir() and not e.name.startswith(".")]
    except OSError:
        return []
    return sorted(dirs, key=lambda p: os.path.basename(p).lower())


def _send2trash(path: str):
    from send2trash import send2trash
    send2trash(path)


def move_to_trash(paths) -> tuple[list[str], list[tuple[str, str]]]:
    """Sposta i file nel cestino del sistema (recuperabili). Restituisce (spostati, [(file, errore)])."""
    done: list[str] = []
    failed: list[tuple[str, str]] = []
    for p in paths:
        if not os.path.exists(p):
            failed.append((p, "file non trovato"))
            continue
        try:
            _send2trash(p)
            done.append(p)
        except Exception as e:  # permessi, file in uso, cestino non disponibile…
            failed.append((p, str(e) or type(e).__name__))
    return done, failed
