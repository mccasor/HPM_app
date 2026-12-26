"""Check of the packaged app: `HomePhotoManager --selftest=report.txt [photo.heic video.mov]`."""
from __future__ import annotations

import sys
import traceback


def run(report_path: str, samples: list[str]) -> int:
    lines, ok = [], True

    def check(name, fn):
        nonlocal ok
        try:
            lines.append(f"OK   {name}: {fn()}")
        except Exception as e:  # noqa: BLE001
            ok = False
            lines.append(f"FAIL {name}: {e!r}")
            lines.append(traceback.format_exc())

    from PIL import Image
    from .core import media  # registers HEIC
    check("heic registered", lambda: ".heic" in Image.registered_extensions())

    def formats():  # the bundled libraries can write every export format
        import os
        import tempfile
        from .core import export
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "a.png")
            Image.new("RGB", (64, 48), (200, 30, 30)).save(src)
            for name, (_, exts) in export.FORMATS.items():
                dst = os.path.join(d, "out" + exts[0])
                export.export_file(src, dst, export.Options(name, max_side=32))
                with Image.open(dst) as img:
                    if img.size != (32, 24):
                        raise RuntimeError(f"{name}: {img.size}")
        return ", ".join(export.FORMATS)
    check("export formats", formats)
    check("send2trash", lambda: __import__("send2trash").__name__)
    from .core import faces
    check("face models", lambda: faces.models_available() or (_ for _ in ()).throw(RuntimeError("missing")))

    def embedding():  # the bundled model really computes
        import numpy as np
        crop = np.random.default_rng(1).integers(0, 255, (112, 112, 3), np.uint8)
        norm = float(np.linalg.norm(faces.FaceEngine().recognizer.feature(crop)))
        if not 0 < norm < float("inf"):
            raise RuntimeError(f"wrong values: {norm}")
        return f"norm {norm:.2f}"
    check("face recognition", embedding)

    def city():  # the data of the map are bundled
        from .core.geo import World
        world = World.get()
        return world.city_name(world.nearest_cities([(43.77, 11.25)])[0][0])
    check("map", city)

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    def tls():  # the online map uses https with the libraries of the system
        from PySide6.QtNetwork import QSslSocket
        if not QSslSocket.supportsSsl():
            raise RuntimeError(f"not available: {QSslSocket.availableBackends()}")
        return QSslSocket.activeBackend()
    check("https", tls)
    check("QtMultimedia", lambda: __import__("PySide6.QtMultimedia", fromlist=["x"]).QMediaPlayer(app) and "ok")

    for s in samples:
        check(f"date {s}", lambda s=s: media.media_date(s))
        if media.is_image(s):
            def thumb(s=s):
                import tempfile
                from .core import thumbs
                return thumbs.make_thumbnail(s, tempfile.mkdtemp()) or "no thumbnail"
            check(f"thumbnail {s}", thumb)
            check(f"faces {s}", lambda s=s: f"{len(faces.FaceEngine().analyze(s))} faces")
        else:
            def video(s=s):
                import tempfile
                from .ui.thumbnails import ThumbnailProvider
                p = ThumbnailProvider(tempfile.mkdtemp())
                result = {}
                p.ready.connect(lambda path: (result.setdefault("ok", not p.is_failed(path)), app.quit()))
                p.get(s)
                QTimer.singleShot(15000, app.quit)
                app.exec()
                if not result.get("ok"):
                    raise RuntimeError("frame not extracted")
                return "frame extracted"
            check(f"video thumbnail {s}", video)

    def crash():  # a real one, in another process
        import os
        import subprocess
        import tempfile
        from .core.crashlog import CrashLog
        folder = tempfile.mkdtemp()
        command = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, sys.argv[0]]
        subprocess.run([*command, f"--crash={folder}"], timeout=60)
        report, = CrashLog(folder, "test").collect()
        with open(report, encoding="utf-8") as f:
            text = f.read()
        if "about to crash" not in text or "in crash_now" not in text:
            raise RuntimeError(text)
        return next(x for x in text.splitlines() if x.startswith("CRASH")) + f" ({os.path.basename(report)})"
    check("crash log", crash)

    lines.append("ALL OK" if ok else "FAILED")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return 0 if ok else 1


def crash_now(folder: str):
    import faulthandler
    from . import __version__
    from .core import crashlog
    crashlog.install(crashlog.CrashLog(folder, __version__))
    crashlog.note("about to crash")
    faulthandler._read_null()


def maybe_run() -> int | None:
    for a in sys.argv[1:]:
        if a.startswith("--crash="):
            crash_now(a.split("=", 1)[1])
        if a.startswith("--selftest="):
            rest = [x for x in sys.argv[1:] if not x.startswith("--")]
            return run(a.split("=", 1)[1], rest)
    return None
