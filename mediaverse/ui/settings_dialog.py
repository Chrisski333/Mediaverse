"""Einstellungsdialog."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from mediaverse.core.ripper import FORMATS, QUALITY_LABELS


class SettingsDialog(QDialog):
    def __init__(self, settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Einstellungen")
        self.resize(620, 460)
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        lay.addWidget(tabs)

        # Mediathek
        lib = QWidget()
        ll = QVBoxLayout(lib)
        ll.addWidget(QLabel("Diese Ordner werden nach Musik und Videos durchsucht:"))
        self.folders = QListWidget()
        self.folders.addItems(settings.get("library_folders"))
        ll.addWidget(self.folders, 1)
        row = QHBoxLayout()
        add = QPushButton("Ordner hinzufügen …")
        add.clicked.connect(self._add_folder)
        rem = QPushButton("Entfernen")
        rem.clicked.connect(lambda: [self.folders.takeItem(self.folders.row(i)) for i in self.folders.selectedItems()])
        row.addWidget(add)
        row.addWidget(rem)
        row.addStretch(1)
        ll.addLayout(row)
        tabs.addTab(lib, "Mediathek")

        # Wiedergabe & Darstellung
        play = QWidget()
        pl = QFormLayout(play)
        self.theme = QComboBox()
        for key, label in (("system", "Wie System"), ("dark", "Dunkel"), ("light", "Hell")):
            self.theme.addItem(label, key)
        self.theme.setCurrentIndex(max(0, self.theme.findData(settings.get("theme"))))
        pl.addRow("Erscheinungsbild:", self.theme)
        self.hwdec = QCheckBox("Hardware-Videodekodierung verwenden (empfohlen)")
        self.hwdec.setChecked(bool(settings.get("hwdec")))
        pl.addRow(self.hwdec)
        pl.addRow(QLabel("Änderungen am Erscheinungsbild und an der Dekodierung werden nach einem "
                         "Neustart wirksam."))
        tabs.addTab(play, "Wiedergabe")

        # Rippen
        rip = QWidget()
        rl = QFormLayout(rip)
        self.fmt = QComboBox()
        for key, fmt in FORMATS.items():
            self.fmt.addItem(fmt.label, key)
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(settings.get("rip_format"))))
        rl.addRow("Standardformat:", self.fmt)
        self.quality = QComboBox()
        for key, label in QUALITY_LABELS.items():
            self.quality.addItem(label, key)
        self.quality.setCurrentIndex(max(0, self.quality.findData(settings.get("rip_quality"))))
        rl.addRow("Qualität:", self.quality)
        frow = QHBoxLayout()
        self.rip_folder = QLineEdit(settings.get("rip_folder"))
        b = QPushButton("…")
        b.clicked.connect(self._rip_folder)
        frow.addWidget(self.rip_folder, 1)
        frow.addWidget(b)
        rl.addRow("Zielordner:", frow)
        self.template = QLineEdit(settings.get("rip_template"))
        rl.addRow("Dateiname:", self.template)
        rl.addRow(QLabel("Platzhalter: {albumartist} {artist} {album} {title} {track:02d} {year} {genre}"))
        self.mb = QCheckBox("Titelinformationen automatisch bei MusicBrainz suchen")
        self.mb.setChecked(bool(settings.get("musicbrainz_lookup")))
        self.add_lib = QCheckBox("Gerippte Titel zur Mediathek hinzufügen")
        self.add_lib.setChecked(bool(settings.get("rip_add_to_library")))
        self.eject = QCheckBox("CD nach dem Rippen auswerfen")
        self.eject.setChecked(bool(settings.get("rip_eject_when_done")))
        for w in (self.mb, self.add_lib, self.eject):
            rl.addRow(w)
        tabs.addTab(rip, "CD rippen")

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _add_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Ordner zur Mediathek hinzufügen")
        if d and not self.folders.findItems(d, Qt.MatchExactly):
            self.folders.addItem(d)

    def _rip_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Zielordner", self.rip_folder.text())
        if d:
            self.rip_folder.setText(d)

    def folder_list(self) -> list[str]:
        return [self.folders.item(i).text() for i in range(self.folders.count())]

    def apply(self) -> None:
        s = self.settings
        s.set("library_folders", self.folder_list(), save=False)
        s.set("theme", self.theme.currentData(), save=False)
        s.set("hwdec", self.hwdec.isChecked(), save=False)
        s.set("rip_format", self.fmt.currentData(), save=False)
        s.set("rip_quality", self.quality.currentData(), save=False)
        s.set("rip_folder", self.rip_folder.text(), save=False)
        s.set("rip_template", self.template.text(), save=False)
        s.set("musicbrainz_lookup", self.mb.isChecked(), save=False)
        s.set("rip_add_to_library", self.add_lib.isChecked(), save=False)
        s.set("rip_eject_when_done", self.eject.isChecked())
