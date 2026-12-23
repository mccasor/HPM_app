"""Undoing the last organization: record of what it did, kept on disk, and the way back.

The record is written line by line while the files are moved, each one before it is touched: if the app is
closed halfway, what was done can still be undone. It is never trusted blindly: every file is checked
again, and those modified, moved or whose place is taken are left alone."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from ..i18n import tr
from .fsutil import transfer, trash, volume_present

FORMAT = 1
FILE_NAME = "last-organization.jsonl"
_MTIME_TOLERANCE = 2  # seconds: FAT and exFAT drives round the date of the files
_SYSTEM_FILES = {".ds_store", "thumbs.db"}  # created by themselves in folders that are only looked at


class Journal:
    """Written by `organizer.execute`. It takes the place of the previous record only when the first file
    has really been organized: an attempt that does nothing doesn't lose the undo of the one before."""

    def __init__(self, path: str, source: str, destination: str, copy: bool):
        self.path = path
        self._new = path + ".new"
        self._committed = False
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self._f = open(self._new, "w", encoding="utf-8")
        self._write(format=FORMAT, date=datetime.now().isoformat(timespec="seconds"), source=source,
                    destination=destination, copy=copy)

    def _write(self, **line):
        self._f.write(json.dumps(line) + "\n")
        self._f.flush()

    def make_folder(self, folder: str):
        """Creates the folder, recording those that didn't exist."""
        new = []
        while not os.path.exists(folder) and os.path.dirname(folder) != folder:
            new.append(folder)
            folder = os.path.dirname(folder)
        for d in reversed(new):
            self._write(folder=d)
            os.makedirs(d, exist_ok=True)

    def before(self, src: str, dst: str, shot: str, main: bool):
        """`shot`: the files that must stay together have the same one; `main`: photo or video, not one of
        their companion files."""
        st = os.stat(src)
        self._write(src=src, dst=dst, size=st.st_size, mtime=st.st_mtime, shot=shot, main=main)

    def done(self):
        if not self._committed:
            self._f.close()
            os.replace(self._new, self.path)
            self._f = open(self.path, "a", encoding="utf-8")
            self._committed = True

    def dated(self, mtime: float):
        """The last file is about to be given another date, after being put in its place."""
        self._write(dated=mtime)

    def failed(self):
        """The last file was not organized."""
        self._write(failed=True)

    def trashed(self):
        self._write(trashed=True)

    def close(self):
        self._f.close()
        if not self._committed:
            os.remove(self._new)


@dataclass
class Move:
    src: str   # where it was
    dst: str   # where the organization put it
    size: int
    mtime: float
    shot: str
    main: bool
    dated: float | None = None  # date given to the file after putting it there, if changed


@dataclass
class Record:
    date: datetime
    source: str
    destination: str
    copy: bool
    moves: list[Move] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)  # created by the organization
    trashed: int = 0                                  # duplicates moved to the trash


@dataclass
class Check:
    ready: list[Move] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (file, why)
    retry: bool = False  # some of the skipped ones may be undone later (place freed, drive connected)

    @property
    def files(self) -> int:
        return sum(m.main for m in self.ready)


@dataclass
class Undone:
    pairs: list[tuple[str, str]] = field(default_factory=list)  # photos and videos: (where they were put, where they are)
    skipped: list[tuple[str, str]] = field(default_factory=list)


def load(path: str) -> Record | None:
    """The last organization, None if there is nothing to undo."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        head = json.loads(lines[0])
        if head["format"] != FORMAT:
            return None
        rec = Record(datetime.fromisoformat(head["date"]), head["source"], head["destination"], head["copy"])
        for text in lines[1:]:
            try:
                line = json.loads(text)
            except ValueError:
                continue  # half-written line: the app was interrupted there, before touching the file
            if "src" in line:
                rec.moves.append(Move(**line))
            elif "folder" in line:
                rec.folders.append(line["folder"])
            elif "failed" in line and rec.moves:
                rec.moves.pop()
            elif "dated" in line and rec.moves:
                rec.moves[-1].dated = line["dated"]
            elif "trashed" in line:
                rec.trashed += 1
        return rec if rec.moves else None
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None


def discard(path: str):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _problem(m: Move, copy: bool) -> tuple[str, bool]:
    """Why the file can't be put back ("" if it can), and whether it may be possible later."""
    if not volume_present(m.dst) or not volume_present(m.src):
        return tr("its drive is not connected"), True
    st = os.stat(m.dst)
    # interrupted before giving it the new date, it still has the original one
    if st.st_size != m.size or not any(abs(st.st_mtime - t) <= _MTIME_TOLERANCE for t in (m.dated, m.mtime)
                                       if t is not None):
        return tr("modified after the organization"), False
    if copy and not os.path.exists(m.src):
        return tr("the original is no longer there: the copy stays"), False
    if copy:
        original = os.stat(m.src)  # e.g. another memory card, with a photo of the same name
        if original.st_size != m.size or abs(original.st_mtime - m.mtime) > _MTIME_TOLERANCE:
            return tr("the original has changed: the copy stays"), False
    if not copy and os.path.exists(m.src):
        return tr("there is another file in its previous place"), True
    return "", False


def check(rec: Record, cancelled: Callable[[], bool] | None = None) -> Check:
    """What can be undone now. The files of a shot (Live Photo, RAW+JPEG, companion files) go back all
    together or not at all, otherwise they would no longer have the same name."""
    out = Check()
    shots: dict[str, list[Move]] = {}
    for m in rec.moves:
        shots.setdefault(m.shot, []).append(m)
    for moves in shots.values():
        if cancelled and cancelled():
            break
        present, blocked = [], []
        for m in moves:
            if not os.path.exists(m.dst) and volume_present(m.dst):
                if not os.path.exists(m.src):
                    out.skipped.append((m.dst, tr("no longer there: moved or deleted")))
                # otherwise it is already in its place (undone before, or never moved)
                continue
            try:
                why, later = _problem(m, rec.copy)
            except OSError as e:
                why, later = str(e), True
            present.append(m)
            if why:
                blocked.append(m)
                out.skipped.append((m.dst, why))
                out.retry |= later
        if blocked:
            name = os.path.basename(blocked[0].dst)
            out.skipped += [(m.dst, tr("stays together with “{name}”", name=name)) for m in present
                            if m not in blocked]
        else:
            out.ready += present
    return out


def _remove_empty(folders: list[str]):
    """Removes the created folders, only if nothing is left in them."""
    for d in sorted(folders, key=len, reverse=True):  # the inner ones first
        try:
            names = os.listdir(d)
            if all(n.casefold() in _SYSTEM_FILES for n in names):
                for n in names:
                    os.remove(os.path.join(d, n))
                os.rmdir(d)
        except OSError:
            pass


def undo(path: str, rec: Record, progress: Callable[..., None] | None = None,
         cancelled: Callable[[], bool] | None = None) -> Undone:
    """Puts the files back (or moves the copies to the trash). The record is deleted when nothing else can
    be undone; otherwise it stays, and what has already gone back is not touched again."""
    todo = check(rec)
    out = Undone(skipped=todo.skipped)
    retry = todo.retry
    phase = tr("Moving to the trash") if rec.copy else tr("Putting the files back")
    weights = [1 if rec.copy else m.size + (1 << 18) for m in todo.ready]
    work, total_work = 0, sum(weights)
    for i, (m, weight) in enumerate(zip(todo.ready, weights)):
        if cancelled and cancelled():
            retry = True
            break
        try:
            if rec.copy:
                trash(m.dst)
            else:
                os.makedirs(os.path.dirname(m.src), exist_ok=True)
                transfer(m.dst, m.src, False)
                if m.dated is not None:
                    try:
                        os.utime(m.src, (m.mtime, m.mtime))
                    except OSError:
                        pass
        except Exception as e:  # noqa: BLE001 - shown to the user
            out.skipped.append((m.dst, str(e) or type(e).__name__))
            retry = True
        else:
            if m.main:
                out.pairs.append((m.dst, m.src))
        work += weight
        if progress:
            progress(phase, i + 1, len(todo.ready), (work, total_work))
    _remove_empty(rec.folders)
    if not retry:
        discard(path)
    return out
