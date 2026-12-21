"""Analisi della cartella di origine, piano di spostamento e sua esecuzione."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from . import duplicates, naming
from .media import image_size, iter_media, media_date

Progress = Callable[[str, int, int], None]  # (fase, fatti, totale)


class Cancelled(Exception):
    pass


@dataclass
class MediaItem:
    path: str
    date: datetime
    size: int
    in_destination: bool = False
    pixels: tuple[int, int] | None = None

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


@dataclass
class Options:
    source: str
    destination: str
    folder_template: str = naming.DEFAULT_FOLDER_TEMPLATE
    name_template: str = naming.DEFAULT_NAME_TEMPLATE
    recursive: bool = True
    copy: bool = False                    # False = sposta
    find_duplicates: bool = True
    threshold: int = duplicates.SENSITIVITY["molto simili"]
    compare_destination: bool = False
    trash_rejected: bool = False          # False = i file scartati restano dove sono
    # etichette (segnaposto {etichetta})
    tag_lookup: Callable[[str], list[str]] | None = None
    untagged_folder: str = "Senza etichetta"
    copy_per_tag: bool = False            # True = una copia per ogni etichetta, False = solo la prima


@dataclass
class Analysis:
    items: list[MediaItem]                         # file da importare (origine)
    groups: list[list[MediaItem]] = field(default_factory=list)  # gruppi di doppioni/simili


@dataclass
class Assignment:
    item: MediaItem
    target: str
    tag: str = ""


@dataclass
class Result:
    done: list[Assignment] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)


def _same_dir(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _inside(child: str, parent: str) -> bool:
    child, parent = os.path.normcase(os.path.abspath(child)), os.path.normcase(os.path.abspath(parent))
    return child == parent or child.startswith(parent.rstrip(os.sep) + os.sep)


def _scan(root: str, recursive: bool, in_dest: bool, skip: str | None, progress: Progress | None,
          cancelled: Callable[[], bool] | None, phase: str) -> list[MediaItem]:
    paths = [p for p in iter_media(root, recursive) if not (skip and _inside(p, skip))]
    items = []
    for i, p in enumerate(paths):
        if cancelled and cancelled():
            raise Cancelled()
        try:
            items.append(MediaItem(p, media_date(p), os.path.getsize(p), in_dest))
        except OSError:
            pass
        if progress:
            progress(phase, i + 1, len(paths))
    return items


def analyze(opts: Options, progress: Progress | None = None,
            cancelled: Callable[[], bool] | None = None) -> Analysis:
    if not os.path.isdir(opts.source):
        raise ValueError("La cartella di origine non esiste")
    # se la destinazione è dentro l'origine non bisogna rimescolare i file già organizzati
    skip = opts.destination if (_inside(opts.destination, opts.source)
                                and not _same_dir(opts.destination, opts.source)) else None
    items = _scan(opts.source, opts.recursive, False, skip, progress, cancelled, "Lettura delle date")
    analysis = Analysis(items)
    if not opts.find_duplicates or not items:
        return analysis

    pool = list(items)
    if opts.compare_destination and os.path.isdir(opts.destination) and not _same_dir(
            opts.destination, opts.source):
        pool += _scan(opts.destination, True, True, None, progress, cancelled,
                      "Lettura della destinazione")

    groups = duplicates.group_similar(
        [it.path for it in pool], opts.threshold,
        progress=(lambda d, t: progress("Ricerca dei doppioni", d, t)) if progress else None,
        cancelled=cancelled)
    if cancelled and cancelled():
        raise Cancelled()
    for g in groups:
        members = [pool[i] for i in g]
        if all(m.in_destination for m in members):
            continue  # doppioni già presenti solo nella destinazione: non li tocchiamo
        for m in members:
            m.pixels = image_size(m.path)
        members.sort(key=lambda m: (m.in_destination is False, m.date, m.name))
        analysis.groups.append(members)
    return analysis


def default_keep(group: list[MediaItem]) -> set[str]:
    """Di default si tiene la versione migliore (più pixel, poi più pesante); se una copia
    è già nella destinazione si tiene quella."""
    in_dest = [m for m in group if m.in_destination]
    if in_dest:
        return {in_dest[0].path}
    best = duplicates.best_index(
        ((m.pixels[0] * m.pixels[1]) if m.pixels else 0, m.size, -i) for i, m in enumerate(group))
    return {group[best].path}


def plan(opts: Options, items: list[MediaItem]) -> list[Assignment]:
    """Calcola il percorso di arrivo di ogni file evitando collisioni con file esistenti
    e tra file dello stesso piano."""
    naming.validate(opts.name_template, allow_slash=False)
    if opts.folder_template.strip():
        naming.validate(opts.folder_template, allow_slash=True)
    taken: set[str] = set()
    out = []
    counter_always = naming.uses_counter(opts.name_template)
    by_tag = naming.uses_tag(opts.folder_template, opts.name_template)
    for item in sorted(items, key=lambda it: (it.date, it.name)):
        tags = [""]
        if by_tag:
            tags = list(opts.tag_lookup(item.path)) if opts.tag_lookup else []
            tags = (tags if opts.copy_per_tag else tags[:1]) or [opts.untagged_folder or "Senza etichetta"]
        for tag in tags:
            rel = naming.folder_for(opts.folder_template, item.date, item.name, tag)
            folder = os.path.join(opts.destination, *rel.split("/")) if rel else opts.destination
            n = 1 if counter_always else None
            while True:
                target = os.path.join(folder, naming.file_name(opts.name_template, item.date, item.name, n, tag))
                key = os.path.normcase(os.path.abspath(target))
                if key not in taken and (not os.path.exists(target) or _same_dir(target, item.path)):
                    break
                n = 1 if n is None else n + 1
            taken.add(key)
            out.append(Assignment(item, target, tag))
    return out


def execute(opts: Options, assignments: list[Assignment], rejected: list[str],
            progress: Progress | None = None, cancelled: Callable[[], bool] | None = None) -> Result:
    res = Result()
    total = len(assignments) + (len(rejected) if opts.trash_rejected else 0)
    done = 0
    # con una copia per etichetta lo stesso file ha più destinazioni: si copia in tutte
    # e si sposta (se richiesto) solo nell'ultima
    remaining: dict[str, int] = {}
    for a in assignments:
        remaining[a.item.path] = remaining.get(a.item.path, 0) + 1
    for a in assignments:
        remaining[a.item.path] -= 1
        if cancelled and cancelled():
            break
        try:
            if not _same_dir(a.item.path, a.target):
                os.makedirs(os.path.dirname(a.target), exist_ok=True)
                if os.path.exists(a.target):  # comparso nel frattempo: non sovrascrivere mai
                    raise FileExistsError(a.target)
                if opts.copy or remaining[a.item.path] > 0:
                    shutil.copy2(a.item.path, a.target)
                else:
                    shutil.move(a.item.path, a.target)
            res.done.append(a)
        except Exception as e:  # noqa: BLE001 - mostriamo l'errore all'utente
            res.errors.append((a.item.path, str(e)))
        done += 1
        if progress:
            progress("Copia dei file" if opts.copy else "Spostamento dei file", done, total)
    if opts.trash_rejected and not (cancelled and cancelled()):
        from send2trash import send2trash
        for p in rejected:
            try:
                send2trash(p)
                res.rejected.append(p)
            except Exception as e:  # noqa: BLE001
                res.errors.append((p, str(e)))
            done += 1
            if progress:
                progress("Spostamento nel Cestino", done, total)
    else:
        res.rejected = list(rejected)
    return res
