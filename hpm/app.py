"""Home Photo Manager (HPM): organizza e sfoglia le tue foto in locale."""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QSettings, QSize, QStandardPaths, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QStackedWidget, QWidget)

from . import __version__
from .ui.library_page import LibraryPage
from .ui.organize_page import OrganizePage
from .ui.people_page import FaceService, PeoplePage
from .ui.icons import library_icon, organize_icon, people_icon
from .ui.style import Style, style_sheet
from .ui.tags_ui import Tags

APP_NAME = "Home Photo Manager"


def resource_path(name: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "assets", name)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.settings = QSettings()
        cache_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
        os.makedirs(cache_dir, exist_ok=True)

        # le etichette sono dati dell'utente: non vanno nella cache, che il sistema può svuotare
        data_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
        self.tags = Tags(os.path.join(data_dir, "tags.sqlite"), self)
        self.faces = FaceService(data_dir, self.tags, self.settings, self)
        self.library = LibraryPage(cache_dir, self.settings, self.tags)
        self.organize = OrganizePage(self.library.provider, self.settings, self.tags, self.faces)
        self.people = PeoplePage(self.faces, self.library)
        self.people.status.connect(self.statusBar().showMessage)
        self.library.status.connect(self.statusBar().showMessage)
        self.organize.status.connect(self.statusBar().showMessage)
        self.organize.organized.connect(self._after_organize)
        self.library.deleted.connect(self._after_delete)
        self.library.moved.connect(self._after_move)

        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFixedWidth(190)
        self.nav.setIconSize(QSize(18, 18))
        for text, icon in (("Libreria", library_icon()), ("Organizza", organize_icon()),
                           ("Persone", people_icon())):
            QListWidgetItem(icon, text, self.nav)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.library)
        self.pages.addWidget(self.organize)
        self.pages.addWidget(self.people)
        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)

        central = QWidget()
        lay = QHBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.nav)
        lay.addWidget(self.pages, 1)
        self.setCentralWidget(central)
        self.statusBar().showMessage(f"{APP_NAME} {__version__}")

        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(1280, 820)

        root = self.settings.value("library_root", "")
        if root and os.path.isdir(root):
            self.nav.setCurrentRow(0)
            self.library.load(root)
        else:
            self.nav.setCurrentRow(1 if not root else 0)

    def _after_organize(self, dest: str):
        if self.library.root and os.path.normcase(dest).startswith(os.path.normcase(self.library.root)):
            self.library.load(self.library.root)
        elif not self.library.root:
            self.library.load(dest)

    def _after_delete(self, paths: list[str]):
        self.faces.store.forget(paths)
        self.faces.changed.emit()

    def _after_move(self, pairs: list):
        # una foto resa privata non deve comparire in Persone: i suoi volti vengono dimenticati
        # (le etichette restano). Se torna visibile, la prossima analisi li ritrova.
        from .core.private import is_private
        self.faces.store.forget([src for src, dst in pairs if is_private(dst, self.library.root)])
        self.faces.store.move_keys([(src, dst) for src, dst in pairs if not is_private(dst, self.library.root)])
        self.faces.changed.emit()

    def _running_work(self) -> list[str]:
        """Attivita' in corso che scrivono file o dati: chiudere le interromperebbe."""
        work = []
        if self.organize.task and self.organize.task.running():
            work.append("un'operazione in Organizza (spostamento e rinomina delle foto)")
        if self.people.task and self.people.task.running():
            work.append("l'analisi dei volti")
        return work

    def closeEvent(self, e):
        work = self._running_work()
        if work:
            box = QMessageBox(QMessageBox.Icon.Warning, APP_NAME, "C'è un'attività in corso", parent=self)
            box.setInformativeText(
                f"È in corso {' e '.join(work)}.\n\nSe chiudi ora l'attività viene interrotta: "
                "quello che è già stato fatto resta, il resto no.")
            stop = box.addButton("Interrompi e chiudi", QMessageBox.ButtonRole.DestructiveRole)
            keep = box.addButton("Continua", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(keep)
            box.setEscapeButton(keep)
            box.exec()
            if box.clickedButton() is not stop:
                e.ignore()   # resta aperta e l'attivita' continua
                return
        # ferma tutto e aspetta che i thread abbiano finito, prima di chiudere i database
        tasks = [t for t in (self.organize.task, self.people.task, self.library.task) if t]
        for t in tasks:
            t.blockSignals(True)   # niente riepiloghi o dialoghi da un'attivita' interrotta
            t.cancel()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for t in tasks:
                t.wait(30)
        finally:
            QApplication.restoreOverrideCursor()
        self.settings.setValue("geometry", self.saveGeometry())
        self.library.shutdown()
        self.faces.close()
        self.tags.store.close()
        super().closeEvent(e)


def main() -> int:
    # i log di FFmpeg (miniature dei video) non servono all'utente
    os.environ.setdefault("QT_LOGGING_RULES", "qt.multimedia*=false")
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setOrganizationName(APP_NAME)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setStyle(Style())
    cache = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
    app.setStyleSheet(style_sheet(os.path.join(cache, "ui")))
    icon = resource_path("icon.png")
    if os.path.exists(icon):
        app.setWindowIcon(QIcon(icon))
    w = MainWindow()
    w.show()
    return app.exec()
