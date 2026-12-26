"""Crash reports: text files that the user can send, in the `crash_log` folder of the library.

While the app runs, a session file in the app data holds the last operations, written at once because after
a crash there is no time left; Python adds to it where the code was if the crash is native (Qt, drivers,
the system). Closing normally deletes the file: one found at startup is a crash, and becomes a report.
Errors of the Python code, which don't close the app, are reported immediately.

Nothing is sent, and the reports have no names of photos, folders or people: see `scrub`.
"""
from __future__ import annotations

import faulthandler
import os
import platform
import re
import sys
import threading
import time
import traceback
from datetime import datetime

from .media import MEDIA_EXT

FOLDER = "crash_log"
SHUTDOWN = "the system is shutting down"
MAX_REPORTS = 20    # in a folder: the oldest ones are deleted
MAX_ERRORS = 10     # different errors reported in a session
KEPT_LINES = 150    # last operations in a report
FROZEN_AFTER = 15   # seconds without a sign of life from the window

_EXTS = "|".join(sorted((e.lstrip(".") for e in MEDIA_EXT), key=len, reverse=True))
_START = r"(?:\\\\\?\\|(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\\w|/(?:Users|home|Volumes|private|var|tmp|mnt|media|run)/)"
_QUOTED = re.compile(rf"(['\"])({_START}.*?)\1")
_BARE = re.compile(rf"{_START}[^\"\n]*")
_NAME = re.compile(rf"[^\\/:*?\"'<>|\n]*[^\s\\/:*?\"'<>|]\.({_EXTS})\b", re.IGNORECASE)
_CODE = re.compile(r".*[\\/]((?:hpm|site-packages|Lib|lib)[\\/][^'\"\n]*?\.pyw?)", re.DOTALL)
_FATAL = ("Fatal Python error", "Windows fatal exception")
_STRINGS = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")
# their messages only quote names in the code; in the others there may be a tag or a person
_PLAIN = (AttributeError, NameError, TypeError, ImportError, IndexError)


def _hide_path(path: str) -> str:
    code = _CODE.match(path)
    if code:
        return code[1] + path[code.end():]
    ext = os.path.splitext(path.rstrip())[1]
    return "<path>" + (ext if re.fullmatch(r"\.\w{1,5}", ext) else "")


def scrub(text: str) -> str:
    """Without the paths (only the kind of file is left) and the names of the photos."""
    text = _QUOTED.sub(lambda m: m[1] + _hide_path(m[2]) + m[1], text)
    text = _BARE.sub(lambda m: _hide_path(m[0]), text)
    return _NAME.sub(lambda m: f"<file>.{m[1]}", text)


def describe(error: BaseException) -> str:
    """Like the usual traceback, without personal data."""
    parts: list[str] = []
    seen: set[int] = set()
    e: BaseException | None = error
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        text = str(e)
        if not isinstance(e, _PLAIN):
            text = _STRINGS.sub("'…'", text)
        where = "".join(f"  File \"{f.filename}\", line {f.lineno}, in {f.name}\n"
                        for f in traceback.extract_tb(e.__traceback__))
        parts.append(scrub(f"{where}{type(e).__name__}: {text}\n"))
        e = e.__cause__ or (None if e.__suppress_context__ else e.__context__)
    return "\nwhich led to:\n".join(reversed(parts))


def system_info(version: str) -> str:
    return "\n".join((
        f"Home Photo Manager {version}" + ("" if getattr(sys, "frozen", False) else " (from source)"),
        f"System: {platform.platform()} {platform.machine()}",
        f"Python {platform.python_version()}, started {datetime.now():%Y-%m-%d %H:%M:%S}", ""))


def boot_time() -> float:
    """When the computer was turned on: a session from before was closed with it (e.g. a power cut)."""
    try:
        if sys.platform == "win32":
            import ctypes
            ticks = ctypes.windll.kernel32.GetTickCount64
            ticks.restype = ctypes.c_ulonglong
            return time.time() - ticks() / 1000
        if sys.platform == "darwin":
            import subprocess
            out = subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True, timeout=5).stdout
            return float(re.search(r"sec = (\d+)", out)[1])
    except Exception:  # noqa: BLE001 - not known: the session is reported
        pass
    return 0.0


def _lock(fd: int) -> bool:
    """On Windows an open file can't be renamed by others, which is enough (see `_in_use`)."""
    if sys.platform == "win32":
        return True
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _in_use(path: str) -> bool:
    """The session is of another window of the app that is still open."""
    if sys.platform == "win32":
        try:
            os.rename(path, path + ".old")
            os.rename(path + ".old", path)
            return False
        except OSError:
            return True
    fd = os.open(path, os.O_RDWR)
    try:
        return not _lock(fd)
    finally:
        os.close(fd)


class CrashLog:
    def __init__(self, data_dir: str, version: str):
        self.sessions = os.path.join(data_dir, "sessions")
        self.fallback = os.path.join(data_dir, FOLDER)  # without a library, or if it can't be reached
        self.version = version
        self.folder = self.fallback
        self._info = system_info(version)
        self._notes: list[str] = []
        self._reported: set[str] = set()
        self._lock = threading.Lock()
        self._fd: int | None = None
        self._path = ""
        self._alive = time.monotonic()
        self._stop = threading.Event()

    # --- the session -----------------------------------------------------------
    def start(self):
        os.makedirs(self.sessions, exist_ok=True)
        self._path = os.path.join(self.sessions, f"{datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}.log")
        self._fd = os.open(self._path, os.O_CREAT | os.O_RDWR | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
        _lock(self._fd)
        os.write(self._fd, self._info.encode())
        faulthandler.enable(self._fd, all_threads=True)

    def note(self, text: str):
        """An operation, to know what was going on. Never with names: tags and people can't be recognized."""
        line = f"{datetime.now():%H:%M:%S} {scrub(text)}"
        with self._lock:
            if self._notes and self._notes[-1][9:] == line[9:]:
                return
            self._notes.append(line)
            del self._notes[:-KEPT_LINES]
            if self._fd is not None:
                try:
                    os.write(self._fd, (line + "\n").encode("utf-8", "replace"))
                except OSError:  # full disk
                    pass

    def end(self):
        """Closed normally: nothing to report."""
        self._stop.set()
        with self._lock:
            fd, self._fd = self._fd, None
        if fd is None:
            return
        faulthandler.disable()
        os.close(fd)
        try:
            os.remove(self._path)
        except OSError:
            pass

    # --- a window that doesn't answer -------------------------------------------
    def alive(self):
        """To be called every few seconds by the thread of the window."""
        self._alive = time.monotonic()

    def watch(self, thread_id: int, every: float = 3.0):
        """If the window stops answering, notes where the code is: the user may close it by force."""
        def look():
            told = False
            last = time.monotonic()
            while not self._stop.wait(every):
                now = time.monotonic()
                if now - last > every * 3:  # the computer was asleep
                    self._alive = now
                last = now
                stuck = now - self._alive > FROZEN_AFTER
                if stuck and not told:
                    frame = sys._current_frames().get(thread_id)
                    where = "".join(f"  File \"{f.filename}\", line {f.lineno}, in {f.name}\n"
                                    for f in traceback.extract_stack(frame)) if frame else ""
                    self.note(f"the window has not answered for {FROZEN_AFTER} seconds, it is in:\n{where}")
                elif told and not stuck:
                    self.note("the window answers again")
                told = stuck
        threading.Thread(target=look, name="crashlog", daemon=True).start()

    # --- reports ----------------------------------------------------------------
    def set_library(self, root: str):
        """The reports go in the library; those made while it couldn't be reached are moved there."""
        if not root or not os.path.isdir(root):
            self.folder = self.fallback
            return
        self.folder = os.path.join(root, FOLDER)
        if os.path.isdir(self.fallback):
            for name in _reports(self.fallback):
                old = os.path.join(self.fallback, name)
                try:
                    with open(old, encoding="utf-8") as f:
                        text = f.read()
                    if self._save(name, text, only_library=True):
                        os.remove(old)
                except OSError:
                    pass

    def _save(self, name: str, text: str, only_library: bool = False) -> str:
        """Path of the report, "" if it couldn't be written."""
        for folder in (self.folder,) if only_library else (self.folder, self.fallback):
            stem, ext = os.path.splitext(name)
            try:
                if folder != self.fallback and not os.path.isdir(os.path.dirname(folder)):
                    continue  # the drive of the library was disconnected: its folder isn't made again
                os.makedirs(folder, exist_ok=True)
                path, n = os.path.join(folder, name), 1
                while os.path.exists(path):
                    n += 1
                    path = os.path.join(folder, f"{stem}-{n}{ext}")
                with open(path, "x", encoding="utf-8") as f:
                    f.write(text)
                for old in _reports(folder)[:-MAX_REPORTS]:
                    os.remove(os.path.join(folder, old))
                return path
            except OSError:
                continue
        return ""

    def error(self, error: BaseException, where: str = "") -> str:
        """Reports an error of the code, once per session. Returns the path, "" if already reported."""
        text = describe(error)
        with self._lock:
            if text in self._reported or len(self._reported) >= MAX_ERRORS:
                return ""
            self._reported.add(text)
            notes = "\n".join(self._notes)
        path = self._save(f"error-{datetime.now():%Y-%m-%d_%H-%M-%S}.txt",
                          f"{self._info}\nERROR{' in ' + where if where else ''} (the app went on)\n\n{text}\n"
                          f"LAST OPERATIONS\n\n{notes}\n")
        self.note(f"error reported: {type(error).__name__}")
        return path

    def collect(self) -> list[str]:
        """Turns the sessions that didn't end into reports. Returns their paths."""
        made = []
        try:
            names = sorted(n for n in os.listdir(self.sessions) if n.endswith(".log"))
        except OSError:
            return []
        for name in names:
            path = os.path.join(self.sessions, name)
            if path == self._path or _in_use(path):
                continue
            try:
                when = datetime.fromtimestamp(os.path.getmtime(path))
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = f.read()
                turned_off = text.rstrip().endswith(SHUTDOWN) or \
                    (when.timestamp() < boot_time() and not any(x.startswith(_FATAL) for x in text.splitlines()))
                report = "" if turned_off else self._save(f"crash-{when:%Y-%m-%d_%H-%M-%S}.txt",
                                                          _crash_report(text, when))
                if report:
                    made.append(report)
                os.remove(path)
            except OSError:
                continue
        return made


def _reports(folder: str) -> list[str]:
    """Only our files, the oldest first."""
    names = [n for n in os.listdir(folder) if re.fullmatch(r"(crash|error)-\d{4}-[\d_-]+\.txt", n)]
    return sorted(names, key=lambda n: n.split("-", 1)[1])


def _crash_report(session: str, when: datetime) -> str:
    lines = session.splitlines()
    marks = [i for i, x in enumerate(lines) if x.startswith(_FATAL)]
    went_on = bool(marks) and any(re.match(r"\d\d:\d\d:\d\d ", x) for x in lines[marks[-1]:])
    if not marks or went_on:  # an exception of Windows that was handled is only one of the things that happened
        cause = ("No trace of the code: closed by force (e.g. from the Task Manager), by the system, "
                 "or by a crash that leaves none."
                 + (" An earlier exception, which didn't close the app, is below." if went_on else ""))
        crash, before = "", lines[3:]
    else:
        first, last = marks[0], marks[-1]
        cause, crash, before = lines[last], "\n".join(lines[max(first, last - 200):last + 400]), lines[3:first]
    return scrub("\n".join((*lines[:3], f"Last sign of life: {when:%Y-%m-%d %H:%M:%S}", "", f"CRASH: {cause}", "",
                            "LAST OPERATIONS", "", *before[-KEPT_LINES:], "", *(["WHERE", "", crash, ""] if crash else []))))


# --- the one of the app -----------------------------------------------------------
_log: CrashLog | None = None


def install(log: CrashLog):
    """Starts the session and catches the errors that nobody handles, in every thread."""
    global _log
    _log = log
    log.start()
    old_main, old_thread = sys.excepthook, threading.excepthook

    def main_hook(kind, value, tb):
        if not issubclass(kind, KeyboardInterrupt):
            log.error(value.with_traceback(tb) if value is not None else kind())
        if sys.stderr is not None:  # None in the packaged app
            old_main(kind, value, tb)

    def thread_hook(args):
        if args.exc_value is not None and not issubclass(args.exc_type, SystemExit):
            log.error(args.exc_value, "a background thread")
        if sys.stderr is not None:
            old_thread(args)

    sys.excepthook, threading.excepthook = main_hook, thread_hook


def current() -> CrashLog | None:
    return _log


def note(text: str):
    if _log:
        _log.note(text)


def error(e: BaseException, where: str = ""):
    if _log:
        _log.error(e, where)
