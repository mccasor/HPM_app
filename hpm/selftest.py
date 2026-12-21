"""Controllo dell'app impacchettata: `HomePhotoManager --selftest=report.txt [foto.heic video.mov]`."""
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
    from .core import media  # registra HEIC
    check("heic registrato", lambda: ".heic" in Image.registered_extensions())
    check("send2trash", lambda: __import__("send2trash").__name__)
    from .core import faces
    check("modelli volti", lambda: faces.models_available() or (_ for _ in ()).throw(RuntimeError("mancano")))

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    check("QtMultimedia", lambda: __import__("PySide6.QtMultimedia", fromlist=["x"]).QMediaPlayer(app) and "ok")

    for s in samples:
        check(f"data {s}", lambda s=s: media.media_date(s))
        if media.is_image(s):
            def thumb(s=s):
                import tempfile
                from .core import thumbs
                return thumbs.make_thumbnail(s, tempfile.mkdtemp()) or "nessuna miniatura"
            check(f"miniatura {s}", thumb)
            check(f"volti {s}", lambda s=s: f"{len(faces.FaceEngine().analyze(s))} volti")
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
                    raise RuntimeError("fotogramma non estratto")
                return "fotogramma estratto"
            check(f"miniatura video {s}", video)

    lines.append("ALL OK" if ok else "FAILED")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return 0 if ok else 1


def maybe_run() -> int | None:
    for a in sys.argv[1:]:
        if a.startswith("--selftest="):
            rest = [x for x in sys.argv[1:] if not x.startswith("--")]
            return run(a.split("=", 1)[1], rest)
    return None
