"""Stati vuoti (#26), file nuovi e mancanti all'apertura (#33), percentuale accanto alla barra (#34)."""

import os
import shutil
import time

import pytest

from hpm.core.library import DateCache, changes_since


def _wait(pred, timeout=10.0):
    from PySide6.QtWidgets import QApplication

    end = time.monotonic() + timeout
    while not pred() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)
    assert pred()


@pytest.fixture
def open_page(qapp, tmp_path):
    """Apre la pagina Libreria come a un nuovo avvio (stesse impostazioni e stessi dati)."""
    from PySide6.QtCore import QSettings

    from hpm.ui.library_page import LibraryPage
    from hpm.ui.tags_ui import Tags

    pages = []

    def make():
        for p in pages:
            p.shutdown()
        pages.clear()
        settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
        page = LibraryPage(str(tmp_path / "cache"), settings, Tags(str(tmp_path / "tags.sqlite")))
        pages.append(page)
        return page

    yield make
    for p in pages:
        p.shutdown()


@pytest.fixture
def lib(tmp_path, make_photo):
    root = tmp_path / "lib"
    for name in ("a.jpg", "b.jpg"):
        make_photo(name, folder=root / "2024" / "Marzo")
    make_photo("c.jpg", folder=root)
    return root


def load(page, root, **kw):
    page.load(str(root), **kw)
    _wait(lambda: page.task is None)


def names(paths):
    return [os.path.basename(p) for p in paths]


# --- #33 ---------------------------------------------------------------------------------------


def test_changes_skip_unreadable_folders(tmp_path):
    cache = DateCache(str(tmp_path / "c.sqlite"))
    root = str(tmp_path / "lib")
    a, b, c = (os.path.join(root, *p) for p in (("x", "a.jpg"), ("y", "b.jpg"), ("c.jpg",)))
    assert cache.last_seen(root) is None
    cache.update_seen(root, added=[a, b])
    assert changes_since(cache.last_seen(root), [c]) == ([c], [a, b])
    assert changes_since(cache.last_seen(root), [c], [os.path.join(root, "x")]) == ([c], [b])
    cache.close()


def test_new_and_missing_are_reported_once(open_page, lib, make_photo):
    page = open_page()
    load(page, lib)
    assert page.changes_bar.isHidden()  # prima apertura: niente da confrontare

    os.remove(lib / "c.jpg")
    make_photo("d.jpg", folder=lib)
    make_photo("segreta.jpg", folder=lib / "private")
    page = open_page()
    messages = []
    page.status.connect(messages.append)
    load(page, lib)
    assert (names(page.changes[0]), names(page.changes[1])) == (["d.jpg"], ["c.jpg"])
    assert not page.changes_bar.isHidden() and "1 nuovo, 1 mancante" in page.changes_label.text()
    assert "1 nuovo, 1 mancante" in messages[-1]

    load(page, lib)
    assert page.changes_bar.isHidden()


def test_changes_made_by_the_app_are_not_reported(open_page, lib, make_photo):
    page = open_page()
    load(page, lib)
    page.set_mode(1)
    grid = page.all_grid
    row = next(i for i, e in enumerate(grid.model_.items) if e.name == "c.jpg")
    page._select_row(grid, row)
    page.toggle_private(grid)
    assert (lib / "private" / "c.jpg").exists()
    load(page, lib)
    assert page.changes == ([], [])

    make_photo("organizzata.jpg", folder=lib)
    load(page, lib, quiet=True)
    assert page.changes == ([], [])
    load(page, lib)
    assert page.changes == ([], [])


def test_reopens_last_folder_or_nearest_parent(open_page, lib):
    page = open_page()
    load(page, lib)
    page.open_folder(str(lib / "2024" / "Marzo"))
    page = open_page()
    load(page, lib)
    assert page.folder == str(lib / "2024" / "Marzo")
    shutil.rmtree(lib / "2024" / "Marzo")
    page = open_page()
    load(page, lib)
    assert page.folder == str(lib / "2024")


def test_private_folder_is_not_reopened(open_page, lib, make_photo):
    make_photo("segreta.jpg", folder=lib / "private")
    page = open_page()
    load(page, lib)
    page.open_folder(str(lib / "private"))
    page = open_page()
    load(page, lib)
    assert page.folder == str(lib)


def test_unreachable_root_is_not_all_missing(open_page, lib, tmp_path):
    page = open_page()
    load(page, lib)
    os.rename(lib, tmp_path / "scollegato")
    page = open_page()
    page.load(str(lib))
    assert page.task is None and "non è raggiungibile" in page.empty.text()
    assert page.refresh_btn.isEnabled() and not page.modes.isEnabled()
    os.rename(tmp_path / "scollegato", lib)
    page.refresh()
    _wait(lambda: page.task is None)
    assert len(page.public) == 3 and page.changes == ([], []) and page.modes.isEnabled()


# --- #26 ---------------------------------------------------------------------------------------


def test_library_controls_off_without_library(open_page, lib):
    page = open_page()
    controls = (page.refresh_btn, page.modes, page.zoom)
    assert not any(w.isEnabled() for w in controls)
    load(page, lib)
    assert all(w.isEnabled() for w in controls)


def test_people_empty_state(qapp, tmp_path):
    import numpy as np
    from PySide6.QtCore import QSettings

    from hpm.core.faces import EMB_DIM, Detection
    from hpm.ui.people_page import FaceService, PeoplePage
    from hpm.ui.tags_ui import Tags

    class Library:
        public = []
        provider = None

    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    service = FaceService(str(tmp_path), Tags(str(tmp_path / "tags.sqlite")), settings)
    service.available = lambda: True
    page = PeoplePage(service, Library())
    try:
        assert [page.analyze_btn.isHidden(), page.empty_btn.isHidden()] == [True, False]
        assert not page.clear_btn.isEnabled()
        emb = np.eye(1, EMB_DIM, dtype=np.float32)[0]
        service.store.add_detections(str(tmp_path / "a.jpg"), 1.0, 1, [Detection((0, 0, 1, 1), 0.9, emb, None)])
        page.refresh()
        assert page.clear_btn.isEnabled()
        for tab in (0, 1):  # Persone è vuota, Da identificare no: «Analizza» resta sempre uno solo
            page.tab_btns[tab].setChecked(True)
            page._sync_stack()
            assert [page.analyze_btn.isHidden(), page.empty_btn.isHidden()] == [False, True]
    finally:
        service.store.close()


# --- #34 ---------------------------------------------------------------------------------------


def test_percent_beside_the_bar(qapp):
    from hpm.ui.widgets import ProgressBar

    p = ProgressBar()
    p.setRange(0, 0)
    assert p.percent.text() == "" and not p.bar.isTextVisible()
    width = p.percent.width()
    p.setRange(0, 2674)
    for value, text in ((0, "0%"), (241, "9%"), (2673, "99%"), (2674, "100%")):
        p.setValue(value)
        assert p.percent.text() == text and p.percent.width() == width
    assert p.percent.fontMetrics().horizontalAdvance("100%") <= width
