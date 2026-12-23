"""Persone: «Annulla ultima azione» rimette volti, persone ed etichette com'erano."""
import numpy as np
import pytest

from hpm.core.faces import EMB_DIM, Detection


@pytest.fixture
def env(qapp, tmp_path):
    from PySide6.QtCore import QSettings

    from hpm.ui.people_page import FaceService
    from hpm.ui.tags_ui import Tags

    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    s = FaceService(str(tmp_path / "data"), Tags(str(tmp_path / "tags.sqlite")), settings)
    s.paths = [str(tmp_path / f"{i}.jpg") for i in range(6)]
    s.ids = [add(s, p, i) for i, p in enumerate(s.paths)]
    s.tags.add(s.paths[:3], "Mare")
    s.anna = s.assign_new(s.ids[:2], "Anna").id
    s.bea = s.assign_new([s.ids[2]], "Bea").id
    s.tags.add([s.paths[5]], "Anna")   # etichetta messa a mano su una foto senza volti di Anna
    s.tags.add(s.paths[:2], "Dopo")    # l'ordine delle etichette deve restare questo
    yield s
    s.store.close()
    s.tags.store.close()


def add(s, path, i):
    return s.store.add_detections(path, 1.0, 1, [Detection((0, 0, 1, 1), 0.9, np.eye(EMB_DIM, dtype=np.float32)[i],
                                                           None)])[0]


def state(s):
    return s.store.snapshot(), [s.tags.tags_of(p) for p in s.paths], s.tags.all_names()


ACTIONS = {
    "nome nuovo": lambda s: s.assign_new(s.ids[3:5], "Carla"),
    "nome esistente": lambda s: s.assign(s.ids[3:5], s.anna),
    "omonima": lambda s: s.assign_new(s.ids[3:5], "Anna"),
    "ignora sconosciuti": lambda s: s.ignore(s.ids[3:5]),
    "ignora di una persona": lambda s: s.ignore(s.ids[:1]),
    "non è lei": lambda s: s.unassign(s.ids[:2]),
    "sposta": lambda s: s.move(s.ids[:1], s.bea),
    "rinomina": lambda s: s.rename(s.anna, "Annalisa"),
    "solo maiuscole": lambda s: s.rename(s.anna, "ANNA"),
    "unisci": lambda s: s.merge(s.anna, s.bea),
    "elimina": lambda s: s.delete_person(s.anna),
    "copertina": lambda s: s.set_cover(s.anna, s.ids[1]),
}


@pytest.mark.parametrize("name", ACTIONS)
def test_undo_restores_everything(env, name):
    before = state(env)
    ACTIONS[name](env)
    assert state(env) != before
    assert env.undo_text()
    assert env.undo()
    assert state(env) == before
    assert env.undo_text() == "" and env.undo() == ""  # solo l'ultima
    assert state(env) == before


def test_only_the_last_action(env):
    env.ignore([env.ids[3]])
    middle = state(env)
    env.assign_new([env.ids[4]], "Carla")
    assert env.undo() == "1 volto assegnato a «Carla»"
    assert state(env) == middle
    assert env.undo() == ""
    assert env.assign_new([env.ids[4]], "Carla").label == "Carla"  # il nome è di nuovo libero


def test_later_changes_are_kept(env, tmp_path):
    """Volti riconosciuti da un'analisi e preferiti messi dopo l'azione non si perdono."""
    env.rename(env.anna, "Annalisa")
    new_path = str(tmp_path / "nuova.jpg")
    fid = add(env, new_path, 0)
    env.store.auto_assign([fid], 0.45)
    env.apply_matches([(env.store.key(new_path), env.anna)])
    env.tags.toggle_favorite([env.paths[0]])
    assert env.undo()
    assert env.store.face(fid).person == env.anna
    assert env.tags.tags_of(new_path) == ["Anna"]
    assert "Preferiti" in env.tags.tags_of(env.paths[0])


@pytest.mark.parametrize("change", [
    lambda s: s.store.forget([s.paths[0]]),
    lambda s: s.store.move_keys([(s.paths[0], s.paths[0] + "x")]),
    lambda s: add(s, s.paths[0], 0),
    lambda s: s.clear_all(),
])
def test_not_available_after_files_change(env, change):
    env.ignore([env.ids[3]])
    change(env)
    now = state(env)
    assert env.undo_text() == "" and env.undo() == ""
    assert state(env) == now


def test_not_available_if_name_was_taken(env):
    env.rename(env.anna, "Annalisa")
    env.tags.add([env.paths[4]], "Anna")
    now = state(env)
    assert env.undo() == "" and state(env) == now


def test_buttons(env, qapp):
    from hpm.ui.people_page import PeoplePage, PersonDialog

    class Library:
        public = []
        provider = None

    env._undo = None
    page = PeoplePage(env, Library())
    assert not page.undo_btn.isEnabled()
    before = state(env)
    dlg = PersonDialog(env, env.anna, None)
    env.merge(env.anna, env.bea)
    dlg._merged_from, dlg.pid = env.anna, env.bea
    dlg.refresh()
    page.refresh()
    assert page.undo_btn.isEnabled() and page.last_action.text() == "Persona «Anna» unita a «Bea»"
    dlg.undo_btn.click()
    assert dlg.pid == env.anna and not dlg.undo_btn.isEnabled() and state(env) == before
    env.ignore([env.ids[3]])
    page.refresh()
    page.undo_btn.click()
    assert state(env) == before and not page.undo_btn.isEnabled() and page.last_action.text() == ""
