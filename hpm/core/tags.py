"""Tag archive in SQLite, with an in-memory copy for immediate reads.

Photos are identified by their normalized path; for each one a quick fingerprint
is saved too (size + start and end of the file) so that tags are found again if
the file is moved or renamed outside the app."""
from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
from typing import Iterable

from ..i18n import tr
from .fsutil import backup_db, copy_db, mark_keys_migrated, needs_key_migration, path_key, volume_present

_SAMPLE = 64 * 1024
# special tag: the heart on photos. This is the name saved in the database, whatever the language:
# to show it use tag_label, to read what the user typed use typed_name
FAVORITE = "Preferiti"
# photos remembered: suggested to be discarded but kept by the user; imported from a card
KEPT, IMPORTED = "kept", "imported"


def tag_label(name: str) -> str:
    return tr("Favorites") if name == FAVORITE else name


def typed_name(text: str) -> str:
    name = clean_name(text)
    return FAVORITE if name.casefold() == tr("Favorites").casefold() else name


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


_AT_ONCE = 20  # beyond this many files their fingerprints are computed in background


class TagStore:
    def __init__(self, db_path: str):
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._lock = threading.RLock()
        self._to_read: dict[str, None] = {}  # files whose fingerprint is still to be computed, in order
        self._reader: threading.Thread | None = None
        self._closed = False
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
            CREATE TABLE IF NOT EXISTS albums (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
            CREATE TABLE IF NOT EXISTS album_photos (
                album INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
                key TEXT NOT NULL, fp TEXT, seq INTEGER NOT NULL,
                PRIMARY KEY (album, key));
            CREATE INDEX IF NOT EXISTS album_photos_key ON album_photos(key);
            CREATE TABLE IF NOT EXISTS remembered (what TEXT NOT NULL, fp TEXT NOT NULL, PRIMARY KEY (what, fp));
        """)
        self._db.commit()
        self._migrate_keys(db_path)
        self._load()

    def _migrate_keys(self, db_path: str):
        """Keys saved by previous versions (without NFC/case folding): they are rewritten, and two
        keys of the same file are merged."""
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
        self._albums: dict[int, str] = dict(self._db.execute("SELECT id, name FROM albums"))
        self._album_keys: dict[int, list[str]] = {a: [] for a in self._albums}
        for album, key in self._db.execute("SELECT album, key FROM album_photos ORDER BY seq"):
            self._album_keys[album].append(key)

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

    # --- reading ------------------------------------------------------------
    # reads take the lock too: relink and move_tags run in a worker thread and change the
    # dictionaries while the interface reads them
    def tags(self) -> list[tuple[str, int]]:
        """(name, number of photos) in alphabetical order, only tags in use."""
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
        """Keys of the photos that have ALL the given tags."""
        with self._lock:
            ids = [self._tag_id(n, False) for n in names]
            if not ids or None in ids:
                return set()
            wanted = set(ids)
            return {k for k, t in self._by_key.items() if wanted.issubset(t)}

    # --- fingerprints --------------------------------------------------------
    # they need reading the files: for many photos, or on a network drive, it takes a while. The tags are saved
    # at once and the fingerprints follow; those still missing when the app is closed are resumed by relink
    def _fingerprint_later(self, keys: Iterable[str]):
        with self._lock:
            self._to_read.update(dict.fromkeys(keys))
            if self._to_read and self._reader is None and not self._closed:
                self._reader = threading.Thread(target=self._read_fingerprints, daemon=True)
                self._reader.start()

    def _read_fingerprints(self):
        while True:
            with self._lock:
                keys = list(self._to_read)[:50]
                if self._closed or not keys:
                    self._reader = None
                    return
            found = []
            for k in keys:
                if self._closed:
                    break
                fp = fingerprint(k)
                if fp:
                    found.append((fp, k))
            with self._lock:
                if self._closed:
                    self._reader = None
                    return
                if found:
                    self._db.executemany("UPDATE photos SET fp = ? WHERE key = ?", found)
                    self._db.executemany("UPDATE album_photos SET fp = ? WHERE key = ?", found)
                    self._db.commit()
                for k in keys:
                    self._to_read.pop(k, None)

    # --- writing ------------------------------------------------------------
    def add(self, paths: Iterable[str], name: str):
        paths = list(paths)
        if not paths:  # without photos no empty tag is created (it would show up in the suggestions)
            return
        with self._lock:
            tid = self._tag_id(name, True)
            if tid is None:
                return
            seq, now, added = self._next_seq(), len(paths) <= _AT_ONCE, []
            for p in paths:
                k = self.key(p)
                if tid in self._by_key.get(k, ()):
                    continue
                added.append(k)
                self._db.execute("INSERT INTO photos(key, fp) VALUES (?, ?) ON CONFLICT(key) DO "
                                 "UPDATE SET fp = COALESCE(excluded.fp, photos.fp)", (k, fingerprint(p) if now else None))
                self._db.execute("INSERT OR IGNORE INTO photo_tags VALUES (?, ?, ?)", (k, tid, seq))
                self._by_key.setdefault(k, []).append(tid)
                seq += 1
            self._db.commit()
            if not now:
                self._fingerprint_later(added)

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
        """Renames; if `new` already exists the two tags are merged."""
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

    def copy_tags(self, pairs: Iterable[tuple[str, str]], same_file: bool = False):
        """Copies the tags from source to destination (copied files). `same_file`: the content is the same
        too, so with many files the fingerprint is that of the source."""
        pairs = list(pairs)
        with self._lock:
            seq, now, copied = self._next_seq(), len(pairs) <= _AT_ONCE, []
            for src, dst in pairs:
                ids = self._by_key.get(self.key(src))
                if not ids:
                    continue
                k = self.key(dst)
                fp = fingerprint(dst) if now else None
                if not now and same_file:
                    row = self._db.execute("SELECT fp FROM photos WHERE key = ?", (self.key(src),)).fetchone()
                    fp = row[0] if row else None
                if fp is None:
                    copied.append(k)
                self._db.execute("INSERT INTO photos(key, fp) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
                                 "fp = COALESCE(excluded.fp, photos.fp)", (k, fp))
                for t in ids:
                    if t not in self._by_key.get(k, ()):
                        self._db.execute("INSERT OR IGNORE INTO photo_tags VALUES (?, ?, ?)", (k, t, seq))
                        self._by_key.setdefault(k, []).append(t)
                        seq += 1
            self._db.commit()
            if not now:
                self._fingerprint_later(copied)

    def move_tags(self, pairs: Iterable[tuple[str, str]]):
        """Tags and albums follow the files that are moved or renamed."""
        pairs = list(pairs)
        with self._lock:
            self.copy_tags(pairs, same_file=True)
            self.replace_in_albums(pairs, same_file=True)
        self.forget(src for src, dst in pairs if self.key(src) != self.key(dst))

    def forget(self, paths: Iterable[str]):
        with self._lock:
            for p in paths:
                k = self.key(p)
                if self._by_key.pop(k, None) is not None:
                    self._db.execute("DELETE FROM photos WHERE key = ?", (k,))
                if self._albums_with(k):
                    self._db.execute("DELETE FROM album_photos WHERE key = ?", (k,))
                    for keys in self._album_keys.values():
                        if k in keys:
                            keys.remove(k)
            self._db.commit()

    def known_keys(self) -> set[str]:
        """Photos with tags or in albums."""
        with self._lock:
            return set(self._by_key).union(*self._album_keys.values())

    def relink(self, existing_paths: Iterable[str]) -> int:
        """Finds the photos with tags or in albums that no longer exist at their path by looking for their
        fingerprint among `existing_paths`. Returns how many were linked again."""
        with self._lock:
            known = self.known_keys()
            self._fingerprint_later([k for (k,) in self._db.execute(
                "SELECT key FROM photos WHERE fp IS NULL UNION SELECT key FROM album_photos WHERE fp IS NULL")
                if k not in self._to_read and os.path.exists(k)])
            # those on a disconnected drive are not missing: their tags stay
            missing = {k for k in known if not os.path.exists(k) and volume_present(k)}
            if not missing:
                return 0
            # several identical files have the same fingerprint: keep a list for each one
            by_fp: dict[str, list[str]] = {}
            for k, fp in self._db.execute("SELECT key, fp FROM photos WHERE fp IS NOT NULL "
                                          "UNION SELECT key, fp FROM album_photos WHERE fp IS NOT NULL"):
                if k in missing:
                    by_fp.setdefault(fp, []).append(k)
            sizes = {fp.split(":", 1)[0] for fp in by_fp}
            moves = []
            for p in existing_paths:
                if self.key(p) in known:
                    continue
                try:
                    if str(os.path.getsize(p)) not in sizes:
                        continue
                except OSError:
                    continue
                olds = by_fp.get(fingerprint(p) or "")
                if olds:
                    old = olds.pop()
                    if old in missing:  # not already found (its tags and its album may have two fingerprints)
                        missing.discard(old)
                        moves.append((old, p))
            if moves:
                self.move_tags(moves)
            return len(moves)

    # --- albums ---------------------------------------------------------------
    # collections of photos with a name and an order. They are here because, like tags, they belong to the
    # photos and must follow them; the files are never moved or copied
    def albums(self) -> list[tuple[int, str]]:
        """(id, name) in alphabetical order."""
        with self._lock:
            return sorted(self._albums.items(), key=lambda a: a[1].casefold())

    def album_keys(self, album: int) -> list[str]:
        """Keys of the photos, in the order of the album."""
        with self._lock:
            return list(self._album_keys.get(album, ()))

    def _albums_with(self, key: str) -> list[int]:
        return [a for a, keys in self._album_keys.items() if key in keys]

    def _album_named(self, name: str) -> int | None:
        return next((a for a, n in self._albums.items() if n.casefold() == name.casefold()), None)

    def create_album(self, name: str) -> int | None:
        """Id of the new album; None if the name is empty or already used."""
        name = clean_name(name)
        with self._lock:
            if not name or self._album_named(name) is not None:
                return None
            album = self._db.execute("INSERT INTO albums(name) VALUES (?)", (name,)).lastrowid
            self._db.commit()
            self._albums[album], self._album_keys[album] = name, []
            return album

    def rename_album(self, album: int, name: str) -> bool:
        """False if the name is empty or belongs to another album."""
        name = clean_name(name)
        with self._lock:
            if not name or album not in self._albums or self._album_named(name) not in (None, album):
                return False
            self._db.execute("UPDATE albums SET name = ? WHERE id = ?", (name, album))
            self._db.commit()
            self._albums[album] = name
            return True

    def delete_album(self, album: int):
        with self._lock:
            self._db.execute("DELETE FROM albums WHERE id = ?", (album,))
            self._db.commit()
            self._albums.pop(album, None)
            self._album_keys.pop(album, None)

    def add_to_album(self, album: int, paths: Iterable[str]) -> int:
        """Adds the photos at the end, in the given order. Returns how many were not there yet."""
        paths = list(paths)
        with self._lock:
            keys = self._album_keys.get(album)
            if keys is None:
                return 0
            now = len(paths) <= _AT_ONCE
            present, before = set(keys), len(keys)
            seq = self._db.execute("SELECT COALESCE(MAX(seq), 0) FROM album_photos WHERE album = ?",
                                   (album,)).fetchone()[0]
            for p in paths:
                k = self.key(p)
                if k not in present:
                    seq += 1
                    self._db.execute("INSERT INTO album_photos VALUES (?, ?, ?, ?)", (album, k, fingerprint(p) if now else None, seq))
                    present.add(k)
                    keys.append(k)
            self._db.commit()
            if not now:
                self._fingerprint_later(keys[before:])
            return len(keys) - before

    def remove_from_album(self, album: int, paths: Iterable[str]):
        with self._lock:
            gone = {self.key(p) for p in paths}
            self._db.executemany("DELETE FROM album_photos WHERE album = ? AND key = ?", [(album, k) for k in gone])
            self._db.commit()
            self._album_keys[album] = [k for k in self._album_keys.get(album, ()) if k not in gone]

    def order_album(self, album: int, paths: Iterable[str]):
        """New order. The photos of the album that are not in `paths` (e.g. on a disconnected drive) go last."""
        with self._lock:
            old = self._album_keys.get(album, [])
            present = set(old)
            first = [k for k in dict.fromkeys(self.key(p) for p in paths) if k in present]
            done = set(first)
            keys = first + [k for k in old if k not in done]
            self._db.executemany("UPDATE album_photos SET seq = ? WHERE album = ? AND key = ?",
                                 [(i, album, k) for i, k in enumerate(keys, 1)])
            self._db.commit()
            self._album_keys[album] = keys

    def replace_in_albums(self, pairs: Iterable[tuple[str, str]], same_file: bool = False):
        """In the albums the second photo of each pair takes the place of the first one."""
        pairs = list(pairs)
        with self._lock:
            now, later = len(pairs) <= _AT_ONCE, []
            for src, dst in pairs:
                a, b = self.key(src), self.key(dst)
                if a == b:
                    continue
                albums = self._albums_with(a)
                fp = fingerprint(dst) if albums and now else None
                if albums and not now and not same_file:
                    later.append(b)
                for album in albums:
                    keys = self._album_keys[album]
                    if b in keys:
                        self._db.execute("DELETE FROM album_photos WHERE album = ? AND key = ?", (album, a))
                        keys.remove(a)
                    else:
                        self._db.execute("UPDATE album_photos SET key = ?, fp = COALESCE(?, fp) "
                                         "WHERE album = ? AND key = ?", (b, fp, album, a))
                        keys[keys.index(a)] = b
            self._db.commit()
            self._fingerprint_later(later)

    # --- undo ---------------------------------------------------------------
    def links(self) -> dict[tuple[str, str], tuple[int, str | None]]:
        """All the (photo, tag) pairs with position and fingerprint: used to tell what an action
        changed and to put it back as it was."""
        with self._lock:
            return {(k, n): (seq, fp) for k, n, seq, fp in self._db.execute(
                "SELECT pt.key, t.name, pt.seq, p.fp FROM photo_tags pt "
                "JOIN tags t ON t.id = pt.tag JOIN photos p ON p.key = pt.key")}

    def restore_links(self, removed: dict[tuple[str, str], tuple[int, str | None]],
                      added: Iterable[tuple[str, str]]):
        """Puts back the `removed` pairs (in their previous position) and removes the `added` ones."""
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
        """Updates the fingerprint of the files modified by the app (e.g. rotated), so they are still
        found if they are moved by hand."""
        with self._lock:
            for p in paths:
                fp = fingerprint(p)
                if fp:
                    self._db.execute("UPDATE photos SET fp = ? WHERE key = ?", (fp, self.key(p)))
                    self._db.execute("UPDATE album_photos SET fp = ? WHERE key = ?", (fp, self.key(p)))
            self._db.commit()

    # --- photos recognized by their content, wherever they are ------------------
    def remember(self, what: str, fingerprints: Iterable[str | None]):
        """`what`: KEPT or IMPORTED."""
        with self._lock:
            self._db.executemany("INSERT OR IGNORE INTO remembered VALUES (?, ?)",
                                 [(what, fp) for fp in fingerprints if fp])
            self._db.commit()

    def remembered(self, what: str) -> set[str]:
        with self._lock:
            return {fp for (fp,) in self._db.execute("SELECT fp FROM remembered WHERE what = ?", (what,))}

    def copy_to(self, path: str):
        """Copy of the database, for the backup."""
        with self._lock:
            copy_db(self._db, path)

    def close(self):
        self._closed = True
        with self._lock:
            self._db.close()
