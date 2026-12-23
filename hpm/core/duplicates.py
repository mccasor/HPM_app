"""Search for identical files (same content) and similar photos (perceptual hash)."""
from __future__ import annotations

import hashlib
import os
from typing import Callable, Iterable, Sequence

import numpy as np
from PIL import Image

from .media import is_image, load_oriented

# Hamming distance thresholds on the 64-bit dHash
SENSITIVITY = {
    "identical": -1,     # only byte-for-byte identical files: the perceptual hash doesn't count
    "very similar": 4,
    "similar": 10,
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


# Below these thresholds an image is almost uniform (sky, wall, black photo, lawn): its dHash is
# 0 or nearly so, the same as many other different photos, and says nothing about similarity.
MIN_CONTRAST = 4.0  # minimum standard deviation of the preview's gray levels (0-255)
MIN_BITS = 4        # minimum number of 1 bits (and of 0 bits) in the hash


def dhash(path: str, size: int = 8) -> int | None:
    """64-bit difference hash; None for videos, unreadable files and almost uniform images."""
    if not is_image(path):
        return None
    try:
        img = load_oriented(path, "L", (size * 16, size * 16))  # reduced JPEG decoding: faster
        small = img.convert("L").resize((size + 1, size), Image.LANCZOS)
    except Exception:
        return None
    values = small.tobytes()  # one byte per pixel (mode "L")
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
    """Disjoint sets: joins similar items into groups."""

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
        """Groups of indices, in order of their first item."""
        out: dict[int, list[int]] = {}
        for i in range(len(self.parent)):
            out.setdefault(self.find(i), []).append(i)
        return list(out.values())


def similar_pairs(hashes: Sequence[int], threshold: int, block: int = 256,
                  cancelled: Callable[[], bool] | None = None) -> list[list[int]]:
    """For each hash, the indices of the others within `threshold` bits (block comparison with numpy:
    20,000 photos in a few seconds even with a high threshold)."""
    n = len(hashes)
    near: list[list[int]] = [[] for _ in range(n)]
    if n < 2 or threshold < 0:
        return near
    arr = np.array(hashes, dtype=np.uint64)
    for start in range(0, n - 1, block):
        if cancelled and cancelled():
            break
        rows = arr[start:start + block, None]
        rest = arr[start + 1:]  # comparing with the following ones is enough
        dist = np.bitwise_count(rows ^ rest[None, :])
        for r, c in zip(*np.nonzero(dist <= threshold)):
            i, j = start + int(r), start + 1 + int(c)
            if j > i:
                near[i].append(j)
                near[j].append(i)
    return near


def cluster(near: list[list[int]]) -> list[list[int]]:
    """Groups around a center: start from the photo with the most neighbors and give it all those
    still free within the threshold, then the next one. Unlike union-find, a chain of photos that
    change a little at a time doesn't join its ends, which can be very different."""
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
    """Returns groups (lists of indices into `paths`, at least 2) of identical or similar files.

    A group holds the files with the same content and those whose dHash differs by at most
    `threshold` bits from the center of the group. Content is read only for files that have the same
    size as another. `hashes` can hold values already computed (path -> (content_hash or None,
    dhash)) and is filled with the new ones.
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
            sizes.append(None)  # gone in the meantime: ignore it
        if p in hashes:
            d = hashes[p][1]
        else:
            d = dhash(p) if threshold >= 0 else None
            hashes[p] = (None, d)
        dh.append(d)
        if progress:
            progress(i + 1, n)

    # 1. identical files: same content, searched only among those of the same size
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

    # 2. similar photos: one representative for each group of identical files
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
    """Index of the best item given (pixels, bytes, -order): resolution first, then size."""
    infos = list(infos)
    return max(range(len(infos)), key=lambda i: infos[i])
