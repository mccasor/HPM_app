"""Ricerca di file identici (stesso contenuto) e di foto simili (hash percettivo)."""
from __future__ import annotations

import hashlib
import os
from typing import Callable, Iterable, Sequence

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


class _BKTree:
    """Albero BK per trovare velocemente gli hash entro una certa distanza."""

    def __init__(self):
        self.root = None  # (hash, [indici], {distanza: nodo})

    def add(self, h: int, idx: int):
        if self.root is None:
            self.root = (h, [idx], {})
            return
        node = self.root
        while True:
            d = hamming(h, node[0])
            if d == 0:
                node[1].append(idx)
                return
            child = node[2].get(d)
            if child is None:
                node[2][d] = (h, [idx], {})
                return
            node = child

    def query(self, h: int, radius: int) -> list[int]:
        out, stack = [], [self.root] if self.root else []
        while stack:
            node = stack.pop()
            d = hamming(h, node[0])
            if d <= radius:
                out.extend(node[1])
            for dist, child in node[2].items():
                if d - radius <= dist <= d + radius:
                    stack.append(child)
        return out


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


def group_similar(
    paths: Sequence[str],
    threshold: int,
    progress: Callable[[int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    hashes: dict[str, tuple[str, int | None]] | None = None,
) -> list[list[int]]:
    """Restituisce gruppi (liste di indici in `paths`, almeno 2) di file identici o simili.

    Due file sono nello stesso gruppo se hanno lo stesso contenuto o se il loro dHash
    differisce al più di `threshold` bit. `hashes` può contenere valori già calcolati
    (percorso -> (content_hash, dhash)) e viene riempito con quelli nuovi.
    """
    n = len(paths)
    uf = UnionFind(n)
    by_content: dict[tuple[int, str], int] = {}
    tree = _BKTree()
    hashes = hashes if hashes is not None else {}

    for i, p in enumerate(paths):
        if cancelled and cancelled():
            return []
        if p in hashes:
            ch, dh = hashes[p]
        else:
            try:
                ch = content_hash(p)
            except OSError:
                ch = None
            dh = dhash(p)
            hashes[p] = (ch, dh)
        if ch is not None:
            key = (os.path.getsize(p), ch)
            if key in by_content:
                uf.union(by_content[key], i)
            else:
                by_content[key] = i
        if dh is not None and threshold >= 0:
            radius = threshold
            for j in tree.query(dh, radius):
                uf.union(i, j)
            tree.add(dh, i)
        if progress:
            progress(i + 1, n)

    return [g for g in uf.groups() if len(g) > 1]


def best_index(infos: Iterable[tuple[int, int, int]]) -> int:
    """Indice dell'elemento migliore dati (pixel, byte, -ordine): risoluzione, poi peso."""
    infos = list(infos)
    return max(range(len(infos)), key=lambda i: infos[i])
