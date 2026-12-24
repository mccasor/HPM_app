"""Checking for and downloading updates from the public GitHub releases.

With the online map (off unless the user turns it on: ui/tiles.py), these are the only network requests of
the app. They send no personal data: a GET to the public
releases API and, if the user asks for it, the download of the file of the new version, whose SHA-256
is compared with the one declared by GitHub before using it."""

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

from ..i18n import tr

REPO = "mccasor/HPM_app"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    size: int
    sha256: str | None  # from the "digest" field of the GitHub API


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
        raise ValueError(tr("invalid version: {tag}", tag=tag))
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
    """Latest published release. Raises an exception if GitHub doesn't answer."""
    with urllib.request.urlopen(
        _request(LATEST_URL, current, "application/vnd.github+json"), timeout=timeout
    ) as resp:
        return parse_release(json.load(resp))


def mac_arch() -> str:
    """Architecture of the Mac (not of the process: under Rosetta an Apple Silicon Mac is still arm64)."""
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
    """The release file suitable for this computer, if there is one with a SHA-256 digest."""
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
    """Downloads `asset` to `folder` and checks its size and SHA-256. Returns the path."""
    if not asset.sha256:
        raise ValueError(tr("the file has no SHA-256 digest: it can't be verified"))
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
            raise ValueError(tr("incomplete download ({done} bytes of {total})", done=done, total=asset.size))
        if h.hexdigest() != asset.sha256:
            raise ValueError(
                tr("the downloaded file doesn't match the published one (different SHA-256)")
            )
        os.replace(part, target)
        return target
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
