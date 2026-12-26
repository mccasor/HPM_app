"""Face recognition, entirely local: OpenCV with YuNet (detection) and SFace (128-value
embedding). No data leaves the computer: the models are files bundled with the app and the results
stay in an SQLite database in the app data."""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import threading
from dataclasses import dataclass
from typing import Iterable

import numpy as np

from . import onnx16
from .fsutil import backup_db, copy_db, inside, mark_keys_migrated, needs_key_migration, path_key, volume_present
from .tags import clean_name

EMB_DIM = 128
DETECTOR_FILE = "face_detection_yunet_2023mar.onnx"
RECOGNIZER_FILE = "face_recognition_sface_2021dec.onnx"
RECOGNIZER_SMALL = "face_recognition_sface_2021dec_fp16.onnx"  # in the packaged app (see onnx16.py)

# MEAN similarity (cosine) between the SFace embeddings of a person, tuned on a real library of
# 5300 faces; the threshold recommended by OpenCV (0.363) is for comparing just two faces
THRESHOLDS = {"strict": 0.50, "normal": 0.45, "loose": 0.38}
DEFAULT_THRESHOLD = THRESHOLDS["normal"]
SAME_FACE = 0.6  # same photo analyzed again (e.g. rotated): above this similarity it's the same face

MAX_SIDE = 1280        # photos are scaled down before the analysis
MIN_FACE_PX = 36       # smaller faces (in the background) are ignored
CROP_SIZE = 160


def models_dir() -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    return os.path.join(base, "models")


def models_available(directory: str | None = None) -> bool:
    d = directory or models_dir()
    try:
        import cv2  # noqa: F401
    except Exception:
        return False
    return os.path.exists(os.path.join(d, DETECTOR_FILE)) and any(
        os.path.exists(os.path.join(d, f)) for f in (RECOGNIZER_FILE, RECOGNIZER_SMALL))


def _load_recognizer(cv2, directory: str):
    path = os.path.join(directory, RECOGNIZER_FILE)
    if os.path.exists(path):
        return cv2.FaceRecognizerSF.create(path, "")
    with open(os.path.join(directory, RECOGNIZER_SMALL), "rb") as f:
        model = onnx16.expand(f.read())
    with tempfile.TemporaryDirectory(prefix="hpm-") as tmp:  # OpenCV 4.10 only loads it from a file
        path = os.path.join(tmp, RECOGNIZER_FILE)
        with open(path, "wb") as f:
            f.write(model)
        return cv2.FaceRecognizerSF.create(path, "")


@dataclass
class Detection:
    box: tuple[float, float, float, float]  # x, y, width, height as fractions of the image
    score: float
    emb: np.ndarray                         # 128 normalized float32
    crop: object                            # PIL.Image of the face (or None)


class FaceEngine:
    """Detects the faces in a photo and computes their embeddings. One instance per thread."""

    def __init__(self, directory: str | None = None, score_threshold: float = 0.8):
        import cv2
        d = directory or models_dir()
        self.cv2 = cv2
        self.detector = cv2.FaceDetectorYN.create(os.path.join(d, DETECTOR_FILE), "", (320, 320),
                                                  score_threshold, 0.3, 5000)
        self.recognizer = _load_recognizer(cv2, d)

    def analyze(self, path: str) -> list[Detection]:
        """The faces of a photo; none if the image is corrupted. OSError if the file can't be read."""
        from PIL import Image
        from .media import load_oriented  # also registers HEIC support
        try:
            img = load_oriented(path, "RGB", (MAX_SIDE * 2, MAX_SIDE * 2)).convert("RGB")
            img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
        except Exception:
            with open(path, "rb") as f:  # corrupted image, or drive disconnected?
                while f.read(1 << 20):
                    pass
            return []
        rgb = np.asarray(img)
        bgr = self.cv2.cvtColor(rgb, self.cv2.COLOR_RGB2BGR)
        h, w = bgr.shape[:2]
        self.detector.setInputSize((w, h))
        _, found = self.detector.detect(bgr)
        out = []
        for row in (found if found is not None else []):
            x, y, fw, fh = (float(v) for v in row[:4])
            if min(fw, fh) < MIN_FACE_PX:
                continue
            emb = self.recognizer.feature(self.recognizer.alignCrop(bgr, row)).flatten().astype(np.float32)
            emb /= max(1e-6, float(np.linalg.norm(emb)))
            m = max(fw, fh) * 0.35  # a little margin around the face
            box = (max(0, x - m), max(0, y - m), min(w, x + fw + m), min(h, y + fh + m))
            crop = img.crop(tuple(int(v) for v in box))
            crop.thumbnail((CROP_SIZE, CROP_SIZE), Image.LANCZOS)
            out.append(Detection((x / w, y / h, fw / w, fh / h), float(row[-1]), emb, crop))
        return out


@dataclass
class Face:
    id: int
    key: str
    box: tuple[float, float, float, float]
    person: int | None
    ignored: bool


@dataclass
class Person:
    id: int
    name: str
    label: str
    faces: int
    photos: int
    cover: int | None  # id of the cover face


def similarity_groups(embs: np.ndarray, threshold: float, ids=None, photos=None) -> list[list[int]]:
    """Groups of indices of `embs` with average linkage: two groups are joined only if the MEAN
    similarity between all their faces is >= `threshold`. (Linking faces in a chain, A~B~C, with
    thousands of faces merges almost everyone into a single group.) If `photos` gives the photo of
    each face, two faces of the same photo never end up together: they are different people.

    Each group is in ascending order; groups go from the largest, ties by first item (by id, if `ids`
    is given). Nearest-neighbor chain algorithm: embeddings are normalized, so the mean similarity
    between two groups is the product of their means and the matrix of all pairs isn't needed."""
    n = len(embs)
    if n == 0:
        return []
    never = -9.0
    sums = np.array(embs, np.float32)
    mean = sums.copy()
    active = np.ones(n, bool)              # groups not yet absorbed by another
    final = np.zeros(n, bool)              # groups with no neighbors left above the threshold
    group_of = np.arange(n)
    members = [[i] for i in range(n)]
    in_photo: dict = {}
    for i, p in enumerate(photos if photos is not None else ()):
        in_photo.setdefault(p, []).append(i)

    chain: list[int] = []
    seed = 0
    while True:
        if not chain:
            while seed < n and (final[seed] or not active[seed]):
                seed += 1
            if seed == n:
                break
            chain = [seed]
        a = chain[-1]
        prev = chain[-2] if len(chain) > 1 else None
        sims = mean @ mean[a]
        sims[~active] = never
        sims[a] = never
        if in_photo:
            sims[group_of[[j for i in members[a] for j in in_photo[photos[i]]]]] = never
        b = int(sims.argmax())
        if prev is not None and sims[prev] >= sims[b] - 1e-6:  # on a tie go back: no cycles
            b = prev
        if sims[b] < threshold:
            final[a] = True
            chain = []
        elif b != prev:
            chain.append(b)
        else:  # mutual neighbors: join them
            del chain[-2:]
            keep, gone = min(a, b), max(a, b)
            group_of[members[gone]] = keep
            members[keep] += members[gone]
            sums[keep] += sums[gone]
            mean[keep] = sums[keep] / len(members[keep])
            active[gone] = False
            seed = min(seed, keep)
    groups = [sorted(members[i]) for i in np.flatnonzero(active)]
    first = (lambda g: ids[g[0]]) if ids is not None else (lambda g: g[0])
    return sorted(groups, key=lambda g: (-len(g), first(g)))


class FaceStore:
    def __init__(self, db_path: str, crops_dir: str):
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        os.makedirs(crops_dir, exist_ok=True)
        self.crops_dir = crops_dir
        self._lock = threading.RLock()
        self.files_version = 0  # changes when saved faces disappear or move to another photo
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.executescript("""
            PRAGMA foreign_keys = ON;
            CREATE TABLE IF NOT EXISTS persons (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, label TEXT NOT NULL UNIQUE COLLATE NOCASE,
                cover INTEGER);
            CREATE TABLE IF NOT EXISTS faces (
                id INTEGER PRIMARY KEY, key TEXT NOT NULL, x REAL, y REAL, w REAL, h REAL, score REAL,
                emb BLOB NOT NULL, person INTEGER REFERENCES persons(id) ON DELETE SET NULL,
                ignored INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS faces_key ON faces(key);
            CREATE INDEX IF NOT EXISTS faces_person ON faces(person);
            CREATE TABLE IF NOT EXISTS scanned (key TEXT PRIMARY KEY, mtime REAL, size INTEGER);
        """)
        self._db.commit()
        self._migrate_keys(db_path)

    def _migrate_keys(self, db_path: str):
        """Keys saved by previous versions (without NFC/case folding): they are rewritten."""
        if not needs_key_migration(self._db):
            return
        keys = {k for (k,) in self._db.execute("SELECT key FROM faces UNION SELECT key FROM scanned")}
        changes = [(k, self.key(k)) for k in keys if self.key(k) != k]
        if changes:
            backup_db(self._db, db_path)
            for old, new in changes:
                self._db.execute("UPDATE faces SET key = ? WHERE key = ?", (new, old))
                self._db.execute("UPDATE OR REPLACE scanned SET key = ? WHERE key = ?", (new, old))
        mark_keys_migrated(self._db)

    @staticmethod
    def key(path: str) -> str:
        return path_key(path)

    def crop_path(self, face_id: int) -> str:
        return os.path.join(self.crops_dir, f"{face_id}.jpg")

    # --- analysis --------------------------------------------------------------
    def is_scanned(self, path: str, mtime: float, size: int) -> bool:
        with self._lock:
            row = self._db.execute("SELECT mtime, size FROM scanned WHERE key = ?", (self.key(path),)).fetchone()
        return row is not None and row[0] == mtime and row[1] == size

    def add_detections(self, path: str, mtime: float, size: int, detections: list[Detection]) -> list[int]:
        """Saves the faces found (replacing a previous analysis of the same photo: faces that were
        already there keep their person, or stay ignored)."""
        k = self.key(path)
        with self._lock:
            _, _, old_embs = self._embeddings("key = ? ORDER BY id", (k,))
            old_rows = self._db.execute("SELECT id, person, ignored FROM faces WHERE key = ? ORDER BY id",
                                        (k,)).fetchall()
            old = [r[0] for r in old_rows]
            self._db.execute("DELETE FROM faces WHERE key = ?", (k,))
            if old:
                self.files_version += 1
            ids = []
            for d in detections:
                cur = self._db.execute(
                    "INSERT INTO faces(key, x, y, w, h, score, emb) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (k, *d.box, d.score, np.asarray(d.emb, np.float32).tobytes()))
                ids.append(cur.lastrowid)
            if old and ids:
                sims = old_embs @ np.stack([np.asarray(d.emb, np.float32) for d in detections]).T
                while sims.max() >= SAME_FACE:
                    i, j = np.unravel_index(int(sims.argmax()), sims.shape)
                    sims[i, :] = sims[:, j] = -1
                    fid, person, ignored = old_rows[i]
                    self._db.execute("UPDATE faces SET person = ?, ignored = ? WHERE id = ?",
                                     (person, ignored, ids[j]))
                    self._db.execute("UPDATE persons SET cover = ? WHERE id = ? AND cover = ?",
                                     (ids[j], person, fid))
            self._db.execute("INSERT OR REPLACE INTO scanned VALUES (?, ?, ?)", (k, mtime, size))
            self._db.commit()
        for fid in old:
            self._remove_crop(fid)
        for fid, d in zip(ids, detections):
            if d.crop is not None:
                try:
                    d.crop.save(self.crop_path(fid), "JPEG", quality=88)
                except Exception:
                    pass
        return ids

    def _remove_crop(self, fid: int):
        try:
            os.remove(self.crop_path(fid))
        except OSError:
            pass

    def _embeddings(self, where: str, args=()) -> tuple[list[int], list[int | None], np.ndarray]:
        with self._lock:
            rows = self._db.execute(f"SELECT id, person, emb FROM faces WHERE {where}", args).fetchall()
        if not rows:
            return [], [], np.zeros((0, EMB_DIM), np.float32)
        return ([r[0] for r in rows], [r[1] for r in rows],
                np.stack([np.frombuffer(r[2], np.float32) for r in rows]))

    def auto_assign(self, face_ids: list[int], threshold: float) -> list[tuple[int, int]]:
        """Links the given faces to the most similar known person (if above the threshold). What counts
        is the mean similarity with the most similar half of their faces: a single wrong or blurry face
        isn't enough to attract others, but someone who looks different at times (age, glasses) is
        still recognized. Each person appears only once in a photo: the highest similarities go first."""
        if not face_ids:
            return []
        _, known_person, known = self._embeddings("person IS NOT NULL")
        if not known_person:
            return []
        marks = ",".join("?" * len(face_ids))
        ids, _, embs = self._embeddings(f"id IN ({marks}) AND person IS NULL AND ignored = 0", face_ids)
        if not ids:
            return []
        with self._lock:
            key_of = dict(self._db.execute(f"SELECT id, key FROM faces WHERE id IN ({marks})", face_ids))
            taken = set(self._db.execute(
                "SELECT DISTINCT key, person FROM faces WHERE person IS NOT NULL AND key IN "
                f"(SELECT key FROM faces WHERE id IN ({marks}))", face_ids))
        sims = embs @ known.T
        owner = np.asarray(known_person)
        candidates = []
        for pid in np.unique(owner).tolist():
            s = np.sort(sims[:, owner == pid], axis=1)
            score = s[:, -((s.shape[1] + 1) // 2):].mean(axis=1)
            candidates += [(-float(score[i]), i, pid) for i in np.flatnonzero(score >= threshold).tolist()]
        found: dict[int, int] = {}
        for _, i, pid in sorted(candidates):
            spot = (key_of[ids[i]], pid)
            if i not in found and spot not in taken:
                found[i] = pid
                taken.add(spot)
        out = [(ids[i], found[i]) for i in sorted(found)]
        with self._lock:
            self._db.executemany("UPDATE faces SET person = ? WHERE id = ?", [(p, f) for f, p in out])
            self._db.commit()
        return out

    def unknown_signature(self) -> tuple[int, int, int, int]:
        """Cheap signature of the set of faces to identify (count, highest id, two sums of the ids): it
        changes when a face enters or leaves “To identify”, so the People page recomputes the groups
        only when needed."""
        with self._lock:
            row = self._db.execute(
                "SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(SUM(id), 0), "
                "COALESCE(SUM((id * 2654435761) % 4294967291), 0) "
                "FROM faces WHERE person IS NULL AND ignored = 0").fetchone()
        return tuple(row)

    def unknown_groups(self, threshold: float) -> list[list[int]]:
        """Faces with no name (and not ignored) grouped by similarity, from the largest group."""
        with self._lock:
            ids, _, embs = self._embeddings("person IS NULL AND ignored = 0")
            key_of = dict(self._db.execute("SELECT id, key FROM faces WHERE person IS NULL AND ignored = 0"))
        photos = [key_of[i] for i in ids]
        return [[ids[i] for i in g] for g in similarity_groups(embs, threshold, ids, photos)]

    # --- people ----------------------------------------------------------------
    def _person(self, row) -> Person:
        pid, name, label, cover = row
        faces_n, photos_n, first = self._db.execute(
            "SELECT COUNT(*), COUNT(DISTINCT key), MIN(id) FROM faces WHERE person = ?", (pid,)).fetchone()
        if cover is None or not self._db.execute("SELECT 1 FROM faces WHERE id = ? AND person = ?",
                                                 (cover, pid)).fetchone():
            cover = first
        return Person(pid, name, label, faces_n, photos_n, cover)

    def persons(self) -> list[Person]:
        with self._lock:
            rows = self._db.execute("SELECT id, name, label, cover FROM persons").fetchall()
            out = [self._person(r) for r in rows]
        return sorted(out, key=lambda p: (-p.photos, p.label.casefold()))

    def person(self, pid: int) -> Person | None:
        with self._lock:
            row = self._db.execute("SELECT id, name, label, cover FROM persons WHERE id = ?", (pid,)).fetchone()
            return self._person(row) if row else None

    def person_by_label(self, label: str) -> Person | None:
        label = clean_name(label).casefold()
        return next((p for p in self.persons() if p.label.casefold() == label), None)

    def persons_named(self, name: str) -> list[Person]:
        name = clean_name(name).casefold()
        return [p for p in self.persons() if p.name.casefold() == name]

    def next_label(self, name: str, reserved: Iterable[str] = (), of: int | None = None) -> str:
        """`name` if free, otherwise name_1, name_2, ... (the first free number). `reserved` are names
        already used by ordinary tags: a person never takes the name of a tag. `of`: the person being renamed."""
        name = clean_name(name)
        with self._lock:
            taken = {label.casefold() for pid, label in self._db.execute("SELECT id, label FROM persons") if pid != of}
        taken |= {r.casefold() for r in reserved}
        if name.casefold() not in taken:
            return name
        n = 1
        while f"{name}_{n}".casefold() in taken:
            n += 1
        return f"{name}_{n}"

    def create_person(self, name: str, reserved: Iterable[str] = ()) -> Person:
        name = clean_name(name)
        with self._lock:
            label = self.next_label(name, reserved)
            cur = self._db.execute("INSERT INTO persons(name, label) VALUES (?, ?)", (name, label))
            self._db.commit()
            return self.person(cur.lastrowid)

    def set_cover(self, pid: int, face_id: int):
        with self._lock:
            self._db.execute("UPDATE persons SET cover = ? WHERE id = ?", (face_id, pid))
            self._db.commit()

    def rename_person(self, pid: int, new_name: str, reserved: Iterable[str] = ()) -> tuple[str, str]:
        """Renames; returns (old label, new label)."""
        new_name = clean_name(new_name)
        with self._lock:
            old = self.person(pid)
            if old is None:  # already deleted (e.g. from another window): nothing to do
                return "", ""
            label = self.next_label(new_name, reserved, of=pid)
            self._db.execute("UPDATE persons SET name = ?, label = ? WHERE id = ?", (new_name, label, pid))
            self._db.commit()
            return old.label, label

    def merge_persons(self, src: int, dst: int):
        if src == dst:
            return
        with self._lock:
            self._db.execute("UPDATE faces SET person = ? WHERE person = ?", (dst, src))
            self._db.execute("DELETE FROM persons WHERE id = ?", (src,))
            self._db.commit()

    def delete_person(self, pid: int) -> str:
        """Deletes the person: their faces go back to be identified. Returns the label."""
        with self._lock:
            p = self.person(pid)
            if p is None:
                return ""
            label = p.label
            self._db.execute("DELETE FROM persons WHERE id = ?", (pid,))
            self._db.commit()
            return label

    # --- faces -----------------------------------------------------------------
    def face(self, fid: int) -> Face | None:
        with self._lock:
            r = self._db.execute("SELECT id, key, x, y, w, h, person, ignored FROM faces WHERE id = ?",
                                 (fid,)).fetchone()
        return Face(r[0], r[1], (r[2], r[3], r[4], r[5]), r[6], bool(r[7])) if r else None

    def faces_of(self, pid: int) -> list[Face]:
        with self._lock:
            rows = self._db.execute("SELECT id FROM faces WHERE person = ? ORDER BY id DESC", (pid,)).fetchall()
        return [self.face(r[0]) for r in rows]

    def keys_of(self, face_ids) -> set[str]:
        return {f.key for f in map(self.face, face_ids) if f}

    def assign(self, face_ids: list[int], pid: int) -> set[str]:
        """Links the faces to the person; returns the photos (keys) to tag."""
        with self._lock:
            self._db.executemany("UPDATE faces SET person = ?, ignored = 0 WHERE id = ?",
                                 [(pid, f) for f in face_ids])
            self._db.commit()
        return self.keys_of(face_ids)

    def _labels_lost(self, faces_before: list[Face]) -> set[tuple[str, str]]:
        """(photo, label) pairs that no longer have any face of that person."""
        out = set()
        for f in faces_before:
            if f.person is None:
                continue
            with self._lock:
                still = self._db.execute("SELECT 1 FROM faces WHERE key = ? AND person = ?",
                                         (f.key, f.person)).fetchone()
                label = self._db.execute("SELECT label FROM persons WHERE id = ?", (f.person,)).fetchone()
            if not still and label:
                out.add((f.key, label[0]))
        return out

    def unassign(self, face_ids: list[int]) -> set[tuple[str, str]]:
        """Takes the faces away from their person (back to be identified)."""
        before = [f for f in map(self.face, face_ids) if f]
        with self._lock:
            self._db.executemany("UPDATE faces SET person = NULL WHERE id = ?", [(f,) for f in face_ids])
            self._db.commit()
        return self._labels_lost(before)

    def ignore(self, face_ids: list[int]) -> set[tuple[str, str]]:
        """The face will no longer be suggested or linked."""
        before = [f for f in map(self.face, face_ids) if f]
        with self._lock:
            self._db.executemany("UPDATE faces SET person = NULL, ignored = 1 WHERE id = ?",
                                 [(f,) for f in face_ids])
            self._db.commit()
        return self._labels_lost(before)

    # --- undo ------------------------------------------------------------------
    def lock(self):
        """To be used with `with`: while it is held, a running analysis doesn't change the faces."""
        return self._lock

    def snapshot(self) -> tuple[dict[int, tuple], dict[int, tuple]]:
        """({person: (name, label, cover)}, {face: (person, ignored)})."""
        with self._lock:
            persons = {r[0]: r[1:] for r in self._db.execute("SELECT id, name, label, cover FROM persons")}
            faces = {r[0]: r[1:] for r in self._db.execute("SELECT id, person, ignored FROM faces")}
        return persons, faces

    def restore(self, persons: dict[int, tuple | None], faces: dict[int, tuple[tuple, tuple]]):
        """Undoes a change. `persons`: how each changed person was (None = didn't exist); `faces`:
        {face: (how it was, how the action left it)}, and those changed again afterwards stay as they are."""
        with self._lock:
            for pid, row in persons.items():
                if row is not None:
                    self._db.execute("INSERT INTO persons(id, name, label, cover) VALUES (?, ?, ?, ?) "
                                     "ON CONFLICT(id) DO UPDATE SET name = excluded.name, "
                                     "label = excluded.label, cover = excluded.cover", (pid, *row))
            self._db.executemany("UPDATE faces SET person = ?, ignored = ? "
                                 "WHERE id = ? AND person IS ? AND ignored = ?",
                                 [(*old, fid, *new) for fid, (old, new) in faces.items()])
            self._db.executemany("DELETE FROM persons WHERE id = ?",
                                 [(pid,) for pid, row in persons.items() if row is None])
            self._db.commit()

    def labels_of_key(self, path: str) -> list[str]:
        with self._lock:
            rows = self._db.execute("SELECT DISTINCT p.label FROM faces f JOIN persons p ON p.id = f.person "
                                    "WHERE f.key = ?", (self.key(path),)).fetchall()
        return [r[0] for r in rows]

    # --- moved files and deletion ----------------------------------------------
    def move_keys(self, pairs):
        with self._lock:
            for src, dst in pairs:
                a, b = self.key(src), self.key(dst)
                if a == b:
                    continue
                self.files_version += 1
                # another file was at the new path (replaced): its faces are no longer valid
                if self._db.execute("SELECT 1 FROM faces WHERE key = ? LIMIT 1", (a,)).fetchone():
                    for (fid,) in self._db.execute("SELECT id FROM faces WHERE key = ?", (b,)).fetchall():
                        self._remove_crop(fid)
                    self._db.execute("DELETE FROM faces WHERE key = ?", (b,))
                self._db.execute("UPDATE faces SET key = ? WHERE key = ?", (b, a))
                self._db.execute("UPDATE OR REPLACE scanned SET key = ? WHERE key = ?", (b, a))
            self._db.commit()

    def copy_keys(self, pairs):
        """Copied files: the copy has the same faces (and the same people) as the original."""
        import shutil
        with self._lock:
            for src, dst in pairs:
                a, b = self.key(src), self.key(dst)
                if a == b or self._db.execute("SELECT 1 FROM scanned WHERE key = ?", (b,)).fetchone():
                    continue
                row = self._db.execute("SELECT mtime, size FROM scanned WHERE key = ?", (a,)).fetchone()
                if not row:
                    continue
                self.files_version += 1
                try:
                    st = os.stat(dst)
                    row = (st.st_mtime, st.st_size)
                except OSError:
                    pass
                for fid, x, y, w, h, score, emb, person, ignored in self._db.execute(
                        "SELECT id, x, y, w, h, score, emb, person, ignored FROM faces WHERE key = ?",
                        (a,)).fetchall():
                    cur = self._db.execute("INSERT INTO faces(key, x, y, w, h, score, emb, person, ignored) "
                                           "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                           (b, x, y, w, h, score, emb, person, ignored))
                    try:
                        shutil.copyfile(self.crop_path(fid), self.crop_path(cur.lastrowid))
                    except OSError:
                        pass
                self._db.execute("INSERT OR REPLACE INTO scanned VALUES (?, ?, ?)", (b, *row))
            self._db.commit()

    def known_keys(self) -> set[str]:
        """Photos with faces."""
        with self._lock:
            return {k for (k,) in self._db.execute("SELECT DISTINCT key FROM faces")}

    def redated(self, paths):
        """Only the date of these files has changed: they don't need to be analyzed again."""
        with self._lock:
            for p in paths:
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                self._db.execute("UPDATE scanned SET mtime = ? WHERE key = ? AND size = ?",
                                 (st.st_mtime, self.key(p), st.st_size))
            self._db.commit()

    def not_scanned(self, paths) -> list[str]:
        """The photos (not videos) still to analyze, or modified after the analysis."""
        from .media import is_image
        out = []
        for p in paths:
            try:
                st = os.stat(p)
            except OSError:
                continue
            if is_image(p) and not self.is_scanned(p, st.st_mtime, st.st_size):
                out.append(p)
        return out

    def relink(self, existing_paths: Iterable[str]) -> int:
        """Analyzed photos that are no longer in place: if `existing_paths` has the same file (moved or
        renamed outside the app, which doesn't change its date and size) the faces follow it. When in
        doubt nothing is touched. Returns how many photos were linked again."""
        from .tags import fingerprint
        with self._lock:
            rows = self._db.execute("SELECT key, mtime, size FROM scanned").fetchall()
        known = {k for k, _, _ in rows}
        missing: dict[tuple, list[str]] = {}
        for k, mtime, size in rows:
            if not os.path.exists(k) and volume_present(k):
                missing.setdefault((mtime, size), []).append(k)
        if not missing:
            return 0
        found: dict[tuple, list[str]] = {}
        for p in existing_paths:
            if self.key(p) not in known:
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                if (st.st_mtime, st.st_size) in missing:
                    found.setdefault((st.st_mtime, st.st_size), []).append(p)
        pairs = []
        for sig, new in found.items():
            old = missing[sig]
            # several candidates are fine only if they are identical copies
            if len(new) > 1 and (len({fingerprint(p) for p in new}) > 1 or fingerprint(new[0]) is None):
                continue
            if len(old) == 1 or len(old) == len(new):
                pairs += zip(old, new)
        self.move_keys(pairs)
        return len(pairs)

    def missing_photos(self, root: str, unreadable: Iterable[str] = ()) -> list[str]:
        """Analyzed photos under `root` that no longer exist. Only those: a folder that couldn't be read
        (`unreadable`), or another library, says nothing."""
        unreadable = list(unreadable)
        with self._lock:
            keys = [k for (k,) in self._db.execute("SELECT key FROM scanned ORDER BY key")]
        return [k for k in keys if inside(k, root) and not os.path.exists(k)
                and not any(inside(k, d) for d in unreadable)]

    def scanned_among(self, paths) -> list[str]:
        with self._lock:
            return [p for p in paths if self._db.execute("SELECT 1 FROM scanned WHERE key = ?",
                                                         (self.key(p),)).fetchone()]

    def count_faces(self, paths) -> tuple[int, int]:
        """(faces in the given photos, how many have a name)."""
        total = named = 0
        with self._lock:
            for p in paths:
                n, m = self._db.execute("SELECT COUNT(*), COUNT(person) FROM faces WHERE key = ?",
                                        (self.key(p),)).fetchone()
                total, named = total + n, named + m
        return total, named

    def forget(self, paths):
        with self._lock:
            for p in paths:
                self.files_version += 1
                k = self.key(p)
                ids = [r[0] for r in self._db.execute("SELECT id FROM faces WHERE key = ?", (k,))]
                self._db.execute("DELETE FROM faces WHERE key = ?", (k,))
                self._db.execute("DELETE FROM scanned WHERE key = ?", (k,))
                for fid in ids:
                    self._remove_crop(fid)
            self._db.commit()

    def clear_all(self) -> list[str]:
        """Deletes all face data (embeddings, crops, people). Returns the people's labels, so they can
        be removed from the photos too."""
        with self._lock:
            self.files_version += 1
            labels = [r[0] for r in self._db.execute("SELECT label FROM persons ORDER BY label")]
            self._db.executescript("DELETE FROM faces; DELETE FROM persons; DELETE FROM scanned; VACUUM;")
            self._db.commit()
        for name in os.listdir(self.crops_dir):
            if name.endswith(".jpg"):
                try:
                    os.remove(os.path.join(self.crops_dir, name))
                except OSError:
                    pass
        return labels

    def stats(self) -> tuple[int, int, int]:
        """(analyzed photos, faces, faces to identify)."""
        with self._lock:
            scanned = self._db.execute("SELECT COUNT(*) FROM scanned").fetchone()[0]
            total = self._db.execute("SELECT COUNT(*) FROM faces").fetchone()[0]
            unknown = self._db.execute("SELECT COUNT(*) FROM faces WHERE person IS NULL AND ignored = 0"
                                       ).fetchone()[0]
        return scanned, total, unknown

    def copy_to(self, path: str):
        """Copy of the database, for the backup."""
        with self._lock:
            copy_db(self._db, path)

    def close(self):
        with self._lock:
            self._db.close()


def analyze_paths(engine: FaceEngine, store: FaceStore, paths, threshold: float | None,
                  progress=None, cancelled=None) -> list[tuple[str, int]]:
    """Analyzes the photos not analyzed yet (or modified) and links the known faces; with `threshold`
    None it links nothing and the new faces stay to be identified.
    Returns [(photo key, person id)] for the faces recognized automatically."""
    from .media import is_image
    paths = [p for p in paths if is_image(p)]
    todo = []
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            continue
        if not store.is_scanned(p, st.st_mtime, st.st_size):
            todo.append((p, st.st_mtime, st.st_size))
    matched = []
    for i, (p, mtime, size) in enumerate(todo):
        if cancelled and cancelled():
            break
        # a photo that can't be read (drive disconnected) or that was moved or modified in the meantime is not
        # recorded: it would result without faces, and those with a name would be lost
        try:
            found = engine.analyze(p)
            st = os.stat(p)
            readable = (st.st_mtime, st.st_size) == (mtime, size)
        except OSError:
            readable = False
        if readable:
            ids = store.add_detections(p, mtime, size, found)
            for fid, pid in store.auto_assign(ids, threshold) if threshold is not None else ():
                matched.append((store.key(p), pid))
        if progress:
            progress(i + 1, len(todo))
    return matched
