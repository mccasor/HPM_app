"""Pagina Organizza: origine, destinazione, nomi, doppioni e avvio."""
from __future__ import annotations

import os
from datetime import datetime

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QRadioButton, QScrollArea, QToolButton, QVBoxLayout,
                               QWidget)

from ..core import duplicates, naming, organizer
from .duplicates_dialog import DuplicatesDialog
from .tags_ui import TagPhotosDialog, Tags
from .tasks import Task
from .thumbnails import ThumbnailProvider
from .widgets import run_modal

SENSITIVITY_LABELS = [
    ("Solo identiche", duplicates.SENSITIVITY["identiche"]),
    ("Molto simili (consigliato)", duplicates.SENSITIVITY["molto simili"]),
    ("Simili (anche ritagli/ritocchi leggeri)", duplicates.SENSITIVITY["simili"]),
]


def disclosure(text: str, target: QWidget) -> QToolButton:
    """Link «▸ testo» che mostra o nasconde `target` (spiegazioni lunghe chiuse di default)."""
    b = QToolButton()
    b.setObjectName("disclosure")
    b.setCheckable(True)
    b.setCursor(Qt.CursorShape.PointingHandCursor)

    def sync(on: bool):
        b.setText(("▾  " if on else "▸  ") + text)
        target.setVisible(on)

    b.toggled.connect(sync)
    sync(False)
    return b


class FolderField(QWidget):
    changed = Signal(str)

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.title = title
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Nessuna cartella")
        self.edit.textChanged.connect(self.changed)
        b = QPushButton("Sfoglia…")
        b.clicked.connect(self.browse)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.edit, 1)
        lay.addWidget(b)

    def browse(self):
        d = QFileDialog.getExistingDirectory(self, self.title, self.text() or os.path.expanduser("~"))
        if d:
            self.edit.setText(os.path.normpath(d))

    def text(self) -> str:
        return self.edit.text().strip()

    def setText(self, t: str):
        self.edit.setText(t)


class OrganizePage(QWidget):
    status = Signal(str)
    organized = Signal(str, str)  # cartelle di origine e di destinazione, a lavoro finito

    def __init__(self, provider: ThumbnailProvider, settings: QSettings, tags: Tags, faces=None, parent=None):
        super().__init__(parent)
        self.provider = provider
        self.tags = tags
        self.faces = faces
        self.settings = settings
        self.task: Task | None = None
        self.analysis: organizer.Analysis | None = None

        # cartelle
        self.source = FolderField("Cartella con le foto da organizzare")
        self.dest = FolderField("Cartella di destinazione")
        self.recursive = QCheckBox("Includi le sottocartelle")
        folders = QGroupBox("1 · Cartelle")
        fl = QFormLayout(folders)
        fl.addRow("Prendi le foto da", self.source)
        fl.addRow("", self.recursive)
        fl.addRow("Salvale in", self.dest)

        # nomi
        self.folder_tpl = QComboBox()
        self.folder_tpl.setEditable(True)
        self.folder_tpl.addItems(["{anno}/{mese_nome}", "{anno}/{etichetta}", "{anno}/{mese_nome}/{etichetta}",
                                  "{anno}/{mese}-{mese_nome}", "{anno}/{mese}", "{anno}", "{anno}-{mese}", ""])
        self.name_tpl = QComboBox()
        self.name_tpl.setEditable(True)
        self.name_tpl.addItems(["{mese_nome}_{anno}", "{anno}-{mese}-{giorno}_{ora}{minuto}{secondo}",
                                "{anno}{mese}{giorno}_{n}", "{nome}", "{mese_nome}_{anno}_{nome}"])
        tokens = "  ".join(f"<code>{{{k}}}</code> {v}" for k, v in naming.TOKENS.items())
        help_l = QLabel(f"Segnaposto: {tokens}<br>Se nel nome manca <code>{{n}}</code>, ai doppioni di "
                        "nome si aggiunge _1, _2… Il modello cartelle vuoto salva tutto nella destinazione.")
        help_l.setWordWrap(True)
        help_l.setObjectName("hint")
        help_l.hide()
        help_toggle = disclosure("Segnaposto disponibili", help_l)
        self.preview = QLabel()
        self.preview.setObjectName("preview")
        self.preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        names = QGroupBox("2 · Nomi dei nuovi file")
        names_l = QVBoxLayout(names)
        nl = QFormLayout()
        nl.addRow("Sottocartelle", self.folder_tpl)
        nl.addRow("Nome del file", self.name_tpl)
        nl.addRow("Esempio", self.preview)
        names_l.addLayout(nl)
        names_l.addWidget(help_toggle)
        names_l.addWidget(help_l)

        # etichette
        self.untagged = QLineEdit()
        self.untagged.setPlaceholderText("Senza etichetta")
        self.tag_btn = QPushButton("Etichetta le foto da organizzare…")
        self.tag_btn.clicked.connect(self.tag_source)
        tag_hint = QLabel("Usa <code>{etichetta}</code> nel modello (es. <code>{anno}/{etichetta}</code>) per "
                          "organizzare per etichetta. Una foto con più etichette va solo nella cartella della "
                          "<b>prima etichetta inserita</b> (nessuna copia), ma nella Libreria compare sotto "
                          "tutte le sue etichette. Le etichette si assegnano qui oppure nella Libreria.")
        tag_hint.setObjectName("hint")
        tag_hint.setWordWrap(True)
        tag_hint.hide()
        tag_toggle = disclosure("Come funziona", tag_hint)
        self.tags_box = QGroupBox("Etichette")
        box_l = QVBoxLayout(self.tags_box)
        tl = QFormLayout()
        tl.addRow("Foto senza etichetta in", self.untagged)
        btn_row = QHBoxLayout()
        btn_row.addWidget(self.tag_btn)
        btn_row.addStretch(1)
        tl.addRow("", btn_row)
        box_l.addLayout(tl)
        box_l.addWidget(tag_toggle)
        box_l.addWidget(tag_hint)

        # azione e doppioni
        self.move_rb = QRadioButton("Sposta i file")
        self.copy_rb = QRadioButton("Copia i file (gli originali restano)")
        mode = QButtonGroup(self)
        mode.addButton(self.move_rb)
        mode.addButton(self.copy_rb)
        self.find_dups = QCheckBox("Cerca foto doppie o simili e fammi scegliere quali tenere")
        self.sensitivity = QComboBox()
        for text, _ in SENSITIVITY_LABELS:
            self.sensitivity.addItem(text)
        self.compare_dest = QCheckBox("Confronta anche con le foto già presenti nella destinazione")
        self.find_faces = QCheckBox("Riconosci i volti: le persone note diventano etichette, quelle nuove "
                                    "compaiono in Persone da identificare")
        self.find_faces.setEnabled(bool(faces and faces.available()))
        self.rejected_action = QComboBox()
        self.rejected_action.addItems(["Lasciali dove sono (non vengono toccati)", "Spostali nel Cestino"])
        actions = QGroupBox("3 · Operazione e doppioni")
        al = QFormLayout(actions)
        row = QHBoxLayout()
        row.addWidget(self.move_rb)
        row.addWidget(self.copy_rb)
        row.addStretch(1)
        al.addRow("Operazione", row)
        al.addRow("", self.find_faces)
        al.addRow("", self.find_dups)
        al.addRow("Somiglianza", self.sensitivity)
        al.addRow("", self.compare_dest)
        al.addRow("File non tenuti", self.rejected_action)

        # avvio
        self.go = QPushButton("Analizza e organizza")
        self.go.setObjectName("primary")
        self.go.setMinimumWidth(220)
        self.go.clicked.connect(self.start)
        self.cancel_btn = QPushButton("Annulla")
        self.cancel_btn.clicked.connect(self.cancel)
        self.cancel_btn.hide()
        self.progress = QProgressBar()
        self.progress.hide()
        self.phase = QLabel()
        self.phase.setObjectName("hint")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("Qui comparirà il resoconto delle operazioni.")
        self.log.setMinimumHeight(140)
        run_row = QHBoxLayout()
        run_row.setSpacing(8)
        run_row.addWidget(self.go)
        run_row.addWidget(self.cancel_btn)
        run_row.addWidget(self.progress, 3)
        run_row.addStretch(1)

        title = QLabel("Organizza le foto")
        title.setObjectName("pageTitle")
        sub = QLabel("Ricava la data di scatto (EXIF, metadati video, nome del file o data del file), "
                     "crea le cartelle e rinomina i file senza mai sovrascrivere nulla.")
        sub.setObjectName("hint")
        sub.setWordWrap(True)

        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(24, 18, 24, 18)
        il.setSpacing(14)
        il.addWidget(title)
        il.addWidget(sub)
        for w in (folders, names, self.tags_box, actions):
            il.addWidget(w)
        il.addWidget(self.log, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)

        # barra in basso sempre visibile: riepilogo, avvio e avanzamento
        self.summary = QLabel()
        self.summary.setObjectName("hint")
        run_bar = QWidget()
        run_bar.setObjectName("runBar")
        run_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        rb = QVBoxLayout(run_bar)
        rb.setContentsMargins(24, 10, 24, 10)
        rb.setSpacing(6)
        rb.addWidget(self.summary)
        rb.addLayout(run_row)
        rb.addWidget(self.phase)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(scroll, 1)
        lay.addWidget(run_bar)

        self._load_settings()
        for sig in (self.folder_tpl.currentTextChanged, self.name_tpl.currentTextChanged):
            sig.connect(self._update_preview)
        self.find_dups.toggled.connect(self._sync_enabled)
        for sig in (self.source.changed, self.dest.changed, self.move_rb.toggled, self.find_dups.toggled,
                    self.find_faces.toggled, self.recursive.toggled):
            sig.connect(self._update_summary)
        self._sync_enabled()
        self._update_preview()
        self._update_summary()

    # ------------------------------------------------------------------
    def _load_settings(self):
        s = self.settings
        self.source.setText(s.value("org/source", ""))
        self.dest.setText(s.value("org/dest", ""))
        self.recursive.setChecked(s.value("org/recursive", True, type=bool))
        self.folder_tpl.setCurrentText(s.value("org/folder_tpl", naming.DEFAULT_FOLDER_TEMPLATE))
        self.name_tpl.setCurrentText(s.value("org/name_tpl", naming.DEFAULT_NAME_TEMPLATE))
        (self.copy_rb if s.value("org/copy", False, type=bool) else self.move_rb).setChecked(True)
        self.find_dups.setChecked(s.value("org/find_dups", True, type=bool))
        self.sensitivity.setCurrentIndex(int(s.value("org/sensitivity", 1)))
        self.compare_dest.setChecked(s.value("org/compare_dest", True, type=bool))
        self.rejected_action.setCurrentIndex(int(s.value("org/rejected", 0)))
        self.untagged.setText(s.value("org/untagged", "Senza etichetta"))
        self.find_faces.setChecked(s.value("org/faces", False, type=bool) and self.find_faces.isEnabled())

    def _save_settings(self):
        s = self.settings
        s.setValue("org/source", self.source.text())
        s.setValue("org/dest", self.dest.text())
        s.setValue("org/recursive", self.recursive.isChecked())
        s.setValue("org/folder_tpl", self.folder_tpl.currentText())
        s.setValue("org/name_tpl", self.name_tpl.currentText())
        s.setValue("org/copy", self.copy_rb.isChecked())
        s.setValue("org/find_dups", self.find_dups.isChecked())
        s.setValue("org/sensitivity", self.sensitivity.currentIndex())
        s.setValue("org/compare_dest", self.compare_dest.isChecked())
        s.setValue("org/rejected", self.rejected_action.currentIndex())
        s.setValue("org/untagged", self.untagged.text())
        s.setValue("org/faces", self.find_faces.isChecked())

    def _sync_enabled(self):
        on = self.find_dups.isChecked()
        for w in (self.sensitivity, self.compare_dest, self.rejected_action):
            w.setEnabled(on)

    def _update_summary(self):
        src, dst = self.source.text(), self.dest.text()
        if not src or not dst:
            missing = "la cartella di origine" if not src else "la cartella di destinazione"
            self.summary.setText(f"Per iniziare scegli {missing} nella sezione 1.")
            return
        verb = "Copia" if self.copy_rb.isChecked() else "Sposta"
        extra = []
        if self.find_dups.isChecked():
            extra.append("cerca i doppioni")
        if self.find_faces.isChecked():
            extra.append("riconosce i volti")
        tail = f", {' e '.join(extra)}" if extra else ""
        sub = " (con le sottocartelle)" if self.recursive.isChecked() else ""
        self.summary.setText(f"{verb} le foto da «{os.path.basename(src) or src}»{sub} a "
                             f"«{os.path.basename(dst) or dst}»{tail}. Prima di toccare i file ti chiede conferma.")

    def _uses_tag(self) -> bool:
        return naming.uses_tag(self.folder_tpl.currentText(), self.name_tpl.currentText())

    def _update_preview(self):
        dt = datetime(2024, 3, 9, 14, 5, 59)
        ftpl, ntpl = self.folder_tpl.currentText(), self.name_tpl.currentText()
        uses_tag = naming.uses_tag(ftpl, ntpl)
        self.untagged.setEnabled(uses_tag)
        try:
            if ftpl.strip():
                naming.validate(ftpl, allow_slash=True)
            naming.validate(ntpl, allow_slash=False)
        except naming.TemplateError as e:
            self.preview.setText(f"<span style='color:#ff8a80'>{e}</span>")
            return False
        folder = naming.folder_for(ftpl, dt, "IMG_4821.HEIC", "Mare")
        first = naming.file_name(ntpl, dt, "IMG_4821.HEIC", 1 if naming.uses_counter(ntpl) else None, "Mare")
        second = naming.file_name(ntpl, dt, "IMG_4822.HEIC", 2 if naming.uses_counter(ntpl) else 1, "Mare")
        prefix = f"{folder}/" if folder else ""
        extra = " &nbsp;(con l'etichetta «Mare»)" if uses_tag else ""
        self.preview.setText(f"<b>{prefix}{first}</b> &nbsp;·&nbsp; poi {prefix}{second}{extra}")
        return True

    def options(self) -> organizer.Options:
        return organizer.Options(
            source=self.source.text(),
            destination=self.dest.text(),
            folder_template=self.folder_tpl.currentText(),
            name_template=self.name_tpl.currentText(),
            recursive=self.recursive.isChecked(),
            copy=self.copy_rb.isChecked(),
            find_duplicates=self.find_dups.isChecked(),
            threshold=SENSITIVITY_LABELS[self.sensitivity.currentIndex()][1],
            compare_destination=self.compare_dest.isChecked(),
            trash_rejected=self.rejected_action.currentIndex() == 1,
            tag_lookup=self.tags.tags_of,
            untagged_folder=self.untagged.text().strip() or "Senza etichetta",
            exclude=self._private_dirs(),
        )

    def _private_dirs(self) -> tuple[str, ...]:
        """La cartella «private» della libreria non va riorganizzata né mostrata tra i doppioni."""
        from ..core.private import private_dir
        root = self.settings.value("library_root", "")
        return (private_dir(root),) if root else ()

    # --- flusso ---------------------------------------------------------
    def _busy(self, on: bool):
        # durante un lavoro non se ne puo' avviare un altro: Annulla deve raggiungere quello in corso
        self.go.setEnabled(not on)
        self.tag_btn.setEnabled(not on)
        self.cancel_btn.setVisible(on)
        self.progress.setVisible(on)
        if on:
            self.progress.setRange(0, 0)

    def _on_progress(self, phase, done, total):
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        self.phase.setText(f"{phase}… {done}/{total}")

    def cancel(self):
        if self.task:
            self.task.cancel()
            self.phase.setText("Annullamento…")

    def start(self):
        opts = self.options()
        if not os.path.isdir(opts.source):
            QMessageBox.warning(self, "Home Photo Manager", "Scegli una cartella di origine valida.")
            return
        if not opts.destination:
            QMessageBox.warning(self, "Home Photo Manager", "Scegli la cartella di destinazione.")
            return
        if not self._update_preview():
            QMessageBox.warning(self, "Home Photo Manager", "Correggi il modello del nome.")
            return
        self._save_settings()
        self.log.clear()
        self._busy(True)
        self.phase.setText("Analisi…")
        self.task = Task(lambda task: organizer.analyze(opts, task.report, task.is_cancelled))
        self.task.progress.connect(self._on_progress)
        self.task.finished.connect(lambda an: self._analyzed(opts, an))
        self.task.failed.connect(self._failed)
        self.task.cancelled_sig.connect(self._cancelled)
        self.task.start()

    def _failed(self, msg: str):
        self._busy(False)
        self.phase.setText("")
        QMessageBox.critical(self, "Home Photo Manager", f"Si è verificato un errore:\n{msg}")

    def _cancelled(self):
        self._busy(False)
        self.phase.setText("Operazione annullata.")

    def _analyzed(self, opts: organizer.Options, an: organizer.Analysis):
        self._busy(False)
        if not an.items:
            self.phase.setText("Nessuna foto o video trovato nella cartella di origine.")
            return
        rejected: list[str] = []
        if an.groups:
            self.phase.setText(f"Trovati {len(an.groups)} gruppi di doppioni: scegli cosa tenere.")
            dlg = DuplicatesDialog(an.groups, self.provider, self.window())
            ok = dlg.exec() == DuplicatesDialog.DialogCode.Accepted
            rejected = dlg.rejected_paths() if ok else []
            dlg.deleteLater()
            if not ok:
                self.phase.setText("Operazione annullata.")
                return
        rejected_set = set(rejected)
        to_import = [it for it in an.items if it.path not in rejected_set]
        face_task = self.faces.analyze_task([it.path for it in to_import]) \
            if self.find_faces.isChecked() and self.faces else None
        if self.find_faces.isChecked() and self.faces and face_task is None:
            box = QMessageBox(QMessageBox.Icon.Warning, "Home Photo Manager",
                              "È in corso un'analisi dei volti in Persone.", parent=self.window())
            box.setInformativeText("Puoi continuare senza riconoscere i volti in questa operazione, "
                                   "oppure annullare e riprovare quando l'analisi è finita.")
            go = box.addButton("Continua senza volti", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Annulla", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is not go:
                self.phase.setText("Operazione annullata.")
                return
        if face_task is not None:
            # prima i volti: le persone riconosciute diventano etichette usabili da {etichetta}
            self._busy(True)
            self.phase.setText("Riconoscimento dei volti…")
            self.task = face_task
            self.task.always_finish = True
            self.task.progress.connect(self._on_progress)
            self.task.finished.connect(lambda matched, t=self.task: self._faces_done(t, matched, opts, to_import,
                                                                                    rejected))
            self.task.failed.connect(self._failed)
            self.task.start()
            return
        self._continue(opts, to_import, rejected)

    def _faces_done(self, task, matched, opts, to_import, rejected):
        self._busy(False)
        self.faces.apply_matches(matched)   # i volti gia' riconosciuti restano, anche se annullato
        if task.is_cancelled():
            self._cancelled()
            return
        self._continue(opts, to_import, rejected)

    def _continue(self, opts: organizer.Options, to_import, rejected: list[str]):
        # dopo «Etichetta adesso» si richiede di nuovo: chi chiude il dialogo può ancora annullare
        while self._uses_tag():
            untagged = sum(1 for it in to_import if not self.tags.tags_of(it.path))
            if not untagged:
                break
            box = QMessageBox(QMessageBox.Icon.Question, "Foto senza etichetta",
                              f"{untagged} foto su {len(to_import)} non hanno etichette e finiranno in "
                              f"«{opts.untagged_folder}».\nVuoi etichettarle adesso?", parent=self)
            now = box.addButton("Etichetta adesso", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Continua così", QMessageBox.ButtonRole.DestructiveRole)
            cancel = box.addButton("Annulla", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is cancel:
                self.phase.setText("Operazione annullata.")
                return
            if box.clickedButton() is not now:
                break
            self._tag_items(to_import)
        try:
            assignments = organizer.plan(opts, to_import)
        except naming.TemplateError as e:
            QMessageBox.warning(self, "Home Photo Manager", str(e))
            return

        verb = "copiati" if opts.copy else "spostati"
        msg = f"{len(assignments)} file verranno {verb} in:\n{opts.destination}"
        if rejected:
            where = "spostati nel Cestino" if opts.trash_rejected else "lasciati dove sono"
            msg += f"\n\n{len(rejected)} doppioni non tenuti verranno {where}."
        if QMessageBox.question(self, "Confermi?", msg) != QMessageBox.StandardButton.Yes:
            self.phase.setText("Operazione annullata.")
            return

        self._busy(True)
        self.task = Task(lambda task: organizer.execute(opts, assignments, rejected, task.report,
                                                        task.is_cancelled))
        self.task.always_finish = True  # se interrotto mostra comunque cosa è stato fatto
        self.task.progress.connect(self._on_progress)
        self.task.finished.connect(lambda res: self._done(opts, res))
        self.task.failed.connect(self._failed)
        self.task.cancelled_sig.connect(self._cancelled)
        self.task.start()

    def _tag_items(self, items):
        from ..core.library import Entry
        entries = []
        for it in sorted(items, key=lambda i: i.date, reverse=True):
            try:
                entries.append(Entry(it.path, it.date, os.path.getmtime(it.path)))
            except OSError:
                pass
        run_modal(TagPhotosDialog(self.tags, self.provider, entries, "Etichetta le foto da organizzare", self.window()))

    def tag_source(self):
        src = self.source.text()
        if not os.path.isdir(src):
            QMessageBox.warning(self, "Home Photo Manager", "Scegli prima la cartella di origine.")
            return
        recursive = self.recursive.isChecked()
        exclude = self._private_dirs()

        def work(task):
            return organizer.scan(src, recursive, False, None, task.report, task.is_cancelled,
                                  "Lettura delle foto", tuple(exclude))

        self._busy(True)
        self.task = Task(work)
        self.task.progress.connect(self._on_progress)
        self.task.finished.connect(lambda items: (self._busy(False), self.phase.setText(""),
                                                  self._tag_items(items)))
        self.task.failed.connect(self._failed)
        self.task.cancelled_sig.connect(self._cancelled)
        self.task.start()

    def _update_tags_after(self, opts: organizer.Options, res: organizer.Result):
        """Le etichette (tutte, non solo quella usata per la cartella) seguono i file."""
        pairs = [(a.item.path, a.target) for a in res.done]
        if pairs:
            self.tags.copy_tags(pairs)
        gone = {src for src, _ in pairs if not os.path.exists(src)}
        if self.faces:  # anche i volti seguono i file
            self.faces.store.move_keys([(s, t) for s, t in pairs if s in gone])
            self.faces.store.copy_keys([(s, t) for s, t in pairs if s not in gone])
        if opts.trash_rejected:
            trashed = {p for p in res.rejected if not os.path.exists(p)}
            gone |= trashed
            if self.faces:
                self.faces.store.forget(trashed)
        if gone:
            self.tags.forget(gone)
        if self.faces:
            self.faces.changed.emit()

    def _done(self, opts: organizer.Options, res: organizer.Result):
        self._busy(False)
        self._update_tags_after(opts, res)
        lines = [f"{os.path.basename(a.item.path)}  →  {os.path.relpath(a.target, opts.destination)}"
                 for a in res.done]
        if res.rejected:
            action = "nel Cestino" if opts.trash_rejected else "non toccati"
            lines.append("")
            lines.append(f"Doppioni {action}:")
            lines += [f"  {p}" for p in res.rejected]
        if res.errors:
            lines.append("")
            lines.append("Errori:")
            lines += [f"  {p}: {e}" for p, e in res.errors]
        self.log.setPlainText("\n".join(lines))
        summary = f"Fatto: {len(res.done)} file organizzati"
        if res.errors:
            summary += f", {len(res.errors)} errori"
        self.phase.setText(summary + ".")
        self.status.emit(summary)
        self.organized.emit(opts.source, opts.destination)
