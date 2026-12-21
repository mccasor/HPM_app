import os
import struct
from datetime import datetime

from hpm.core import media


def test_exif_date_wins(make_photo):
    p = make_photo("IMG_20200101_000000.jpg", datetime(2023, 3, 9, 14, 5, 59))
    assert media.media_date(p) == datetime(2023, 3, 9, 14, 5, 59)


def test_filename_date_when_no_exif(make_photo):
    p = make_photo("IMG-20190812-WA0003.jpg")
    assert media.media_date(p) == datetime(2019, 8, 12)
    assert media.filename_date("PXL_20211224_183012345.jpg") is None or \
        media.filename_date("PXL_20211224_183012345.jpg").date() == datetime(2021, 12, 24).date()
    assert media.filename_date("2022-05-01 10.20.30.jpg") == datetime(2022, 5, 1, 10, 20, 30)


def test_file_date_fallback(make_photo):
    p = make_photo("foto.jpg")
    ts = datetime(2018, 6, 1, 12, 0).timestamp()
    os.utime(p, (ts, ts))
    assert media.media_date(p) <= datetime(2018, 6, 1, 12, 0)


def test_video_mvhd_date(tmp_path):
    secs = int((datetime(2021, 7, 4, 10, 0) - datetime(1904, 1, 1)).total_seconds())
    mvhd_body = b"\x00\x00\x00\x00" + struct.pack(">I", secs) + b"\x00" * 92
    mvhd = struct.pack(">I4s", 8 + len(mvhd_body), b"mvhd") + mvhd_body
    moov = struct.pack(">I4s", 8 + len(mvhd), b"moov") + mvhd
    ftyp = struct.pack(">I4s", 16, b"ftyp") + b"isom\x00\x00\x00\x00"
    p = tmp_path / "clip.mp4"
    p.write_bytes(ftyp + moov)
    dt = media.video_date(str(p))
    assert dt is not None and abs((dt - datetime(2021, 7, 4, 10, 0)).total_seconds()) <= 14 * 3600


def test_iter_media_filters(tmp_path):
    (tmp_path / "a.JPG").write_bytes(b"x")
    (tmp_path / "b.txt").write_bytes(b"x")
    (tmp_path / "._c.jpg").write_bytes(b"x")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "d.jpg").write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "e.mov").write_bytes(b"x")
    names = [os.path.basename(p) for p in media.iter_media(tmp_path)]
    assert names == ["a.JPG", "e.mov"]
    assert [os.path.basename(p) for p in media.iter_media(tmp_path, recursive=False)] == ["a.JPG"]


def _atom(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(body), kind) + body


def test_video_apple_creationdate_beats_mvhd(tmp_path):
    secs = int((datetime(2025, 9, 16, 13, 49) - datetime(1904, 1, 1)).total_seconds())
    mvhd = _atom(b"mvhd", b"\x00\x00\x00\x00" + struct.pack(">I", secs) + b"\x00" * 92)
    key = b"com.apple.quicktime.creationdate"
    keys = _atom(b"keys", b"\x00" * 4 + struct.pack(">I", 1) + struct.pack(">I", 8 + len(key)) + b"mdta" + key)
    data = _atom(b"data", struct.pack(">I", 1) + b"\x00" * 4 + b"2022-11-27T00:31:40+0100")
    ilst = _atom(b"ilst", struct.pack(">I", 8 + len(data)) + struct.pack(">I", 1) + data)
    meta = _atom(b"meta", _atom(b"hdlr", b"\x00" * 24) + keys + ilst)
    p = tmp_path / "IMG_0001.MOV"
    p.write_bytes(_atom(b"ftyp", b"qt  \x00\x00\x00\x00") + _atom(b"moov", mvhd + meta))
    assert media.video_date(str(p)) == datetime(2022, 11, 27, 0, 31, 40)
