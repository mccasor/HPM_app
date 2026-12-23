"""Funzioni comuni sui percorsi e sui file, usate da libreria, organizzazione, foto private,
etichette e volti: confronto dei percorsi, scelta di un nome libero e spostamento nel Cestino."""

from __future__ import annotations

import errno
import os
import shutil
import sys
import unicodedata
from typing import Callable, Iterable

# APFS e NTFS di solito non distinguono maiuscole/minuscole né le forme Unicode (NFC/NFD)
_CASE_INSENSITIVE = sys.platform in ("darwin", "win32")


def path_key(path: str) -> str:
    """Chiave con cui un percorso viene confrontato e salvato nei database dell'app (etichette,
    volti). Su macOS e Windows ignora maiuscole/minuscole e forma Unicode (NFC/NFD) come fa il file
    system, così un file si ritrova anche se il percorso arriva scritto in un altro modo.
    Non è un percorso da mostrare: per quello c'è real_path."""
    key = os.path.normcase(os.path.abspath(path))
    if _CASE_INSENSITIVE:
        key = unicodedata.normalize("NFC", key).casefold()
    return key


compare_key = path_key  # per decidere se due percorsi sono lo stesso file


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _disk_path(path: str) -> str | None:
    """Percorso del file secondo il sistema (link simbolici risolti), None se non esiste."""
    if sys.platform == "darwin":
        import fcntl
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            return None
        try:
            raw = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024))
            return os.fsdecode(raw.split(b"\0", 1)[0]) or None
        except OSError:
            return None
        finally:
            os.close(fd)
    if sys.platform == "win32" and os.path.exists(path):
        return os.path.realpath(path)
    return None


def real_path(path: str) -> str:
    """Il percorso con le maiuscole e gli accenti scritti sul disco, utile per mostrare o aprire
    un file di cui si ha solo la chiave. Si correggono solo i nomi, non le cartelle raggiunte da
    link simbolici (la chiave del risultato resta quella di `path`). Se il file non esiste
    restituisce `path`."""
    if not _CASE_INSENSITIVE:
        return path
    disk = _disk_path(path)
    if not disk:
        return path
    mine, theirs = os.path.abspath(path).split(os.sep), disk.split(os.sep)
    i = 1
    while i <= min(len(mine), len(theirs)) and _fold(mine[-i]) == _fold(theirs[-i]):
        mine[-i] = theirs[-i]
        i += 1
    return os.sep.join(mine)


KEYS_VERSION = 1  # PRAGMA user_version dei database con chiavi di path_key normalizzate


def needs_key_migration(db) -> bool:
    return db.execute("PRAGMA user_version").fetchone()[0] < KEYS_VERSION


def backup_db(db, db_path: str):
    """Copia del database prima di una migrazione (`<nome>.prima-delle-chiavi-v1`), una volta sola."""
    backup = f"{db_path}.prima-delle-chiavi-v{KEYS_VERSION}"
    if os.path.exists(backup) or db_path == ":memory:":
        return
    import sqlite3
    dst = sqlite3.connect(backup)
    try:
        db.backup(dst)
    finally:
        dst.close()


def mark_keys_migrated(db):
    db.execute(f"PRAGMA user_version = {KEYS_VERSION}")
    db.commit()


def same_path(a: str, b: str) -> bool:
    return compare_key(a) == compare_key(b)


def inside(child: str, parent: str) -> bool:
    """True se `child` è `parent` o sta (a qualsiasi profondità) dentro `parent`."""
    child, parent = compare_key(child), compare_key(parent)
    return child == parent or child.startswith(parent.rstrip(os.sep) + os.sep)


def volume_present(path: str) -> bool:
    """False se il disco di `path` è scollegato: i suoi file non ci sono, ma non sono stati tolti."""
    path = os.path.abspath(path)
    drive = os.path.splitdrive(path)[0]
    if drive:
        return os.path.exists(drive + os.sep)
    parts = path.split(os.sep)
    if len(parts) > 2 and parts[1].casefold() == "volumes":  # dischi esterni su macOS
        return os.path.ismount(os.sep.join(parts[:3]))
    return True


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


def transfer(src: str, dst: str, copy: bool):
    """Copia o sposta senza mai lasciare un file a metà in `dst`: si scrive in un file temporaneo
    nella stessa cartella e lo si rinomina solo a copia finita. Non sovrascrive mai."""
    if os.path.exists(dst):  # comparso nel frattempo
        raise FileExistsError(dst)
    if not copy:
        try:
            os.rename(src, dst)  # stesso volume: istantaneo, niente copia
            return
        except OSError as e:
            if e.errno != errno.EXDEV:
                raise
    part = os.path.join(os.path.dirname(dst), f".{os.path.basename(dst)}.hpm-part")
    try:
        shutil.copy2(src, part)
        if os.path.exists(dst):
            raise FileExistsError(dst)
        os.replace(part, dst)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    if not copy:
        os.remove(src)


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
