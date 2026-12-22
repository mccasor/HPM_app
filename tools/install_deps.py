"""Installa le dipendenze nel Python in uso (di solito il venv).

Uso:  python tools/install_deps.py [requirements-dev.txt]

Su macOS pip sceglierebbe i pacchetti compilati per la versione di macOS del computer che fa la
build: l'app poi non partirebbe sui Mac più vecchi. Qui invece i pacchetti vengono scaricati
per MIN_MACOS (hpm/__init__.py) e l'architettura del Python in uso, poi installati da lì.
Su Windows e Linux è un normale `pip install -r`.
"""

import os
import platform
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from hpm import MIN_MACOS  # noqa: E402


def pip(*args):
    cmd = [sys.executable, "-m", "pip", *args]
    print("+", " ".join(cmd), flush=True)
    subprocess.check_call(cmd, cwd=ROOT)


def main() -> int:
    req = sys.argv[1] if len(sys.argv) > 1 else "requirements-dev.txt"
    if sys.platform != "darwin":
        pip("install", "-r", req)
        return 0
    arch = platform.machine()  # arm64, oppure x86_64 (anche sotto Rosetta)
    plat = f"macosx_{MIN_MACOS.replace('.', '_')}_{arch}"
    wheels = os.path.join(ROOT, "build", "wheels", plat)
    pyver = f"{sys.version_info.major}{sys.version_info.minor}"
    pip(
        "download",
        "--only-binary=:all:",
        "--platform",
        plat,
        "--python-version",
        pyver,
        "--implementation",
        "cp",
        "-d",
        wheels,
        "-r",
        req,
    )
    pip("install", "--force-reinstall", "--no-index", "--find-links", wheels, "-r", req)
    return 0


if __name__ == "__main__":
    sys.exit(main())
