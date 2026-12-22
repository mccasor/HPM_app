"""Build: Windows -> dist/HomePhotoManager.exe, macOS -> dist/HomePhotoManager-<versione>-<arch>.dmg.

Uso:  python tools/build.py
Il .dmg si può creare solo su un Mac (serve hdiutil): in alternativa usa il workflow
GitHub Actions in .github/workflows/build.yml che produce entrambi.

La versione viene dal tag git vX.Y.Z (in CI quello che ha avviato la build); senza tag resta
quella di base di hpm/__init__.py. Su macOS la build si ferma se una libreria inclusa richiede
un macOS più recente di MIN_MACOS: installa le dipendenze con tools/install_deps.py.
"""

import os
import platform
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = "Home Photo Manager"
VERSION_FILE = os.path.join(ROOT, "hpm", "_version.py")


def run(*cmd):
    print("+", " ".join(cmd), flush=True)
    subprocess.check_call(cmd, cwd=ROOT)


def _base_version() -> str:
    with open(os.path.join(ROOT, "hpm", "__init__.py"), encoding="utf-8") as f:
        return re.search(r'__version__ = "([^"]+)"', f.read()).group(1)


def resolve_version() -> str:
    """vX.Y.Z dal tag (GITHUB_REF_NAME in CI, altrimenti l'ultimo tag git), se no la versione di base."""
    tag = (
        os.environ.get("GITHUB_REF_NAME", "")
        if os.environ.get("GITHUB_REF_TYPE") == "tag"
        else ""
    )
    if not tag:
        try:
            tag = subprocess.run(
                ["git", "describe", "--tags", "--abbrev=0", "--match", "v*"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            tag = ""
    m = re.fullmatch(r"v?(\d+\.\d+\.\d+)", tag)
    return m.group(1) if m else _base_version()


def write_version(version: str):
    with open(VERSION_FILE, "w", encoding="utf-8") as f:
        f.write(f'__version__ = "{version}"  # generato da tools/build.py\n')


def _version_tuple(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


def check_min_macos(app: str, minimum: str):
    """Ferma la build se un file eseguibile dell'app richiede un macOS più recente di `minimum`."""
    too_new = []
    for dirpath, _, files in os.walk(app):
        for name in files:
            path = os.path.join(dirpath, name)
            if os.path.islink(path):
                continue
            with open(path, "rb") as f:
                magic = f.read(4)
            if magic not in (
                b"\xcf\xfa\xed\xfe",
                b"\xca\xfe\xba\xbe",
            ):  # Mach-O 64 bit / universale
                continue
            out = subprocess.run(
                ["otool", "-l", path], capture_output=True, text=True
            ).stdout
            found = []
            for block in out.split("Load command"):
                if "cmd LC_BUILD_VERSION" in block:
                    found += re.findall(r"\bminos (\d+\.\d+(?:\.\d+)?)", block)
                elif "cmd LC_VERSION_MIN_MACOSX" in block:
                    found += re.findall(r"\bversion (\d+\.\d+(?:\.\d+)?)", block)
            if found and max(map(_version_tuple, found)) > _version_tuple(minimum):
                too_new.append(
                    (max(found, key=_version_tuple), os.path.relpath(path, app))
                )
    if too_new:
        for v, p in sorted(too_new):
            print(f"  richiede macOS {v}: {p}", file=sys.stderr)
        sys.exit(
            f"ERRORE: {len(too_new)} file richiedono un macOS più recente di {minimum}. "
            "Reinstalla le dipendenze con: python tools/install_deps.py"
        )
    print(f"Compatibilità verificata: macOS {minimum} o successivo")


def make_dmg(version: str):
    app = os.path.join(ROOT, "dist", f"{APP}.app")
    stage = os.path.join(ROOT, "build", "dmg")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    run("ditto", app, os.path.join(stage, f"{APP}.app"))
    os.symlink(
        "/Applications", os.path.join(stage, "Applications")
    )  # trascina qui per installare
    arch = "arm64" if platform.machine() == "arm64" else "x86_64"
    dmg = os.path.join(ROOT, "dist", f"HomePhotoManager-{version}-{arch}.dmg")
    if os.path.exists(dmg):
        os.remove(dmg)
    run(
        "hdiutil",
        "create",
        "-volname",
        APP,
        "-srcfolder",
        stage,
        "-ov",
        "-format",
        "UDZO",
        dmg,
    )
    print("Creato", dmg)


def main():
    version = resolve_version()
    write_version(version)
    print("Versione", version)
    run(sys.executable, "tools/make_icon.py")
    run(sys.executable, "tools/fetch_models.py")
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "hpm.spec")
    if sys.platform == "darwin":
        sys.path.insert(0, ROOT)
        from hpm import MIN_MACOS

        check_min_macos(os.path.join(ROOT, "dist", f"{APP}.app"), MIN_MACOS)
        make_dmg(version)
    elif sys.platform == "win32":
        print("Creato", os.path.join(ROOT, "dist", "HomePhotoManager.exe"))


if __name__ == "__main__":
    main()
