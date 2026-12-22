"""Installazione di un aggiornamento scaricato (macOS).

1. `stage`: monta il .dmg in sola lettura, copia la nuova app in una cartella nascosta accanto a
   quella in uso (stesso disco, così la sostituzione è una rinomina) e smonta il .dmg.
2. `apply_on_exit`: avvia uno script che aspetta la chiusura dell'app, mette la nuova al posto
   della vecchia (rimettendo la vecchia se qualcosa va storto) e, se richiesto, la riapre.

Etichette, volti e impostazioni stanno fuori dall'app e non vengono toccati."""

from __future__ import annotations

import glob
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile

_SCRIPT = """#!/bin/sh
# Aggiornamento di Home Photo Manager: aspetta che l'app si chiuda, la sostituisce, la riapre.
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
    """Il pacchetto .app in uso, solo per l'app impacchettata su macOS."""
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    path = os.path.realpath(sys.executable)
    while path and path != os.path.dirname(path):
        if path.endswith(".app"):
            return path
        path = os.path.dirname(path)
    return None


def can_replace(bundle: str) -> bool:
    """Si può sostituire l'app senza password di amministratore?"""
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
    """Copia la nuova app dal .dmg accanto a `bundle`. Restituisce il percorso della copia."""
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
                f"impossibile aprire il file scaricato: {r.stderr.strip() or r.returncode}"
            )
        try:
            apps = glob.glob(os.path.join(mount, "*.app"))
            if len(apps) != 1:
                raise UpdateError("il file scaricato non contiene l'app")
            info, mine = bundle_info(apps[0]), bundle_info(bundle)
            if info.get("CFBundleIdentifier") != mine.get("CFBundleIdentifier"):
                raise UpdateError("il file scaricato contiene un'altra app")
            if info.get("CFBundleShortVersionString") != version:
                raise UpdateError(
                    f"il file scaricato contiene la versione "
                    f"{info.get('CFBundleShortVersionString')} invece della {version}"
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
                    f"copia della nuova versione non riuscita: {r.stderr.strip()}"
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
    """Avvia lo script che sostituisce `bundle` con `staged` quando il processo `pid` è chiuso."""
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
    """Elimina una nuova versione preparata e non installata."""
    shutil.rmtree(staging_dir(bundle), ignore_errors=True)
