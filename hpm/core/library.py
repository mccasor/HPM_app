"""Indice della libreria: elenca le foto di una cartella con la loro data, usando una cache
SQLite così le aperture successive sono immediate."""
from __future__ import annotations

import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from .fsutil import inside, path_key
from .media import is_video, iter_media, media_date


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
        # la data di scatto si salva com'è (testo ISO, senza fuso): un timestamp sposterebbe di
        # un'ora gli orari che non esistono nel giorno del cambio dell'ora (02:30 -> 03:30).
        # La vecchia tabella «dates» (con il timestamp) è solo una cache: si butta.
        self._db.executescript("""
            DROP TABLE IF EXISTS dates;
            CREATE TABLE IF NOT EXISTS shot_dates (path TEXT PRIMARY KEY, mtime REAL, size INTEGER,
                                                   taken TEXT);
            CREATE TABLE IF NOT EXISTS seen_roots (root TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS seen_files (root TEXT, key TEXT, path TEXT, PRIMARY KEY (root, key));
        """)
        self._db.commit()

    def load_under(self, root: str) -> dict[str, tuple[float, int, datetime]]:
        prefix = os.path.join(os.path.abspath(root), "")
        with self._lock:
            rows = self._db.execute(
                "SELECT path, mtime, size, taken FROM shot_dates WHERE substr(path, 1, ?) = ?",
                (len(prefix), prefix)).fetchall()
        out = {}
        for p, m, s, t in rows:
            try:
                out[p] = (m, s, datetime.fromisoformat(t))
            except (TypeError, ValueError):
                pass  # riga illeggibile: la data si rilegge dal file
        return out

    def store(self, rows: list[tuple[str, float, int, str]]):
        if not rows:
            return
        with self._lock:
            self._db.executemany("INSERT OR REPLACE INTO shot_dates VALUES (?, ?, ?, ?)", rows)
            self._db.commit()

    def forget(self, paths: list[str]):
        if not paths:
            return
        with self._lock:
            self._db.executemany("DELETE FROM shot_dates WHERE path = ?", [(p,) for p in paths])
            self._db.commit()

    # --- file dell'ultima apertura (per segnalare quelli nuovi e quelli mancanti) ---
    def last_seen(self, root: str) -> dict[str, str] | None:
        """{chiave: percorso} dei file visti l'ultima volta sotto `root`; None se è la prima."""
        r = path_key(root)
        with self._lock:
            if not self._db.execute("SELECT 1 FROM seen_roots WHERE root = ?", (r,)).fetchone():
                return None
            return dict(self._db.execute("SELECT key, path FROM seen_files WHERE root = ?", (r,)))

    def update_seen(self, root: str, added=(), removed=()):
        r = path_key(root)
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO seen_roots VALUES (?)", (r,))
            self._db.executemany("DELETE FROM seen_files WHERE root = ? AND key = ?",
                                 [(r, path_key(p)) for p in removed])
            self._db.executemany("INSERT OR REPLACE INTO seen_files VALUES (?, ?, ?)",
                                 [(r, path_key(p), p) for p in added])
            self._db.commit()

    def close(self):
        with self._lock:
            self._db.close()


def changes_since(seen: dict[str, str], paths: list[str], unreadable=()) -> tuple[list[str], list[str]]:
    """(nuovi, mancanti) rispetto ai file dell'ultima apertura. I file nelle cartelle che questa
    volta non si sono potute leggere (`unreadable`) non sono mancanti: non si sa."""
    now = {path_key(p): p for p in paths}
    new = [p for k, p in now.items() if k not in seen]
    missing = [p for k, p in seen.items() if k not in now and not any(inside(p, d) for d in unreadable)]
    return sorted(new, key=path_key), sorted(missing, key=path_key)


def scan_library(root: str, cache: DateCache | None = None,
                 progress: Callable[[int, int], None] | None = None,
                 cancelled: Callable[[], bool] | None = None,
                 errors: list | None = None) -> list[Entry]:
    """Tutte le foto/video sotto `root`, dalla più recente. Le cartelle illeggibili vanno in `errors`."""
    root = os.path.abspath(root)
    files: list[tuple[str, float, int]] = []
    for p in iter_media(root, errors=errors):
        if cancelled and cancelled():
            return []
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
            dt = hit[2]
        else:
            dt = media_date(p)
            fresh.append((p, mtime, size, dt.isoformat()))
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

