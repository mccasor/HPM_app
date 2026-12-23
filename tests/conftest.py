import os
import sys
from datetime import datetime

import pytest
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _exif_bytes(dt: datetime) -> bytes:
    exif = Image.Exif()
    exif.get_ifd(0x8769)[36867] = dt.strftime("%Y:%m:%d %H:%M:%S")
    return exif.tobytes()


@pytest.fixture
def make_photo(tmp_path):
    def make(name, dt=None, color=(200, 30, 30), size=(64, 48), folder=None, pattern=False):
        folder = folder or tmp_path / "src"
        folder.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", size, color)
        if pattern:  # half of the image is different: non-trivial dHash
            for x in range(size[0] // 2):
                for y in range(size[1]):
                    img.putpixel((x, y), (255 - color[0], 255 - color[1], 255 - color[2]))
        path = folder / name
        kwargs = {"exif": _exif_bytes(dt)} if dt else {}
        img.save(path, "JPEG", quality=95, **kwargs)
        return str(path)
    return make


@pytest.fixture(scope="session")
def qapp():
    """A single QApplication for all the tests that use Qt (widgets don't work with a
    QGuiApplication created earlier)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])
