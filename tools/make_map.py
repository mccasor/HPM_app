"""Prepares assets/map.npz, the map of the Library, from the Natural Earth data (public domain).

Usage:  python tools/make_map.py <folder>
The folder must contain these files of https://github.com/nvkelso/natural-earth-vector (v5.1.2, geojson/):
ne_50m_admin_0_countries.geojson, ne_50m_lakes.geojson, ne_10m_populated_places.geojson.
Only needed to update the map: the result is in the repository.
"""
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "map.npz")
UNIT = 180  # 1/180 of a degree (~600 m) fits in 16 bits


def features(folder: str, name: str) -> list[dict]:
    with open(os.path.join(folder, name + ".geojson"), encoding="utf-8") as f:
        return json.load(f)["features"]


def shapes(feats: list[dict]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(points lon/lat, end of each ring, end of each polygon in rings): the first ring is the outline, then the holes."""
    points, rings, polygons = [], [], []
    n = 0
    for feat in feats:
        g = feat["geometry"]
        for polygon in g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]:
            for ring in polygon:
                p = np.round(np.array(ring, float)[:, :2] * UNIT).astype(np.int16)
                p = p[np.r_[True, np.any(p[1:] != p[:-1], axis=1)]]
                points.append(p)
                n += len(p)
                rings.append(n)
            polygons.append(len(rings))
    return np.concatenate(points), np.array(rings, np.int32), np.array(polygons, np.int32)


def main(folder: str):
    data = {}
    lakes = [f for f in features(folder, "ne_50m_lakes") if f["properties"]["scalerank"] <= 6]
    for key, feats in (("land", features(folder, "ne_50m_admin_0_countries")), ("lakes", lakes)):
        data[key], data[key + "_rings"], data[key + "_polygons"] = shapes(feats)
    cities = [f["properties"] | {"at": f["geometry"]["coordinates"]} for f in features(folder, "ne_10m_populated_places")
              if "station" not in (f["properties"]["FEATURECLA"] or "").lower()]
    cities.sort(key=lambda c: (c["SCALERANK"], -(c["POP_MAX"] or 0)))  # the most important first
    data["cities"] = np.array([c["at"] for c in cities], np.float32)
    names = {"en": [c["NAME_EN"] or c["NAME"] for c in cities], "it": [c["NAME_IT"] or c["NAME"] for c in cities]}
    for code, values in names.items():
        data["names_" + code] = np.frombuffer("\n".join(values).encode("utf-8"), np.uint8)
    np.savez_compressed(OUT, **data)
    print(f"{OUT}: {os.path.getsize(OUT) // 1024} KB, {len(data['land'])} points, {len(cities)} cities")


if __name__ == "__main__":
    main(sys.argv[1])
