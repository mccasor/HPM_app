"""Settings window, in sections: general, map, updates, backup. Changes are saved at once."""
from __future__ import annotations

import os

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from ..core import backup
from ..i18n import LANGUAGES, language, tr
from . import tiles
from .backup_service import BackupService
from .widgets import ElidedLabel, segmented


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("hint")
    label.setWordWrap(True)
    return label


class SettingsDialog(QDialog):
    """After it closes, `language` is the one chosen and `restore` tells whether a restore was asked."""

    GENERAL, MAP, UPDATES, BACKUP = range(4)

    def __init__(self, settings: QSettings, backups: BackupService, section: int = GENERAL, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.backups = backups
        self.restore = False
        self.setWindowTitle(tr("Settings"))
        self.setMinimumSize(560, 440)

        self.sections = QButtonGroup(self)
        self.pages = QStackedWidget()
        for i, (name, page) in enumerate(((tr("General"), self._general()), (tr("Map"), self._map()),
                                          (tr("Updates"), self._updates()), (tr("Backup"), self._backup()))):
            b = QToolButton()
            b.setText(name)
            b.setCheckable(True)
            b.setObjectName("segment")
            self.sections.addButton(b, i)
            self.pages.addWidget(page)
        self.sections.idClicked.connect(self.pages.setCurrentIndex)
        self.sections.button(section).setChecked(True)
        self.pages.setCurrentIndex(section)
        self.sections.button(section).setFocus()

        buttons = QDialogButtonBox()
        buttons.addButton(tr("Close"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 16)
        lay.setSpacing(16)
        lay.addWidget(segmented(self.sections.buttons()), 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.pages, 1)
        lay.addWidget(buttons)

    @property
    def language(self) -> str:
        return self.lang.currentData()

    def _general(self) -> QWidget:
        self.lang = QComboBox()
        for code, name in LANGUAGES.items():
            self.lang.addItem(name, code)
        self.lang.setCurrentIndex(self.lang.findData(language()))
        self.start = QComboBox()
        for name, page in ((tr("Home"), "home"), (tr("Library"), "library")):
            self.start.addItem(name, page)
        self.start.setCurrentIndex(max(0, self.start.findData(self.settings.value("start_page", "home"))))
        self.start.currentIndexChanged.connect(
            lambda _: self.settings.setValue("start_page", self.start.currentData()))
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow(tr("Language"), self.lang)
        form.addRow("", _hint(tr("If you change it, the window is reopened when you close the settings.")))
        form.addRow(tr("Page shown at startup"), self.start)
        return w

    def _map(self) -> QWidget:
        self.online = QCheckBox(tr("Use the online map"))
        self.online.setChecked(self.settings.value(tiles.SETTING, False, type=bool))
        self.online.toggled.connect(self._set_online)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(self.online)
        lay.addWidget(_hint(tr("It shows streets and place names, to see exactly where a photo was taken. It needs an "
                               "Internet connection and sends data to OpenStreetMap: which areas of the map you look "
                               "at, so where your photos were taken, and your IP address.")))
        lay.addWidget(_hint(tr("When it is off, HPM uses its own map: simpler, it works without a connection and "
                               "sends nothing.")))
        lay.addStretch(1)
        return w

    def _set_online(self, on: bool):
        if on and not self._confirm_online():
            self.online.blockSignals(True)
            self.online.setChecked(False)
            self.online.blockSignals(False)
            return
        self.settings.setValue(tiles.SETTING, on)

    def _confirm_online(self) -> bool:
        box = QMessageBox(QMessageBox.Icon.Warning, tr("Online map"),
                          tr("Turn on the online map? Some data will be sent over the Internet."), parent=self)
        box.setInformativeText(tr(
            "Every time you look at a map, HPM asks OpenStreetMap for the area shown. OpenStreetMap receives:\n"
            "• the areas you look at, so where your photos were taken: the more you zoom in, the more precisely\n"
            "• your IP address and the name and version of the app\n\n"
            "The photos, their names, the people and the tags are never sent. The areas seen are also kept on this "
            "computer, and deleted when you turn the online map off."))
        ok = box.addButton(tr("Turn on"), QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is ok

    def _updates(self) -> QWidget:
        self.auto = QCheckBox(tr("Automatically check for updates"))
        self.auto.setChecked(self.settings.value("updates/auto", True, type=bool))
        self.auto.toggled.connect(lambda on: self.settings.setValue("updates/auto", on))
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.auto)
        lay.addWidget(_hint(tr("At startup the app asks GitHub which version is the latest. No personal data is "
                               "sent.")))
        lay.addStretch(1)
        return w

    def _backup(self) -> QWidget:
        self.folder = ElidedLabel()
        self.choose_btn = QPushButton(tr("Choose folder…"))
        self.choose_btn.clicked.connect(self._choose)
        self.off_btn = QPushButton(tr("Turn off"))
        self.off_btn.clicked.connect(lambda: self.backups.set_folder(""))
        self.now_btn = QPushButton(tr("Back up now"))
        self.now_btn.setObjectName("primary")
        self.now_btn.clicked.connect(self.backups.run)
        self.restore_btn = QPushButton(tr("Restore a backup…"))
        self.restore_btn.clicked.connect(self._restore)
        self.state = QLabel()
        self.state.setWordWrap(True)
        self.problem = QLabel()
        self.problem.setObjectName("warn")
        self.problem.setWordWrap(True)

        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(_hint(tr("Saves tags, Favorites, albums, people, faces and settings in a single file. The photos "
                               "are not included.")))
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Backup folder:")))
        row.addWidget(self.folder, 1)
        row.addWidget(self.choose_btn)
        row.addWidget(self.off_btn)
        lay.addLayout(row)
        lay.addWidget(_hint(tr("One backup a week, made by itself while HPM is open; the last {n} are kept. A drive "
                               "other than the computer's is best. The file contains names and face data: put it "
                               "where only you can read it.", n=backup.KEEP)))
        lay.addWidget(self.state)
        lay.addWidget(self.problem)
        lay.addStretch(1)
        row = QHBoxLayout()
        row.addWidget(self.now_btn)
        row.addWidget(self.restore_btn)
        row.addStretch(1)
        lay.addLayout(row)
        self.backups.changed.connect(self._sync)
        self._sync()
        return w

    def _sync(self):
        folder, busy = self.backups.folder, self.backups.running()
        self.folder.setText(folder or tr("none"))
        self.off_btn.setVisible(bool(folder))
        for b in (self.choose_btn, self.off_btn, self.restore_btn):
            b.setEnabled(not busy)
        self.now_btn.setEnabled(bool(folder) and not busy)
        self.state.setText(self.backups.status_text())
        self.problem.setText(tr("Backup failed: {error}", error=self.backups.error) if self.backups.error else "")
        self.problem.setVisible(bool(self.backups.error))

    def _choose(self):
        d = QFileDialog.getExistingDirectory(self, tr("Backup folder"), self.backups.folder or os.path.expanduser("~"))
        if d:
            self.backups.set_folder(os.path.normpath(d))
            self.backups.run()  # the first one at once: it shows that the folder works

    def _restore(self):
        self.restore = True
        self.accept()
