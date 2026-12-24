"""Search field of the library, with the existing tags and people suggested while typing."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QCompleter, QLineEdit

from ..i18n import tr
from ..core.search import complete, last_word, suggestions
from ..core.tags import FAVORITE, tag_label
from .icons import heart_icon, people_icon, tag_icon

NameRole = Qt.ItemDataRole.UserRole


class SearchField(QLineEdit):
    search = Signal(str)     # text to look for, shortly after typing
    leave = Signal()         # Esc
    to_results = Signal()    # Enter or down arrow

    def __init__(self, tag_names: Callable[[], list[str]], persons: Callable[[], set[str]], parent=None):
        super().__init__(parent)
        self.tag_names, self.persons = tag_names, persons
        self.setPlaceholderText(tr("E.g. Anna August 2023 sea"))
        self.setToolTip(tr("Name, folder, date (2023, August 2023, 12/08/2023), tag or person. "
                           "With more words, all of them must be found."))
        self.setClearButtonEnabled(True)
        self._timer = QTimer(self, singleShot=True, interval=200)
        self._timer.timeout.connect(lambda: self.search.emit(self.text()))
        self.textChanged.connect(lambda *_: self._timer.start())
        self.textEdited.connect(lambda *_: self._suggest())
        self.returnPressed.connect(self._enter)
        # not with setCompleter(): it would complete the whole text instead of the word being written
        self.model_ = QStandardItemModel(self)
        self.completer_ = QCompleter(self.model_, self)
        self.completer_.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.completer_.setWidget(self)
        self.completer_.activated.connect(self._pick)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=self._escape,
                  context=Qt.ShortcutContext.WidgetShortcut)

    def reset(self):
        self.clear()
        self._timer.stop()
        self.completer_.popup().hide()

    def _suggest(self):
        _, word = last_word(self.text(), self.cursorPosition())
        names = suggestions(word, self.tag_names())
        if len(names) == 1 and tag_label(names[0]).casefold() == word.casefold():
            names = []  # already written in full
        self.model_.clear()
        if not names:
            self.completer_.popup().hide()
            return
        persons = self.persons()
        for n in names:
            icon = heart_icon() if n == FAVORITE else people_icon() if n.casefold() in persons else tag_icon()
            it = QStandardItem(icon, tag_label(n))
            it.setData(n, NameRole)
            self.model_.appendRow(it)
        self.completer_.complete()

    def _pick(self, label: str):
        name = next((n for n in (self.model_.item(i).data(NameRole) for i in range(self.model_.rowCount()))
                     if tag_label(n) == label), None)
        if name is None:
            return
        text, cursor = complete(self.text(), self.cursorPosition(), name)
        self.setText(text)
        self.setCursorPosition(cursor)

    def _escape(self):
        """The suggestions first, then the search."""
        if self.completer_.popup().isVisible():
            self.completer_.popup().hide()
        else:
            self.leave.emit()

    def _enter(self):
        if self.completer_.popup().isVisible() and self.completer_.popup().currentIndex().isValid():
            return  # Enter chooses the suggestion
        self.completer_.popup().hide()
        self._timer.stop()
        self.search.emit(self.text())
        self.to_results.emit()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Down:
            self._enter()
            return
        super().keyPressEvent(e)
