# -*- mode: python ; coding: utf-8 -*-
# PyInstaller: on Windows it produces a single HomePhotoManager.exe, on macOS the app
# "Home Photo Manager.app" (which tools/build.py packs into the .dmg).
import os
import sys

from hpm import MIN_MACOS, __version__
from hpm.core.faces import RECOGNIZER_FILE, RECOGNIZER_SMALL
from hpm.core.onnx16 import shrink

APP = "Home Photo Manager"
EXCLUDES = [
    "tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel", "PySide6.QtWebSockets", "PySide6.Qt3DCore", "PySide6.Qt3DRender",
    "PySide6.Qt3DExtras", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtDesigner", "PySide6.QtBluetooth",
    "PySide6.QtNfc", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtSensors", "PySide6.QtSerialPort",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtTextToSpeech", "PySide6.QtLocation",
    "PySide6.QtPositioning", "PySide6.QtQuick3D", "PySide6.QtHelp", "PySide6.QtSpatialAudio",
]

# the face recognition model is bundled with 16-bit weights: half the size, same results
os.makedirs("build", exist_ok=True)
with open(f"models/{RECOGNIZER_FILE}", "rb") as src, open(f"build/{RECOGNIZER_SMALL}", "wb") as dst:
    dst.write(shrink(src.read()))

a = Analysis(
    ["main.py"],
    pathex=["."],
    datas=[("assets/icon.png", "assets"), ("assets/map.npz", "assets"),
           ("models/face_detection_yunet_2023mar.onnx", "models"),
           (f"build/{RECOGNIZER_SMALL}", "models")],
    hiddenimports=["pillow_heif", "send2trash", "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "cv2"],
    excludes=EXCLUDES,
    noarchive=False,
)
# the OpenCV video module (FFmpeg, ~30 MB) isn't needed: videos are handled by Qt
a.binaries = [b for b in a.binaries if "opencv_videoio_ffmpeg" not in b[0]]
# AVIF isn't among the formats of the app (and Pillow works without it)
a.binaries = [b for b in a.binaries if "_avif" not in b[0]]

# Parts of Qt that only come with plugins the app doesn't use (it uses QtCore/Gui/Widgets/Multimedia):
# - imageformats/qpdf -> QtPdf
# - platforminputcontexts (virtual keyboard) -> QtVirtualKeyboard, QtQuick, QtQml*, QtOpenGL
# - networkinformation, generic (TUIO touch): not used
# - tls: the online map needs it, but with the libraries of the system: the OpenSSL backend isn't needed
# - opengl32sw (software OpenGL) and qdirect2d: Windows only, the app doesn't use OpenGL
# QtNetwork stays: QtMultimedia depends on it. The files are called QtPdf on macOS and Qt6Pdf on Windows.
QT_UNUSED = (
    "QtPdf", "libqpdf", "QtQuick", "QtQml", "QtVirtualKeyboard", "QtOpenGL",
    "plugins/platforminputcontexts", "opensslbackend", "certonlybackend", "plugins/networkinformation", "plugins/generic",
    "opengl32sw", "plugins/platforms/qdirect2d",
)


def _qt_used(entry):
    dest = entry[0].replace("\\", "/").replace("/Qt6", "/Qt")
    return not (("PySide6/" in dest or dest.startswith("PySide6")) and any(x in dest for x in QT_UNUSED))


a.binaries = [b for b in a.binaries if _qt_used(b)]
a.datas = [d for d in a.datas if _qt_used(d)]
pyz = PYZ(a.pure)

if sys.platform == "darwin":
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=APP, console=False,
              icon="assets/icon.icns", upx=False)
    coll = COLLECT(exe, a.binaries, a.datas, name=APP, upx=False)
    app = BUNDLE(
        coll,
        name=f"{APP}.app",
        icon="assets/icon.icns",
        bundle_identifier="it.homephotomanager.hpm",
        version=__version__,
        info_plist={
            "CFBundleDisplayName": APP,
            "CFBundleShortVersionString": __version__,
            "LSMinimumSystemVersion": MIN_MACOS,
            "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.photography",
            "NSDesktopFolderUsageDescription": "To read and organize the photos you choose.",
            "NSDocumentsFolderUsageDescription": "To read and organize the photos you choose.",
            "NSDownloadsFolderUsageDescription": "To read and organize the photos you choose.",
            "NSRemovableVolumesUsageDescription": "To read photos from external drives and cards.",
        },
    )
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="HomePhotoManager", console=False,
              icon="assets/icon.ico", upx=False, version=None)
