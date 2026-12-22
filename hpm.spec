# -*- mode: python ; coding: utf-8 -*-
# PyInstaller: su Windows produce un unico HomePhotoManager.exe, su macOS l'app
# "Home Photo Manager.app" (che tools/build.py impacchetta nel .dmg).
import sys

from hpm import MIN_MACOS, __version__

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

a = Analysis(
    ["main.py"],
    pathex=["."],
    datas=[("assets/icon.png", "assets"),
           ("models/face_detection_yunet_2023mar.onnx", "models"),
           ("models/face_recognition_sface_2021dec.onnx", "models")],
    hiddenimports=["pillow_heif", "send2trash", "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "cv2"],
    excludes=EXCLUDES,
    noarchive=False,
)
# il modulo video di OpenCV (FFmpeg, ~30 MB) non serve: i video li gestisce Qt
a.binaries = [b for b in a.binaries if "opencv_videoio_ffmpeg" not in b[0]]

# Parti di Qt che arrivano solo tramite plugin che l'app non usa (usa QtCore/Gui/Widgets/Multimedia):
# - imageformats/qpdf -> QtPdf
# - platforminputcontexts (tastiera virtuale) -> QtVirtualKeyboard, QtQuick, QtQml*, QtOpenGL
# - tls, networkinformation, generic (TUIO touch): rete di Qt non usata (gli aggiornamenti usano urllib)
# QtNetwork resta: QtMultimedia ne dipende.
QT_UNUSED = (
    "QtPdf", "libqpdf", "QtQuick", "QtQml", "QtVirtualKeyboard", "QtOpenGL",
    "plugins/platforminputcontexts", "plugins/tls", "plugins/networkinformation", "plugins/generic",
)


def _qt_used(entry):
    dest = entry[0].replace("\\", "/")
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
            "NSDesktopFolderUsageDescription": "Per leggere e organizzare le foto che scegli.",
            "NSDocumentsFolderUsageDescription": "Per leggere e organizzare le foto che scegli.",
            "NSDownloadsFolderUsageDescription": "Per leggere e organizzare le foto che scegli.",
            "NSRemovableVolumesUsageDescription": "Per leggere le foto da dischi esterni e schede.",
        },
    )
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="HomePhotoManager", console=False,
              icon="assets/icon.ico", upx=False, version=None)
