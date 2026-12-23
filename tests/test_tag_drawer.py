"""Visualizzatore: etichette nel pannello a destra che si apre e si chiude (#35)."""
import os
import time
from datetime import datetime

import pytest
from PySide6.QtCore import Qt

TEN = ["Chiara", "Marco", "Rosa", "Natale", "Famiglia", "Nonni", "Casa", "Da stampare", "Album 2025",
       "Cena della vigilia con tutti i cugini"]


def wait(pred, timeout=5.0):
    from PySide6.QtWidgets import QApplication
    end = time.time() + timeout
    while not pred():
        assert time.time() < end, "tempo scaduto"
        QApplication.processEvents()
        time.sleep(0.005)


@pytest.fixture
def viewer(qapp, make_photo, tmp_path):
    from hpm.core.library import Entry
    from hpm.ui.tags_ui import Tags
    from hpm.ui.viewer import Viewer

    Viewer.drawer_open = False
    tags = Tags(str(tmp_path / "tags.sqlite"))
    paths = [make_photo(f"{i}.jpg") for i in range(3)]
    tags.add([paths[0]], "Natale")
    for name in TEN:
        tags.add([paths[1]], name)
    made = []

    def make(index=0):
        v = Viewer([Entry(p, datetime(2024, 1, 1), os.path.getmtime(p)) for p in paths], index, tags=tags)
        v.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        v.resize(1000, 600)
        v.show()
        made.append(v)
        return v

    yield make
    for v in made:
        v.close()
    Viewer.drawer_open = False
    tags.store.close()


def settled(d):
    from PySide6.QtCore import QAbstractAnimation
    return d.anim.state() == QAbstractAnimation.State.Stopped


@pytest.mark.parametrize("index, names", [(0, ["Natale"]), (1, TEN)])
def test_opens_and_closes(viewer, index, names):
    from hpm.ui.tag_drawer import PANEL_WIDTH, TAB_WIDTH

    v = viewer(index)
    d = v.drawer
    assert d.width() == TAB_WIDTH and d.count.text() == str(len(names))
    assert "Etichette" not in v.title.text()
    closed = v.stack.width()
    d.tab.click()
    wait(lambda: settled(d))
    assert d.width() == TAB_WIDTH + PANEL_WIDTH and d.names == names
    wait(lambda: v.stack.width() == closed - PANEL_WIDTH)  # la foto si restringe, non viene coperta
    assert not any(w.graphicsEffect().isEnabled() for w in d._rows)
    assert [w.y() for w in d._rows] == sorted({w.y() for w in d._rows})
    d.tab.click()
    wait(lambda: settled(d))
    assert d.width() == TAB_WIDTH and not d.is_open


def test_cascade_order_and_reversal(viewer):
    d = viewer(1).drawer
    d.is_open = True
    d._apply(300)
    seen = [w.graphicsEffect().opacity() for w in d._rows]
    assert seen[0] > seen[1] > seen[2] > 0 and seen[-1] == 0  # una dopo l'altra, dall'alto
    d.set_open(False)  # a metà: torna indietro da lì, senza scatti
    assert d.anim.startValue() == 300
    wait(lambda: settled(d))
    assert d._time == 0


def test_many_tags_stay_quick_and_scroll(viewer):
    v = viewer(0)
    v.drawer.set_names([f"Etichetta {i}" for i in range(40)])
    assert v.drawer._total() < 1000
    v.drawer.set_open(True, animate=False)
    wait(lambda: v.drawer.scroll.verticalScrollBar().maximum() > 0)


def test_changes_and_navigation(viewer):
    from PySide6.QtWidgets import QPushButton

    v = viewer(1)
    d = v.drawer
    d.set_open(True, animate=False)
    d._rows[0].findChild(QPushButton).click()  # ✕ su «Chiara»
    assert d.names == TEN[1:] and v.tags.tags_of(v.current.path) == TEN[1:]
    v.toggle_favorite()
    assert d.names == TEN[1:]  # i Preferiti si vedono dal cuore
    v.step(1)
    assert d.names == [] and d.is_open and d.count.isHidden()
    v.step(-1)
    assert d.names == TEN[1:]
    assert viewer(0).drawer.is_open  # resta come lo si è lasciato


def test_add_opens_the_dialog(viewer, monkeypatch):
    from hpm.ui import viewer as module

    opened = []
    monkeypatch.setattr(module, "run_modal", opened.append)
    v = viewer(0)
    v.drawer.add_btn.click()
    assert len(opened) == 1 and opened[0].panel.paths == [v.current.path]


def test_hidden_without_tags(qapp, make_photo):
    from hpm.core.library import Entry
    from hpm.ui.viewer import Viewer

    p = make_photo("a.jpg")
    v = Viewer([Entry(p, datetime(2024, 1, 1), os.path.getmtime(p))], 0)
    assert v.drawer.isHidden()
