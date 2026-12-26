"""Analysis of the source folder, move plan and its execution."""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from ..i18n import tr
from . import duplicates, naming
from .tags import tag_label
from .fsutil import compare_key, inside, same_path, transfer, trash
from .media import file_date, filename_date, image_size, is_video, iter_media, media_date
from .private import excluded
from .undo_organize import Journal

Progress = Callable[..., None]  # (phase, done, total[, (work done, total work)])

# companion files of a photo: edits made in Photos (.aae) and XMP metadata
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
    copy: bool = False                    # False = move
    find_duplicates: bool = True
    threshold: int = duplicates.SENSITIVITY["very similar"]
    compare_destination: bool = False
    trash_rejected: bool = False          # False = the discarded files stay where they are
    # tags ({tag} placeholder)
    tag_lookup: Callable[[str], list[str]] | None = None
    untagged_folder: str = ""  # "" = the default name; photos with several tags go in the first one added
    exclude: tuple[str, ...] = ()         # folders not to touch nor show (e.g. the private photos)
    # keys (compare_key) of photos that are no longer there but still have tags, albums or faces: their names
    # are not given to other photos, which would get those data
    reserved: frozenset[str] = frozenset()


@dataclass
class Analysis:
    items: list[MediaItem]                         # files to import (source)
    groups: list[list[MediaItem]] = field(default_factory=list)  # groups of duplicates/similar photos


@dataclass
class Assignment:
    item: MediaItem
    target: str
    tag: str = ""
    sidecars: list[tuple[str, str]] = field(default_factory=list)  # (companion file, its destination)


@dataclass
class Result:
    done: list[Assignment] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)


def scan(root: str, recursive: bool, in_dest: bool, skip: str | None, progress: Progress | None,
          cancelled: Callable[[], bool] | None, phase: str, exclude: tuple[str, ...] = ()) -> list[MediaItem]:
    paths = [p for p in iter_media(root, recursive)
             if not (skip and inside(p, skip)) and not excluded(p, root, exclude)]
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
        raise ValueError(tr("The source folder doesn't exist"))
    # if the destination is inside the source, files already organized must not be shuffled again
    skip = opts.destination if (inside(opts.destination, opts.source)
                                and not same_path(opts.destination, opts.source)) else None
    items = scan(opts.source, opts.recursive, False, skip, progress, cancelled, tr("Reading dates"),
                  opts.exclude)
    analysis = Analysis(items)
    if not opts.find_duplicates or not items:
        return analysis

    pool = list(items)
    if opts.compare_destination and os.path.isdir(opts.destination) and not same_path(
            opts.destination, opts.source):
        # the source may be inside the destination: a file is not a duplicate of itself
        mine = {compare_key(it.path) for it in items}
        pool += [m for m in scan(opts.destination, True, True, None, progress, cancelled,
                                 tr("Reading the destination"), opts.exclude) if compare_key(m.path) not in mine]

    groups = duplicates.group_similar(
        [it.path for it in pool], opts.threshold,
        progress=(lambda d, t: progress(tr("Looking for duplicates"), d, t)) if progress else None,
        cancelled=cancelled)
    if cancelled and cancelled():
        raise Cancelled()
    for g in groups:
        members = [pool[i] for i in g]
        if all(m.in_destination for m in members):
            continue  # duplicates that are only in the destination: we don't touch them
        for m in members:
            m.pixels = image_size(m.path)
        members.sort(key=lambda m: (m.in_destination is False, m.date, m.name))
        analysis.groups.append(members)
    return analysis


def trash_duplicates(groups: list[list[MediaItem]], rejected: list[str], progress: Progress | None = None,
                     cancelled: Callable[[], bool] | None = None) -> Result:
    """Moves the discarded duplicates to the trash. If the photos to keep of a group have disappeared in
    the meantime (moved, drive disconnected), the others of that group are not touched."""
    return execute(Options("", "", trash_rejected=True), [], rejected, progress, cancelled, groups=groups)


def _without_kept(groups: list[list[MediaItem]], rejected: list[str], placed: dict[str, str]) -> set[str]:
    """Discarded photos of the groups in which none of the photos to keep exists any more. `placed`: where
    the organized files are now."""
    drop, lost = set(rejected), set()
    for g in groups:
        kept = [m.path for m in g if m.path not in drop]
        if kept and not any(os.path.isfile(p) or os.path.isfile(placed.get(p, p)) for p in kept):
            lost.update(m.path for m in g if m.path in drop)
    return lost


def heirs(groups: list[list[MediaItem]], rejected, gone, placed=()) -> list[tuple[str, list[str]]]:
    """For each discarded photo that is `gone`, the photos kept in its group: they get its tags, and the
    first one its place in the albums. `placed`: previous paths of the files just organized."""
    drop, gone, placed = set(rejected), set(gone), set(placed)
    out = []
    for g in groups:
        kept = [m.path for m in g if m.path not in drop and (m.path in placed or os.path.exists(m.path))]
        if kept:
            out += [(m.path, kept) for m in g if m.path in gone]
    return out


def default_keep(group: list[MediaItem]) -> set[str]:
    """By default the best version is kept (more pixels, then larger); if a copy is already in the
    destination, that one is kept."""
    in_dest = [m for m in group if m.in_destination]
    if in_dest:
        return {in_dest[0].path}
    best = duplicates.best_index(
        ((m.pixels[0] * m.pixels[1]) if m.pixels else 0, m.size, -i) for i, m in enumerate(group))
    return {group[best].path}


def _shots(items: list[MediaItem]) -> list[list[MediaItem]]:
    """Groups files in the same folder with the same base name: Live Photos (HEIC/JPG + MOV) or
    RAW+JPEG are a single shot and must get the same name. The photo comes first."""
    by_stem: dict[tuple[str, str], list[MediaItem]] = {}
    for it in items:
        key = (compare_key(os.path.dirname(it.path)), os.path.splitext(it.name)[0].casefold())
        by_stem.setdefault(key, []).append(it)
    shots = []
    for group in by_stem.values():
        group.sort(key=lambda it: (is_video(it.path), it.name.casefold()))
        # two files with the same extension (e.g. IMG_1.JPG and IMG_1.jpg on a case-sensitive drive)
        # can't have the same name: the second one becomes a shot of its own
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
    """Companion files of `item` in its folder: (path, suffix to put after the new base name).
    Recognizes `IMG_1.aae`, `IMG_1.xmp` and `IMG_1.jpg.xmp`."""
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


def _is_free(target: str, taken: set[str], reuse: str | None, reserved: frozenset[str] = frozenset()) -> bool:
    key = compare_key(target)
    if key in taken:
        return False
    if reuse is not None and same_path(target, reuse):
        return True
    return key not in reserved and not os.path.exists(target)


def _own_number(base_name: Callable[[int | None], str], lead: MediaItem, folder: str,
                first: int | None, start: int) -> int | None:
    """The number (from `first` up to `start`) that `lead` already has in `folder`, otherwise `start`."""
    if not same_path(os.path.dirname(lead.path), folder):
        return start
    stem = os.path.splitext(lead.name)[0]
    if compare_key(stem) == compare_key(base_name(first)):
        return first
    for digits in set(re.findall(r"\d+", stem)):
        # with the date in the name the number may be attached to other digits: all the endings are tried
        for i in range(len(digits)):
            for j in range(i + 1, min(len(digits), i + 7) + 1):
                n = int(digits[i:j])
                if 0 < n < start and compare_key(stem) == compare_key(base_name(n)):
                    return n
    return start


def plan(opts: Options, items: list[MediaItem]) -> list[Assignment]:
    """Computes the target path of each file avoiding collisions with existing files and between
    files of the same plan. The files of one shot (same base name in the same folder) get the same name
    with a shared counter, and their companion files follow them."""
    naming.validate(opts.name_template, allow_slash=False)
    if opts.folder_template.strip():
        naming.validate(opts.folder_template, allow_slash=True)
    taken: set[str] = set()
    listing: dict[str, dict[str, str]] = {}
    out = []
    counter_always = naming.uses_counter(opts.name_template)
    # where to start counting for the names already used: with thousands of photos of the same month, trying
    # all the numbers from 1 for each one would take minutes
    following: dict[tuple, int] = {}
    by_tag = naming.uses_tag(opts.folder_template, opts.name_template)
    for shot in sorted(_shots(items), key=lambda g: (g[0].date, g[0].name)):
        lead = shot[0]  # date, folder and tag of the shot are those of the photo
        tag = ""
        if by_tag:
            # one folder only (the first tag added): the app shows it under all its tags
            tags = list(opts.tag_lookup(lead.path)) if opts.tag_lookup else []
            tag = tag_label(tags[0]) if tags else (opts.untagged_folder or tr("Untagged"))
        rel = naming.folder_for(opts.folder_template, lead.date, lead.name, tag)
        folder = os.path.join(opts.destination, *rel.split("/")) if rel else opts.destination
        extras = {}
        seen = set()
        for it in shot:
            extras[it.path] = [sc for sc in _sidecars(it, listing) if compare_key(sc[0]) not in seen]
            seen.update(compare_key(sc[0]) for sc in extras[it.path])

        def base_name(n):
            return os.path.splitext(naming.file_name(opts.name_template, lead.date, lead.name, n, tag))[0]

        n = 1 if counter_always else None
        kinds = sorted({os.path.splitext(it.name)[1].lower() for it in shot}
                       | {suffix for pairs in extras.values() for _, suffix in pairs})
        series = (compare_key(os.path.join(folder, base_name(n))), *kinds)
        if series in following:
            # the lower numbers are taken, unless this file is the one that has it
            n = _own_number(base_name, lead, folder, n, following[series])
        while True:
            base = base_name(n)
            targets = [(it, os.path.join(folder, base + os.path.splitext(it.name)[1].lower()))
                       for it in shot]
            side = {it.path: [(src, os.path.join(folder, base + suffix)) for src, suffix in extras[it.path]]
                    for it in shot}
            ok = all(_is_free(t, taken, it.path, opts.reserved) for it, t in targets) and all(
                _is_free(t, taken, src) for pairs in side.values() for src, t in pairs)
            if ok and len({compare_key(t) for _, t in targets}) == len(targets):
                break
            n = 1 if n is None else max(n + 1, following.get(series, 0))
        following[series] = max(following.get(series, 1), n or 1)
        for it, target in targets:
            taken.add(compare_key(target))
            taken.update(compare_key(t) for _, t in side[it.path])
            out.append(Assignment(it, target, tag, side[it.path]))
    return out


def _existing(path: str) -> str:
    """`path` or its nearest folder that exists."""
    path = os.path.abspath(path)
    while not os.path.exists(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    return path


class _Volumes:
    """Tells whether a file has to be written again in the destination or only changes its path."""

    def __init__(self, opts: Options):
        self.copy = opts.copy
        self.dest = self._device(_existing(opts.destination)) if opts.destination else None
        self.devices: dict[str, int | None] = {}

    @staticmethod
    def _device(path: str) -> int | None:
        try:
            return os.stat(path).st_dev
        except OSError:
            return None

    def writes(self, a: Assignment) -> bool:
        if same_path(a.item.path, a.target):
            return False
        folder = os.path.dirname(a.item.path)
        if folder not in self.devices:
            self.devices[folder] = self._device(folder)
        return self.copy or self.devices[folder] != self.dest


@dataclass
class Summary:
    """What is about to happen, to show before confirming."""
    photos: int
    videos: int
    size: int               # bytes of all the files
    needed: int             # bytes to write in the destination (0 if the files only change folder)
    free: int | None        # free bytes in the destination, None if unknown
    new_folders: list[str]  # folders to create, relative to the destination

    @property
    def enough_space(self) -> bool:
        return self.free is None or self.needed <= self.free


def total_size(paths) -> int:
    size = 0
    for p in paths:
        try:
            size += os.path.getsize(p)
        except OSError:
            pass
    return size


def summarize(opts: Options, assignments: list[Assignment]) -> Summary:
    volumes = _Volumes(opts)
    size = needed = 0
    for a in assignments:
        n = a.item.size + total_size(src for src, _ in a.sidecars)
        size += n
        needed += n if volumes.writes(a) else 0
    try:
        free = shutil.disk_usage(_existing(opts.destination)).free
    except OSError:
        free = None
    folders = dict.fromkeys(os.path.dirname(a.target) for a in assignments)
    new = [os.path.relpath(f, opts.destination).replace(os.sep, "/") for f in folders if not os.path.isdir(f)]
    videos = sum(1 for a in assignments if is_video(a.item.path))
    return Summary(len(assignments) - videos, videos, size, needed, free, [f for f in new if f != "."])


def _place(src: str, dst: str, copy: bool, journal: Journal | None, shot: str, main: bool):
    """Moves or copies a file to its new place, recording it so that it can be undone."""
    if journal is None:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        transfer(src, dst, copy)
        return
    journal.make_folder(os.path.dirname(dst))
    journal.before(src, dst, shot, main)
    try:
        transfer(src, dst, copy)
    except BaseException:
        journal.failed()
        raise
    journal.done()


def _weak_date(item: MediaItem) -> bool:
    """The date of the file is only in its name or in its file date: moving or copying it may lose it."""
    try:
        return item.date in (filename_date(item.path), file_date(item.path))
    except (OSError, ValueError, OverflowError):
        return False


def _keep_date(item: MediaItem, target: str, journal: Journal | None):
    """If the new name no longer has the shooting date, it is kept as the date of the file."""
    try:
        if (filename_date(target) or file_date(target)).date() == item.date.date():
            return
        when = item.date.timestamp()
        if journal:
            journal.dated(when)
        os.utime(target, (when, when))
    except (OSError, ValueError, OverflowError):
        pass  # the file has been organized anyway


def execute(opts: Options, assignments: list[Assignment], rejected: list[str],
            progress: Progress | None = None, cancelled: Callable[[], bool] | None = None,
            journal_path: str = "", groups: list[list[MediaItem]] = ()) -> Result:
    """`journal_path`: where to record what is done, for `undo_organize`. `groups`: those of the duplicates;
    the discarded photos are not touched if the ones to keep have disappeared."""
    if not journal_path:
        return _execute(opts, assignments, rejected, progress, cancelled, None, groups)
    journal = Journal(journal_path, opts.source, opts.destination, opts.copy)
    try:
        return _execute(opts, assignments, rejected, progress, cancelled, journal, groups)
    finally:
        journal.close()


def _execute(opts: Options, assignments: list[Assignment], rejected: list[str], progress: Progress | None,
             cancelled: Callable[[], bool] | None, journal: Journal | None,
             groups: list[list[MediaItem]]) -> Result:
    res = Result()
    total = len(assignments) + (len(rejected) if opts.trash_rejected else 0)
    done = 0
    # a rename takes the same time for any file, a copy depends on the bytes (plus something for each file)
    volumes = _Volumes(opts)
    weights = [a.item.size + (1 << 18) if volumes.writes(a) else 1 for a in assignments]
    work, total_work = 0, sum(weights)
    for a, weight in zip(assignments, weights):
        if cancelled and cancelled():
            break
        shot = os.path.splitext(a.target)[0]
        try:
            if not same_path(a.item.path, a.target):
                weak = _weak_date(a.item)
                _place(a.item.path, a.target, opts.copy, journal, shot, True)
                if weak:
                    _keep_date(a.item, a.target, journal)
            res.done.append(a)
        except Exception as e:  # noqa: BLE001 - the error is shown to the user
            res.errors.append((a.item.path, str(e)))
        else:
            for src, dst in a.sidecars:  # companion files follow the file (an error on them doesn't undo it)
                if same_path(src, dst):
                    continue
                try:
                    _place(src, dst, opts.copy, journal, shot, False)
                except Exception as e:  # noqa: BLE001
                    res.errors.append((src, str(e)))
        done += 1
        work += weight
        if progress:
            progress(tr("Copying files") if opts.copy else tr("Moving files"), done, total, (work, total_work))
    if not opts.trash_rejected:
        res.rejected = list(rejected)  # they stay where they are
    else:
        # res.rejected only has those that really ended up in the trash (none if cancelled before)
        lost = _without_kept(groups, rejected, {a.item.path: a.target for a in res.done})
        for p in rejected:
            if cancelled and cancelled():
                break
            if p in lost:
                res.errors.append((p, tr("not touched: the photo to keep is no longer there")))
                continue
            try:
                trash(p)
                res.rejected.append(p)
                if journal:
                    journal.trashed()
            except Exception as e:  # noqa: BLE001
                res.errors.append((p, str(e)))
            done += 1
            if progress:
                progress(tr("Moving to the trash"), done, total)
    return res
