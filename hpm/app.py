"""Home Photo Manager (HPM): organizza e sfoglia le tue foto in locale."""
from __future__ import annotations

import os
import sys

import time

from PySide6.QtCore import QSettings, QSize, QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QIcon, QKeySequence
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox, QStackedWidget, QVBoxLayout, QWidget)

from . import __version__
from .core.fsutil import inside
from .ui.library_page import LibraryPage
from .ui.organize_page import OrganizePage
from .ui.people_page import FaceService, PeoplePage
from .ui.icons import library_icon, organize_icon, people_icon
from .ui.style import Style, style_sheet
from .ui.tags_ui import Tags
from .ui.tasks import Task

APP_NAME = "Home Photo Manager"
MAC = sys.platform == "darwin"
CMD = "⌘" if MAC else "Ctrl+"
UPDATE_EVERY = 24 * 3600  # controllo automatico degli aggiornamenti al massimo una volta al giorno

SHORTCUTS = [
    ("Libreria", [
        ("Doppio clic / Invio", "Apre la foto"),
        ("T", "Etichette delle foto selezionate"),
        (".", "Aggiunge o toglie dai Preferiti"),
        (f"{CMD}⌫" if MAC else "Canc", "Sposta nel cestino le foto selezionate"),
        ("⌫" if MAC else "Backspace", "Torna alla cartella superiore (in Cartelle)"),
        ("Esc", "Deseleziona"),
        (f"{CMD}A", "Seleziona tutto"),
    ]),
    ("Visualizzatore", [
        ("← →", "Foto precedente / successiva"),
        ("Spazio", "Avanti, oppure play/pausa sui video"),
        (".", "Aggiunge o toglie dai Preferiti"),
        (f"{CMD}R", "Ruota a sinistra"),
        ("⌥⌘R" if MAC else "Ctrl+Alt+R", "Ruota a destra"),
        ("T", "Etichette"),
        ("F", "Schermo intero"),
        ("Rotellina / doppio clic", "Zoom"),
        ("Esc", "Chiude"),
    ]),
    ("Finestra", [
        (f"{CMD}1  {CMD}2  {CMD}3", "Libreria, Organizza, Persone"),
        (f"{CMD}O", "Scegli la cartella della libreria"),
        (f"{CMD}," if MAC else "Ctrl+,", "Preferenze"),
    ]),
]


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
        self.library.faces = self.faces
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
        self.update_task: Task | None = None
        self._build_menus()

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
        if self.settings.value("updates/auto", True, type=bool):
            QTimer.singleShot(3000, lambda: self.check_updates(manual=False))

    # --- menu --------------------------------------------------------------
    def _build_menus(self):
        mb = self.menuBar()

        def action(menu, text, fn, shortcut=None, role=None):
            a = QAction(text, self)
            a.triggered.connect(fn)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            if role is not None:
                a.setMenuRole(role)  # su macOS finisce nel menu dell'app
            menu.addAction(a)
            return a

        file_m = mb.addMenu("File")
        action(file_m, "Scegli la cartella della libreria…", self._choose_library, "Ctrl+O")
        action(file_m, "Aggiorna la libreria", lambda: self.library.root and self.library.load(self.library.root))
        file_m.addSeparator()
        action(file_m, "Preferenze…", self.show_preferences, QKeySequence.StandardKey.Preferences,
               QAction.MenuRole.PreferencesRole)
        file_m.addSeparator()
        action(file_m, "Esci", self.close, QKeySequence.StandardKey.Quit, QAction.MenuRole.QuitRole)

        view_m = mb.addMenu("Vista")
        for i, name in enumerate(("Libreria", "Organizza", "Persone")):
            action(view_m, name, lambda _=False, i=i: self.nav.setCurrentRow(i), f"Ctrl+{i + 1}")

        help_m = mb.addMenu("Aiuto")
        action(help_m, "Scorciatoie da tastiera", self.show_shortcuts, "Ctrl+/")
        action(help_m, "Controlla aggiornamenti…", lambda: self.check_updates(manual=True),
               role=QAction.MenuRole.ApplicationSpecificRole)
        action(help_m, f"Informazioni su {APP_NAME}", self.show_about, role=QAction.MenuRole.AboutRole)

    def _choose_library(self):
        self.nav.setCurrentRow(0)
        self.library.choose_root()

    def show_about(self):
        QMessageBox.about(
            self, f"Informazioni su {APP_NAME}",
            f"<h3>{APP_NAME}</h3><p>Versione {__version__}</p>"
            "<p>Organizza e sfoglia le tue foto in locale, senza cloud. Volti, etichette e foto private "
            "restano sul tuo computer.</p>")

    def show_shortcuts(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Scorciatoie da tastiera")
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(24, 20, 24, 16)
        lay.setSpacing(4)
        for title, rows in SHORTCUTS:
            head = QLabel(f"<b>{title}</b>")
            lay.addSpacing(8)
            lay.addWidget(head)
            for keys, what in rows:
                row = QHBoxLayout()
                k = QLabel(keys)
                k.setMinimumWidth(170)
                k.setObjectName("shortcutKeys")
                row.addWidget(k)
                row.addWidget(QLabel(what), 1)
                lay.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dlg.reject)
        lay.addSpacing(12)
        lay.addWidget(buttons)
        dlg.exec()
        dlg.deleteLater()

    def show_preferences(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Preferenze")
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(24, 20, 24, 16)
        auto = QCheckBox("Controlla automaticamente se ci sono aggiornamenti")
        auto.setChecked(self.settings.value("updates/auto", True, type=bool))
        note = QLabel("Una volta al giorno, all'avvio, l'app chiede a GitHub qual è l'ultima versione. "
                      "Non viene inviato nessun dato personale.")
        note.setWordWrap(True)
        note.setObjectName("hint")
        lay.addWidget(auto)
        lay.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addSpacing(8)
        lay.addWidget(buttons)
        dlg.setMinimumWidth(420)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.settings.setValue("updates/auto", auto.isChecked())
        dlg.deleteLater()

    # --- aggiornamenti -------------------------------------------------------
    def check_updates(self, manual: bool):
        """Chiede a GitHub l'ultima versione. Automatico: al massimo una volta al giorno e in
        silenzio se non c'è niente di nuovo o la rete non risponde."""
        from .core import updates
        if self.update_task and self.update_task.running():
            return
        if not manual:
            last = float(self.settings.value("updates/last_check", 0) or 0)
            if time.time() - last < UPDATE_EVERY:
                return
        self.update_task = Task(lambda task: updates.latest_release(__version__))
        self.update_task.finished.connect(lambda rel: self._on_update_info(rel, manual))
        self.update_task.failed.connect(lambda msg: self._on_update_failed(msg, manual))
        if manual:
            self.statusBar().showMessage("Controllo degli aggiornamenti…")
        self.update_task.start()

    def _on_update_info(self, rel, manual: bool):
        from .core import updates
        self.settings.setValue("updates/last_check", time.time())
        if updates.is_newer(rel.version, __version__):
            box = QMessageBox(QMessageBox.Icon.Information, "Aggiornamento disponibile",
                              f"È disponibile {APP_NAME} {rel.version} (hai la {__version__}).", parent=self)
            box.setInformativeText("Scarica il file per il tuo computer dalla pagina della versione, poi "
                                   "sostituisci l'app. Etichette, volti e impostazioni restano.")
            get = box.addButton("Apri la pagina di download", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Più tardi", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is get:
                QDesktopServices.openUrl(QUrl(rel.url))
        elif manual:
            self.statusBar().clearMessage()
            QMessageBox.information(self, "Aggiornamenti", f"Hai già l'ultima versione ({__version__}).")

    def _on_update_failed(self, msg: str, manual: bool):
        if manual:
            self.statusBar().clearMessage()
            if "404" in msg:  # nessuna release pubblica su GitHub
                msg = "Non c'è ancora nessuna versione pubblicata."
            QMessageBox.warning(self, "Aggiornamenti",
                                f"Non è stato possibile controllare gli aggiornamenti.\n\n{msg}")

    def _after_organize(self, source: str, dest: str):
        root = self.library.root
        if not root:
            self.library.load(dest)
            return
        # la libreria cambia se dei file sono entrati (destinazione) o usciti (origine): basta
        # che una delle due cartelle si sovrapponga alla libreria, sopra o sotto la sua radice
        if any(inside(folder, root) or inside(root, folder) for folder in (source, dest)):
            self.library.load(root)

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
        tasks = [t for t in (self.organize.task, self.people.task, self.library.task, self.update_task) if t]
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
