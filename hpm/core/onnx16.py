"""ONNX models with 16-bit weights, to halve their size in the packaged app.

`shrink` (used by hpm.spec) rounds the 32-bit weights to 16 bits; `expand` (used when loading) writes
them as 32-bit again, because not all versions of OpenCV compute correctly with 16-bit ones. The
results are the same as the original model's to the third decimal place. An ONNX file is a protobuf
message: here only the fields leading to the weights are rewritten, without needing the onnx package."""
from __future__ import annotations

import numpy as np

FLOAT, FLOAT16 = 1, 10                       # TensorProto.DataType
GRAPH, INITIALIZER = 7, 5                    # fields of ModelProto and GraphProto
DATA_TYPE, FLOAT_DATA, RAW_DATA = 2, 4, 9    # fields of TensorProto
MIN_BYTES = 4096                             # smaller tensors stay as they are


def _fields(b: bytes):
    """(number, value, original bytes) of each field of a message."""
    i = 0

    def varint() -> int:
        nonlocal i
        value = shift = 0
        while True:
            c = b[i]
            i += 1
            value |= (c & 127) << shift
            shift += 7
            if c < 128:
                return value

    while i < len(b):
        start = i
        key = varint()
        if key & 7 == 0:
            value = varint()
        else:
            size = varint() if key & 7 == 2 else {1: 8, 5: 4}[key & 7]
            value = b[i:i + size]
            i += size
        yield key >> 3, value, b[start:i]


def _varint(n: int) -> bytes:
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    return bytes(out + bytes([n]))


def _message(number: int, content: bytes) -> bytes:
    return _varint(number << 3 | 2) + _varint(len(content)) + content


def _tensor(b: bytes, source: int, target: int) -> bytes:
    fields = {number: value for number, value, _ in _fields(b)}
    data = fields.get(RAW_DATA) or fields.get(FLOAT_DATA)
    if fields.get(DATA_TYPE) != source or not isinstance(data, bytes) or (source == FLOAT and len(data) < MIN_BYTES):
        return b
    dtypes = {FLOAT: "<f4", FLOAT16: "<f2"}
    values = np.frombuffer(data, dtypes[source]).astype(dtypes[target])
    if not np.isfinite(values).all():
        raise ValueError("weights out of the 16-bit range")
    rest = b"".join(raw for number, _, raw in _fields(b) if number not in (DATA_TYPE, FLOAT_DATA, RAW_DATA))
    return rest + _varint(DATA_TYPE << 3) + _varint(target) + _message(RAW_DATA, values.tobytes())


def _convert(model: bytes, source: int, target: int) -> bytes:
    def graph(b: bytes) -> bytes:
        return b"".join(_message(INITIALIZER, _tensor(value, source, target)) if number == INITIALIZER else raw
                        for number, value, raw in _fields(b))

    return b"".join(_message(GRAPH, graph(value)) if number == GRAPH else raw for number, value, raw in _fields(model))


def shrink(model: bytes) -> bytes:
    return _convert(model, FLOAT, FLOAT16)


def expand(model: bytes) -> bytes:
    return _convert(model, FLOAT16, FLOAT)
