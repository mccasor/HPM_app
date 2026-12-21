import shutil

from PIL import Image

from hpm.core import duplicates


def test_exact_and_similar_grouping(make_photo, tmp_path):
    a = make_photo("a.jpg", color=(10, 120, 200), size=(200, 150), pattern=True)
    b = str(tmp_path / "src" / "b.jpg")
    shutil.copy(a, b)  # identica
    c = str(tmp_path / "src" / "c.jpg")
    Image.open(a).resize((100, 75)).save(c, quality=60)  # ridimensionata: simile
    d = make_photo("d.jpg", color=(250, 250, 10), size=(200, 150))  # diversa
    groups = duplicates.group_similar([a, b, c, d], threshold=4)
    assert len(groups) == 1 and sorted(groups[0]) == [0, 1, 2]
    exact = duplicates.group_similar([a, b, c, d], threshold=-1)
    assert [sorted(g) for g in exact] == [[0, 1]]


def test_bktree_matches_bruteforce():
    import random
    rnd = random.Random(1)
    hashes = [rnd.getrandbits(64) for _ in range(300)]
    hashes += [h ^ (1 << rnd.randrange(64)) for h in hashes[:50]]
    tree = duplicates._BKTree()
    for i, h in enumerate(hashes):
        tree.add(h, i)
    for q in hashes[:40]:
        expect = {i for i, h in enumerate(hashes) if duplicates.hamming(q, h) <= 5}
        assert set(tree.query(q, 5)) == expect
