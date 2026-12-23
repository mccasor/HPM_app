"""Archivio delle etichette in SQLite, con copia in memoria per letture immediate.

Le foto sono identificate dal percorso normalizzato; per ognuna si salva anche
un'impronta veloce (dimensione + inizio e fine del file) così le etichette si
ritrovano se il file viene spostato o rinominato fuori dall'app."""
from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
from typing import Iterable

from .fsutil import backup_db, mark_keys_migrated, needs_key_migration, path_key

_SAMPLE = 64 * 1024
FAVORITE = "Preferiti"  # etichetta speciale: il cuore sulle foto


def fingerprint(path: str) -> str | None:
    try:
        size = os.path.getsize(path)
        h = hashlib.blake2b(digest_size=16)
        with open(path, "rb") as f:
            h.update(f.read(_SAMPLE))
            if size > _SAMPLE:
                f.seek(max(_SAMPLE, size - _SAMPLE))
                h.update(f.read(_SAMPLE))
        return f"{size}:{h.hexdigest()}"
    except OSError:
        return None


def clean_name(name: str) -> str:
    return " ".join(name.split())


class TagStore:
    def __init__(self, db_path: str):
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.executescript("""
            PRAGMA foreign_keys = ON;
            CREATE TABLE IF NOT EXISTS tags (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
            CREATE TABLE IF NOT EXISTS photos (key TEXT PRIMARY KEY, fp TEXT);
            CREATE TABLE IF NOT EXISTS photo_tags (
                key TEXT NOT NULL REFERENCES photos(key) ON DELETE CASCADE ON UPDATE CASCADE,
                tag INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
                seq INTEGER NOT NULL,
                PRIMARY KEY (key, tag));
            CREATE INDEX IF NOT EXISTS photo_tags_tag ON photo_tags(tag);
            CREATE INDEX IF NOT EXISTS photos_fp ON photos(fp);
        """)
        self._db.commit()
        self._migrate_keys(db_path)
        self._load()

    def _migrate_keys(self, db_path: str):
        """Chiavi salvate dalle versioni precedenti (senza NFC/maiuscole): vengono riscritte, e
        due chiavi dello stesso file vengono unite."""
        if not needs_key_migration(self._db):
            return
        changes = [(k, self.key(k)) for (k,) in self._db.execute("SELECT key FROM photos")]
        changes = [(old, new) for old, new in changes if old != new]
        if changes:
            backup_db(self._db, db_path)
            for old, new in changes:
                if self._db.execute("SELECT 1 FROM photos WHERE key = ?", (new,)).fetchone():
                    self._db.execute("UPDATE OR IGNORE photo_tags SET key = ? WHERE key = ?", (new, old))
                    self._db.execute("DELETE FROM photos WHERE key = ?", (old,))
                else:
                    self._db.execute("UPDATE photos SET key = ? WHERE key = ?", (new, old))
        mark_keys_migrated(self._db)

    # --- cache --------------------------------------------------------------
    def _load(self):
        self._names: dict[int, str] = dict(self._db.execute("SELECT id, name FROM tags"))
        self._by_key: dict[str, list[int]] = {}
        for key, tag in self._db.execute("SELECT key, tag FROM photo_tags ORDER BY seq"):
            self._by_key.setdefault(key, []).append(tag)

    @staticmethod
    def key(path: str) -> str:
        return path_key(path)

    def _tag_id(self, name: str, create: bool) -> int | None:
        name = clean_name(name)
        for tid, n in self._names.items():
            if n.casefold() == name.casefold():
                return tid
        if not create or not name:
            return None
        cur = self._db.execute("INSERT INTO tags(name) VALUES (?)", (name,))
        self._names[cur.lastrowid] = name
        return cur.lastrowid

    def _next_seq(self) -> int:
        return (self._db.execute("SELECT COALESCE(MAX(seq), 0) FROM photo_tags").fetchone()[0]) + 1

    # --- lettura ------------------------------------------------------------
    # anche le letture prendono il lock: relink e move_tags girano in un thread di lavoro e
    # cambiano i dizionari mentre l'interfaccia li legge
    def tags(self) -> list[tuple[str, int]]:
        """(nome, numero di foto) in ordine alfabetico, solo etichette usate."""
        with self._lock:
            counts: dict[int, int] = {}
            for ids in self._by_key.values():
                for t in ids:
                    counts[t] = counts.get(t, 0) + 1
            return sorted(((self._names[t], c) for t, c in counts.items()), key=lambda x: x[0].casefold())

    def all_names(self) -> list[str]:
        with self._lock:
            return sorted(self._names.values(), key=str.casefold)

    def tags_of(self, path: str) -> list[str]:
        with self._lock:
            return [self._names[t] for t in self._by_key.get(self.key(path), ())]

    def has_tags(self) -> bool:
        with self._lock:
            return bool(self._by_key)

    def paths_with(self, names: Iterable[str]) -> set[str]:
        """Chiavi delle foto che hanno TUTTE le etichette indicate."""
        with self._lock:
            ids = [self._tag_id(n, False) for n in names]
            if not ids or None in ids:
                return set()
            wanted = set(ids)
            return {k for k, t in self._by_key.items() if wanted.issubset(t)}

    # --- scrittura ----------------------------------------------------------
    def add(self, paths: Iterable[str], name: str):
        paths = list(paths)
        if not paths:  # senza foto non si crea un'etichetta vuota (comparirebbe nei suggerimenti)
            return
        with self._lock:
            tid = self._tag_id(name, True)
            if tid is None:
                return
            seq = self._next_seq()
            for p in paths:
                k = self.key(p)
                if tid in self._by_key.get(k, ()):
                    continue
                self._db.execute("INSERT INTO photos(key, fp) VALUES (?, ?) ON CONFLICT(key) DO "
                                 "UPDATE SET fp = COALESCE(excluded.fp, photos.fp)", (k, fingerprint(p)))
                self._db.execute("INSERT OR IGNORE INTO photo_tags VALUES (?, ?, ?)", (k, tid, seq))
                self._by_key.setdefault(k, []).append(tid)
                seq += 1
            self._db.commit()

    def remove(self, paths: Iterable[str], name: str):
        with self._lock:
            tid = self._tag_id(name, False)
            if tid is None:
                return
            for p in paths:
                k = self.key(p)
                if tid in self._by_key.get(k, ()):
                    self._db.execute("DELETE FROM photo_tags WHERE key = ? AND tag = ?", (k, tid))
                    self._by_key[k].remove(tid)
                    if not self._by_key[k]:
                        del self._by_key[k]
                        self._db.execute("DELETE FROM photos WHERE key = ?", (k,))
            self._db.commit()

    def rename(self, old: str, new: str):
        """Rinomina; se `new` esiste già le due etichette vengono unite."""
        with self._lock:
            src = self._tag_id(old, False)
            new = clean_name(new)
            if src is None or not new:
                return
            dst = self._tag_id(new, False)
            if dst is None or dst == src:
                self._db.execute("UPDATE tags SET name = ? WHERE id = ?", (new, src))
                self._names[src] = new
            else:
                self._db.execute("UPDATE OR IGNORE photo_tags SET tag = ? WHERE tag = ?", (dst, src))
                self._db.execute("DELETE FROM tags WHERE id = ?", (src,))
                del self._names[src]
            self._db.commit()
            self._load()

    def delete(self, name: str):
        with self._lock:
            tid = self._tag_id(name, False)
            if tid is None:
                return
            self._db.execute("DELETE FROM tags WHERE id = ?", (tid,))
            self._db.execute("DELETE FROM photos WHERE key NOT IN (SELECT key FROM photo_tags)")
            self._db.commit()
            self._load()

    def copy_tags(self, pairs: Iterable[tuple[str, str]]):
        """Copia le etichette da origine a destinazione (file copiati)."""
        with self._lock:
            seq = self._next_seq()
            for src, dst in pairs:
                ids = self._by_key.get(self.key(src))
                if not ids:
                    continue
                k = self.key(dst)
                self._db.execute("INSERT INTO photos(key, fp) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
                                 "fp = COALESCE(excluded.fp, photos.fp)", (k, fingerprint(dst)))
                for t in ids:
                    if t not in self._by_key.get(k, ()):
                        self._db.execute("INSERT OR IGNORE INTO photo_tags VALUES (?, ?, ?)", (k, t, seq))
                        self._by_key.setdefault(k, []).append(t)
                        seq += 1
            self._db.commit()

    def move_tags(self, pairs: Iterable[tuple[str, str]]):
        """Le etichette seguono i file spostati o rinominati."""
        pairs = list(pairs)
        self.copy_tags(pairs)
        self.forget(src for src, dst in pairs if self.key(src) != self.key(dst))

    def forget(self, paths: Iterable[str]):
        with self._lock:
            for p in paths:
                k = self.key(p)
                if self._by_key.pop(k, None) is not None:
                    self._db.execute("DELETE FROM photos WHERE key = ?", (k,))
            self._db.commit()

    def relink(self, existing_paths: Iterable[str]) -> int:
        """Ritrova le foto etichettate che non esistono più al loro percorso cercandone
        l'impronta tra `existing_paths`. Restituisce quante ne ha ricollegate."""
        with self._lock:
            missing = {k for k in self._by_key if not os.path.exists(k)}
            if not missing:
                return 0
            # più file identici hanno la stessa impronta: si tiene una lista per impronta
            by_fp: dict[str, list[str]] = {}
            for k, fp in self._db.execute("SELECT key, fp FROM photos WHERE fp IS NOT NULL"):
                if k in missing:
                    by_fp.setdefault(fp, []).append(k)
            sizes = {fp.split(":", 1)[0] for fp in by_fp}
            moves = []
            for p in existing_paths:
                if self.key(p) in self._by_key:
                    continue
                try:
                    if str(os.path.getsize(p)) not in sizes:
                        continue
                except OSError:
                    continue
                olds = by_fp.get(fingerprint(p) or "")
                if olds:
                    moves.append((olds.pop(), p))
            if moves:
                self.move_tags(moves)
            return len(moves)

    # --- annullamento ---------------------------------------------------------
    def links(self) -> dict[tuple[str, str], tuple[int, str | None]]:
        """Tutte le coppie (foto, etichetta) con posizione e impronta: serve a capire che cosa ha
        cambiato un'azione e a rimetterlo com'era."""
        with self._lock:
            return {(k, n): (seq, fp) for k, n, seq, fp in self._db.execute(
                "SELECT pt.key, t.name, pt.seq, p.fp FROM photo_tags pt "
                "JOIN tags t ON t.id = pt.tag JOIN photos p ON p.key = pt.key")}

    def restore_links(self, removed: dict[tuple[str, str], tuple[int, str | None]],
                      added: Iterable[tuple[str, str]]):
        """Rimette le coppie `removed` (nella posizione di prima) e toglie quelle `added`."""
        with self._lock:
            for (k, name), (seq, fp) in removed.items():
                tid = self._tag_id(name, True)
                self._db.execute("INSERT OR IGNORE INTO photos(key, fp) VALUES (?, ?)", (k, fp))
                self._db.execute("INSERT OR IGNORE INTO photo_tags VALUES (?, ?, ?)", (k, tid, seq))
            for k, name in added:
                tid = self._tag_id(name, False)
                self._db.execute("DELETE FROM photo_tags WHERE key = ? AND tag = ?", (k, tid))
                self._db.execute("DELETE FROM photos WHERE key = ? AND key NOT IN "
                                 "(SELECT key FROM photo_tags)", (k,))
            self._db.commit()
            self._load()

    def refresh_fingerprints(self, paths: Iterable[str]):
        """Aggiorna l'impronta dei file modificati dall'app (es. ruotati), così si ritrovano ancora
        se vengono spostati a mano."""
        with self._lock:
            for p in paths:
                fp = fingerprint(p)
                if fp:
                    self._db.execute("UPDATE photos SET fp = ? WHERE key = ?", (fp, self.key(p)))
            self._db.commit()

    def close(self):
        with self._lock:
            self._db.close()
