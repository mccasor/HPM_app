"""Map of the photos (issue 41)."""
import os
import struct
from datetime import datetime

import numpy as np
import pytest
from PIL import Image

from hpm.core import geo, media
from hpm.core.library import DateCache, scan_library

from test_serious_bugs import wait  # noqa: F401
from test_undo_organize import trashed, window  # noqa: F401 - fixtures

FLORENCE, ROME, SYDNEY = (43.7696, 11.2558), (41.8902, 12.4922), (-33.8688, 151.2093)


def dms(v):
    v = abs(v)
    return int(v), int(v * 60 % 60), round(v * 3600 % 60, 3)


def photo(path, at=None, dt="2024:03:09 07:05:01", **gps):
    exif = Image.Exif()
    exif.get_ifd(0x8769)[36867] = dt
    if at:
        exif.get_ifd(0x8825).update({1: "S" if at[0] < 0 else "N", 2: dms(at[0]), 3: "W" if at[1] < 0 else "E",
                                     4: dms(at[1])})
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGB", (64, 48), (200, 30, 30)).save(path, exif=exif.tobytes())
    return str(path)


def atom(kind, data):
    return struct.pack(">I4s", len(data) + 8, kind) + data


@pytest.mark.parametrize("name", ["a.jpg", "a.heic", "a.webp"])
@pytest.mark.parametrize("at", [FLORENCE, SYDNEY, (40.7128, -74.006)])
def test_position_of_a_photo(tmp_path, name, at):
    assert media.media_place(photo(str(tmp_path / name), at)) == pytest.approx(at, abs=1e-4)


def test_photos_without_a_position(tmp_path):
    assert media.media_place(photo(str(tmp_path / "a.jpg"))) is None
    assert media.media_place(photo(str(tmp_path / "b.jpg"), (0.0, 0.0))) is None
    assert media.media_place(photo(str(tmp_path / "c.jpg"), (95.0, 10.0))) is None
    (tmp_path / "d.jpg").write_bytes(b"no")
    assert media.media_place(str(tmp_path / "d.jpg")) is None


def test_position_of_a_video(tmp_path):
    def write(name, moov):
        path = tmp_path / name
        path.write_bytes(atom(b"ftyp", b"qt  ") + atom(b"moov", moov))
        return str(path)

    xyz = b"+43.7696+011.2558/"
    android = write("a.mp4", atom(b"udta", atom(b"\xa9xyz", struct.pack(">HH", len(xyz), 0x15C7) + xyz)))
    assert media.media_place(android) == FLORENCE
    keys = b"".join(atom(b"mdta", k) for k in (b"com.apple.quicktime.creationdate", b"com.apple.quicktime.location.ISO6709"))
    ilst = b"".join(atom(struct.pack(">I", i), atom(b"data", struct.pack(">II", 1, 0) + v)) for i, v in
                    ((1, b"2023-05-12T10:15:30+0200"), (2, b"-33.8688+151.2093+020.123/")))
    meta = atom(b"hdlr", b"\0" * 24) + atom(b"keys", struct.pack(">II", 0, 2) + keys) + atom(b"ilst", ilst)
    apple = write("b.mov", atom(b"meta", meta))
    assert media.media_place(apple) == SYDNEY and media.video_date(apple) == datetime(2023, 5, 12, 10, 15, 30)
    assert media.media_place(write("c.mov", atom(b"udta", b"\0\0"))) is None


def test_names_of_the_places():
    from hpm import i18n
    world = geo.World.get()

    def name(*at):
        return geo.place_name([geo.Place(*at, *world.nearest_cities([at])[0])])

    assert name(*FLORENCE) == "Florence" and name(*SYDNEY) == "Sydney" and name(0, -30) == ""
    assert name(41.9022, 12.4539) == "Rome"  # not Vatican City, that is closer
    assert name(43.35, 11.0).startswith("Near ")
    i18n.set_language("it")
    try:
        assert name(*FLORENCE) == "Firenze" and name(43.35, 11.0).startswith("Vicino a ")
    finally:
        i18n.set_language("en")


def test_groups():
    at = [FLORENCE, (43.77, 11.256), ROME, SYDNEY]
    xy = np.stack(geo.project([p[1] for p in at], [p[0] for p in at]), axis=1)

    def groups(scale):
        return sorted(g.members.tolist() for g in geo.group_places(xy, scale, (108, 88)))

    assert groups(800) == [[0, 1, 2], [3]] and groups(60_000) == [[0, 1], [2], [3]]
    assert geo.group_places(xy[:0], 800, (108, 88)) == []
    rng = np.random.default_rng(3)
    many = np.stack([rng.normal(0.5, 0.01, 3000), rng.normal(0.4, 0.01, 3000)], axis=1)
    found = geo.group_places(many, 20_000, (108, 88))
    assert sorted(i for g in found for i in g.members.tolist()) == list(range(3000))
    boxes = [(g.x * 20_000, g.y * 20_000) for g in found]
    assert all(abs(a[0] - b[0]) >= 108 or abs(a[1] - b[1]) >= 88 for i, a in enumerate(boxes) for b in boxes[:i])


def test_outlines_are_cut_at_the_window():
    land = geo.World.get().land
    x, y = geo.project(*FLORENCE[::-1])
    for scale in (800, 30_000, 1_500_000):
        rings = land.visible(scale, x * scale - 500, y * scale - 400, 1000, 800)
        assert rings and all(np.all(np.abs(r - (500, 400)) <= 521) for r in rings if scale > 800)
    # Florence is on land also when no border is in sight: a rectangle that covers the window
    assert len(rings) == 1 and np.ptp(rings[0], axis=0) == pytest.approx((1040, 840))


def test_only_new_or_modified_files_are_read(tmp_path, monkeypatch):
    root = tmp_path / "lib"
    a, b, c = photo(str(root / "a.jpg"), FLORENCE), photo(str(root / "b.jpg")), photo(str(root / "c.jpg"), ROME)
    cache, read = DateCache(str(tmp_path / "d.sqlite")), []
    real = geo.media_place
    monkeypatch.setattr(geo, "media_place", lambda p: read.append(p) or real(p))

    def positions():
        read.clear()
        found = {}
        geo.read_places(str(root), scan_library(str(root), cache), cache, found)
        return found

    found = positions()
    assert len(read) == 3 and found[b] is None and found[a].lat == pytest.approx(FLORENCE[0], abs=1e-4)
    assert positions() == found and read == []
    os.utime(b, (1, 1))
    os.remove(c)
    assert set(positions()) == {a, b} and read == [b]
    assert set(cache.places_under(str(root))) == {a, b}
    cache.close()


@pytest.fixture
def lib(qapp, window, tmp_path):
    root = tmp_path / "lib"
    for i in range(6):
        photo(str(root / f"f{i}.jpg"), FLORENCE, f"2024:03:09 07:05:0{i}")
    photo(str(root / "r.jpg"), ROME)
    photo(str(root / "none.jpg"))
    lib = window.library
    window.show_page(lib)
    lib.load(str(root))
    wait(qapp, lambda: lib.task is None and lib.index is not None)
    window.show_page(lib.map_view)
    wait(qapp, lambda: lib.map_view.task is None and lib.map_view.map.entries)
    qapp.processEvents()
    return lib


def spot(m, name):
    return next(m._bubble(g).center() for g in m.groups() if m.name_of(g) == name)


def test_map_in_the_library(qapp, lib, monkeypatch, trashed):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    view, m = lib.map_view, lib.map_view.map
    assert view.info.text() == "7 photos on the map · 1 without position"
    assert {m.name_of(g): len(g.members) for g in m.groups()} == {"Florence": 6, "Rome": 1}
    assert not m.grab().isNull() and view.side.isHidden()

    QTest.mouseClick(m, Qt.MouseButton.LeftButton, pos=spot(m, "Florence").toPoint())
    assert not view.side.isHidden() and view.title.text() == "Florence · 6 photos"
    assert not view.actions_b.isEnabled()
    # private photos disappear from the map and leave no position behind
    view.grid.setCurrentIndex(view.grid.model_.index(0))
    assert view.actions_b.isEnabled()
    gone = view.grid.selected_entries()[0].path
    lib.toggle_private(view.grid)
    wait(qapp, lambda: view.task is None)
    assert view.title.text() == "Florence · 5 photos" and view.info.text().startswith("6 photos")
    assert gone not in lib.dates.places_under(lib.root) and len(lib.dates.places_under(lib.root)) == 7
    # Esc deselects, then closes the group
    view.grid.setCurrentIndex(view.grid.model_.index(0))
    lib._escape(view.grid)
    assert not view.side.isHidden()
    lib._escape(view.grid)
    assert view.side.isHidden() and not view.grid.model_.items


def test_moving_the_map(qapp, lib):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtTest import QTest
    m = lib.map_view.map
    start = m.scale
    at = QPointF(100, 80)
    before = m.cx + (at.x() - m.width() / 2) / m.scale
    m.zoom(2, at)
    assert m.scale == start * 2 and m.cx + (at.x() - m.width() / 2) / m.scale == pytest.approx(before)
    cx = m.cx
    QTest.mousePress(m, Qt.MouseButton.LeftButton, pos=QPoint(200, 150))
    QTest.mouseMove(m, QPoint(150, 150))
    QTest.mouseRelease(m, Qt.MouseButton.LeftButton, pos=QPoint(150, 150))
    assert m.cx == pytest.approx(cx + 50 / m.scale) and lib.map_view.side.isHidden()
    for _ in range(30):
        m.zoom(2)
    assert m.scale == 1_500_000 and not m.grab().isNull()
    for _ in range(40):
        m.zoom(0.5)
    assert m.scale == m._min_scale() and 0 < m.cx < 1
    QTest.keyClick(m, Qt.Key.Key_0)
    assert m.scale == start
    m.zoom_to(next(g for g in m.groups() if m.name_of(g) == "Rome"))
    assert m.scale > start


@pytest.mark.parametrize("n", [12, 200])  # without and with the scroll bar
def test_the_photos_fill_the_width(qapp, tmp_path, n):
    from hpm.core.library import Entry
    from hpm.ui.grid import MediaGrid
    from hpm.ui.thumbnails import ThumbnailProvider
    grid = MediaGrid(ThumbnailProvider(str(tmp_path / "cache")))
    grid.set_items([Entry(str(tmp_path / f"{i}.jpg"), datetime(2024, 1, 1), 1.0) for i in range(n)])
    grid.resize(500, 900)
    grid.show()
    for width in range(500, 900, 7):
        grid.resize(width, 900)
        for _ in range(3):
            qapp.processEvents()
        cols = round(grid.viewport().width() / grid.delegate.cell - 0.05)
        assert len({grid.visualRect(grid.model_.index(i)).y() for i in range(cols)}) == 1, (width, grid.delegate.cell)


def test_closing_while_reading(qapp, lib, monkeypatch):
    import time
    monkeypatch.setattr(geo, "media_place", lambda p: time.sleep(0.2))
    for e in lib.public:
        os.utime(e.path, (5, 5))
    lib.load(lib.root)
    wait(qapp, lambda: lib.task is None and lib.map_view.task is not None)
    start = time.time()
    assert lib.window().close() and time.time() - start < 3


# --- page, viewer and online map ---------------------------------------------------
def test_map_page(qapp, window, tmp_path):
    lib, view = window.library, window.library.map_view
    assert window.nav.item(2).text() == "Map" and window.pages.widget(2) is view
    window.show_page(view)
    assert view.info.text() == "Choose a folder to see your photos"
    photo(str(tmp_path / "lib" / "sub" / "a.jpg"), FLORENCE)
    lib.load(str(tmp_path / "lib"))
    wait(qapp, lambda: view.task is None and view.map.entries)
    # “Go to the folder in HPM” from the photos of the map shows the Library
    view.open_group(view.map.groups()[0])
    view.grid.setCurrentIndex(view.grid.model_.index(0))
    menu = lib._photo_menu(view.grid, view.grid.selected_entries()[0])
    next(a for a in menu.actions() if a.text() == "Go to the folder in HPM").trigger()
    assert window.pages.currentWidget() is lib and lib.folder == str(tmp_path / "lib" / "sub")
    assert lib.current_grid() is lib.folder_grid


def test_old_map_mode_is_not_a_problem(qapp, window, tmp_path):
    from hpm.ui.library_page import LibraryPage
    window.settings.setValue("library_mode", 5)  # the map was a view of the library
    page = LibraryPage(str(tmp_path / "other"), window.settings, window.tags)
    assert page.mode_group.checkedId() == 1
    page.shutdown()


def test_place_of_the_open_photo(qapp, window, tmp_path, monkeypatch):
    from hpm.core.library import Entry
    from hpm.ui import viewer
    from hpm.ui.map_view import PhotoMapDialog
    paths = [photo(str(tmp_path / "a.jpg"), FLORENCE), photo(str(tmp_path / "b.jpg"))]
    entries = [Entry(p, datetime(2024, 1, 1), os.path.getmtime(p)) for p in paths]
    v = viewer.Viewer(entries, 0, window.library.provider, tags=window.tags)
    assert not v.map_b.isEnabled()
    wait(qapp, lambda: v.map_b.isEnabled())
    shown = []
    monkeypatch.setattr(viewer, "run_modal", shown.append)
    v.map_b.click()
    dlg = shown[0]
    assert isinstance(dlg, PhotoMapDialog) and dlg.title.text() == "Florence · 43.76960, 11.25580"
    dlg.resize(800, 600)
    tip = dlg.map._screen(*dlg.map.xy[0])
    assert abs(tip.x() - dlg.map.width() / 2) < 1 and not dlg.map.grab().isNull()
    v.step(1)
    assert not v.map_b.isEnabled()
    finish_jobs(qapp)
    assert v.place is None and not v.map_b.isEnabled()
    v.show_map()
    assert len(shown) == 1
    v.done(0)


def finish_jobs(qapp):
    from PySide6.QtCore import QThreadPool
    QThreadPool.globalInstance().waitForDone(5000)
    qapp.processEvents()


@pytest.fixture
def server(monkeypatch):
    """Tiles from this computer: the tests never ask OpenStreetMap."""
    import io
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from hpm.ui import tiles
    asked = []
    buf = io.BytesIO()
    Image.new("RGB", (256, 256), (10, 200, 10)).save(buf, "PNG")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append((self.path, {k.lower(): v for k, v in self.headers.items()}))  # Qt may write them in lower case
            self.send_response(503 if httpd.down else 200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "max-age=604800")
            self.send_header("Content-Length", str(len(buf.getvalue())))
            self.end_headers()
            self.wfile.write(buf.getvalue())

        def log_message(self, *_):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.down, httpd.asked = False, asked
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setattr(tiles, "URL", f"http://127.0.0.1:{httpd.server_port}/{{z}}/{{x}}/{{y}}.png")
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def green(m):
    img = m.grab().toImage()
    c = img.pixelColor(img.width() // 2 + 90, img.height() // 2 + 90)
    return c.green() > 150 and c.red() < 60


def test_online_map(qapp, lib, server):
    from hpm import __version__
    window, m, tiles = lib.window(), lib.map_view.map, lib.provider.tiles
    for _ in range(30):
        qapp.processEvents()
    assert not m.online and m.credit.isHidden() and not server.asked and tiles._net is None

    window.settings.setValue("map/online", True)
    tiles.sync()
    assert m.online and not m.credit.isHidden()
    wait(qapp, lambda: server.asked and not tiles._pending and not m._ask.isActive())
    assert green(m) and m.notice.isHidden()
    path, headers = server.asked[0]
    assert headers["user-agent"] == f"HomePhotoManager/{__version__}" and "referer" not in headers
    z, _, _, squares = m._tiles_in_sight()
    assert {p for p, _ in server.asked} <= {f"/{z}/{x}/{y}.png" for x, y in squares}  # only what is in sight
    for _ in range(40):
        m.zoom(2)
    assert m.scale == 256 * 2 ** 19 and m._tiles_in_sight()[0] == 19 and not m.grab().isNull()

    tiles.sync()  # nothing has changed
    window.settings.setValue("map/online", False)
    tiles.sync()
    assert not m.online and m.scale == 1_500_000 and m.credit.isHidden()
    assert not tiles._mem and not tiles._pending
    assert not [f for _, _, fs in os.walk(tiles.folder) for f in fs if f.endswith(".d")]
    n = len(server.asked)
    m.show_all()
    m.grab()
    for _ in range(30):
        qapp.processEvents()
    assert len(server.asked) == n


def test_online_map_not_reachable(qapp, lib, server):
    window, m, tiles = lib.window(), lib.map_view.map, lib.provider.tiles
    server.down = True
    window.settings.setValue("map/online", True)
    tiles.sync()
    wait(qapp, lambda: tiles.error and not tiles._pending)
    n = len(server.asked)
    assert not m.notice.isHidden() and not green(m)
    m._ask_tiles()
    qapp.processEvents()
    assert len(server.asked) == n and not tiles._pending  # not asked again at once
    server.down = False
    tiles._failed = {k: -1000 for k in tiles._failed}
    m._ask_tiles()
    wait(qapp, lambda: not tiles.error and not tiles._pending)
    assert m.notice.isHidden() and green(m)


def test_the_online_map_asks_first(qapp, window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from hpm.ui.settings_dialog import SettingsDialog
    dlg = SettingsDialog(window.settings, window.backups, SettingsDialog.MAP, window)
    assert not dlg.online.isChecked()
    texts, answer = [], ["Cancel"]
    monkeypatch.setattr(QMessageBox, "exec", lambda box: texts.append(box.informativeText()) or next(
        b for b in box.buttons() if b.text() == answer[0]).click())
    dlg.online.click()
    assert not dlg.online.isChecked() and not window.settings.value("map/online", False, type=bool)
    assert "IP address" in texts[0]
    answer[0] = "Turn on"
    dlg.online.click()
    assert dlg.online.isChecked() and window.settings.value("map/online", False, type=bool)
    dlg.online.click()  # turning it off needs no question
    assert len(texts) == 2 and not window.settings.value("map/online", True, type=bool)
