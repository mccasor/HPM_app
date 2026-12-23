"""Private photos: they live in the “private” folder of the library and don't show up in the general views.

The folder itself is the marker: everything under `<library>/private` is private. Where each file came
from is noted in `private/.hpm-origini.json` (paths relative to the library), so “Remove from private”
puts it back in place even if the library was moved or the app data deleted.
"""
from __future__ import annotations

import json
import os
import stat
import sys

from ..i18n import tr
from .fsutil import free_name, inside, transfer

PRIVATE_DIR = "private"
ORIGINS_FILE = ".hpm-origini.json"  # existing libraries have it: the name must not change


def private_dir(root: str) -> str:
    return os.path.join(os.path.abspath(root), PRIVATE_DIR)


def is_private(path: str, root: str) -> bool:
    return inside(path, private_dir(root))


def _origins_path(root: str) -> str:
    return os.path.join(private_dir(root), ORIGINS_FILE)


def load_origins(root: str) -> dict[str, str]:
    try:
        with open(_origins_path(root), encoding="utf-8") as f:
            data = json.load(f)
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_origins(root: str, origins: dict[str, str]):
    path = _origins_path(root)
    if not origins:
        if os.path.exists(path):
            os.remove(path)
        return
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(origins, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)


def _rel(path: str, root: str) -> str:
    return os.path.relpath(os.path.abspath(path), os.path.abspath(root)).replace(os.sep, "/")


def _abs(rel: str, root: str) -> str:
    return os.path.normpath(os.path.join(os.path.abspath(root), rel))


Moves = tuple[list[tuple[str, str]], list[tuple[str, str]]]  # ([(from, to)], [(file, error)])


def _hide(folder: str):
    """On macOS the private folder doesn't show up in the Finder (still reachable with ⌘⇧.)."""
    if sys.platform == "darwin":
        try:
            os.chflags(folder, os.stat(folder).st_flags | stat.UF_HIDDEN)
        except (OSError, AttributeError):
            pass


def make_private(root: str, paths) -> Moves:
    """Moves the files to `<root>/private`. Files that are already private are skipped."""
    dest = private_dir(root)
    os.makedirs(dest, exist_ok=True)
    _hide(dest)
    origins = load_origins(root)
    done, failed = [], []
    try:
        for p in paths:
            if is_private(p, root):
                continue
            if not os.path.isfile(p):
                failed.append((p, tr("file not found")))
                continue
            target = free_name(dest, os.path.basename(p))
            try:
                transfer(p, target, copy=False)
            except OSError as e:
                failed.append((p, str(e) or type(e).__name__))
                continue
            origins[_rel(target, root)] = _rel(p, root)
            done.append((p, target))
    finally:  # even if it stops halfway, the original locations of the moved files are kept
        if done:
            _save_origins(root, origins)
    return done, failed


def make_public(root: str, paths) -> Moves:
    """Puts the private files back where they were (or in the main folder if unknown)."""
    origins = load_origins(root)
    done, failed = [], []
    for p in paths:
        if not is_private(p, root):
            continue
        if not os.path.isfile(p):
            failed.append((p, tr("file not found")))
            continue
        rel = origins.get(_rel(p, root))
        # unknown origin (e.g. file put by hand in private/): same subfolder, outside private
        unknown = os.path.join(os.path.abspath(root), os.path.relpath(p, private_dir(root)))
        back = _abs(rel, root) if rel else unknown
        if is_private(back, root):  # invalid note: never “put back” inside private
            back = unknown
        folder = os.path.dirname(back)
        try:
            os.makedirs(folder, exist_ok=True)
            target = free_name(folder, os.path.basename(back))
            transfer(p, target, copy=False)
        except OSError as e:
            failed.append((p, str(e) or type(e).__name__))
            continue
        origins.pop(_rel(p, root), None)
        done.append((p, target))
    if done:
        _save_origins(root, origins)
        try:
            os.rmdir(private_dir(root))  # only if it's now empty
        except OSError:
            pass
    return done, failed
