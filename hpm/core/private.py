"""Foto private: stanno nella cartella «private» della libreria e non compaiono nelle viste generali.

La cartella stessa è il segno: tutto ciò che sta sotto `<libreria>/private` è privato. Da dove veniva
ogni file è annotato in `private/.hpm-origini.json` (percorsi relativi alla libreria), così «Togli da
private» lo rimette al suo posto anche se la libreria è stata spostata o i dati dell'app cancellati.
"""
from __future__ import annotations

import json
import os
import shutil

PRIVATE_DIR = "private"
ORIGINS_FILE = ".hpm-origini.json"


def private_dir(root: str) -> str:
    return os.path.join(os.path.abspath(root), PRIVATE_DIR)


def is_private(path: str, root: str) -> bool:
    base = os.path.normcase(private_dir(root))
    p = os.path.normcase(os.path.abspath(path))
    return p == base or p.startswith(base + os.sep)


def free_path(folder: str, name: str) -> str:
    """`folder/name`, oppure `nome_1.ext`, `nome_2.ext`… se esiste già: non si sovrascrive mai nulla."""
    stem, ext = os.path.splitext(name)
    candidate, n = os.path.join(folder, name), 1
    while os.path.exists(candidate):
        candidate = os.path.join(folder, f"{stem}_{n}{ext}")
        n += 1
    return candidate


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


Moves = tuple[list[tuple[str, str]], list[tuple[str, str]]]  # ([(da, a)], [(file, errore)])


def make_private(root: str, paths) -> Moves:
    """Sposta i file in `<root>/private`. I file già privati vengono saltati."""
    dest = private_dir(root)
    os.makedirs(dest, exist_ok=True)
    origins = load_origins(root)
    done, failed = [], []
    for p in paths:
        if is_private(p, root):
            continue
        if not os.path.isfile(p):
            failed.append((p, "file non trovato"))
            continue
        target = free_path(dest, os.path.basename(p))
        try:
            shutil.move(p, target)
        except OSError as e:
            failed.append((p, str(e) or type(e).__name__))
            continue
        origins[_rel(target, root)] = _rel(p, root)
        done.append((p, target))
    if done:
        _save_origins(root, origins)
    return done, failed


def make_public(root: str, paths) -> Moves:
    """Rimette i file privati dove stavano (o nella cartella principale se non si sa)."""
    origins = load_origins(root)
    done, failed = [], []
    for p in paths:
        if not is_private(p, root):
            continue
        if not os.path.isfile(p):
            failed.append((p, "file non trovato"))
            continue
        rel = origins.get(_rel(p, root))
        back = _abs(rel, root) if rel else os.path.join(os.path.abspath(root), os.path.basename(p))
        if is_private(back, root):  # annotazione non valida: mai «rimettere» dentro private
            back = os.path.join(os.path.abspath(root), os.path.basename(p))
        folder = os.path.dirname(back)
        try:
            os.makedirs(folder, exist_ok=True)
            target = free_path(folder, os.path.basename(back))
            shutil.move(p, target)
        except OSError as e:
            failed.append((p, str(e) or type(e).__name__))
            continue
        origins.pop(_rel(p, root), None)
        done.append((p, target))
    if done:
        _save_origins(root, origins)
        try:
            os.rmdir(private_dir(root))  # solo se è rimasta vuota
        except OSError:
            pass
    return done, failed
