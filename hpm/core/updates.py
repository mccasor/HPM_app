"""Controllo degli aggiornamenti: confronta la versione in uso con l'ultima release pubblicata su
GitHub. È l'unica richiesta di rete dell'app e non invia nessun dato personale: solo una GET
all'API pubblica delle release."""

from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass

REPO = "mccasor/HPM_app"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"


@dataclass(frozen=True)
class Release:
    version: str
    url: str


def parse_version(text: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", (text or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def is_newer(remote: str, local: str) -> bool:
    r, loc = parse_version(remote), parse_version(local)
    if r is None or loc is None:
        return False
    n = max(len(r), len(loc))
    return r + (0,) * (n - len(r)) > loc + (0,) * (n - len(loc))


def latest_release(current: str, timeout: float = 8.0) -> Release:
    """Ultima release pubblicata. Solleva un'eccezione se GitHub non risponde."""
    req = urllib.request.Request(
        LATEST_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"HomePhotoManager/{current}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    tag = str(data.get("tag_name", ""))
    if parse_version(tag) is None:
        raise ValueError(f"versione non valida: {tag!r}")
    return Release(tag.lstrip("v"), str(data.get("html_url") or RELEASES_PAGE))
