"""Installing a downloaded update.

macOS:
1. `stage`: mounts the .dmg read-only, copies the new app to a hidden folder next to the one in use
   (same drive, so the replacement is a rename) and unmounts the .dmg.
2. `apply_on_exit` only notes what to do; `apply_pending`, the last thing the app does, starts a script
   that waits for the app to close, puts the new one in place of the old one (putting the old one back if
   something goes wrong) and, if asked, opens it again.

Windows (a single .exe):
1. `stage`: copies the new .exe, hidden, next to the one in use.
2. `apply_on_exit` as above; `apply_pending` renames the
   .exe in use (Windows allows it, while it can't be overwritten) and puts the new one in its place.
   The old one is deleted by `cleanup` at the next start, when it is no longer in use.

Tags, faces and settings live outside the app and are not touched."""

from __future__ import annotations

import glob
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile

from ..i18n import tr

_SCRIPT = """#!/bin/sh
# Home Photo Manager update: waits for the app to close, replaces it, opens it again.
pid="$1"; old="$2"; new="$3"; backup="$4"; relaunch="$5"
while kill -0 "$pid" 2>/dev/null; do sleep 0.5; done
if [ -d "$new" ] && mv "$old" "$backup"; then
  if mv "$new" "$old"; then
    rm -rf "$backup"
  else
    mv "$backup" "$old"
  fi
fi
rm -rf "$(dirname "$new")"
if [ "$relaunch" = "1" ]; then open "$old"; fi
rm -f "$0"
"""


class UpdateError(Exception):
    pass


def current_bundle() -> str | None:
    """The .app bundle in use, only for the packaged app on macOS."""
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    path = os.path.realpath(sys.executable)
    while path and path != os.path.dirname(path):
        if path.endswith(".app"):
            return path
        path = os.path.dirname(path)
    return None


def current_app() -> str | None:
    """What an update replaces: the .app on macOS, the .exe on Windows; None when run from the source."""
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        return os.path.realpath(sys.executable)
    return current_bundle()


def can_replace(bundle: str) -> bool:
    """Can the app be replaced without the administrator password?"""
    parent = os.path.dirname(bundle)
    if sys.platform == "win32":  # os.access doesn't look at the permissions of folders
        try:
            with tempfile.TemporaryFile(dir=parent):
                return True
        except OSError:
            return False
    return (
        os.access(parent, os.W_OK)
        and os.access(bundle, os.W_OK)
        and os.access(os.path.join(bundle, "Contents"), os.W_OK)
    )


def bundle_info(bundle: str) -> dict:
    with open(os.path.join(bundle, "Contents", "Info.plist"), "rb") as f:
        return plistlib.load(f)


def staging_dir(bundle: str) -> str:
    return os.path.join(
        os.path.dirname(bundle), f".{os.path.basename(bundle)}.aggiornamento"
    )


def _exe_files(exe: str) -> tuple[str, str]:
    """Hidden files next to the .exe: the new version ready to install and the replaced one."""
    folder, name = os.path.split(exe)
    return os.path.join(folder, f".{name}.new"), os.path.join(folder, f".{name}.old")


def _set_hidden(path: str, hidden: bool):
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(path, 0x2 if hidden else 0x80)  # HIDDEN / NORMAL


def _remove(path: str):
    try:
        os.remove(path)
    except OSError:
        pass  # missing, or still in use: next time


def _stage_exe(downloaded: str, exe: str) -> str:
    with open(downloaded, "rb") as f:
        if f.read(2) != b"MZ":
            raise UpdateError(tr("the downloaded file doesn't contain the app"))
    staged = _exe_files(exe)[0]
    _remove(staged)
    try:
        shutil.copyfile(downloaded, staged)
    except OSError as e:
        _remove(staged)
        raise UpdateError(tr("copying the new version failed: {error}", error=e)) from e
    _set_hidden(staged, True)
    return staged


_pending: tuple[str, str, bool] | None = None  # app in use, new one, open it again?


def apply_pending() -> bool:
    """Installs the update prepared by `apply_on_exit`. To be called when the app has finished: after this,
    on Windows, modules not yet loaded can no longer be read from the replaced .exe."""
    global _pending
    if not _pending:
        return False
    (exe, staged, relaunch), _pending = _pending, None
    if sys.platform != "win32":
        _replace_after_exit(exe, staged, relaunch, os.getpid())
        return True
    old = _exe_files(exe)[1]
    done = False
    if os.path.exists(staged):
        try:
            _remove(old)
            os.rename(exe, old)
            try:
                os.rename(staged, exe)
                done = True
            except OSError:
                os.rename(old, exe)
        except OSError:
            pass
    if done:
        _set_hidden(exe, False)
        _set_hidden(old, True)
    if relaunch:
        # the packaged app must unpack itself again, not reuse the files of the one that is closing
        env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
        subprocess.Popen([exe], cwd=os.path.dirname(exe), env=env, close_fds=True)
    return done


def cleanup():
    """Windows: deletes what an update left next to the .exe."""
    exe = current_app() if sys.platform == "win32" else None
    if exe:
        for path in _exe_files(exe):
            _remove(path)


def stage(dmg: str, bundle: str, version: str) -> str:
    """Copies the new app from the downloaded file next to `bundle`. Returns the path of the copy."""
    global _pending
    _pending = None  # one prepared before is about to be overwritten: halfway it must not be installed
    if sys.platform == "win32":
        return _stage_exe(dmg, bundle)
    mount = tempfile.mkdtemp(prefix="hpm-update-")
    try:
        r = subprocess.run(
            [
                "hdiutil",
                "attach",
                dmg,
                "-nobrowse",
                "-readonly",
                "-noautoopen",
                "-mountpoint",
                mount,
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if r.returncode != 0:
            raise UpdateError(
                tr("the downloaded file can't be opened: {error}", error=r.stderr.strip() or r.returncode)
            )
        try:
            apps = glob.glob(os.path.join(mount, "*.app"))
            if len(apps) != 1:
                raise UpdateError(tr("the downloaded file doesn't contain the app"))
            info, mine = bundle_info(apps[0]), bundle_info(bundle)
            if info.get("CFBundleIdentifier") != mine.get("CFBundleIdentifier"):
                raise UpdateError(tr("the downloaded file contains another app"))
            if info.get("CFBundleShortVersionString") != version:
                raise UpdateError(
                    tr("the downloaded file contains version {found} instead of {version}",
                       found=info.get('CFBundleShortVersionString'), version=version)
                )
            stage_dir = staging_dir(bundle)
            shutil.rmtree(stage_dir, ignore_errors=True)
            os.makedirs(stage_dir)
            staged = os.path.join(stage_dir, os.path.basename(bundle))
            r = subprocess.run(
                ["ditto", apps[0], staged], capture_output=True, text=True, timeout=600
            )
            if r.returncode != 0:
                shutil.rmtree(stage_dir, ignore_errors=True)
                raise UpdateError(
                    tr("copying the new version failed: {error}", error=r.stderr.strip())
                )
            return staged
        finally:
            if (
                subprocess.run(
                    ["hdiutil", "detach", mount, "-quiet"], timeout=120
                ).returncode
                != 0
            ):
                subprocess.run(
                    ["hdiutil", "detach", mount, "-force", "-quiet"], timeout=120
                )
    finally:
        try:
            os.rmdir(mount)
        except OSError:
            pass


def apply_on_exit(bundle: str, staged: str, relaunch: bool):
    """When the app closes `apply_pending` will replace `bundle` with `staged`. Called again, the last one counts."""
    global _pending
    _pending = (bundle, staged, relaunch)


def _replace_after_exit(bundle: str, staged: str, relaunch: bool, pid: int) -> subprocess.Popen:
    """macOS: starts the script that replaces `bundle` with `staged` when the process `pid` has ended."""
    fd, script = tempfile.mkstemp(prefix="hpm-update-", suffix=".sh")
    with os.fdopen(fd, "w") as f:
        f.write(_SCRIPT)
    backup = os.path.join(os.path.dirname(staged), "versione-precedente.app")
    return subprocess.Popen(
        [
            "/bin/sh",
            script,
            str(pid),
            bundle,
            staged,
            backup,
            "1" if relaunch else "0",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def discard(bundle: str):
    """Deletes a new version that was prepared and not installed."""
    global _pending
    _pending = None
    if sys.platform == "win32":
        _remove(_exe_files(bundle)[0])
        return
    shutil.rmtree(staging_dir(bundle), ignore_errors=True)
