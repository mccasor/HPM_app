"""Export: formats, size, shooting date, orientation, GPS position, folder and .zip."""
import io
import os
import zipfile
from datetime import datetime

import numpy as np
import pytest
from PIL import Image, ImageCms

from hpm.core import export
from hpm.core.export import FORMATS, Options, export_file
from hpm.core.media import exif_date, image_size, load_oriented, media_date

DT = datetime(2021, 7, 14, 18, 30, 5)
CITY = b"Reggio Calabria"  # to look for in the bytes of the files


def exif_with_gps(orientation=1, date=True):
    ex = Image.Exif()
    ex[0x010F] = "TestCam"
    ex[0x0112] = orientation
    sub = {0xA002: 800, 0xA003: 600}
    if date:
        sub[0x9003] = DT.strftime("%Y:%m:%d %H:%M:%S")
    ex[0x8769] = sub
    ex[0x8825] = {1: "N", 2: (38.0, 6.0, 0.0), 3: "E", 4: (15.0, 38.0, 0.0), 0x1B: CITY}
    return ex.tobytes()


def picture(size=(800, 600)):
    """Red on the left, blue on the right, with a bit of texture."""
    a = np.zeros((size[1], size[0], 3), np.uint8)
    a[:, : size[0] // 2, 0] = 220
    a[:, size[0] // 2:, 2] = 220
    a[::7, :, 1] = 60
    return Image.fromarray(a)


@pytest.fixture
def photo(tmp_path):
    def make(name="a.jpg", fmt="JPEG", orientation=1, date=True, img=None, **kw):
        path = tmp_path / "src" / name
        path.parent.mkdir(exist_ok=True)
        (img or picture()).save(path, fmt, exif=exif_with_gps(orientation, date), **kw)
        os.utime(path, (DT.timestamp(), DT.timestamp()))
        return str(path)
    return make


def gps(path):
    with Image.open(path) as img:
        return dict(img.getexif().get_ifd(0x8825))


@pytest.mark.parametrize("fmt", list(FORMATS))
@pytest.mark.parametrize("source", ["jpeg", "heic", "png", "tiff"])
def test_every_format(photo, tmp_path, fmt, source):
    # rotated photo: 800×600 on disk, to be seen as 600×800 with the red at the top
    orientation = 6 if source == "jpeg" else 1
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    src = photo("a" + FORMATS[source][1][0], FORMATS[source][0], orientation, icc_profile=srgb)
    before = open(src, "rb").read()
    dst = str(tmp_path / ("out" + FORMATS[fmt][1][0]))
    export_file(src, dst, Options(fmt, max_side=400, remove_gps=False))
    assert open(src, "rb").read() == before
    size = (300, 400) if orientation == 6 else (400, 300)
    with Image.open(dst) as img:
        assert img.format == FORMATS[fmt][0] and img.size == size
        assert img.info.get("icc_profile") == srgb
        assert img.getexif().get(0x0112, 1) == 1 and img.getexif()[0x010F] == "TestCam"
        assert img.getexif().get_ifd(0x8769)[0xA002] == size[0]
    assert image_size(dst) == size and exif_date(dst) == DT and gps(dst)[1] == "N"
    r, _, b = load_oriented(dst).convert("RGB").getpixel((30, 30))
    assert r > 150 and b < 80  # the first corner is still the red one
    export_file(src, dst + "2", Options(fmt, max_side=400, remove_gps=True))
    assert not gps(dst + "2") and CITY not in open(dst + "2", "rb").read() and exif_date(dst + "2") == DT


def test_never_enlarged_and_identical_copy(photo, tmp_path):
    src = photo()
    dst = str(tmp_path / "x.jpg")
    export_file(src, dst, Options(max_side=3840))
    assert open(dst, "rb").read() == open(src, "rb").read()
    export_file(src, dst + "2", Options("png", max_side=3840))
    assert image_size(dst + "2") is None or Image.open(dst + "2").size == (800, 600)


def test_position_removed_without_recompressing(photo, tmp_path):
    src = photo(orientation=6, progressive=True)
    data = open(src, "rb").read()
    xmp = b"http://ns.adobe.com/xap/1.0/\0<x>" + CITY + b"</x>"
    iptc = b"Photoshop 3.0\0" + CITY
    extra = b"".join(b"\xff" + bytes([m]) + (len(b) + 2).to_bytes(2, "big") + b
                     for m, b in ((0xE1, xmp), (0xED, iptc)))
    # XMP and IPTC before the image, and a “motion photo” video after it
    with open(src, "wb") as f:
        f.write(data[:2] + extra + data[2:] + b"ftypmp42" + CITY)
    dst = str(tmp_path / "x.jpg")
    export_file(src, dst, Options(remove_gps=True))
    assert CITY not in open(dst, "rb").read() and not gps(dst)
    assert exif_date(dst) == DT and image_size(dst) == (600, 800)
    a, b = (np.asarray(load_oriented(p)) for p in (src, dst))
    assert (a == b).all()  # same pixels


def test_date_known_only_from_the_name(photo, tmp_path):
    src = photo("IMG-20190305-WA0001.jpg", date=False)
    dst = str(tmp_path / "other name.webp")
    export_file(src, dst, Options("webp"))
    assert media_date(dst) == datetime(2019, 3, 5)


@pytest.mark.parametrize("mode", ["RGBA", "P", "L", "1", "LA", "CMYK", "I;16"])
@pytest.mark.parametrize("fmt", list(FORMATS))
def test_color_modes(tmp_path, mode, fmt):
    img = Image.fromarray(np.full((60, 80), 40000, np.uint16)) if mode == "I;16" else picture((80, 60)).convert(mode)
    src = str(tmp_path / "a.tif")
    img.save(src)
    for side in (0, 40):
        dst = str(tmp_path / f"{side}{FORMATS[fmt][1][0]}")
        export_file(src, dst, Options(fmt, max_side=side))
        out = load_oriented(dst)
        assert max(out.size) == (side or 80)
        if mode == "I;16" and fmt not in ("png", "tiff"):
            assert abs(out.convert("L").getpixel((9, 9)) - 40000 / 257) < 4


def test_transparency_becomes_white_in_jpeg(tmp_path):
    src = str(tmp_path / "a.png")
    Image.new("RGBA", (20, 20), (0, 0, 0, 0)).save(src)
    export_file(src, str(tmp_path / "a.jpg"), Options("jpeg"))
    assert Image.open(tmp_path / "a.jpg").getpixel((5, 5)) == (255, 255, 255)


def test_smaller_only_if_it_helps(photo, tmp_path):
    src = photo(quality=60)
    dst = str(tmp_path / "x.jpg")
    export_file(src, dst, Options("jpeg", quality=100))
    assert os.path.getsize(dst) == os.path.getsize(src)


def test_folder_never_overwrites(photo, tmp_path):
    a, b = photo("a.jpg"), photo("b.HEIC", "HEIF")
    (tmp_path / "src" / "sub").mkdir()
    a2 = str(tmp_path / "src" / "sub" / "A.jpeg")
    os.link(a, a2)
    video = tmp_path / "src" / "v.mov"
    video.write_bytes(b"video")
    gif = tmp_path / "src" / "g.gif"
    picture().save(gif, save_all=True, append_images=[Image.new("RGB", (800, 600))])
    broken = tmp_path / "src" / "broken.jpg"
    broken.write_bytes(b"xx")
    out = tmp_path / "out"
    out.mkdir()
    (out / "a.jpg").write_bytes(b"mine")
    steps = []
    res = export.export([a, b, a2, str(video), str(gif), str(broken)], str(out), Options("jpeg", max_side=100),
                        progress=lambda *x: steps.append(x))
    assert res.files == ["A.jpeg", "a_1.jpg", "b.jpg", "g.gif", "v.mov"]
    assert [p for p, _ in res.errors] == [str(broken)] and steps[-1][1:] == (6, 6)
    assert (out / "a.jpg").read_bytes() == b"mine" and (out / "v.mov").read_bytes() == b"video"
    assert (out / "g.gif").read_bytes() == gif.read_bytes()
    assert sorted(os.listdir(out)) == sorted(res.files + ["a.jpg"])  # no temporary files left
    # the name says JPEG but the content is HEIC: the copy gets the right extension
    wrong = str(tmp_path / "src" / "wrong.jpg")
    os.replace(b, wrong)
    assert export.export([wrong], str(out), Options()).files == ["wrong.heic"]


def test_new_folder_and_zip(photo, tmp_path):
    paths = [photo("z.jpg"), photo("y.jpg"), photo("x.jpg")]
    opts = Options(numbered=True)
    for expected in ("Estate 1.5", "Estate 1.5_1"):
        res = export.export(paths, str(tmp_path / "Estate 1.5"), opts, new_folder=True)
        assert res.path == str(tmp_path / expected)
        assert sorted(os.listdir(res.path)) == ["001_z.jpg", "002_y.jpg", "003_x.jpg"]
    for expected in ("Città.zip", "Città_1.zip"):
        res = export.export(paths, str(tmp_path / "Città.zip"), opts)
        assert os.path.basename(res.path) == expected
        with zipfile.ZipFile(res.path) as z:
            assert sorted(z.namelist()) == ["001_z.jpg", "002_y.jpg", "003_x.jpg"] and z.testzip() is None
            assert exif_date(io.BytesIO(z.read("001_z.jpg"))) == DT


def test_cancelled(photo, tmp_path):
    paths = [photo(f"{i}.jpg") for i in range(8)]
    before = sorted(os.listdir(tmp_path))
    res = export.export(paths, str(tmp_path / "a.zip"), Options(), cancelled=lambda: True)
    assert res.cancelled and not res.path and not res.files
    res = export.export(paths, str(tmp_path / "New"), Options(), new_folder=True, cancelled=lambda: True)
    assert res.cancelled and sorted(os.listdir(tmp_path)) == before
    with pytest.raises(export.ExportError):
        export.export(paths, str(tmp_path / "missing" / "a.zip"), Options())
