"""Map of the photos: bundled geographic data (Natural Earth, public domain), nearest city, groups of photos.

Everything is computed on the computer: no position is sent anywhere (the online map is in ui/tiles.py)."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Callable, Iterable

import numpy as np

from ..i18n import language
from .library import DateCache, Entry
from .media import media_place

_UNIT = 180          # see tools/make_map.py
_MAX_LAT = 85.0511   # beyond this the projection goes to infinity
_EARTH_KM = 6371.0
NEAR_KM = 15         # within this distance the photo is said to be in the city, not near it
FAR_KM = 400         # beyond this, the nearest city says nothing


def map_file() -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    return os.path.join(base, "assets", "map.npz")


def project(lon, lat) -> tuple[np.ndarray, np.ndarray]:
    """Web Mercator, with the whole world in 0..1 (y goes down)."""
    lat = np.radians(np.clip(np.asarray(lat, float), -_MAX_LAT, _MAX_LAT))
    return np.asarray(lon, float) / 360 + 0.5, 0.5 - np.log(np.tan(np.pi / 4 + lat / 2)) / (2 * np.pi)


class Shapes:
    """Outlines (countries or lakes), projected."""

    def __init__(self, points: np.ndarray, rings: np.ndarray):
        lonlat = points / _UNIT
        self.points = np.stack(project(lonlat[:, 0], lonlat[:, 1]), axis=1)
        self.ends = rings
        self.starts = np.r_[0, rings[:-1]]
        self.low = np.minimum.reduceat(self.points, self.starts)
        self.high = np.maximum.reduceat(self.points, self.starts)

    def visible(self, scale: float, left: float, top: float, width: float, height: float) -> list[np.ndarray]:
        """The outlines in the window, in pixels: cut a little outside it and without the points that would
        fall on the same pixel. (left, top) is the corner of the window in pixels of the world."""
        origin = np.array([left, top])
        low, high = self.low * scale - origin, self.high * scale - origin
        size = np.array([width, height])
        ok = np.all(high > 0, axis=1) & np.all(low < size, axis=1) & np.any(high - low > 1.0, axis=1)
        out = []
        for i in np.flatnonzero(ok):
            p = self.points[self.starts[i]:self.ends[i]] * scale - origin
            if len(p) > 8:
                q = np.round(p)
                p = p[np.r_[True, np.any(q[1:] != q[:-1], axis=1)]]
            if np.any(low[i] < -50) or np.any(high[i] > size + 50):
                p = _clip(p, -20.0, -20.0, width + 20, height + 20)
            if len(p) > 2:
                out.append(p)
        return out


def _clip(p: np.ndarray, x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
    """Part of the polygon inside the rectangle (Sutherland-Hodgman)."""
    for axis, limit, sign in ((0, x0, 1), (0, x1, -1), (1, y0, 1), (1, y1, -1)):
        if len(p) < 3:
            return p[:0]
        d = (p[:, axis] - limit) * sign
        nxt, dn = np.roll(p, -1, axis=0), np.roll(d, -1)
        inside = d >= 0
        crosses = inside != (dn >= 0)
        span = np.where(crosses, d - dn, 1.0)
        cut = p + (nxt - p) * (d / span)[:, None]
        both = np.stack([p, cut], axis=1).reshape(-1, 2)  # each point, then where its side crosses the limit
        p = both[np.stack([inside, crosses], axis=1).reshape(-1)]
    return p


class World:
    """Geographic data of the map, read once."""

    _instance: "World | None" = None

    def __init__(self):
        with np.load(map_file(), allow_pickle=False) as d:
            self.land = Shapes(d["land"], d["land_rings"])
            self.lakes = Shapes(d["lakes"], d["lakes_rings"])
            self.cities = d["cities"].astype(float)  # lon, lat; the most important first
            self._names = {k[6:]: bytes(d[k]).decode("utf-8").split("\n") for k in d.files if k.startswith("names_")}
        self.city_xy = np.stack(project(self.cities[:, 0], self.cities[:, 1]), axis=1)
        self._city_vectors = _vectors(self.cities[:, 1], self.cities[:, 0])

    @classmethod
    def get(cls) -> "World":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def city_name(self, i: int) -> str:
        return self._names.get(language(), self._names["en"])[i]

    def nearest_cities(self, places: list[tuple[float, float]]) -> list[tuple[int, float]]:
        """For each (latitude, longitude), the nearest city and its distance in km."""
        if not places:
            return []
        spots, where = np.unique(np.round(np.array(places, float), 3), axis=0, return_inverse=True)  # ~100 m
        best, km = [], []
        for i in range(0, len(spots), 256):
            cos = _vectors(spots[i:i + 256, 0], spots[i:i + 256, 1]) @ self._city_vectors.T
            near = np.arccos(np.clip(cos.max(axis=1), -1, 1)) * _EARTH_KM
            # in the outskirts of a large city, the large city: not the small one a little closer
            limit = np.cos(np.where(near < 30, near + 6, near + 0.01) / _EARTH_KM)
            found = np.argmax(cos >= limit[:, None], axis=1)
            best.append(found)
            km.append(np.arccos(np.clip(cos[np.arange(len(found)), found], -1, 1)) * _EARTH_KM)
        best, km = np.concatenate(best), np.concatenate(km)
        return [(int(best[j]), float(km[j])) for j in where.reshape(-1)]


def _vectors(lat, lon) -> np.ndarray:
    lat, lon = np.radians(lat), np.radians(lon)
    return np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], axis=1)


@dataclass(frozen=True)
class Place:
    lat: float
    lon: float
    city: int   # index in World
    km: float   # distance from it


def read_places(root: str, entries: list[Entry], cache: DateCache, found: dict[str, Place | None],
                progress: Callable[[int, int], None] | None = None,
                cancelled: Callable[[], bool] | None = None):
    """Puts in `found` the position of each photo (None: it doesn't have one), little by little; only the
    files never read, or modified since, are opened."""
    world = World.get()
    known = cache.places_under(root)
    ready, todo = [], []
    for e in entries:
        hit = known.get(e.path)
        if hit and hit[0] == e.mtime:
            ready.append((e.path, hit[1], hit[2]))
        else:
            todo.append(e)

    def deliver(rows):
        placed = [(p, (lat, lon)) for p, lat, lon in rows if lat is not None and lon is not None]
        found.update((p, None) for p, lat, lon in rows if lat is None or lon is None)
        for (p, at), (city, km) in zip(placed, world.nearest_cities([at for _, at in placed])):
            found[p] = Place(*at, city, km)

    deliver(ready)
    batch = []
    for i, e in enumerate(todo):
        if cancelled and cancelled():
            break
        lat, lon = media_place(e.path) or (None, None)
        batch.append((e.path, e.mtime, lat, lon))
        if len(batch) >= 200:
            cache.store_places(batch)
            deliver([(p, la, lo) for p, _, la, lo in batch])
            batch = []
        if progress and (i % 20 == 0 or i == len(todo) - 1):
            progress(i + 1, len(todo))
    cache.store_places(batch)
    deliver([(p, la, lo) for p, _, la, lo in batch])


@dataclass
class Group:
    x: float             # centre, in 0..1
    y: float
    members: np.ndarray  # positions in the list of the photos, in its order


def group_places(xy: np.ndarray, scale: float, cell: tuple[float, float]) -> list[Group]:
    """Groups the points that at this scale (pixels of the world) would be closer than `cell`. The result
    doesn't depend on the part of the map shown: moving it, the groups stay the same."""
    if not len(xy):
        return []
    size = np.array(cell, float)
    grid = np.floor(xy * scale / size).astype(np.int64)
    _, where, counts = np.unique(grid, axis=0, return_inverse=True, return_counts=True)
    where = where.reshape(-1)
    order = np.argsort(where, kind="stable")
    cells = np.split(order, np.cumsum(counts)[:-1])
    centres = np.stack([np.bincount(where, xy[:, k]) / counts for k in (0, 1)], axis=1) * scale
    # the cells cut in two what is near their borders: the smaller ones join the larger ones close to them
    taken: dict[tuple[int, int], list[int]] = {}
    joined: dict[int, list[int]] = {}
    for i in np.argsort(-counts, kind="stable"):
        cx, cy = centres[i]
        gx, gy = int(cx // size[0]), int(cy // size[1])
        near = [j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for j in taken.get((gx + dx, gy + dy), ())
                if abs(centres[j][0] - cx) < size[0] and abs(centres[j][1] - cy) < size[1]]
        if near:
            joined[min(near, key=lambda j: np.hypot(*(centres[j] - centres[i])))].append(i)
        else:
            joined[i] = [i]
            taken.setdefault((gx, gy), []).append(i)
    # the group stays where its largest cell is: moved to the centre of all, it could cover another one
    return [Group(centres[i][0] / scale, centres[i][1] / scale, np.sort(np.concatenate([cells[j] for j in js])))
            for i, js in joined.items()]


def place_name(places: Iterable[Place]) -> str:
    """The city nearest to most of the photos; empty if there is none in the area."""
    from ..i18n import tr
    votes: dict[int, list[float]] = {}
    for p in places:
        votes.setdefault(p.city, []).append(p.km)
    if not votes:
        return ""
    city, kms = max(votes.items(), key=lambda kv: (len(kv[1]), -kv[0]))
    km = sorted(kms)[len(kms) // 2]
    if km > FAR_KM:
        return ""
    name = World.get().city_name(city)
    return name if km <= NEAR_KM else tr("Near {city}", city=name)
