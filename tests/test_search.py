"""Search in the library (issue 43)."""
import os
from datetime import datetime

import pytest

from hpm.core import search
from hpm.core.library import Entry
from hpm.core.tags import FAVORITE

from test_serious_bugs import library, wait  # noqa: F401 - fixtures
from test_undo_organize import name_face, trashed, window  # noqa: F401 - fixtures

ROOT = os.path.abspath("lib")
TAGS = {"Anna Rossi": {1, 2}, "Anna Bianchi": {3}, "Città": {1, 4}, "Mare": {2, 3}, FAVORITE: {5}}
FILES = [("Vacanze 2023/Forte dei Marmi/IMG_0001.jpg", datetime(2023, 8, 12, 9)),
         ("Vacanze 2023/IMG_20231.jpg", datetime(2023, 8, 30, 9)),
         ("Vari/Perché no.png", datetime(2021, 8, 12, 9)),
         ("Vari/gennaio neve.jpg", datetime(2022, 2, 1, 9)),
         ("video/MOV_7.mov", datetime(2022, 12, 8, 9)),
         ("IMG_20231.jpg", datetime(2019, 5, 1, 9))]


def find(query):
    entries = [Entry(os.path.join(ROOT, *p.split("/")), d, 1.0) for p, d in FILES]
    index = search.SearchIndex(ROOT, entries, lambda p: next(i for i, e in enumerate(entries) if e.path == p))
    found = index.search(search.parse(query), TAGS, lambda names: TAGS[names[0]])
    return [entries.index(e) for e in found]


@pytest.mark.parametrize("query, expected", [
    ("0001", [0]), ("img_0001.JPG", [0]), ("perche", [2]), ("PERCHÉ", [2]), ("marmi", [0]),
    ("lib", []),  # the folder of the library isn't part of the search
    ("anna", [1, 2, 3]), ('"anna rossi"', [1, 2]), ("anna mare", [2, 3]), ("citta", [1, 4]), ("CITTÀ anna", [1]),
    ("2023", [0, 1]), ("agosto", [0, 1, 2]), ("August 2023", [0, 1]), ("anna agosto 2023", [1]),
    ("gennaio", [3]),  # by name: nothing was taken in January
    ("12/08/2023", [0]), ("12.8.23", [0]), ("2023-08-12", [0]), ("08/30/2023", [1]), ("12/08", [0, 2]),
    ("08/2023", [0, 1]), ("2022/12", [4]), ("12 agosto", [0, 2]), ("August 12 2021", [2]),
    ("31/02/2023", []), ("favorites", [5]), ("anna 2050", []), ("&", [0, 1, 2, 3, 4, 5]), ('"', [0, 1, 2, 3, 4, 5]),
])
def test_search(query, expected):
    assert find(query) == expected


def test_suggestions():
    assert search.suggestions("ross", TAGS) == ["Anna Rossi"]
    assert search.suggestions("ANN", TAGS) == ["Anna Bianchi", "Anna Rossi"]
    assert search.suggestions("fav", TAGS) == [FAVORITE] and search.suggestions("", TAGS) == []
    assert search.complete("2023 ann", 8, "Anna Rossi") == ('2023 "Anna Rossi" ', 18)
    assert search.complete("cit 2023", 3, "Città") == ("Città 2023", 6)
    assert search.last_word('sea "anna ro') == (4, "anna ro") and search.last_word('"anna rossi"')[1] == ""


def type_in(qapp, lib, text):
    from PySide6.QtTest import QTest
    lib.search_field.selectAll()
    QTest.keyClicks(lib.search_field, text)
    lib.search_field._timer.stop()
    lib._search(lib.search_field.text())
    qapp.processEvents()


def test_the_search_opens_and_goes_back(qapp, library, monkeypatch):
    lib, w = library, library.window()
    a, b = lib.public[3].path, lib.public[4].path
    w.tags.add([a, b], "Sea")
    lib.zoom.setValue(lib.zoom.maximum())
    qapp.processEvents()
    lib.all_grid.verticalScrollBar().setValue(300)
    w.show_page(w.people)
    w._search_library()
    assert w.pages.currentWidget() is lib and not lib.search_bar.isHidden()
    assert lib.stack.currentWidget() is lib.all_grid  # until something is typed
    type_in(qapp, lib, "sea t")  # “t” is also a shortcut
    assert lib.current_grid() is lib.search_grid and not lib.search_grid.model_.items
    assert lib.search_count.text() == "No photos found"
    type_in(qapp, lib, "sea 2024")
    assert [e.path for e in lib.search_grid.model_.items] == [a, b] and lib.search_count.text() == "2 photos"
    # same actions as in the other views, and the results follow the changes
    lib._focus_results()
    lib.search_grid.selectAll()
    assert not lib.sel_bar.isHidden() or lib._bar_timer.isActive()
    w.tags.remove([b], "Sea")
    assert [e.path for e in lib.search_grid.model_.items] == [a]
    lib.load(lib.root)
    wait(qapp, lambda: lib.task is None)
    assert lib.searching and len(lib.search_grid.model_.items) == 1
    lib.search_grid.selectAll()
    lib._escape(lib.search_grid)  # the first Esc only deselects
    assert lib.searching
    lib._escape(lib.search_grid)
    assert not lib.searching and lib.search_bar.isHidden() and lib.search_field.text() == ""
    assert lib.stack.currentWidget() is lib.all_grid and lib.all_grid.verticalScrollBar().value() == 300
    # choosing a view closes it too
    lib.open_search()
    type_in(qapp, lib, "sea")
    lib.mode_group.button(1).click()
    assert not lib.searching and lib.stack.currentWidget() is lib.all_grid
    lib.open_search()
    type_in(qapp, lib, "sea")
    lib.search_field.completer_.popup().hide()
    lib.search_field._escape()
    assert lib.search_bar.isHidden()


def test_private_photos_are_not_found(qapp, library):
    lib, w = library, library.window()
    path = lib.public[0].path
    w.tags.add([path], "Secret")
    lib.open_search()
    type_in(qapp, lib, "secret")
    lib.search_grid.selectAll()
    lib.toggle_private()
    assert lib.search_grid.model_.items == [] and lib.searching
    type_in(qapp, lib, os.path.basename(path))
    assert lib.search_grid.model_.items == []
    lib.search_field._suggest()
    assert "Secret" not in lib._tag_names()


def test_deleting_from_the_results(qapp, library, trashed, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    lib = library
    monkeypatch.setattr(QMessageBox, "exec", lambda box: box.defaultButton().click())
    lib.open_search()
    type_in(qapp, lib, "p0")
    assert len(lib.search_grid.model_.items) == 10
    lib.search_grid.setCurrentIndex(lib.search_grid.model_.index(2))
    lib.delete_selected()
    assert len(trashed) == 1 and len(lib.search_grid.model_.items) == 9 and len(lib.public) == 59


def test_people_are_suggested(qapp, library):
    lib, w = library, library.window()
    name_face(w, lib.public[0].path, "Anna Rossi")
    w.tags.add([lib.public[1].path], "Annecy")
    lib.open_search()
    from PySide6.QtTest import QTest
    QTest.keyClicks(lib.search_field, "2024 ann")
    model = lib.search_field.model_
    assert [model.item(i).text() for i in range(model.rowCount())] == ["Anna Rossi", "Annecy"]
    lib.search_field.completer_.activated.emit("Anna Rossi")
    assert lib.search_field.text() == '2024 "Anna Rossi" '
    wait(qapp, lambda: lib.searching)
    assert len(lib.search_grid.model_.items) == 1
