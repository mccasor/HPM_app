"""Home Photo Manager (HPM): organize and browse your photos locally."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import time

from PySide6.QtCore import (QLibraryInfo, QLocale, QSettings, QSize, QStandardPaths, Qt, QTimer, QTranslator, QtMsgType,
                            QUrl, Signal, qInstallMessageHandler)
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QIcon, QKeySequence
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QProgressDialog, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)

from . import __version__
from .i18n import LANGUAGES, language, set_language, tr
from .core import backup, crashlog, undo_organize
from .core.fsutil import inside
from .core.media import format_date
from .ui.backup_service import BackupService
from .ui.discard_page import DiscardPage
from .ui.duplicates_page import DuplicatesPage
from .ui.import_page import ImportPage
from .ui.library_page import LibraryPage
from .ui.organize_page import OrganizePage
from .ui.people_page import FaceService, PeoplePage
from .ui.icons import discard_icon, home_icon, duplicates_icon, import_icon, library_icon, map_icon, organize_icon, people_icon
from .ui.home_page import HomePage
from .ui.settings_dialog import SettingsDialog
from .ui.style import Style, style_sheet
from .ui.tags_ui import Tags
from .ui.tasks import Task
from .ui.viewer import reveal_in_file_manager

APP_NAME = "Home Photo Manager"
MAC = sys.platform == "darwin"
CMD = "⌘" if MAC else "Ctrl+"
REMIND_AFTER = 24 * 3600  # after “Later”, the same version is announced again at startup only after a day

def shortcuts() -> list:
    return [
        (tr("Library"), [
            (f"{CMD}F", tr("Searches by name, folder, date, tag and person")),
            (tr("Double click / Enter"), tr("Opens the photo")),
            ("T", tr("Tags of the selected photos")),
            (".", tr("Adds to or removes from Favorites")),
            (f"{CMD}⌫" if MAC else tr("Del"), tr("Moves the selected photos to the trash")),
            ("⌫" if MAC else "Backspace", tr("Goes to the parent folder (in Folders)")),
            ("Esc", tr("Clears the selection")),
            (f"{CMD}A", tr("Selects everything")),
        ]),
        (tr("Viewer"), [
            ("← →", tr("Previous / next photo")),
            (tr("Space"), tr("Next, or play/pause on videos")),
            (".", tr("Adds to or removes from Favorites")),
            (f"{CMD}R", tr("Rotates left")),
            ("⌥⌘R" if MAC else "Ctrl+Alt+R", tr("Rotates right")),
            ("T", tr("Tags")),
            ("M", tr("Shows where it was taken")),
            ("F", tr("Full screen")),
            ("S", tr("Slideshow (Space pauses it)")),
            (tr("Wheel / double click"), "Zoom"),
            ("Esc", tr("Closes")),
        ]),
        (tr("Map"), [
            (tr("Wheel, + and −"), "Zoom"),
            (tr("Drag, or arrows"), tr("Moves the map")),
            ("0", tr("Shows all the photos")),
        ]),
        (tr("Window"), [
            (f"{CMD}1 … {CMD}8", tr("Home, Library, Map, Organize, People, Duplicates, To discard, Import")),
            (f"{CMD}O", tr("Choose the library folder")),
            (f"{CMD}," if MAC else "Ctrl+,", tr("Settings")),
        ]),
    ]


def resource_path(name: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "assets", name)


class LanguageDialog(QDialog):
    """First start: choose the language. The texts are in both, since it isn't known yet."""

    def __init__(self, suggested: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(APP_NAME)
        self.choice = ""  # stays empty if the window is closed without choosing
        title = QLabel("Choose your language\nScegli la lingua")
        title.setObjectName("pageTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        note = QLabel("You can change it later from File > Language.\n"
                      "Puoi cambiarla in seguito da File > Lingua.")
        note.setObjectName("hint")
        note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row = QHBoxLayout()
        row.setSpacing(12)
        self.buttons = {}
        for code, name in LANGUAGES.items():
            b = self.buttons[code] = QPushButton(name)
            b.setMinimumSize(150, 44)
            b.setDefault(code == suggested)
            b.setAutoDefault(code == suggested)
            b.clicked.connect(lambda _=False, code=code: self._pick(code))
            row.addWidget(b)
        self.buttons[suggested].setFocus()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(36, 28, 36, 28)
        lay.setSpacing(20)
        lay.addWidget(title)
        lay.addLayout(row)
        lay.addWidget(note)

    def _pick(self, code: str):
        self.choice = code
        self.accept()


def system_language() -> str:
    code = QLocale.system().name().split("_")[0]
    return code if code in LANGUAGES else "en"


def initial_language(settings: QSettings) -> str:
    """The saved language, or the one chosen now if there is none (first start)."""
    code = settings.value("language", "")
    if code in LANGUAGES:
        return code
    suggested = system_language()
    dlg = LanguageDialog(suggested)
    dlg.exec()
    if dlg.choice:
        settings.setValue("language", dlg.choice)
    return dlg.choice or suggested  # closed without choosing: asked again at the next start


_qt_translator: QTranslator | None = None


def apply_language(code: str):
    """The app's texts and those of Qt (standard buttons such as Yes/No, text field menus)."""
    global _qt_translator
    set_language(code)
    app = QApplication.instance()
    if _qt_translator is not None:
        app.removeTranslator(_qt_translator)
        _qt_translator = None
    translator = QTranslator(app)
    if code != "en" and translator.load(
            f"qtbase_{code}", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)
        _qt_translator = translator


class MainWindow(QMainWindow):
    language_changed = Signal(str)  # the window has closed: open another one in this language

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.settings = QSettings()
        cache_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
        os.makedirs(cache_dir, exist_ok=True)

        # tags are user data: they don't go in the cache, which the system may empty
        data_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
        if os.path.isdir(data_dir):
            backup.recover(data_dir)  # a restore interrupted halfway (e.g. power cut)
        self.tags = Tags(os.path.join(data_dir, "tags.sqlite"), self)
        self.faces = FaceService(data_dir, self.tags, self.settings, self)
        self.library = LibraryPage(cache_dir, self.settings, self.tags)
        self.library.faces = self.faces
        self.home = HomePage(self.library)
        self.home.choose_requested.connect(self._choose_library)
        self.home.organize_requested.connect(lambda: self.show_page(self.organize))
        self.home.favorites_requested.connect(self._show_favorites)
        self.organize = OrganizePage(self.library.provider, self.settings, self.tags, self.faces,
                                     journal_path=os.path.join(data_dir, undo_organize.FILE_NAME))
        self.people = PeoplePage(self.faces, self.library)
        self.duplicates = DuplicatesPage(self.library.provider, self.settings, self.tags, self.faces)
        self.duplicates.status.connect(self.statusBar().showMessage)
        self.duplicates.trashed.connect(self._after_trash)
        self.discard = DiscardPage(self.library.provider, self.settings, self.tags, self.faces)
        self.discard.status.connect(self.statusBar().showMessage)
        self.discard.trashed.connect(self._after_trash)
        self.importer = ImportPage(self.library.provider, self.settings, self.tags, self.faces)
        self.importer.status.connect(self.statusBar().showMessage)
        self.importer.imported.connect(lambda root: self._after_organize(root, root))
        self.importer.organize_requested.connect(lambda: self.show_page(self.organize))
        self.importer.card_found.connect(self._sync_card_notice)
        self.people.status.connect(self.statusBar().showMessage)
        self.library.status.connect(self.statusBar().showMessage)
        self.organize.status.connect(self.statusBar().showMessage)
        self.organize.organized.connect(self._after_organize)
        self.library.deleted.connect(self._after_delete)
        self.library.moved.connect(self._after_move)
        self.library.analyze_requested.connect(self._analyze_new)
        self.library.page_requested.connect(lambda: self.show_page(self.library))
        self.faces.changed.connect(self.library.sync_analyze)
        self.faces.busy_changed.connect(self.library.sync_analyze)

        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFixedWidth(190)
        self.nav.setIconSize(QSize(18, 18))
        for text, icon in ((tr("Home"), home_icon()), (tr("Library"), library_icon()), (tr("Map"), map_icon()),
                           (tr("Organize"), organize_icon()), (tr("People"), people_icon()), (tr("Duplicates"), duplicates_icon()),
                           (tr("To discard"), discard_icon()), (tr("Import"), import_icon())):
            QListWidgetItem(icon, text, self.nav)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.home)
        self.pages.addWidget(self.library)
        self.pages.addWidget(self.library.map_view)
        self.pages.addWidget(self.organize)
        self.pages.addWidget(self.people)
        self.pages.addWidget(self.duplicates)
        self.pages.addWidget(self.discard)
        self.pages.addWidget(self.importer)
        self.nav.currentRowChanged.connect(self._show_page)

        central = QWidget()
        lay = QHBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.nav)
        lay.addWidget(self.pages, 1)
        self.setCentralWidget(central)
        # always visible at the bottom right: status messages don't cover it
        self.version_label = QLabel(f"v{__version__}")
        self.version_label.setObjectName("version")
        self.version_label.setToolTip(tr("{app}, version {version}", app=APP_NAME, version=__version__))
        self.backups = BackupService(data_dir, self.settings, self.tags, self.faces, self)
        self.backups.message.connect(self.statusBar().showMessage)
        self.backups.changed.connect(self._sync_backup_notice)
        self.backup_notice = QPushButton(tr("Backup failed"))
        self.backup_notice.setObjectName("backupNotice")
        self.backup_notice.setCursor(Qt.CursorShape.PointingHandCursor)
        self.backup_notice.clicked.connect(lambda: self.show_settings(SettingsDialog.BACKUP))
        self.backup_notice.hide()
        self.card_notice = QPushButton()  # a camera card has been connected
        self.card_notice.setObjectName("cardNotice")
        self.card_notice.setCursor(Qt.CursorShape.PointingHandCursor)
        self.card_notice.clicked.connect(lambda: self.show_page(self.importer))
        self.card_notice.hide()
        self.statusBar().addPermanentWidget(self.card_notice)
        self.statusBar().addPermanentWidget(self.backup_notice)
        self.statusBar().addPermanentWidget(self.version_label)
        self.update_task: Task | None = None
        self._language_after_restore = ""
        self.install_task: Task | None = None  # download and preparation of an update
        self.restore_task: Task | None = None
        self._build_menus()

        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(1280, 820)

        root = self.settings.value("library_root", "")
        # with no library yet, Home explains how to start
        self.show_page(self.library if root and self.settings.value("start_page", "home") == "library" else self.home)
        self.library.load(root)  # if it can't be reached (e.g. disconnected drive) the page says so
        if self.settings.value("updates/auto", True, type=bool):
            timer = QTimer(self)  # owned by the window: it stops if the window is replaced
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: self.check_updates(manual=False))
            timer.start(3000)
        # checked again every hour: the backup drive may be connected later
        QTimer(self, singleShot=True, interval=30_000, timeout=self.backups.run_if_due).start()
        QTimer(self, interval=3600_000, timeout=self.backups.run_if_due).start()

    # --- menu --------------------------------------------------------------
    def _build_menus(self):
        mb = self.menuBar()

        def action(menu, text, fn, shortcut=None, role=None):
            a = QAction(text, self)
            a.triggered.connect(fn)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            if role is not None:
                a.setMenuRole(role)  # on macOS it ends up in the app menu
            menu.addAction(a)
            return a

        file_m = mb.addMenu(tr("File"))
        action(file_m, tr("Choose the library folder…"), self._choose_library, "Ctrl+O")
        action(file_m, tr("Refresh the library"), lambda: self.library.refresh())
        file_m.addSeparator()
        lang_m = file_m.addMenu(tr("Language"))
        self.lang_actions = QActionGroup(self)
        for code, name in LANGUAGES.items():
            a = action(lang_m, name, lambda _=False, code=code: self.change_language(code))
            a.setCheckable(True)
            a.setChecked(code == language())
            a.setData(code)
            self.lang_actions.addAction(a)
        action(file_m, tr("Settings…"), lambda: self.show_settings(), QKeySequence.StandardKey.Preferences,
               QAction.MenuRole.PreferencesRole)
        file_m.addSeparator()
        action(file_m, tr("Exit"), self.close, QKeySequence.StandardKey.Quit, QAction.MenuRole.QuitRole)

        view_m = mb.addMenu(tr("View"))
        action(view_m, tr("Search the library"), self._search_library, QKeySequence.StandardKey.Find)
        view_m.addSeparator()
        for i, name in enumerate((tr("Home"), tr("Library"), tr("Map"), tr("Organize"), tr("People"),
                                  tr("Duplicates"), tr("To discard"), tr("Import"))):
            action(view_m, name, lambda _=False, i=i: self.nav.setCurrentRow(i), f"Ctrl+{i + 1}")

        help_m = mb.addMenu(tr("Help"))
        action(help_m, tr("Keyboard shortcuts"), self.show_shortcuts, "Ctrl+/")
        action(help_m, tr("Crash reports…"), self.show_crash_reports)
        action(help_m, tr("Check for updates…"), lambda: self.check_updates(manual=True),
               role=QAction.MenuRole.ApplicationSpecificRole)
        action(help_m, tr("About {app}", app=APP_NAME), self.show_about, role=QAction.MenuRole.AboutRole)

    def change_language(self, code: str):
        """Every text is set when the window is built: close it and open a new one. Closing asks for
        confirmation if a task is running, and the user can refuse."""
        if code == language():
            return
        QApplication.setQuitOnLastWindowClosed(False)
        if not self.close():
            QApplication.setQuitOnLastWindowClosed(True)
            for a in self.lang_actions.actions():
                a.setChecked(a.data() == language())
            return
        self.settings.setValue("language", code)
        self.language_changed.emit(code)

    def show_page(self, page: QWidget):
        self.nav.setCurrentRow(self.pages.indexOf(page))

    def _show_favorites(self):
        self.show_page(self.library)
        self.library.show_favorites()

    def _show_page(self, i: int):
        self.pages.setCurrentIndex(i)
        crashlog.note(f"page: {type(self.pages.currentWidget()).__name__}")
        page = self.pages.currentWidget()
        if page in (self.duplicates, self.discard):
            page.suggest_folder(self.library.root)

    def _sync_card_notice(self, name: str):
        self.card_notice.setText(tr("{name} connected: import the photos", name=name))
        self.card_notice.setVisible(bool(name))

    def _search_library(self):
        self.show_page(self.library)
        self.library.open_search()

    def _choose_library(self):
        self.show_page(self.library)
        self.library.choose_root()

    def show_about(self):
        QMessageBox.about(
            self, tr("About {app}", app=APP_NAME),
            tr("<h3>{app}</h3><p>Version {version}</p><p>Organize and browse your photos locally, with no cloud. "
               "Faces, tags and private photos stay on your computer.</p>", app=APP_NAME, version=__version__))

    def show_shortcuts(self):
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("Keyboard shortcuts"))
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(24, 20, 24, 16)
        lay.setSpacing(4)
        for title, rows in shortcuts():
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

    def show_crash_reports(self):
        log = crashlog.current()
        folder = next((f for f in ((log.folder, log.fallback) if log else ()) if os.path.isdir(f) and os.listdir(f)), "")
        if folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        else:
            QMessageBox.information(self, tr("Crash reports"), tr("There are no reports: the app has had no problems."))

    def tell_crash(self, path: str):
        """The last time the app didn't close normally: there is a report to send."""
        box = QMessageBox(QMessageBox.Icon.Warning, APP_NAME, tr("The last time the app closed unexpectedly"), parent=self)
        box.setInformativeText(tr(
            "A report was saved in:\n{path}\n\nTo help fix the problem, send that file to whoever gave you the app. "
            "It has the technical details and the last operations, without names of photos, folders or people. "
            "Nothing is sent by itself.", path=path))
        show = box.addButton(tr("Show in folder"), QMessageBox.ButtonRole.ActionRole)
        box.addButton(tr("Close"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is show:
            reveal_in_file_manager(path if os.path.exists(path) else crashlog.current().folder)

    def show_settings(self, section: int = SettingsDialog.GENERAL):
        dlg = SettingsDialog(self.settings, self.backups, section, self)
        dlg.exec()
        self.library.provider.tiles.sync()
        lang, restore = dlg.language, dlg.restore
        dlg.deleteLater()
        if restore:
            self._language_after_restore = lang  # chosen in the same window: it isn't lost if nothing is restored
            if not self.choose_restore():
                self._keep_chosen_language()
        elif lang != language():
            self.change_language(lang)

    def _keep_chosen_language(self):
        lang, self._language_after_restore = self._language_after_restore, ""
        if lang and lang != language():
            self.change_language(lang)

    # --- backup --------------------------------------------------------------
    def _sync_backup_notice(self):
        self.backup_notice.setVisible(bool(self.backups.error))
        self.backup_notice.setToolTip(self.backups.error)

    def choose_restore(self) -> bool:
        """Asks which backup to restore, where its photos are now and for confirmation. True if it has started."""
        path, _ = QFileDialog.getOpenFileName(self, tr("Choose the backup to restore"), self.backups.folder,
                                              tr("HPM backups") + f" (*{backup.SUFFIX})")
        if not path:
            return False
        try:
            info = backup.read_info(path)
        except backup.BackupError as e:
            QMessageBox.warning(self, tr("Restore a backup"), str(e))
            return False
        root = info.library_root
        if root and not os.path.isdir(root):
            root = self._ask_library(root)
            if not root:
                return False
        box = QMessageBox(QMessageBox.Icon.Warning, tr("Restore a backup"),
                          tr("Restore the backup of {date}?", date=format_date(info.created)), parent=self)
        box.setInformativeText(tr(
            "It contains {tagged} photos with tags and {persons} people. Tags, people, faces and settings in use "
            "now are replaced. The photos are not touched.\n\nA copy of the current data is kept in:\n{folder}",
            tagged=info.tagged, persons=info.persons,
            folder=os.path.join(self.backups.data_dir, backup.SAFETY_DIR)))
        ok = box.addButton(tr("Restore"), QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is not ok:
            return False
        self.restore_backup(info, root)
        return True

    def _ask_library(self, root: str) -> str:
        """The library of the backup isn't there: moved, on another computer or on a disconnected drive."""
        box = QMessageBox(QMessageBox.Icon.Question, tr("Restore a backup"),
                          tr("The photos of this backup were in a folder that can't be reached:\n{folder}",
                             folder=root), parent=self)
        box.setInformativeText(tr("If they are somewhere else now, choose their folder: tags and faces are linked "
                                  "to the photos again. If the drive is only disconnected, keep the same folder."))
        choose = box.addButton(tr("Choose folder…"), QMessageBox.ButtonRole.AcceptRole)
        keep = box.addButton(tr("Keep the same"), QMessageBox.ButtonRole.ActionRole)
        cancel = box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(choose)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is keep:
            return root
        if box.clickedButton() is not choose:
            return ""
        d = QFileDialog.getExistingDirectory(self, tr("Folder with the photos of the backup"), self.library.root)
        return os.path.normpath(d) if d else ""

    def restore_backup(self, info: backup.Info, root: str):
        dlg = QProgressDialog(tr("Preparing the backup…"), "", 0, 0, self)
        dlg.setWindowTitle(tr("Restore a backup"))
        dlg.setCancelButton(None)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)

        def failed(msg):
            dlg.close()
            QMessageBox.critical(self, tr("Restore a backup"),
                                 tr("The backup was not restored: nothing has changed.\n\n{error}", error=msg))
            self._keep_chosen_language()

        def ready(settings):
            dlg.close()
            self._finish_restore(settings)

        self.restore_task = Task(lambda task: self.backups.prepare_restore(info, root))
        self.restore_task.finished.connect(ready)
        self.restore_task.failed.connect(failed)
        self.restore_task.start()
        dlg.show()

    def _finish_restore(self, settings: dict):
        """The databases can be replaced only when closed: the window closes and a new one opens."""
        QApplication.setQuitOnLastWindowClosed(False)
        if not self.close():  # a task is running and the user wants it to go on
            QApplication.setQuitOnLastWindowClosed(True)
            backup.discard(self.backups.data_dir)
            return
        try:
            backup.apply(self.backups.data_dir)
        except OSError as e:
            QMessageBox.critical(None, tr("Restore a backup"),
                                 tr("The backup was not restored: nothing has changed.\n\n{error}", error=e))
        else:
            for k, v in settings.items():
                self.settings.setValue(k, v)
        self.language_changed.emit(language())

    # --- updates -------------------------------------------------------------
    def check_updates(self, manual: bool):
        """Asks GitHub for the latest version. Automatic: at every start, and silent if there is
        nothing new or the network doesn't answer."""
        from .core import updates
        if self.update_task and self.update_task.running():
            return
        self.update_task = Task(lambda task: updates.latest_release(__version__))
        self.update_task.finished.connect(lambda rel: self._on_update_info(rel, manual))
        self.update_task.failed.connect(lambda msg: self._on_update_failed(msg, manual))
        if manual:
            self.statusBar().showMessage(tr("Checking for updates…"))
        self.update_task.start(detached=True)

    def _on_update_info(self, rel, manual: bool):
        from .core import selfupdate, updates
        self.statusBar().clearMessage()
        if not updates.is_newer(rel.version, __version__):
            if manual:
                QMessageBox.information(self, tr("Updates"), tr("You already have the latest version "
                                                                  "({version}).", version=__version__))
            return
        if not manual and self.settings.value("updates/later_version", "") == rel.version:
            if 0 <= time.time() - float(self.settings.value("updates/later_time", 0) or 0) < REMIND_AFTER:
                return
        bundle = selfupdate.current_app()
        asset = updates.asset_for(rel) if bundle else None
        installable = bool(asset) and selfupdate.can_replace(bundle)
        box = QMessageBox(QMessageBox.Icon.Information, tr("Update available"),
                          tr("{app} {new} is available (you have {current}).",
                             app=APP_NAME, new=rel.version, current=__version__), parent=self)
        if installable:
            box.setInformativeText(tr("The update ({size} MB) is downloaded and installed by the app, which then "
                                      "restarts. Tags, faces and settings are kept.",
                                      size=f"{asset.size / 1e6:.0f}"))
        elif asset:
            box.setInformativeText(tr("The app in the folder “{folder}” can't be replaced without the "
                                      "administrator password: download the new version from the page and drag "
                                      "it over this one. Tags, faces and settings are kept.",
                                      folder=os.path.dirname(bundle)))
        else:
            box.setInformativeText(tr("Download the file for your computer from the release page, then replace "
                                      "the app. Tags, faces and settings are kept."))
        if rel.notes.strip():
            box.setDetailedText(rel.notes.strip())
        install = box.addButton(tr("Update now"), QMessageBox.ButtonRole.AcceptRole) if installable else None
        page = box.addButton(tr("Open the release page"), QMessageBox.ButtonRole.ActionRole)
        later = box.addButton(tr("Later"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(install or page)
        box.setEscapeButton(later)
        box.exec()
        if install is not None and box.clickedButton() is install:
            self.install_update(rel, asset, bundle)
        elif box.clickedButton() is page:
            QDesktopServices.openUrl(QUrl(rel.url))
        else:
            self.settings.setValue("updates/later_version", rel.version)
            self.settings.setValue("updates/later_time", time.time())

    def install_update(self, rel, asset, bundle: str):
        """Downloads the new version, verifies it, prepares it next to the app and installs it on exit."""
        from .core import selfupdate, updates
        if self.install_task and self.install_task.running():
            return
        dlg = QProgressDialog(tr("Downloading the update…"), tr("Cancel"), 0, max(1, asset.size), self)
        dlg.setWindowTitle(tr("Update"))
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setMinimumWidth(380)

        def work(task):
            folder = tempfile.mkdtemp(prefix="hpm-download-")
            try:
                dmg = updates.download(asset, folder, __version__,
                                       progress=lambda d, t: task.report("download", d, t),
                                       cancelled=task.is_cancelled)
                task.report("stage", 0, 0)
                return selfupdate.stage(dmg, bundle, rel.version)
            finally:
                shutil.rmtree(folder, ignore_errors=True)

        def on_progress(phase, done, total):
            if phase == "download":
                dlg.setMaximum(max(1, total))
                dlg.setValue(min(done, max(1, total)))
                dlg.setLabelText(tr("Downloading the update… {done} of {total} MB",
                                    done=f"{done / 1e6:.0f}", total=f"{total / 1e6:.0f}")
                                 + self.install_task.time_left())
            else:
                dlg.setCancelButton(None)  # copying the app can't be interrupted halfway
                dlg.setRange(0, 0)
                dlg.setLabelText(tr("Preparing the new version…"))

        def on_failed(msg):
            dlg.close()
            box = QMessageBox(QMessageBox.Icon.Warning, tr("Update"),
                              tr("The update could not be installed."), parent=self)
            box.setInformativeText(tr("{msg}\n\nYou can download the new version from the release page.", msg=msg))
            page = box.addButton(tr("Open the release page"), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(tr("Close"), QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is page:
                QDesktopServices.openUrl(QUrl(rel.url))

        def on_ready(staged):
            dlg.close()
            box = QMessageBox(QMessageBox.Icon.Information, tr("Update ready"),
                              tr("{app} {version} is ready.", app=APP_NAME, version=rel.version), parent=self)
            box.setInformativeText(tr("Restart now to use it. If you choose “On exit”, the new version is "
                                      "installed when you close the app and will be active the next time you "
                                      "open it."))
            now = box.addButton(tr("Restart now"), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(tr("On exit"), QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(now)
            box.exec()
            restart = box.clickedButton() is now
            selfupdate.apply_on_exit(bundle, staged, relaunch=restart)
            if restart and self.close():
                return
            # a task is running and the user wants it to go on: later the app must not open again by itself
            selfupdate.apply_on_exit(bundle, staged, relaunch=False)
            self.statusBar().showMessage(tr("Version {version} will be installed on exit", version=rel.version))

        self.install_task = Task(work)
        self.install_task.progress.connect(on_progress)
        self.install_task.finished.connect(on_ready)
        self.install_task.failed.connect(on_failed)
        self.install_task.cancelled_sig.connect(dlg.close)
        dlg.canceled.connect(self.install_task.cancel)
        self.install_task.start()
        dlg.show()

    def _on_update_failed(self, msg: str, manual: bool):
        if manual:
            self.statusBar().clearMessage()
            if "404" in msg:  # no public release on GitHub
                msg = tr("No version has been published yet.")
            QMessageBox.warning(self, tr("Updates"),
                                tr("Could not check for updates.\n\n{msg}", msg=msg))

    def _after_organize(self, source: str, dest: str):
        root = self.library.root
        if not root:
            self.library.load(dest, quiet=True)
            return
        # the library changes if files came in (destination) or went out (source): it's enough that
        # one of the two folders overlaps the library, above or below its root
        if any(inside(folder, root) or inside(root, folder) for folder in (source, dest)):
            self.library.load(root, quiet=True)

    def _after_trash(self, paths: list[str]):
        root = self.library.root
        if root and any(inside(p, root) for p in paths):
            self.library.load(root, quiet=True)

    def _analyze_new(self, paths: list[str]):
        self.show_page(self.people)
        self.people.analyze_new(paths)

    def _after_delete(self, paths: list[str]):
        self.faces.store.forget(paths)
        self.faces.changed.emit()

    def _after_move(self, pairs: list):
        # a photo made private must not show up in People: its faces are forgotten (its tags stay).
        # If it becomes visible again, the next analysis finds them.
        from .core.private import is_private
        self.faces.store.forget([src for src, dst in pairs if is_private(dst, self.library.root)])
        self.faces.store.move_keys([(src, dst) for src, dst in pairs if not is_private(dst, self.library.root)])
        self.faces.changed.emit()

    def _running_work(self) -> list[str]:
        """Running tasks that write files or data: closing would interrupt them."""
        work = []
        if self.organize.task and self.organize.task.running():
            work.append(tr("an operation in Organize (moving and renaming the photos)"))
        if self.people.task and self.people.task.running():
            work.append(tr("the face analysis"))
        if self.duplicates.task and self.duplicates.task.running():
            work.append(tr("the duplicate check"))
        if self.discard.running():
            work.append(tr("the search for photos to discard"))
        if self.importer.running():
            work.append(tr("the import of the photos"))
        if self.library.exporter.task and self.library.exporter.task.running():
            work.append(tr("the export"))
        if self.install_task and self.install_task.running():
            work.append(tr("the download of the update"))
        return work

    def closeEvent(self, e):
        work = self._running_work()
        if work:
            box = QMessageBox(QMessageBox.Icon.Warning, APP_NAME, tr("A task is in progress"), parent=self)
            box.setInformativeText(tr(
                "In progress: {work}.\n\nIf you close now it is interrupted: "
                "what has already been done stays, the rest doesn't.", work=", ".join(work)))
            stop = box.addButton(tr("Interrupt and close"), QMessageBox.ButtonRole.DestructiveRole)
            keep = box.addButton(tr("Continue"), QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(keep)
            box.setEscapeButton(keep)
            box.exec()
            if box.clickedButton() is not stop:
                e.ignore()   # the window stays open and the task goes on
                return
        # stop everything and wait for the threads to finish before closing the databases
        self.importer.stop()
        tasks = [t for t in (self.organize.task, self.people.task, self.duplicates.task, self.library.task,
                              self.discard.task, self.importer.task,
                              self.install_task, self.backups.task, self.restore_task,
                              self.library.exporter.task, self.library.map_view.task) if t]
        if self.update_task:  # not waited for: the site may be slow to answer
            self.update_task.blockSignals(True)
        for t in tasks:
            t.blockSignals(True)   # no summaries or dialogs from an interrupted task
            t.cancel()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for t in tasks:
                t.wait(30)
            # what has already been done stays: tags, albums and faces must follow those files
            self.organize.saver.save_interrupted()
            self.duplicates.saver.save_interrupted()
            self.discard.saver.save_interrupted()
            self.importer.saver.save_interrupted()
            self.faces.save_interrupted()
        finally:
            QApplication.restoreOverrideCursor()
        self.settings.setValue("geometry", self.saveGeometry())
        self.library.shutdown()
        self.faces.close()
        self.tags.store.close()
        super().closeEvent(e)


def start_crash_log(app: QApplication) -> list[str]:
    """Returns the reports of the crashes of the last times (almost always none)."""
    log = crashlog.CrashLog(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation), __version__)
    log.set_library(QSettings().value("library_root", ""))
    try:
        crashes = log.collect()
        crashlog.install(log)
    except OSError:  # app data not writable: the app works all the same
        return []

    def qt_message(kind, _context, text):
        if kind in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            log.note(f"Qt: {text}")
        if sys.stderr is not None:
            print(text, file=sys.stderr)

    qInstallMessageHandler(qt_message)
    app.commitDataRequest.connect(lambda _manager: log.note(crashlog.SHUTDOWN), Qt.ConnectionType.DirectConnection)
    QTimer(app, interval=3000, timeout=log.alive).start()
    log.watch(threading.get_ident())
    return crashes


def main() -> int:
    from .core import selfupdate
    # the FFmpeg logs (video thumbnails) are of no use to the user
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
    apply_language(initial_language(QSettings()))
    crashes = start_crash_log(app)
    windows = []

    def open_window() -> MainWindow:
        w = MainWindow()
        # queued: the old window is deleted after its own menu action has finished
        w.language_changed.connect(change_language, Qt.ConnectionType.QueuedConnection)
        windows.append(w)
        w.show()
        return w

    def change_language(code: str):
        apply_language(code)
        old = windows.pop()
        open_window().nav.setCurrentRow(old.nav.currentRow())
        old.deleteLater()
        app.setQuitOnLastWindowClosed(True)

    open_window()
    if crashes:
        QTimer.singleShot(1000, lambda: windows[-1].tell_crash(crashes[-1]))
    QTimer.singleShot(5000, selfupdate.cleanup)  # by then the replaced version has closed
    code = app.exec()
    selfupdate.apply_pending()
    crashlog.current().end()
    return code
