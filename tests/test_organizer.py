import os
import shutil
from datetime import datetime

from hpm.core import organizer


def _opts(tmp_path, **kw):
    return organizer.Options(str(tmp_path / "src"), str(tmp_path / "dst"), **kw)


def test_full_flow_moves_and_renames(make_photo, tmp_path):
    make_photo("x.jpg", datetime(2023, 3, 1), color=(1, 2, 3), pattern=True)
    make_photo("y.jpg", datetime(2023, 3, 2), color=(200, 10, 90), size=(80, 80))
    make_photo("z.JPG", datetime(2022, 12, 25), color=(30, 200, 30), size=(50, 90), pattern=True)
    opts = _opts(tmp_path, find_duplicates=False)
    an = organizer.analyze(opts)
    plan = organizer.plan(opts, an.items)
    res = organizer.execute(opts, plan, [])
    assert not res.errors
    dst = tmp_path / "dst"
    assert sorted(os.listdir(dst / "2023" / "Marzo")) == ["Marzo_2023.jpg", "Marzo_2023_1.jpg"]
    assert os.listdir(dst / "2022" / "Dicembre") == ["Dicembre_2022.jpg"]
    assert os.listdir(tmp_path / "src") == []


def test_no_overwrite_of_existing_destination(make_photo, tmp_path):
    make_photo("x.jpg", datetime(2023, 3, 1))
    existing = tmp_path / "dst" / "2023" / "Marzo"
    existing.mkdir(parents=True)
    (existing / "Marzo_2023.jpg").write_bytes(b"vecchia")
    opts = _opts(tmp_path, find_duplicates=False, copy=True)
    plan = organizer.plan(opts, organizer.analyze(opts).items)
    assert os.path.basename(plan[0].target) == "Marzo_2023_1.jpg"
    organizer.execute(opts, plan, [])
    assert (existing / "Marzo_2023.jpg").read_bytes() == b"vecchia"
    assert os.path.exists(tmp_path / "src" / "x.jpg")  # copia: l'originale resta


def test_duplicates_and_default_keep(make_photo, tmp_path):
    a = make_photo("a.jpg", datetime(2023, 1, 1), size=(200, 150), pattern=True)
    shutil.copy(a, tmp_path / "src" / "b.jpg")
    from PIL import Image
    Image.open(a).resize((400, 300)).save(tmp_path / "src" / "big.jpg", quality=95)
    make_photo("other.jpg", datetime(2023, 1, 1), color=(250, 250, 0))
    opts = _opts(tmp_path)
    an = organizer.analyze(opts)
    assert len(an.items) == 4 and len(an.groups) == 1
    group = an.groups[0]
    assert len(group) == 3
    keep = organizer.default_keep(group)
    assert {os.path.basename(p) for p in keep} == {"big.jpg"}


def test_compare_with_destination(make_photo, tmp_path):
    a = make_photo("a.jpg", datetime(2023, 1, 1), pattern=True)
    (tmp_path / "dst" / "old").mkdir(parents=True)
    shutil.copy(a, tmp_path / "dst" / "old" / "copia.jpg")
    opts = _opts(tmp_path, compare_destination=True)
    an = organizer.analyze(opts)
    assert len(an.groups) == 1
    keep = organizer.default_keep(an.groups[0])
    assert keep == {str(tmp_path / "dst" / "old" / "copia.jpg")}


def test_destination_inside_source_is_skipped(make_photo, tmp_path):
    make_photo("a.jpg", datetime(2023, 1, 1))
    make_photo("old.jpg", datetime(2020, 1, 1), folder=tmp_path / "src" / "Foto" / "2020")
    opts = organizer.Options(str(tmp_path / "src"), str(tmp_path / "src" / "Foto"),
                             find_duplicates=False)
    names = [i.name for i in organizer.analyze(opts).items]
    assert names == ["a.jpg"]


def _tags(mapping):
    return lambda p: mapping.get(os.path.basename(p), [])


def test_organize_by_tag_first_and_untagged(make_photo, tmp_path):
    make_photo("a.jpg", datetime(2023, 3, 1))
    make_photo("b.jpg", datetime(2023, 4, 1), color=(1, 2, 3), pattern=True)
    make_photo("c.jpg", datetime(2023, 5, 1), color=(9, 200, 9), size=(90, 30))
    opts = _opts(tmp_path, find_duplicates=False, folder_template="{anno}/{etichetta}",
                 tag_lookup=_tags({"a.jpg": ["Mare", "Estate"], "b.jpg": ["Estate"]}),
                 untagged_folder="Senza etichetta")
    plan = organizer.plan(opts, organizer.analyze(opts).items)
    rel = sorted(os.path.relpath(a.target, opts.destination).replace(os.sep, "/") for a in plan)
    assert rel == ["2023/Estate/Aprile_2023.jpg", "2023/Mare/Marzo_2023.jpg",
                   "2023/Senza etichetta/Maggio_2023.jpg"]


def test_organize_copy_per_tag_with_move(make_photo, tmp_path):
    make_photo("a.jpg", datetime(2023, 3, 1))
    opts = _opts(tmp_path, find_duplicates=False, folder_template="{anno}/{mese_nome}/{etichetta}",
                 tag_lookup=_tags({"a.jpg": ["Mare", "Estate"]}), copy_per_tag=True)
    plan = organizer.plan(opts, organizer.analyze(opts).items)
    assert len(plan) == 2
    res = organizer.execute(opts, plan, [])
    assert not res.errors and len(res.done) == 2
    dst = tmp_path / "dst" / "2023" / "Marzo"
    assert os.path.exists(dst / "Mare" / "Marzo_2023.jpg") and os.path.exists(dst / "Estate" / "Marzo_2023.jpg")
    assert os.listdir(tmp_path / "src") == []  # spostato: l'originale non resta
