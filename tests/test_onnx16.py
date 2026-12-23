"""The face recognition model in the packaged app has 16-bit weights: same results as the original."""
import shutil

import numpy as np
import pytest

from hpm.core import faces, onnx16


def _model(values, data_type=1):
    v, m = onnx16._varint, onnx16._message
    tensor = v(1 << 3) + v(len(values)) + v(2 << 3) + v(data_type) + m(8, b"weights") + m(9, values.tobytes())
    return v(1 << 3) + v(300) + m(7, m(2, b"graph") + m(5, tensor)) + m(8, b"end")


def test_shrink_and_expand():
    values = np.random.default_rng(1).normal(size=5000).astype("<f4")
    small = onnx16.shrink(_model(values))
    assert len(small) < len(_model(values)) * 0.52
    assert len(onnx16.expand(small)) == len(_model(values))
    assert sorted(onnx16.expand(small)) == sorted(_model(values.astype("<f2").astype("<f4")))


def test_other_data_is_untouched():
    for model in (_model(np.ones(10, "<f4")), _model(np.arange(5000, dtype="<i8"), data_type=7)):
        assert onnx16.shrink(model) == model


def test_values_that_do_not_fit():
    with pytest.raises(ValueError), np.errstate(over="ignore"):
        onnx16.shrink(_model(np.full(5000, 1e6, "<f4")))


@pytest.mark.skipif(not faces.models_available(), reason="models not downloaded")
def test_same_embeddings_as_the_original(tmp_path):
    from pathlib import Path
    src = Path(faces.models_dir())
    shutil.copy(src / faces.DETECTOR_FILE, tmp_path)
    assert not faces.models_available(str(tmp_path))
    (tmp_path / faces.RECOGNIZER_SMALL).write_bytes(onnx16.shrink((src / faces.RECOGNIZER_FILE).read_bytes()))
    assert faces.models_available(str(tmp_path))
    engines = [faces.FaceEngine(), faces.FaceEngine(str(tmp_path))]
    rng = np.random.default_rng(3)
    for _ in range(5):
        crop = rng.integers(0, 255, (112, 112, 3), np.uint8)
        a, b = (e.recognizer.feature(crop).flatten() for e in engines)
        assert a @ b / np.linalg.norm(a) / np.linalg.norm(b) > 0.9999
