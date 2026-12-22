"""Controllo e download degli aggiornamenti dalle release pubbliche di GitHub.

Sono le uniche richieste di rete dell'app e non inviano nessun dato personale: una GET all'API
pubblica delle release e, se l'utente lo chiede, il download del file della nuova versione, il cui
SHA-256 viene confrontato con quello dichiarato da GitHub prima di usarlo."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

REPO = "mccasor/HPM_app"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    size: int
    sha256: str | None  # dal campo "digest" dell'API di GitHub


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    notes: str = ""
    assets: tuple[Asset, ...] = field(default_factory=tuple)


def parse_version(text: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", (text or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def is_newer(remote: str, local: str) -> bool:
    r, loc = parse_version(remote), parse_version(local)
    if r is None or loc is None:
        return False
    n = max(len(r), len(loc))
    return r + (0,) * (n - len(r)) > loc + (0,) * (n - len(loc))


def _request(url: str, current: str, accept: str) -> urllib.request.Request:
    return urllib.request.Request(
        url, headers={"Accept": accept, "User-Agent": f"HomePhotoManager/{current}"}
    )


def parse_release(data: dict) -> Release:
    tag = str(data.get("tag_name", ""))
    if parse_version(tag) is None:
        raise ValueError(f"versione non valida: {tag!r}")
    assets = []
    for a in data.get("assets") or ():
        digest = str(a.get("digest") or "")
        assets.append(
            Asset(
                str(a.get("name", "")),
                str(a.get("browser_download_url", "")),
                int(a.get("size") or 0),
                digest.split(":", 1)[1].lower()
                if digest.startswith("sha256:")
                else None,
            )
        )
    return Release(
        tag.lstrip("v"),
        str(data.get("html_url") or RELEASES_PAGE),
        str(data.get("body") or ""),
        tuple(assets),
    )


def latest_release(current: str, timeout: float = 8.0) -> Release:
    """Ultima release pubblicata. Solleva un'eccezione se GitHub non risponde."""
    with urllib.request.urlopen(
        _request(LATEST_URL, current, "application/vnd.github+json"), timeout=timeout
    ) as resp:
        return parse_release(json.load(resp))


def mac_arch() -> str:
    """Architettura del Mac (non del processo: sotto Rosetta un Mac Apple Silicon resta arm64)."""
    try:
        out = subprocess.run(
            ["sysctl", "-n", "hw.optional.arm64"],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
        if out == "1":
            return "arm64"
    except (OSError, subprocess.SubprocessError):
        pass
    import platform

    return "arm64" if platform.machine() == "arm64" else "x86_64"


def asset_for(
    release: Release, platform: str | None = None, arch: str | None = None
) -> Asset | None:
    """Il file della release adatto a questo computer, se c'è e ha un'impronta SHA-256."""
    platform = platform or sys.platform
    if platform == "darwin":
        suffix = f"-{arch or mac_arch()}.dmg"
    elif platform == "win32":
        suffix = ".exe"
    else:
        return None
    for a in release.assets:
        if a.name.endswith(suffix) and a.sha256 and a.url.startswith("https://"):
            return a
    return None


class Cancelled(Exception):
    pass


def download(
    asset: Asset,
    folder: str,
    current: str,
    progress: Callable[[int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    timeout: float = 30.0,
) -> str:
    """Scarica `asset` in `folder` e ne verifica dimensione e SHA-256. Restituisce il percorso."""
    if not asset.sha256:
        raise ValueError("il file non ha un'impronta SHA-256: impossibile verificarlo")
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, os.path.basename(asset.name))
    part = target + ".part"
    h = hashlib.sha256()
    done = 0
    try:
        with (
            urllib.request.urlopen(
                _request(asset.url, current, "application/octet-stream"),
                timeout=timeout,
            ) as resp,
            open(part, "wb") as f,
        ):
            total = int(resp.headers.get("Content-Length") or asset.size or 0)
            while True:
                if cancelled and cancelled():
                    raise Cancelled()
                block = resp.read(1 << 20)
                if not block:
                    break
                f.write(block)
                h.update(block)
                done += len(block)
                if progress:
                    progress(done, total)
        if asset.size and done != asset.size:
            raise ValueError(f"download incompleto ({done} byte su {asset.size})")
        if h.hexdigest() != asset.sha256:
            raise ValueError(
                "il file scaricato non corrisponde a quello pubblicato (SHA-256 diverso)"
            )
        os.replace(part, target)
        return target
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
