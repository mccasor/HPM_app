"""Riconoscimento dei volti, tutto in locale: OpenCV con YuNet (rilevamento) e SFace
(impronta a 128 valori). Nessun dato lascia il computer: i modelli sono file inclusi
nell'app e i risultati restano in un database SQLite nei dati dell'app."""
from __future__ import annotations

import os
import sqlite3
import sys
import threading
from dataclasses import dataclass
from typing import Iterable

import numpy as np

from .fsutil import backup_db, mark_keys_migrated, needs_key_migration, path_key
from .tags import clean_name

EMB_DIM = 128
DETECTOR_FILE = "face_detection_yunet_2023mar.onnx"
RECOGNIZER_FILE = "face_recognition_sface_2021dec.onnx"

# somiglianza del coseno tra impronte SFace (la soglia consigliata da OpenCV è 0,363)
THRESHOLDS = {"Rigorosa": 0.45, "Normale": 0.38, "Permissiva": 0.32}
DEFAULT_THRESHOLD = THRESHOLDS["Normale"]

MAX_SIDE = 1280        # le foto vengono ridotte prima dell'analisi
MIN_FACE_PX = 36       # volti più piccoli (sullo sfondo) vengono ignorati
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
    return all(os.path.exists(os.path.join(d, f)) for f in (DETECTOR_FILE, RECOGNIZER_FILE))


@dataclass
class Detection:
    box: tuple[float, float, float, float]  # x, y, larghezza, altezza in frazioni dell'immagine
    score: float
    emb: np.ndarray                         # 128 float32 normalizzati
    crop: object                            # PIL.Image del volto (o None)


class FaceEngine:
    """Rileva i volti in una foto e ne calcola l'impronta. Un'istanza per thread."""

    def __init__(self, directory: str | None = None, score_threshold: float = 0.8):
        import cv2
        d = directory or models_dir()
        self.cv2 = cv2
        self.detector = cv2.FaceDetectorYN.create(os.path.join(d, DETECTOR_FILE), "", (320, 320),
                                                  score_threshold, 0.3, 5000)
        self.recognizer = cv2.FaceRecognizerSF.create(os.path.join(d, RECOGNIZER_FILE), "")

    def analyze(self, path: str) -> list[Detection]:
        from PIL import Image
        from .media import load_oriented  # registra anche il supporto HEIC
        try:
            img = load_oriented(path, "RGB", (MAX_SIDE * 2, MAX_SIDE * 2)).convert("RGB")
            img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
        except Exception:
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
            m = max(fw, fh) * 0.35  # un po' di margine attorno al volto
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
    cover: int | None  # id del volto di copertina


def similarity_groups(embs: np.ndarray, threshold: float, ids=None, block: int = 1024) -> list[list[int]]:
    """Gruppi di indici di `embs` collegati da somiglianza (prodotto scalare) >= `threshold`,
    anche indirettamente. Ogni gruppo è in ordine crescente; i gruppi vanno dal più grande, a
    parità per primo elemento (per id, se `ids` è dato). Stesso risultato di un UnionFind sulle
    coppie, ma tutto con numpy: le coppie si confrontano a blocchi (memoria limitata) e le unioni
    si fanno per ogni blocco con «aggancio al minimo» + compressione dei puntatori."""
    n = len(embs)
    if n == 0:
        return []
    root = np.arange(n, dtype=np.int64)  # ogni elemento punta a un rappresentante (sempre più piccolo)
    for start in range(0, n, block):
        sims = embs[start:start + block] @ embs[start:].T
        rows, cols = np.nonzero(sims >= threshold)
        a = rows.astype(np.int64) + start
        b = cols.astype(np.int64) + start
        keep = b > a  # solo il triangolo superiore: la diagonale e i simmetrici non aggiungono nulla
        a, b = a[keep], b[keep]
        while a.size:
            ra, rb = root[a], root[b]
            diff = ra != rb
            if not diff.any():
                break
            a, b, ra, rb = a[diff], b[diff], ra[diff], rb[diff]
            lo = np.minimum(ra, rb)
            np.minimum.at(root, ra, lo)  # il rappresentante più grande si aggancia al più piccolo
            np.minimum.at(root, rb, lo)
            while True:  # compressione: ognuno punta direttamente al proprio rappresentante
                nxt = root[root]
                if np.array_equal(nxt, root):
                    break
                root = nxt
    # il rappresentante è il primo (più piccolo) indice del gruppo
    order = np.argsort(root, kind="stable")
    cuts = np.flatnonzero(np.diff(root[order])) + 1
    groups = [g.tolist() for g in np.split(order, cuts)]
    first = (lambda g: ids[g[0]]) if ids is not None else (lambda g: g[0])
    return sorted(groups, key=lambda g: (-len(g), first(g)))


class FaceStore:
    def __init__(self, db_path: str, crops_dir: str):
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        os.makedirs(crops_dir, exist_ok=True)
        self.crops_dir = crops_dir
        self._lock = threading.RLock()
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
        """Chiavi salvate dalle versioni precedenti (senza NFC/maiuscole): vengono riscritte."""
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

    # --- analisi --------------------------------------------------------------
    def is_scanned(self, path: str, mtime: float, size: int) -> bool:
        with self._lock:
            row = self._db.execute("SELECT mtime, size FROM scanned WHERE key = ?", (self.key(path),)).fetchone()
        return row is not None and row[0] == mtime and row[1] == size

    def add_detections(self, path: str, mtime: float, size: int, detections: list[Detection]) -> list[int]:
        """Salva i volti trovati (sostituendo un'analisi precedente della stessa foto)."""
        k = self.key(path)
        with self._lock:
            old = [r[0] for r in self._db.execute("SELECT id FROM faces WHERE key = ?", (k,))]
            self._db.execute("DELETE FROM faces WHERE key = ?", (k,))
            ids = []
            for d in detections:
                cur = self._db.execute(
                    "INSERT INTO faces(key, x, y, w, h, score, emb) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (k, *d.box, d.score, np.asarray(d.emb, np.float32).tobytes()))
                ids.append(cur.lastrowid)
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
        """Associa i volti indicati alla persona nota più somigliante (se sopra soglia)."""
        if not face_ids:
            return []
        known_ids, known_person, known = self._embeddings("person IS NOT NULL")
        if not known_ids:
            return []
        marks = ",".join("?" * len(face_ids))
        ids, _, embs = self._embeddings(f"id IN ({marks}) AND person IS NULL AND ignored = 0", face_ids)
        if not ids:
            return []
        sims = embs @ known.T
        out = []
        for i, fid in enumerate(ids):
            j = int(np.argmax(sims[i]))
            if sims[i, j] >= threshold:
                out.append((fid, known_person[j]))
        with self._lock:
            self._db.executemany("UPDATE faces SET person = ? WHERE id = ?", [(p, f) for f, p in out])
            self._db.commit()
        return out

    def unknown_signature(self) -> tuple[int, int, int, int]:
        """Impronta economica dell'insieme dei volti da identificare (numero, id massimo, due somme
        degli id): cambia quando un volto entra o esce da «Da identificare», così la pagina Persone
        ricalcola i gruppi solo quando serve."""
        with self._lock:
            row = self._db.execute(
                "SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(SUM(id), 0), "
                "COALESCE(SUM((id * 2654435761) % 4294967291), 0) "
                "FROM faces WHERE person IS NULL AND ignored = 0").fetchone()
        return tuple(row)

    def unknown_groups(self, threshold: float) -> list[list[int]]:
        """Volti senza nome (e non ignorati) raggruppati per somiglianza, dal gruppo più grande."""
        ids, _, embs = self._embeddings("person IS NULL AND ignored = 0")
        return [[ids[i] for i in g] for g in similarity_groups(embs, threshold, ids)]

    # --- persone --------------------------------------------------------------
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

    def next_label(self, name: str, reserved: Iterable[str] = ()) -> str:
        """`name` se libero, altrimenti name_1, name_2, ... (il primo numero libero). `reserved` sono
        nomi già usati da etichette normali: una persona non prende mai il nome di un'etichetta."""
        name = clean_name(name)
        with self._lock:
            taken = {r[0].casefold() for r in self._db.execute("SELECT label FROM persons")}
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
        """Rinomina; restituisce (etichetta vecchia, etichetta nuova)."""
        new_name = clean_name(new_name)
        with self._lock:
            old = self.person(pid)
            if old is None:  # già eliminata (es. da un'altra finestra): niente da fare
                return "", ""
            label = old.label if old.label.casefold() == new_name.casefold() else \
                self.next_label(new_name, reserved)
            self._db.execute("UPDATE persons SET name = ?, label = ? WHERE id = ?", (new_name, label, pid))
            self._db.commit()
            return old.label, label

    def merge_persons(self, src: int, dst: int):
        with self._lock:
            self._db.execute("UPDATE faces SET person = ? WHERE person = ?", (dst, src))
            self._db.execute("DELETE FROM persons WHERE id = ?", (src,))
            self._db.commit()

    def delete_person(self, pid: int) -> str:
        """Elimina la persona: i suoi volti tornano da identificare. Restituisce l'etichetta."""
        with self._lock:
            p = self.person(pid)
            if p is None:
                return ""
            label = p.label
            self._db.execute("DELETE FROM persons WHERE id = ?", (pid,))
            self._db.commit()
            return label

    # --- volti ----------------------------------------------------------------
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
        """Associa i volti alla persona; restituisce le foto (chiavi) da etichettare."""
        with self._lock:
            self._db.executemany("UPDATE faces SET person = ?, ignored = 0 WHERE id = ?",
                                 [(pid, f) for f in face_ids])
            self._db.commit()
        return self.keys_of(face_ids)

    def _labels_lost(self, faces_before: list[Face]) -> set[tuple[str, str]]:
        """(foto, etichetta) che non hanno più nessun volto di quella persona."""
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
        """Toglie i volti dalla loro persona (tornano da identificare)."""
        before = [f for f in map(self.face, face_ids) if f]
        with self._lock:
            self._db.executemany("UPDATE faces SET person = NULL WHERE id = ?", [(f,) for f in face_ids])
            self._db.commit()
        return self._labels_lost(before)

    def ignore(self, face_ids: list[int]) -> set[tuple[str, str]]:
        """Il volto non verrà più proposto né associato."""
        before = [f for f in map(self.face, face_ids) if f]
        with self._lock:
            self._db.executemany("UPDATE faces SET person = NULL, ignored = 1 WHERE id = ?",
                                 [(f,) for f in face_ids])
            self._db.commit()
        return self._labels_lost(before)

    def labels_of_key(self, path: str) -> list[str]:
        with self._lock:
            rows = self._db.execute("SELECT DISTINCT p.label FROM faces f JOIN persons p ON p.id = f.person "
                                    "WHERE f.key = ?", (self.key(path),)).fetchall()
        return [r[0] for r in rows]

    # --- file spostati e cancellazione ---------------------------------------
    def move_keys(self, pairs):
        with self._lock:
            for src, dst in pairs:
                a, b = self.key(src), self.key(dst)
                if a == b:
                    continue
                # al nuovo percorso c'era un altro file (sostituito): i suoi volti non valgono più
                if self._db.execute("SELECT 1 FROM faces WHERE key = ? LIMIT 1", (a,)).fetchone():
                    for (fid,) in self._db.execute("SELECT id FROM faces WHERE key = ?", (b,)).fetchall():
                        self._remove_crop(fid)
                    self._db.execute("DELETE FROM faces WHERE key = ?", (b,))
                self._db.execute("UPDATE faces SET key = ? WHERE key = ?", (b, a))
                self._db.execute("UPDATE OR REPLACE scanned SET key = ? WHERE key = ?", (b, a))
            self._db.commit()

    def copy_keys(self, pairs):
        """File copiati: la copia ha gli stessi volti (e le stesse persone) dell'originale."""
        import shutil
        with self._lock:
            for src, dst in pairs:
                a, b = self.key(src), self.key(dst)
                if a == b or self._db.execute("SELECT 1 FROM scanned WHERE key = ?", (b,)).fetchone():
                    continue
                row = self._db.execute("SELECT mtime, size FROM scanned WHERE key = ?", (a,)).fetchone()
                if not row:
                    continue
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

    def forget(self, paths):
        with self._lock:
            for p in paths:
                k = self.key(p)
                ids = [r[0] for r in self._db.execute("SELECT id FROM faces WHERE key = ?", (k,))]
                self._db.execute("DELETE FROM faces WHERE key = ?", (k,))
                self._db.execute("DELETE FROM scanned WHERE key = ?", (k,))
                for fid in ids:
                    self._remove_crop(fid)
            self._db.commit()

    def clear_all(self) -> list[str]:
        """Cancella tutti i dati dei volti (impronte, ritagli, persone). Restituisce le etichette
        delle persone, così si possono togliere anche dalle foto."""
        with self._lock:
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
        """(foto analizzate, volti, volti da identificare)."""
        with self._lock:
            scanned = self._db.execute("SELECT COUNT(*) FROM scanned").fetchone()[0]
            total = self._db.execute("SELECT COUNT(*) FROM faces").fetchone()[0]
            unknown = self._db.execute("SELECT COUNT(*) FROM faces WHERE person IS NULL AND ignored = 0"
                                       ).fetchone()[0]
        return scanned, total, unknown

    def close(self):
        with self._lock:
            self._db.close()


def analyze_paths(engine: FaceEngine, store: FaceStore, paths, threshold: float,
                  progress=None, cancelled=None) -> list[tuple[str, int]]:
    """Analizza le foto non ancora analizzate (o modificate) e associa i volti noti.
    Restituisce [(chiave foto, id persona)] per i volti riconosciuti automaticamente."""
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
        ids = store.add_detections(p, mtime, size, engine.analyze(p))
        for fid, pid in store.auto_assign(ids, threshold):
            matched.append((store.key(p), pid))
        if progress:
            progress(i + 1, len(todo))
    return matched
