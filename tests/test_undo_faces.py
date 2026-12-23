"""People: “Undo last action” puts faces, people and tags back as they were."""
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
    s.tags.add(s.paths[:3], "Sea")
    s.anna = s.assign_new(s.ids[:2], "Anna").id
    s.bea = s.assign_new([s.ids[2]], "Bea").id
    s.tags.add([s.paths[5]], "Anna")   # tag set by hand on a photo without Anna's faces
    s.tags.add(s.paths[:2], "After")    # the order of the tags must stay this one
    yield s
    s.store.close()
    s.tags.store.close()


def add(s, path, i):
    return s.store.add_detections(path, 1.0, 1, [Detection((0, 0, 1, 1), 0.9, np.eye(EMB_DIM, dtype=np.float32)[i],
                                                           None)])[0]


def state(s):
    return s.store.snapshot(), [s.tags.tags_of(p) for p in s.paths], s.tags.all_names()


ACTIONS = {
    "new name": lambda s: s.assign_new(s.ids[3:5], "Carla"),
    "existing name": lambda s: s.assign(s.ids[3:5], s.anna),
    "omonima": lambda s: s.assign_new(s.ids[3:5], "Anna"),
    "ignore unknown faces": lambda s: s.ignore(s.ids[3:5]),
    "ignore a person's face": lambda s: s.ignore(s.ids[:1]),
    "not this person": lambda s: s.unassign(s.ids[:2]),
    "sposta": lambda s: s.move(s.ids[:1], s.bea),
    "rinomina": lambda s: s.rename(s.anna, "Annalisa"),
    "only case": lambda s: s.rename(s.anna, "ANNA"),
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
    assert env.undo_text() == "" and env.undo() == ""  # only the last one
    assert state(env) == before


def test_only_the_last_action(env):
    env.ignore([env.ids[3]])
    middle = state(env)
    env.assign_new([env.ids[4]], "Carla")
    assert env.undo() == "1 face assigned to “Carla”"
    assert state(env) == middle
    assert env.undo() == ""
    assert env.assign_new([env.ids[4]], "Carla").label == "Carla"  # the name is free again


def test_later_changes_are_kept(env, tmp_path):
    """Faces recognized by an analysis and favorites set after the action aren't lost."""
    env.rename(env.anna, "Annalisa")
    new_path = str(tmp_path / "new.jpg")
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
    assert page.undo_btn.isEnabled() and page.last_action.text() == "Person “Anna” merged with “Bea”"
    dlg.undo_btn.click()
    assert dlg.pid == env.anna and not dlg.undo_btn.isEnabled() and state(env) == before
    env.ignore([env.ids[3]])
    page.refresh()
    page.undo_btn.click()
    assert state(env) == before and not page.undo_btn.isEnabled() and page.last_action.text() == ""
