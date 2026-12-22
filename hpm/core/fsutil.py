"""Funzioni comuni sui percorsi e sui file, usate da libreria, organizzazione, foto private,
etichette e volti: confronto dei percorsi, scelta di un nome libero e spostamento nel Cestino."""

from __future__ import annotations

import os
import sys
import unicodedata
from typing import Callable, Iterable

# APFS e NTFS di solito non distinguono maiuscole/minuscole né le forme Unicode (NFC/NFD)
_CASE_INSENSITIVE = sys.platform in ("darwin", "win32")


def path_key(path: str) -> str:
    """Chiave con cui un percorso viene confrontato e salvato nei database dell'app."""
    return os.path.normcase(os.path.abspath(path))


def compare_key(path: str) -> str:
    """Chiave per decidere se due percorsi sono lo stesso file, come fa il file system:
    su macOS e Windows ignora maiuscole/minuscole e forma Unicode. Non va salvata nei database."""
    key = path_key(path)
    if _CASE_INSENSITIVE:
        key = unicodedata.normalize("NFC", key).casefold()
    return key


def same_path(a: str, b: str) -> bool:
    return compare_key(a) == compare_key(b)


def inside(child: str, parent: str) -> bool:
    """True se `child` è `parent` o sta (a qualsiasi profondità) dentro `parent`."""
    child, parent = compare_key(child), compare_key(parent)
    return child == parent or child.startswith(parent.rstrip(os.sep) + os.sep)


def free_path(
    folder: str,
    name_for: Callable[[int | None], str],
    start: int | None = None,
    taken: set[str] | None = None,
    reuse: str | None = None,
) -> str:
    """Primo percorso libero in `folder` provando name_for(start), poi name_for(1), name_for(2)…

    Un percorso è libero se non esiste e non è in `taken` (chiavi di compare_key). `reuse` è un file
    che può restare dov'è: se il nome coincide con lui, va bene lo stesso."""
    n = start
    while True:
        target = os.path.join(folder, name_for(n))
        if (taken is None or compare_key(target) not in taken) and (
            not os.path.exists(target)
            or (reuse is not None and same_path(target, reuse))
        ):
            return target
        n = 1 if n is None else n + 1


def free_name(folder: str, name: str) -> str:
    """`folder/name`, oppure `nome_1.ext`, `nome_2.ext`… se esiste già: non si sovrascrive mai nulla."""
    stem, ext = os.path.splitext(name)
    return free_path(folder, lambda n: name if n is None else f"{stem}_{n}{ext}")


def _send2trash(path: str):
    from send2trash import send2trash

    send2trash(path)


def trash(path: str):
    """Sposta un file nel Cestino del sistema (recuperabile). Solleva un'eccezione se non riesce."""
    _send2trash(path)


def move_to_trash(paths: Iterable[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """Sposta i file nel Cestino. Restituisce (spostati, [(file, errore)])."""
    done: list[str] = []
    failed: list[tuple[str, str]] = []
    for p in paths:
        if not os.path.exists(p):
            failed.append((p, "file non trovato"))
            continue
        try:
            trash(p)
            done.append(p)
        except Exception as e:  # permessi, file in uso, cestino non disponibile…
            failed.append((p, str(e) or type(e).__name__))
    return done, failed
