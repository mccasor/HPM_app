"""Installing a downloaded update (macOS).

1. `stage`: mounts the .dmg read-only, copies the new app to a hidden folder next to the one in use
   (same drive, so the replacement is a rename) and unmounts the .dmg.
2. `apply_on_exit`: starts a script that waits for the app to close, puts the new one in place of the
   old one (putting the old one back if something goes wrong) and, if asked, opens it again.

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
if mv "$old" "$backup"; then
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


def can_replace(bundle: str) -> bool:
    """Can the app be replaced without the administrator password?"""
    parent = os.path.dirname(bundle)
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


def stage(dmg: str, bundle: str, version: str) -> str:
    """Copies the new app from the .dmg next to `bundle`. Returns the path of the copy."""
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


def apply_on_exit(
    bundle: str, staged: str, relaunch: bool, pid: int | None = None
) -> subprocess.Popen:
    """Starts the script that replaces `bundle` with `staged` when the process `pid` has ended."""
    fd, script = tempfile.mkstemp(prefix="hpm-update-", suffix=".sh")
    with os.fdopen(fd, "w") as f:
        f.write(_SCRIPT)
    backup = os.path.join(os.path.dirname(staged), "versione-precedente.app")
    return subprocess.Popen(
        [
            "/bin/sh",
            script,
            str(pid or os.getpid()),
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
    shutil.rmtree(staging_dir(bundle), ignore_errors=True)
