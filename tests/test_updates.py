"""Updating from the app: reading the release, choosing the file, verified download and
replacing the app (with a fake .app inside a real .dmg)."""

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
        "body": "What's new",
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
    assert rel.version == "1.2.0" and rel.notes == "What's new" and len(rel.assets) == 3
    assert updates.asset_for(rel, "darwin", "arm64").name == DMG
    assert updates.asset_for(rel, "darwin", "x86_64").url == "https://e/b.dmg"
    assert updates.asset_for(rel, "win32") is None  # without a digest it isn't installed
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
    assert os.listdir(tmp_path / "bad") == []  # no half-written files
    with pytest.raises(ValueError, match="incomplete"):
        updates.download(_asset(root, base, size=5), str(tmp_path / "short"), "1.0.0")
    with pytest.raises(updates.Cancelled):
        updates.download(
            _asset(root, base), str(tmp_path / "stop"), "1.0.0", cancelled=lambda: True
        )
    assert os.listdir(tmp_path / "stop") == []


# --- replacing the app (macOS) -------------------------------------------------------------------
mac_only = pytest.mark.skipif(
    sys.platform != "darwin" or not shutil.which("hdiutil"),
    reason="needs macOS with hdiutil",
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
    _fake_app(src, version, f"new {version}", ident)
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
    bundle = _fake_app(apps, "1.0.0", "old")
    staged = selfupdate.stage(_fake_dmg(tmp_path, "1.2.0"), str(bundle), "1.2.0")
    assert os.path.dirname(os.path.dirname(staged)) == str(
        apps
    )  # same drive: renaming is enough
    assert (bundle / "Contents" / "MacOS" / "marker").read_text() == "old"
    running = subprocess.Popen(["sleep", "1"])  # the app “in use”
    helper = selfupdate._replace_after_exit(
        str(bundle), staged, relaunch=False, pid=running.pid
    )
    time.sleep(0.3)
    assert (
        bundle / "Contents" / "MacOS" / "marker"
    ).read_text() == "old"  # waits for the app to close
    running.wait()
    helper.wait(timeout=20)
    assert (bundle / "Contents" / "MacOS" / "marker").read_text() == "new 1.2.0"
    assert sorted(os.listdir(apps)) == [
        "Home Photo Manager.app"
    ]  # no copies left around


@mac_only
def test_stage_refuses_wrong_version_or_app(tmp_path):
    bundle = _fake_app(tmp_path / "Applications", "1.0.0", "old")
    with pytest.raises(selfupdate.UpdateError, match="contains version"):
        selfupdate.stage(_fake_dmg(tmp_path, "1.1.0"), str(bundle), "1.2.0")
    with pytest.raises(selfupdate.UpdateError, match="another app"):
        selfupdate.stage(
            _fake_dmg(tmp_path, "1.2.0", "com.esempio.altra"), str(bundle), "1.2.0"
        )
    assert sorted(os.listdir(tmp_path / "Applications")) == ["Home Photo Manager.app"]


# --- Windows: replacing the .exe -----------------------------------------------------------------
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture
def exe(tmp_path, monkeypatch):
    path = tmp_path / "app" / "HomePhotoManager.exe"
    path.parent.mkdir()
    path.write_bytes(b"MZ old")
    (tmp_path / "download.exe").write_bytes(b"MZ new")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(path))
    monkeypatch.setattr(selfupdate, "_pending", None)
    started = []
    monkeypatch.setattr(selfupdate.subprocess, "Popen", lambda cmd, **kw: started.append((cmd, kw["env"])))
    return path, str(tmp_path / "download.exe"), started


@windows_only
@pytest.mark.parametrize("restart", [True, False])
def test_windows_update(exe, restart):
    path, downloaded, started = exe
    assert selfupdate.current_app() == str(path) and selfupdate.can_replace(str(path))
    staged = selfupdate.stage(downloaded, str(path), "1.2.0")
    selfupdate.apply_on_exit(str(path), staged, relaunch=restart)
    assert path.read_bytes() == b"MZ old"  # nothing changes while the app is open
    assert selfupdate.apply_pending() and path.read_bytes() == b"MZ new"
    assert [c for c, _ in started] == ([[str(path)]] if restart else [])
    assert all(env["PYINSTALLER_RESET_ENVIRONMENT"] == "1" for _, env in started)
    assert not selfupdate.apply_pending()  # only once
    selfupdate.cleanup()
    assert os.listdir(path.parent) == [path.name]


@windows_only
def test_windows_update_keeps_the_old_one_if_it_fails(exe, monkeypatch):
    path, downloaded, _ = exe
    staged = selfupdate.stage(downloaded, str(path), "1.2.0")
    selfupdate.apply_on_exit(str(path), staged, relaunch=False)
    rename = os.rename

    def failing(a, b):
        if a == staged:
            raise PermissionError(a)
        rename(a, b)

    monkeypatch.setattr(os, "rename", failing)
    assert not selfupdate.apply_pending() and path.read_bytes() == b"MZ old"
    selfupdate.apply_on_exit(str(path), staged, relaunch=False)
    selfupdate.discard(str(path))
    assert not selfupdate.apply_pending() and os.listdir(path.parent) == [path.name]


@windows_only
def test_windows_refuses_other_files(exe, tmp_path):
    path, _, _ = exe
    (tmp_path / "page.exe").write_text("<html>")
    with pytest.raises(selfupdate.UpdateError, match="doesn't contain the app"):
        selfupdate.stage(str(tmp_path / "page.exe"), str(path), "1.2.0")
    assert os.listdir(path.parent) == [path.name]


# --- when the new version is announced -----------------------------------------------------------
def test_announced_at_every_start_until_later(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from hpm import app

    shown = []

    def later(box):
        shown.append(box.text())
        next(b for b in box.buttons() if b.text() == "Later").click()

    monkeypatch.setattr(QMessageBox, "exec", later)
    monkeypatch.setattr(app, "__version__", "1.1.0")
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    settings.setValue("updates/last_check", time.time())  # saved by previous versions: no longer counts
    win = app.QMainWindow()
    win.settings = settings
    info = lambda version, manual: app.MainWindow._on_update_info(  # noqa: E731
        win, SimpleNamespace(version=version, notes="", url="", assets=()), manual)
    info("1.1.0", False)
    assert not shown
    info("1.2.0", False)
    info("1.2.0", False)
    assert len(shown) == 1  # “Later”: not again today at startup...
    info("1.2.0", True)
    info("1.3.0", False)
    assert len(shown) == 3  # ...but yes if asked, or for another version
    settings.setValue("updates/later_time", time.time() - app.REMIND_AFTER - 1)
    info("1.3.0", False)
    assert len(shown) == 4
