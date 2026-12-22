"""Analisi della cartella di origine, piano di spostamento e sua esecuzione."""
from __future__ import annotations

import errno
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from . import duplicates, naming
from .fsutil import compare_key, inside, same_path, trash
from .media import image_size, is_video, iter_media, media_date

Progress = Callable[[str, int, int], None]  # (fase, fatti, totale)

# file accessori che accompagnano una foto: le modifiche di Foto (.aae) e i metadati XMP
SIDECAR_EXTS = (".aae", ".xmp")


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
    untagged_folder: str = "Senza etichetta"  # le foto con più etichette vanno nella prima inserita
    exclude: tuple[str, ...] = ()         # cartelle da non toccare né mostrare (es. le foto private)


@dataclass
class Analysis:
    items: list[MediaItem]                         # file da importare (origine)
    groups: list[list[MediaItem]] = field(default_factory=list)  # gruppi di doppioni/simili


@dataclass
class Assignment:
    item: MediaItem
    target: str
    tag: str = ""
    sidecars: list[tuple[str, str]] = field(default_factory=list)  # (accessorio, sua destinazione)


@dataclass
class Result:
    done: list[Assignment] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)


def scan(root: str, recursive: bool, in_dest: bool, skip: str | None, progress: Progress | None,
          cancelled: Callable[[], bool] | None, phase: str, exclude: tuple[str, ...] = ()) -> list[MediaItem]:
    paths = [p for p in iter_media(root, recursive)
             if not (skip and inside(p, skip)) and not any(inside(p, x) for x in exclude)]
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
    skip = opts.destination if (inside(opts.destination, opts.source)
                                and not same_path(opts.destination, opts.source)) else None
    items = scan(opts.source, opts.recursive, False, skip, progress, cancelled, "Lettura delle date",
                  opts.exclude)
    analysis = Analysis(items)
    if not opts.find_duplicates or not items:
        return analysis

    pool = list(items)
    if opts.compare_destination and os.path.isdir(opts.destination) and not same_path(
            opts.destination, opts.source):
        pool += scan(opts.destination, True, True, None, progress, cancelled,
                      "Lettura della destinazione", opts.exclude)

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


def _shots(items: list[MediaItem]) -> list[list[MediaItem]]:
    """Raggruppa i file della stessa cartella con lo stesso nome base: le Live Photo (HEIC/JPG +
    MOV) o RAW+JPEG sono un unico scatto e devono ricevere lo stesso nome. Prima la foto."""
    by_stem: dict[tuple[str, str], list[MediaItem]] = {}
    for it in items:
        key = (compare_key(os.path.dirname(it.path)), os.path.splitext(it.name)[0].casefold())
        by_stem.setdefault(key, []).append(it)
    shots = []
    for group in by_stem.values():
        group.sort(key=lambda it: (is_video(it.path), it.name.casefold()))
        # due file con la stessa estensione (es. IMG_1.JPG e IMG_1.jpg su un disco che distingue
        # le maiuscole) non possono avere lo stesso nome: il secondo diventa uno scatto a sé
        by_ext: list[list[MediaItem]] = []
        for it in group:
            ext = os.path.splitext(it.name)[1].lower()
            dest = next((sh for sh in by_ext if all(os.path.splitext(o.name)[1].lower() != ext
                                                     for o in sh)), None)
            if dest is None:
                by_ext.append([it])
            else:
                dest.append(it)
        shots.extend(by_ext)
    return shots


def _sidecars(item: MediaItem, listing: dict[str, dict[str, str]]) -> list[tuple[str, str]]:
    """Accessori di `item` nella sua cartella: (percorso, suffisso da mettere dopo il nuovo nome
    base). Riconosce `IMG_1.aae`, `IMG_1.xmp` e `IMG_1.jpg.xmp`."""
    folder = os.path.dirname(item.path)
    if folder not in listing:
        try:
            listing[folder] = {n.casefold(): n for n in os.listdir(folder)}
        except OSError:
            listing[folder] = {}
    names = listing[folder]
    stem, ext = os.path.splitext(item.name)
    found = []
    for sext in SIDECAR_EXTS:
        for candidate, suffix in ((stem + sext, sext), (item.name + sext, ext.lower() + sext)):
            real = names.get(candidate.casefold())
            if real:
                found.append((os.path.join(folder, real), suffix))
    return found


def _is_free(target: str, taken: set[str], reuse: str | None) -> bool:
    return compare_key(target) not in taken and (
        not os.path.exists(target) or (reuse is not None and same_path(target, reuse)))


def plan(opts: Options, items: list[MediaItem]) -> list[Assignment]:
    """Calcola il percorso di arrivo di ogni file evitando collisioni con file esistenti
    e tra file dello stesso piano. I file di uno stesso scatto (stesso nome base nella stessa
    cartella) ricevono lo stesso nome con un contatore comune, e i loro accessori li seguono."""
    naming.validate(opts.name_template, allow_slash=False)
    if opts.folder_template.strip():
        naming.validate(opts.folder_template, allow_slash=True)
    taken: set[str] = set()
    listing: dict[str, dict[str, str]] = {}
    out = []
    counter_always = naming.uses_counter(opts.name_template)
    by_tag = naming.uses_tag(opts.folder_template, opts.name_template)
    for shot in sorted(_shots(items), key=lambda g: (g[0].date, g[0].name)):
        lead = shot[0]  # data, cartella ed etichetta dello scatto sono quelle della foto
        tag = ""
        if by_tag:
            # una sola cartella (la prima etichetta inserita): l'app la mostra sotto tutte le sue etichette
            tags = list(opts.tag_lookup(lead.path)) if opts.tag_lookup else []
            tag = tags[0] if tags else (opts.untagged_folder or "Senza etichetta")
        rel = naming.folder_for(opts.folder_template, lead.date, lead.name, tag)
        folder = os.path.join(opts.destination, *rel.split("/")) if rel else opts.destination
        extras = {}
        seen = set()
        for it in shot:
            extras[it.path] = [sc for sc in _sidecars(it, listing) if compare_key(sc[0]) not in seen]
            seen.update(compare_key(sc[0]) for sc in extras[it.path])
        n = 1 if counter_always else None
        while True:
            base = os.path.splitext(naming.file_name(opts.name_template, lead.date, lead.name, n, tag))[0]
            targets = [(it, os.path.join(folder, base + os.path.splitext(it.name)[1].lower()))
                       for it in shot]
            side = {it.path: [(src, os.path.join(folder, base + suffix)) for src, suffix in extras[it.path]]
                    for it in shot}
            ok = all(_is_free(t, taken, it.path) for it, t in targets) and all(
                _is_free(t, taken, src) for pairs in side.values() for src, t in pairs)
            if ok and len({compare_key(t) for _, t in targets}) == len(targets):
                break
            n = 1 if n is None else n + 1
        for it, target in targets:
            taken.add(compare_key(target))
            taken.update(compare_key(t) for _, t in side[it.path])
            out.append(Assignment(it, target, tag, side[it.path]))
    return out


def _transfer(src: str, dst: str, copy: bool):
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


def execute(opts: Options, assignments: list[Assignment], rejected: list[str],
            progress: Progress | None = None, cancelled: Callable[[], bool] | None = None) -> Result:
    res = Result()
    total = len(assignments) + (len(rejected) if opts.trash_rejected else 0)
    done = 0
    for a in assignments:
        if cancelled and cancelled():
            break
        try:
            if not same_path(a.item.path, a.target):
                os.makedirs(os.path.dirname(a.target), exist_ok=True)
                _transfer(a.item.path, a.target, opts.copy)
            res.done.append(a)
        except Exception as e:  # noqa: BLE001 - mostriamo l'errore all'utente
            res.errors.append((a.item.path, str(e)))
        else:
            for src, dst in a.sidecars:  # gli accessori seguono il file (un loro errore non lo annulla)
                if same_path(src, dst):
                    continue
                try:
                    _transfer(src, dst, opts.copy)
                except Exception as e:  # noqa: BLE001
                    res.errors.append((src, str(e)))
        done += 1
        if progress:
            progress("Copia dei file" if opts.copy else "Spostamento dei file", done, total)
    if not opts.trash_rejected:
        res.rejected = list(rejected)  # restano dove sono
    else:
        # in res.rejected solo quelli finiti davvero nel Cestino (nessuno se si annulla prima)
        for p in rejected:
            if cancelled and cancelled():
                break
            try:
                trash(p)
                res.rejected.append(p)
            except Exception as e:  # noqa: BLE001
                res.errors.append((p, str(e)))
            done += 1
            if progress:
                progress("Spostamento nel Cestino", done, total)
    return res
