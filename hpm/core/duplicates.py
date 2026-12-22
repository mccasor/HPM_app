"""Ricerca di file identici (stesso contenuto) e di foto simili (hash percettivo)."""
from __future__ import annotations

import hashlib
import os
from typing import Callable, Iterable, Sequence

import numpy as np
from PIL import Image

from .media import is_image, load_oriented

# Soglie di distanza di Hamming sul dHash a 64 bit
SENSITIVITY = {
    "identiche": -1,     # solo file identici byte per byte: l'hash percettivo non conta
    "molto simili": 4,
    "simili": 10,
}


def content_hash(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.blake2b(digest_size=20)
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


# Sotto queste soglie un'immagine è quasi uniforme (cielo, muro, foto nera, prato): il suo dHash
# è 0 o quasi, uguale a quello di tante altre foto diverse, e non dice niente sulla somiglianza.
MIN_CONTRAST = 4.0  # deviazione standard minima dei livelli di grigio (0-255) dell'anteprima
MIN_BITS = 4        # bit a 1 (e a 0) minimi nell'hash


def dhash(path: str, size: int = 8) -> int | None:
    """Difference hash a 64 bit; None per video, file illeggibili e immagini quasi uniformi."""
    if not is_image(path):
        return None
    try:
        img = load_oriented(path, "L", (size * 16, size * 16))  # decodifica JPEG ridotta: più veloce
        small = img.convert("L").resize((size + 1, size), Image.LANCZOS)
    except Exception:
        return None
    values = small.tobytes()  # un byte per pixel (modo "L")
    mean = sum(values) / len(values)
    if (sum((v - mean) ** 2 for v in values) / len(values)) ** 0.5 < MIN_CONTRAST:
        return None
    px = small.load()
    value = 0
    for y in range(size):
        for x in range(size):
            value = (value << 1) | (1 if px[x, y] > px[x + 1, y] else 0)
    if not MIN_BITS <= value.bit_count() <= size * size - MIN_BITS:
        return None
    return value


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


class UnionFind:
    """Insiemi disgiunti: unisce gli elementi simili in gruppi."""

    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, a: int, b: int):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)

    def groups(self) -> list[list[int]]:
        """Gruppi di indici, nell'ordine del primo elemento."""
        out: dict[int, list[int]] = {}
        for i in range(len(self.parent)):
            out.setdefault(self.find(i), []).append(i)
        return list(out.values())


def similar_pairs(hashes: Sequence[int], threshold: int, block: int = 256,
                  cancelled: Callable[[], bool] | None = None) -> list[list[int]]:
    """Per ogni hash, gli indici degli altri entro `threshold` bit (confronto a blocchi con numpy:
    20.000 foto in pochi secondi anche a soglia alta)."""
    n = len(hashes)
    near: list[list[int]] = [[] for _ in range(n)]
    if n < 2 or threshold < 0:
        return near
    arr = np.array(hashes, dtype=np.uint64)
    for start in range(0, n - 1, block):
        if cancelled and cancelled():
            break
        rows = arr[start:start + block, None]
        rest = arr[start + 1:]  # basta confrontare con i successivi
        dist = np.bitwise_count(rows ^ rest[None, :])
        for r, c in zip(*np.nonzero(dist <= threshold)):
            i, j = start + int(r), start + 1 + int(c)
            if j > i:
                near[i].append(j)
                near[j].append(i)
    return near


def cluster(near: list[list[int]]) -> list[list[int]]:
    """Gruppi intorno a un centro: si parte dalla foto con più vicine e le si danno tutte quelle
    ancora libere entro la soglia, poi la successiva. A differenza dell'union-find, una catena di
    foto che cambiano poco alla volta non unisce gli estremi, che possono essere molto diversi."""
    order = sorted(range(len(near)), key=lambda i: (-len(near[i]), i))
    taken = [False] * len(near)
    groups = []
    for c in order:
        if taken[c] or not near[c]:
            continue
        members = [c] + [j for j in near[c] if not taken[j]]
        if len(members) < 2:
            continue
        for m in members:
            taken[m] = True
        groups.append(sorted(members))
    return groups


def group_similar(
    paths: Sequence[str],
    threshold: int,
    progress: Callable[[int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    hashes: dict[str, tuple[str | None, int | None]] | None = None,
) -> list[list[int]]:
    """Restituisce gruppi (liste di indici in `paths`, almeno 2) di file identici o simili.

    Sono nello stesso gruppo i file con lo stesso contenuto e quelli il cui dHash differisce al più
    di `threshold` bit dal centro del gruppo. Il contenuto si legge solo per i file che hanno la
    stessa dimensione di un altro. `hashes` può contenere valori già calcolati
    (percorso -> (content_hash o None, dhash)) e viene riempito con quelli nuovi.
    """
    n = len(paths)
    hashes = hashes if hashes is not None else {}
    sizes: list[int | None] = []
    dh: list[int | None] = []
    for i, p in enumerate(paths):
        if cancelled and cancelled():
            return []
        try:
            sizes.append(os.path.getsize(p))
        except OSError:
            sizes.append(None)  # sparito nel frattempo: lo si ignora
        if p in hashes:
            d = hashes[p][1]
        else:
            d = dhash(p) if threshold >= 0 else None
            hashes[p] = (None, d)
        dh.append(d)
        if progress:
            progress(i + 1, n)

    # 1. file identici: stesso contenuto, cercato solo tra quelli con la stessa dimensione
    by_size: dict[int, list[int]] = {}
    for i, size in enumerate(sizes):
        if size is not None:
            by_size.setdefault(size, []).append(i)
    uf = UnionFind(n)
    for same in by_size.values():
        if len(same) < 2:
            continue
        by_content: dict[str, int] = {}
        for i in same:
            if cancelled and cancelled():
                return []
            ch, d = hashes.get(paths[i], (None, None))
            if ch is None:
                try:
                    ch = content_hash(paths[i])
                except OSError:
                    continue
                hashes[paths[i]] = (ch, d)
            if ch in by_content:
                uf.union(by_content[ch], i)
            else:
                by_content[ch] = i
    exact = uf.groups()

    # 2. foto simili: un rappresentante per ogni gruppo di identici
    reps = [k for k, g in enumerate(exact) if any(dh[i] is not None for i in g)]
    rep_hash = [next(dh[i] for i in exact[k] if dh[i] is not None) for k in reps]
    similar = cluster(similar_pairs(rep_hash, threshold, cancelled=cancelled))
    if cancelled and cancelled():
        return []
    out = [sorted(i for r in grp for i in exact[reps[r]]) for grp in similar]
    in_similar = {reps[r] for grp in similar for r in grp}
    out += [sorted(g) for k, g in enumerate(exact) if len(g) > 1 and k not in in_similar]
    out.sort(key=lambda g: g[0])
    return out


def best_index(infos: Iterable[tuple[int, int, int]]) -> int:
    """Indice dell'elemento migliore dati (pixel, byte, -ordine): risoluzione, poi peso."""
    infos = list(infos)
    return max(range(len(infos)), key=lambda i: infos[i])
