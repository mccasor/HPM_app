"""Crash reports. The crashes are real, in another process; everything is in temporary folders."""
import os
import subprocess
import sys
import threading
import time

import pytest

from hpm.core import crashlog
from hpm.core.crashlog import FOLDER, SHUTDOWN, CrashLog, describe, scrub

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def run(code, folder):
    subprocess.run([sys.executable, "-c", f"import sys\nfrom hpm.core import crashlog\nlog = crashlog.CrashLog("
                    f"sys.argv[1], '9.9')\ncrashlog.install(log)\n{code}", str(folder)],
                   cwd=ROOT, capture_output=True, timeout=60)


@pytest.fixture
def library(tmp_path):
    lib = tmp_path / "Foto di Maria"
    lib.mkdir()
    return lib


def test_native_crash_becomes_a_report_in_the_library(tmp_path, library):
    run("crashlog.note('delete 3 items')\nimport faulthandler\ndef boom():\n    faulthandler._read_null()\nboom()", tmp_path)
    log = CrashLog(str(tmp_path), "9.9")
    log.set_library(str(library))
    report, = log.collect()
    assert os.path.dirname(report) == str(library / FOLDER)
    text = read(report)
    assert "Home Photo Manager 9.9" in text and "delete 3 items" in text and "in boom" in text
    assert "CRASH: Windows fatal exception" in text or "CRASH: Fatal Python error" in text
    assert "Maria" not in text
    assert log.collect() == [] and os.listdir(tmp_path / "sessions") == []  # told once


@pytest.mark.skipif(sys.platform != "win32", reason="exceptions of Windows")
def test_a_handled_exception_is_not_the_crash(tmp_path):
    run("import ctypes, os\ntry:\n    ctypes.string_at(1)\nexcept OSError:\n    crashlog.note('went on')\nos._exit(1)",
        tmp_path)
    text = read(CrashLog(str(tmp_path), "9.9").collect()[0])
    assert "CRASH: No trace" in text and "didn't close the app" in text and "access violation" in text


def test_killed_without_a_trace(tmp_path):
    run("crashlog.note('page: Home')\nimport os\nos._exit(3)", tmp_path)
    text = read(CrashLog(str(tmp_path), "9.9").collect()[0])
    assert "No trace of the code" in text and "page: Home" in text


def test_nothing_to_report(tmp_path, monkeypatch):
    run("log.end()", tmp_path)
    assert os.listdir(tmp_path / "sessions") == []
    run(f"crashlog.note({SHUTDOWN!r})\nimport os\nos._exit(1)", tmp_path)  # Windows turned off with the app open
    log = CrashLog(str(tmp_path), "9.9")
    assert log.collect() == [] and os.listdir(tmp_path / "sessions") == []
    run("import os\nos._exit(1)", tmp_path)
    monkeypatch.setattr(crashlog, "boot_time", lambda: time.time() + 60)  # turned on after: a power cut
    assert log.collect() == [] and os.listdir(tmp_path / "sessions") == []


def test_a_window_still_open_is_not_a_crash(tmp_path):
    child = subprocess.Popen([sys.executable, "-c", "import sys\nfrom hpm.core import crashlog\ncrashlog.CrashLog("
                              "sys.argv[1], '9.9').start()\nprint('ready', flush=True)\nsys.stdin.read()",
                              str(tmp_path)], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        child.stdout.readline()
        assert CrashLog(str(tmp_path), "9.9").collect() == [] and len(os.listdir(tmp_path / "sessions")) == 1
    finally:
        child.kill()
        child.communicate()
    assert len(CrashLog(str(tmp_path), "9.9").collect()) == 1


def test_errors_are_reported_once_without_names(tmp_path, library):
    log = CrashLog(str(tmp_path), "9.9")
    log.set_library(str(library))
    log.note("page: People")

    def fail():
        try:
            open(library / "Anna al mare.jpg", "rb")
        except OSError as e:
            raise KeyError("Anna Rossi") from e

    paths = []
    for _ in range(2):
        try:
            fail()
        except KeyError as e:
            paths.append(log.error(e))
    assert paths[0] and paths[1] == ""
    text = read(paths[0])
    assert "KeyError: '…'" in text and "FileNotFoundError" in text and "in fail" in text and "page: People" in text
    assert "Anna" not in text and "Maria" not in text


@pytest.mark.parametrize("text, expected", [
    (r"can't open 'C:\Users\Maria\Foto\Anna.jpg' now", "can't open '<path>.jpg' now"),
    (r"C:\Users\Maria\L'estate al mare\Anna.HEIC", "<path>.HEIC"),
    ("/Users/maria/Pictures/Anna e Luca.mov", "<path>.mov"),
    (r"\\nas\Foto\Anna", "<path>"),
    ("Anna e Luca.jpg not found", "<file>.jpg not found"),
    ('File "hpm\\ui\\grid.py", line 3, in paint', 'File "hpm\\ui\\grid.py", line 3, in paint'),
    ('File "F:\\dev\\app\\hpm\\ui\\grid.py", line 3', 'File "hpm\\ui\\grid.py", line 3'),
    ("https://tile.openstreetmap.org/1/2/3.png", None),
    ("to the trash: .jpg", "to the trash: .jpg"),
])
def test_scrub(text, expected):
    if expected is not None:
        assert scrub(text) == expected


def test_code_names_stay_in_the_messages():
    try:
        None.path
    except AttributeError as e:
        assert "'NoneType' object has no attribute 'path'" in describe(e)


def test_library_not_reachable(tmp_path, library):
    log = CrashLog(str(tmp_path), "9.9")
    log.set_library(str(tmp_path / "unplugged"))
    path = log.error(ValueError("x"))
    assert os.path.dirname(path) == log.fallback
    log.set_library(str(library))  # connected again: the report goes there
    assert os.listdir(library / FOLDER) == [os.path.basename(path)] and not os.path.exists(path)
    library.joinpath(FOLDER, os.path.basename(path)).unlink()
    (library / FOLDER).rmdir()
    library.rmdir()  # disconnected while in use: it must not be made again
    assert os.path.dirname(log.error(ValueError("another"))) == log.fallback
    assert not library.exists()


def test_only_the_last_reports_are_kept(tmp_path, library, monkeypatch):
    monkeypatch.setattr(crashlog, "MAX_REPORTS", 3)
    log = CrashLog(str(tmp_path), "9.9")
    log.set_library(str(library))
    (library / FOLDER).mkdir()
    (library / FOLDER / "mine.txt").write_text("not ours")
    for kind in (TypeError, ValueError, OSError, KeyError, RuntimeError):
        log.error(kind())
    assert len(os.listdir(library / FOLDER)) == 4 and (library / FOLDER / "mine.txt").exists()


def test_frozen_window_is_noted(tmp_path, monkeypatch):
    monkeypatch.setattr(crashlog, "FROZEN_AFTER", 0.2)
    log = CrashLog(str(tmp_path), "9.9")
    log.start()
    log.alive()
    log.watch(threading.get_ident(), every=0.1)

    def long_work():
        time.sleep(0.8)

    long_work()
    log.alive()
    time.sleep(0.15)
    text = "\n".join(log._notes)
    log.end()
    assert "has not answered" in text and "in long_work" in text


def test_progress_runs_in_a_thread_and_can_fail(qapp, monkeypatch):
    from PySide6.QtWidgets import QProgressDialog
    from hpm.ui.tasks import run_with_progress
    main, where = threading.get_ident(), []
    assert run_with_progress(None, "x", 1, lambda task: where.append(threading.get_ident()) or 7) == 7
    assert where[0] != main
    with pytest.raises(PermissionError):
        run_with_progress(None, "x", 1, lambda task: (_ for _ in ()).throw(PermissionError("no")))

    shown = []
    monkeypatch.setattr(QProgressDialog, "show", lambda dlg: shown.append(dlg))

    def slow(task):  # cancelled: what was done so far comes back
        done = 0
        while not task.is_cancelled() and done < 200:
            time.sleep(0.02)
            done += 1
            task.report("", done, 200)
            if done == 40:
                task.cancel()
        return done

    assert run_with_progress(None, "x", 200, slow) == 40
