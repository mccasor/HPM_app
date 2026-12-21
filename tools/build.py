"""Build: Windows -> dist/HomePhotoManager.exe, macOS -> dist/HomePhotoManager-<versione>-<arch>.dmg.

Uso:  python tools/build.py
Il .dmg si può creare solo su un Mac (serve hdiutil): in alternativa usa il workflow
GitHub Actions in .github/workflows/build.yml che produce entrambi.
"""
import os
import platform
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from hpm import __version__  # noqa: E402

APP = "Home Photo Manager"


def run(*cmd):
    print("+", " ".join(cmd), flush=True)
    subprocess.check_call(cmd, cwd=ROOT)


def make_dmg():
    app = os.path.join(ROOT, "dist", f"{APP}.app")
    stage = os.path.join(ROOT, "build", "dmg")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    run("ditto", app, os.path.join(stage, f"{APP}.app"))
    os.symlink("/Applications", os.path.join(stage, "Applications"))  # trascina qui per installare
    arch = "arm64" if platform.machine() == "arm64" else "x86_64"
    dmg = os.path.join(ROOT, "dist", f"HomePhotoManager-{__version__}-{arch}.dmg")
    if os.path.exists(dmg):
        os.remove(dmg)
    run("hdiutil", "create", "-volname", APP, "-srcfolder", stage, "-ov", "-format", "UDZO", dmg)
    print("Creato", dmg)


def main():
    run(sys.executable, "tools/make_icon.py")
    run(sys.executable, "tools/fetch_models.py")
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "hpm.spec")
    if sys.platform == "darwin":
        make_dmg()
    elif sys.platform == "win32":
        print("Creato", os.path.join(ROOT, "dist", "HomePhotoManager.exe"))


if __name__ == "__main__":
    main()
