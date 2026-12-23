"""Installs the dependencies in the Python in use (usually the venv).

Usage:  python tools/install_deps.py [requirements-dev.txt]

On macOS pip would choose the packages compiled for the macOS version of the computer doing the
build: the app would then not start on older Macs. Here instead the packages are downloaded for
MIN_MACOS (hpm/__init__.py) and the architecture of the Python in use, then installed from there.
On Windows and Linux it's a plain `pip install -r`.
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
    arch = platform.machine()  # arm64, or x86_64 (under Rosetta too)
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
