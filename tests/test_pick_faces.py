"""People, “To identify”: ignoring more groups at once and leaving faces out with a click."""
import os

import numpy as np
import pytest
from PIL import Image

from hpm.core import faces as fc

from test_undo_organize import window  # noqa: F401 - fixture


@pytest.fixture
def groups(qapp, window, make_photo):
    """Three groups, of 3, 2 and 1 faces."""
    embs, page = np.eye(3, fc.EMB_DIM, dtype=np.float32), window.people
    for i, who in enumerate((0, 0, 0, 1, 1, 2)):
        path = make_photo(f"{i}.jpg")
        st = os.stat(path)
        crop = np.asarray(Image.new("RGB", (112, 112), (200, 60 * who, 30 * i)))
        window.faces.store.add_detections(path, st.st_mtime, st.st_size,
                                          [fc.Detection((0, 0, 9, 9), 0.9, embs[who], crop)])
    window.show_page(page)
    page.tab_btns[1].setChecked(True)
    page.refresh()
    qapp.processEvents()
    assert [len(g) for g in page._groups] == [3, 2, 1]
    return page


def right_click(page, row, monkeypatch, choose=True):
    from PySide6.QtWidgets import QMenu

    from hpm.ui import people_page
    seen = []

    class Menu(QMenu):
        def exec(self, *args):
            seen.extend(a.text() for a in self.actions())
            if choose:
                self.actions()[0].trigger()

    monkeypatch.setattr(people_page, "QMenu", Menu)
    page.unknown.customContextMenuRequested.emit(page.unknown.visualItemRect(page.unknown.item(row)).center())
    return seen


def test_more_groups_are_ignored_together(qapp, groups, window, monkeypatch):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    page, lst = groups, groups.unknown
    for row, key in ((0, Qt.KeyboardModifier.NoModifier), (2, Qt.KeyboardModifier.ControlModifier)):
        QTest.mouseClick(lst.viewport(), Qt.MouseButton.LeftButton, key, lst.visualItemRect(lst.item(row)).center())
    assert right_click(page, 2, monkeypatch) == ["Ignore 4 faces"]
    assert [len(g) for g in page._groups] == [2] and lst.count() == 1
    page.undo()
    assert [len(g) for g in page._groups] == [3, 2, 1]
    # on a group that isn't selected, only that one
    lst.item(0).setSelected(True)
    assert right_click(page, 1, monkeypatch, choose=False) == ["Ignore 2 faces"]
    assert [lst.row(i) for i in lst.selectedItems()] == [1]
    page.unknown.customContextMenuRequested.emit(QPoint(lst.viewport().width() - 1, lst.viewport().height() - 1))


def test_a_click_leaves_a_face_out(qapp, groups, window, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from hpm.ui import people_page
    group = groups._groups[0]
    dlg = people_page.NameFacesDialog(window.faces, group, None, window)
    dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    dlg.show()
    qapp.processEvents()

    def spot(row):
        return dlg.list.visualItemRect(dlg.list.item(row)).center()

    def click(row):
        QTest.mouseClick(dlg.list.viewport(), Qt.MouseButton.LeftButton, pos=spot(row))

    assert dlg.chosen() == group and dlg.count.text() == "3 faces selected of 3"
    click(1)
    assert dlg.chosen() == [group[0], group[2]] and dlg.count.text() == "2 faces selected of 3"
    click(2)
    click(1)
    assert dlg.chosen() == group[:2]
    # double click opens the photo and leaves the choice as it was
    opened = []
    monkeypatch.setattr(people_page, "open_photo_of_face", lambda store, ids, fid, *a: opened.append(fid))
    for row in (0, 2):
        vp = dlg.list.viewport()
        click(row)  # QTest only sends the second click
        QTest.mouseDClick(vp, Qt.MouseButton.LeftButton, pos=spot(row))
        qapp.processEvents()
        assert opened.pop() == group[row] and dlg.chosen() == group[:2]
    dlg.name.setText("Anna")
    dlg._assign()
    anna = window.faces.store.persons()[0]
    assert (anna.label, anna.faces) == ("Anna", 2)
    assert window.faces.store.stats()[2] == 4
