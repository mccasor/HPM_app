"""Aggiornamento dall'app: lettura della release, scelta del file, download verificato e
sostituzione dell'app (con un finto .app dentro un vero .dmg)."""

import hashlib
import http.server
import os
import plistlib
import shutil
import subprocess
import sys
import threading
import time

import pytest

from hpm.core import selfupdate, updates

DMG = "HomePhotoManager-1.2.0-arm64.dmg"


def _release_json(digest="sha256:" + "ab" * 32):
    return {
        "tag_name": "v1.2.0",
        "html_url": "https://github.com/x/y/releases/tag/v1.2.0",
        "body": "Novità",
        "assets": [
            {
                "name": DMG,
                "browser_download_url": "https://e/a.dmg",
                "size": 10,
                "digest": digest,
            },
            {
                "name": "HomePhotoManager-1.2.0-x86_64.dmg",
                "browser_download_url": "https://e/b.dmg",
                "size": 11,
                "digest": digest,
            },
            {
                "name": "HomePhotoManager.exe",
                "browser_download_url": "https://e/c.exe",
                "size": 12,
                "digest": None,
            },
        ],
    }


def test_parse_release_and_pick_asset():
    rel = updates.parse_release(_release_json())
    assert rel.version == "1.2.0" and rel.notes == "Novità" and len(rel.assets) == 3
    assert updates.asset_for(rel, "darwin", "arm64").name == DMG
    assert updates.asset_for(rel, "darwin", "x86_64").url == "https://e/b.dmg"
    assert updates.asset_for(rel, "win32") is None  # senza impronta non si installa
    assert updates.asset_for(rel, "linux") is None


@pytest.fixture
def server(tmp_path):
    root = tmp_path / "www"
    root.mkdir()

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(root), **kw)

        def log_message(self, *a):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield root, f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def _asset(root, base, data=b"x" * 3_000_000, digest=None, size=None):
    (root / DMG).write_bytes(data)
    return updates.Asset(
        DMG,
        f"{base}/{DMG}",
        len(data) if size is None else size,
        digest or hashlib.sha256(data).hexdigest(),
    )


def test_download_verifies_checksum(server, tmp_path):
    root, base = server
    seen = []
    path = updates.download(
        _asset(root, base),
        str(tmp_path / "dl"),
        "1.0.0",
        progress=lambda d, t: seen.append((d, t)),
    )
    assert open(path, "rb").read() == b"x" * 3_000_000 and seen[-1] == (
        3_000_000,
        3_000_000,
    )
    with pytest.raises(ValueError, match="SHA-256"):
        updates.download(
            _asset(root, base, digest="00" * 32), str(tmp_path / "bad"), "1.0.0"
        )
    assert os.listdir(tmp_path / "bad") == []  # niente file a metà
    with pytest.raises(ValueError, match="incompleto"):
        updates.download(_asset(root, base, size=5), str(tmp_path / "short"), "1.0.0")
    with pytest.raises(updates.Cancelled):
        updates.download(
            _asset(root, base), str(tmp_path / "stop"), "1.0.0", cancelled=lambda: True
        )
    assert os.listdir(tmp_path / "stop") == []


# --- sostituzione dell'app (macOS) ---------------------------------------------------------------
mac_only = pytest.mark.skipif(
    sys.platform != "darwin" or not shutil.which("hdiutil"),
    reason="serve macOS con hdiutil",
)


def _fake_app(folder, version, marker, ident="it.homephotomanager.hpm"):
    app = folder / "Home Photo Manager.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    with open(app / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump(
            {"CFBundleIdentifier": ident, "CFBundleShortVersionString": version}, f
        )
    (app / "Contents" / "MacOS" / "marker").write_text(marker)
    return app


def _fake_dmg(tmp_path, version, ident="it.homephotomanager.hpm"):
    src = tmp_path / f"dmgsrc-{version}-{ident}"
    _fake_app(src, version, f"nuova {version}", ident)
    dmg = tmp_path / f"new-{version}-{ident}.dmg"
    subprocess.run(
        [
            "hdiutil",
            "create",
            "-quiet",
            "-srcfolder",
            str(src),
            "-format",
            "UDZO",
            "-ov",
            str(dmg),
        ],
        check=True,
        timeout=120,
    )
    return str(dmg)


@mac_only
def test_stage_and_replace_after_exit(tmp_path):
    apps = tmp_path / "Applications"
    bundle = _fake_app(apps, "1.0.0", "vecchia")
    staged = selfupdate.stage(_fake_dmg(tmp_path, "1.2.0"), str(bundle), "1.2.0")
    assert os.path.dirname(os.path.dirname(staged)) == str(
        apps
    )  # stesso disco: basta rinominare
    assert (bundle / "Contents" / "MacOS" / "marker").read_text() == "vecchia"
    running = subprocess.Popen(["sleep", "1"])  # l'app "in uso"
    helper = selfupdate.apply_on_exit(
        str(bundle), staged, relaunch=False, pid=running.pid
    )
    time.sleep(0.3)
    assert (
        bundle / "Contents" / "MacOS" / "marker"
    ).read_text() == "vecchia"  # aspetta la chiusura
    running.wait()
    helper.wait(timeout=20)
    assert (bundle / "Contents" / "MacOS" / "marker").read_text() == "nuova 1.2.0"
    assert sorted(os.listdir(apps)) == [
        "Home Photo Manager.app"
    ]  # niente copie lasciate in giro


@mac_only
def test_stage_refuses_wrong_version_or_app(tmp_path):
    bundle = _fake_app(tmp_path / "Applications", "1.0.0", "vecchia")
    with pytest.raises(selfupdate.UpdateError, match="versione"):
        selfupdate.stage(_fake_dmg(tmp_path, "1.1.0"), str(bundle), "1.2.0")
    with pytest.raises(selfupdate.UpdateError, match="un'altra app"):
        selfupdate.stage(
            _fake_dmg(tmp_path, "1.2.0", "com.esempio.altra"), str(bundle), "1.2.0"
        )
    assert sorted(os.listdir(tmp_path / "Applications")) == ["Home Photo Manager.app"]
