"""Interface languages: catalog, choice at the first start, File > Language, language-neutral data."""
import ast
import os
import re
from datetime import datetime
from pathlib import Path

import pytest

from hpm import i18n
from hpm.core import naming
from hpm.core.tags import FAVORITE, tag_label, typed_name
from hpm.i18n import tr, trn
from hpm.locales.it import TEXTS

HPM = Path(i18n.__file__).parent
DT = datetime(2024, 3, 9, 7, 5, 1)


@pytest.fixture
def language():
    yield i18n.set_language
    i18n.set_language("en")


def _calls():
    """(file:line, text, has values) of all the tr/trn calls."""
    for path in HPM.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("tr", "trn") and path.name != "i18n.py":
                args = node.args if node.func.id == "tr" else node.args[1:]
                for a in args:
                    where = f"{path.name}:{node.lineno}"
                    assert isinstance(a, ast.Constant), f"{where}: the text must be a literal"
                    yield where, a.value, node.func.id == "trn" or bool(node.keywords)


def test_every_text_is_translated():
    used = set()
    for where, text, has_values in _calls():
        used.add(text)
        assert text in TEXTS, where
        if has_values:  # same placeholders in both languages
            fields = [set(re.findall(r"(?<!\{)\{(\w+)\}", t)) for t in (text, TEXTS[text])]
            assert fields[0] == fields[1], where
    assert used == set(TEXTS)  # no leftovers in the catalog


def test_tr_and_plurals(language):
    assert (tr("Library"), trn(1, "1 video", "{n} videos"), trn(3, "1 video", "{n} videos")) == \
        ("Library", "1 video", "3 videos")
    language("it")
    assert (tr("Library"), trn(1, "1 new", "{n} new"), trn(3, "1 new", "{n} new")) == ("Libreria", "1 nuovo", "3 nuovi")
    with pytest.raises(ValueError):
        i18n.set_language("xx")


def test_templates_work_in_both_languages(language):
    italian, english = "{anno}/{mese_nome}/{etichetta}", "{year}/{month_name}/{tag}"
    for t in (italian, english):
        naming.validate(t, allow_slash=True)
        assert naming.uses_tag(t)
        assert naming.folder_for(t, DT, tag="x") == "2024/March/x"
        assert naming.localize(t) == english
    language("it")
    for t in (italian, english):
        assert naming.folder_for(t, DT, tag="x") == "2024/Marzo/x"
        assert naming.localize(t) == italian
    assert naming.localize("{boh}_{n}") == "{boh}_{n}"


def test_favorites_keep_their_saved_name(language):
    assert tag_label(FAVORITE) == "Favorites" and typed_name(" favorites ") == FAVORITE
    language("it")
    assert tag_label(FAVORITE) == "Preferiti" and typed_name("preferiti") == FAVORITE
    assert tag_label("Favorites") == "Favorites"


def _settings(tmp_path, **values):
    from PySide6.QtCore import QSettings
    s = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    for k, v in values.items():
        s.setValue(k.replace("__", "/"), v)
    return s


def test_first_start_asks_only_once(qapp, tmp_path, monkeypatch):
    from hpm import app

    asked = []

    def choose(dlg):
        asked.append(1)
        dlg.buttons["it"].click()

    monkeypatch.setattr(app.LanguageDialog, "exec", choose)
    s = _settings(tmp_path)
    assert app.initial_language(s) == "it" and app.initial_language(s) == "it"
    assert len(asked) == 1


def test_closing_the_question_asks_again(qapp, tmp_path, monkeypatch):
    from hpm import app

    monkeypatch.setattr(app.LanguageDialog, "exec", lambda dlg: dlg.reject())
    monkeypatch.setattr(app, "system_language", lambda: "it")
    s = _settings(tmp_path)
    assert app.initial_language(s) == "it" and s.value("language") is None


def test_saved_settings_follow_the_language(qapp, tmp_path, language):
    from hpm.ui.organize_page import OrganizePage
    from hpm.ui.people_page import FaceService
    from hpm.ui.tags_ui import Tags

    s = _settings(tmp_path, org__folder_tpl="{anno}/{etichetta}", org__untagged="Senza etichetta",
                  faces__similarity="Permissiva")
    tags = Tags(str(tmp_path / "t.sqlite"))
    faces = FaceService(str(tmp_path), tags, s)
    assert s.value("faces/similarity") == "loose" and faces.threshold == 0.38
    page = OrganizePage(None, s, tags, None)
    assert page.folder_tpl.currentText() == "{year}/{tag}" and page.untagged.text() == "Untagged"
    page._save_settings()
    language("it")
    page = OrganizePage(None, s, tags, None)
    assert page.folder_tpl.currentText() == "{anno}/{etichetta}" and page.untagged.text() == "Senza etichetta"
    faces.close()
    tags.store.close()


@pytest.fixture
def window(qapp, tmp_path, monkeypatch, language):
    from PySide6.QtCore import QStandardPaths, Qt
    from hpm import app

    s = _settings(tmp_path, updates__auto=False, language="en")
    monkeypatch.setattr(app, "QSettings", lambda: s)
    monkeypatch.setattr(QStandardPaths, "writableLocation", lambda _: str(tmp_path / "data"))
    os.makedirs(tmp_path / "data", exist_ok=True)
    w = app.MainWindow()
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.show()
    yield w, s
    qapp.setQuitOnLastWindowClosed(True)
    app.apply_language("en")


def test_file_language_menu(window):
    w, s = window
    changed = []
    w.language_changed.connect(changed.append)
    assert {a.text(): a.isChecked() for a in w.lang_actions.actions()} == {"English": True, "Italiano": False}
    w.change_language("en")  # already in use: nothing happens
    assert not changed and w.isVisible()
    next(a for a in w.lang_actions.actions() if a.data() == "it").trigger()
    assert changed == ["it"] and s.value("language") == "it" and not w.isVisible()


def test_refused_closing_keeps_the_language(window, monkeypatch):
    w, s = window
    monkeypatch.setattr(w, "close", lambda: False)
    next(a for a in w.lang_actions.actions() if a.data() == "it").trigger()
    assert s.value("language") == "en"
    assert [a.data() for a in w.lang_actions.actions() if a.isChecked()] == ["en"]
    monkeypatch.undo()
    w.close()


def test_qt_buttons_are_translated(qapp, language):
    from PySide6.QtWidgets import QMessageBox
    from hpm.app import apply_language

    def yes():
        box = QMessageBox()
        return box.addButton(QMessageBox.StandardButton.Yes).text().replace("&", "")

    apply_language("it")
    assert yes() == "Sì"
    apply_language("en")
    assert yes() == "Yes"
