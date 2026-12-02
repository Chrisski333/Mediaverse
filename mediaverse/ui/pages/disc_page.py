"""Optische Medien: DVD- und Blu-ray-Wiedergabe, Audio-CD abspielen und rippen."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QSpinBox,
    QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from mediaverse.core import discs
from mediaverse.core.cd import CdInfo, apply_release, download_cover, lookup_musicbrainz, read_toc
from mediaverse.core.discs import Drive
from mediaverse.core.formats import format_duration
from mediaverse.core.media import MediaItem
from mediaverse.core.ripper import FORMATS, QUALITY_LABELS, RipCancelled, build_target, rip_track
from mediaverse.paths import cover_cache_dir
from mediaverse.ui import icons, theme
from mediaverse.ui.widgets import EmptyState, PageHeader, cover_pixmap
from mediaverse.ui.workers import run_async


class DiscPage(QWidget):
    playRequested = Signal(list, int)
    ripFinished = Signal(list)          # neu erzeugte Dateien
    statusMessage = Signal(str)
    drivesChanged = Signal(list)

    def __init__(self, settings, library, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.library = library
        self.drives: list[Drive] = []
        self.drive: Drive | None = None
        self.cd: CdInfo | None = None
        self.cover_file: Path | None = None
        self._cancel: threading.Event | None = None
        self._ripping = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.header = PageHeader("Disc", "CDs, DVDs und Blu-rays abspielen und CDs rippen")
        self.drive_combo = QComboBox()
        self.drive_combo.setMinimumWidth(320)
        self.drive_combo.currentIndexChanged.connect(self._drive_selected)
        self.header.actions.addWidget(self.drive_combo)
        self.header.add_button("Aktualisieren", "refresh", False, self.refresh_drives)
        self.header.add_button("Auswerfen", "eject", False, self._eject)
        lay.addWidget(self.header)

        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)

        # 0: kein Medium
        self.empty = EmptyState("disc", "Keine Disc eingelegt",
                                "Lege eine Audio-CD, DVD oder Blu-ray ein. Du kannst auch einen "
                                "DVD-/Blu-ray-Ordner oder ein ISO-Abbild öffnen.")
        self.empty.add_button("Ordner oder ISO öffnen …", self.open_folder_or_iso, primary=False)
        self.stack.addWidget(self.empty)

        # 1: Video-Disc
        self.video_panel = QWidget()
        vl = QVBoxLayout(self.video_panel)
        vl.setContentsMargins(24, 24, 24, 24)
        row = QHBoxLayout()
        self.video_icon = QLabel()
        self.video_icon.setPixmap(cover_pixmap(None, 200, "disc"))
        row.addWidget(self.video_icon)
        col = QVBoxLayout()
        col.addStretch(1)
        self.video_type = QLabel(objectName="Dim")
        self.video_label = QLabel(objectName="PageTitle")
        col.addWidget(self.video_type)
        col.addWidget(self.video_label)
        tl = QHBoxLayout()
        tl.addWidget(QLabel("Titel:"))
        self.title_spin = QSpinBox()
        self.title_spin.setRange(0, 999)
        self.title_spin.setSpecialValueText("Hauptfilm (automatisch)")
        self.title_spin.setMinimumWidth(200)
        tl.addWidget(self.title_spin)
        tl.addStretch(1)
        col.addLayout(tl)
        btns = QHBoxLayout()
        play = QPushButton("  Abspielen", objectName="Primary")
        play.setIcon(icons.icon("play", "#ffffff", 16))
        play.clicked.connect(self._play_video_disc)
        btns.addWidget(play)
        btns.addStretch(1)
        col.addLayout(btns)
        hint = QLabel("Titel, Kapitel, Tonspuren und Untertitel wählst du während der Wiedergabe "
                      "in der Leiste über dem Video.\nKopiergeschützte Discs benötigen libdvdcss "
                      "(DVD) bzw. libaacs mit Schlüsseldatei (Blu-ray).", objectName="Dim")
        hint.setWordWrap(True)
        col.addWidget(hint)
        col.addStretch(1)
        row.addLayout(col, 1)
        vl.addLayout(row)
        vl.addStretch(1)
        self.stack.addWidget(self.video_panel)

        # 2: Audio-CD
        self.stack.addWidget(self._build_cd_panel())

        # 3: Laden
        loading = QLabel("Disc wird gelesen …", objectName="SectionTitle")
        loading.setAlignment(Qt.AlignCenter)
        self.stack.addWidget(loading)

        self._poll = QTimer(self, interval=4000)
        self._poll.timeout.connect(self._poll_drives)

    # ------------------------------------------------------------------ Aufbau CD-Bereich

    def _build_cd_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(24, 8, 24, 16)
        top = QHBoxLayout()
        self.cd_cover = QLabel()
        self.cd_cover.setFixedSize(160, 160)
        top.addWidget(self.cd_cover, 0, Qt.AlignTop)
        form = QGridLayout()
        self.album_edit = QLineEdit()
        self.artist_edit = QLineEdit()
        self.year_edit = QLineEdit()
        self.year_edit.setMaximumWidth(80)
        self.genre_edit = QLineEdit()
        form.addWidget(QLabel("Album"), 0, 0)
        form.addWidget(self.album_edit, 0, 1, 1, 3)
        form.addWidget(QLabel("Interpret"), 1, 0)
        form.addWidget(self.artist_edit, 1, 1, 1, 3)
        form.addWidget(QLabel("Jahr"), 2, 0)
        form.addWidget(self.year_edit, 2, 1)
        form.addWidget(QLabel("Genre"), 2, 2)
        form.addWidget(self.genre_edit, 2, 3)
        btns = QHBoxLayout()
        play = QPushButton("  CD abspielen", objectName="Primary")
        play.setIcon(icons.icon("play", "#ffffff", 16))
        play.clicked.connect(lambda: self._play_cd(0))
        self.mb_button = QPushButton("Titelinfos suchen (MusicBrainz)")
        self.mb_button.clicked.connect(self._lookup)
        self.release_combo = QComboBox()
        self.release_combo.setVisible(False)
        self.release_combo.currentIndexChanged.connect(self._release_chosen)
        btns.addWidget(play)
        btns.addWidget(self.mb_button)
        btns.addWidget(self.release_combo)
        btns.addStretch(1)
        form.addLayout(btns, 3, 0, 1, 4)
        top.addLayout(form, 1)
        lay.addLayout(top)

        self.track_table = QTableWidget(0, 4)
        self.track_table.setHorizontalHeaderLabels(["#", "Titel", "Interpret", "Dauer"])
        self.track_table.verticalHeader().hide()
        self.track_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.track_table.setAlternatingRowColors(True)
        self.track_table.setShowGrid(False)
        hh = self.track_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.Interactive)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.track_table.setColumnWidth(2, 220)
        self.track_table.cellDoubleClicked.connect(lambda r, c: c == 0 and self._play_cd(r))
        lay.addWidget(self.track_table, 1)

        rip = QGroupBox("CD rippen")
        rl = QFormLayout(rip)
        frow = QHBoxLayout()
        self.format_combo = QComboBox()
        for key, fmt in FORMATS.items():
            self.format_combo.addItem(fmt.label, key)
        self.format_combo.setCurrentIndex(max(0, self.format_combo.findData(self.settings.get("rip_format"))))
        self.quality_combo = QComboBox()
        for key, label in QUALITY_LABELS.items():
            self.quality_combo.addItem(label, key)
        self.quality_combo.setCurrentIndex(max(0, self.quality_combo.findData(self.settings.get("rip_quality"))))
        self.format_combo.currentIndexChanged.connect(self._format_changed)
        frow.addWidget(self.format_combo)
        frow.addWidget(QLabel("Qualität:"))
        frow.addWidget(self.quality_combo)
        frow.addStretch(1)
        rl.addRow("Format:", frow)
        drow = QHBoxLayout()
        self.folder_edit = QLineEdit(self.settings.get("rip_folder"))
        browse = QPushButton("Durchsuchen …")
        browse.clicked.connect(self._choose_folder)
        drow.addWidget(self.folder_edit, 1)
        drow.addWidget(browse)
        rl.addRow("Zielordner:", drow)
        self.template_edit = QLineEdit(self.settings.get("rip_template"))
        self.template_edit.setToolTip("Platzhalter: {albumartist} {artist} {album} {title} {track:02d} {year} {genre}")
        rl.addRow("Dateiname:", self.template_edit)
        prow = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.rip_status = QLabel(objectName="Dim")
        self.rip_button = QPushButton("  Ausgewählte Titel rippen", objectName="Primary")
        self.rip_button.setIcon(icons.icon("rip", "#ffffff", 16))
        self.rip_button.clicked.connect(self._rip_clicked)
        prow.addWidget(self.progress, 1)
        prow.addWidget(self.rip_button)
        rl.addRow(prow)
        rl.addRow(self.rip_status)
        lay.addWidget(rip)
        self._format_changed()
        return w

    # ------------------------------------------------------------------ Laufwerke

    def showEvent(self, event) -> None:  # noqa: ANN001
        super().showEvent(event)
        if not self.drives:
            self.refresh_drives()
        self._poll.start()

    def hideEvent(self, event) -> None:  # noqa: ANN001
        super().hideEvent(event)
        self._poll.stop()

    def refresh_drives(self) -> None:
        run_async(discs.list_drives, self._drives_loaded)

    def _poll_drives(self) -> None:
        if not self._ripping:
            run_async(discs.list_drives, lambda d: self._drives_loaded(d, only_if_changed=True))

    def _drives_loaded(self, drives: list[Drive], only_if_changed: bool = False) -> None:
        sig = [(d.device, d.disc_type, d.label) for d in drives]
        if only_if_changed and sig == [(d.device, d.disc_type, d.label) for d in self.drives]:
            return
        previous = self.drive.device if self.drive else None
        self.drives = drives
        self.drivesChanged.emit(drives)
        self.drive_combo.blockSignals(True)
        self.drive_combo.clear()
        for d in drives:
            label = f"{d.name} – {d.type_label}"
            if d.label:
                label += f" ({d.label})"
            self.drive_combo.addItem(icons.icon("disc", theme.current().text_dim), label)
        if not drives:
            self.drive_combo.addItem("Kein optisches Laufwerk gefunden")
        idx = next((i for i, d in enumerate(drives) if d.device == previous), 0)
        self.drive_combo.setCurrentIndex(idx)
        self.drive_combo.blockSignals(False)
        self._drive_selected(idx)

    def select_device(self, device: str) -> None:
        for i, d in enumerate(self.drives):
            if d.device == device:
                self.drive_combo.setCurrentIndex(i)

    def _drive_selected(self, idx: int) -> None:
        if self._ripping:
            return
        self.drive = self.drives[idx] if 0 <= idx < len(self.drives) else None
        self.show_drive(self.drive)

    def show_drive(self, drive: Drive | None) -> None:
        self.drive = drive
        if drive is None or drive.disc_type in (discs.EMPTY, discs.DATA, discs.UNKNOWN):
            self.stack.setCurrentIndex(0)
            self.cd = None
            return
        if drive.disc_type in (discs.DVD, discs.BLURAY):
            self.video_type.setText(drive.type_label)
            self.video_label.setText(drive.label or drive.name)
            self.stack.setCurrentIndex(1)
            return
        if drive.disc_type == discs.AUDIO_CD:
            self.stack.setCurrentIndex(3)
            run_async(lambda: read_toc(drive), self._toc_loaded, self._toc_failed)

    def _toc_loaded(self, info: CdInfo) -> None:
        self.cd = info
        self.cover_file = None
        self.release_combo.setVisible(False)
        self._fill_cd()
        self.stack.setCurrentIndex(2)
        if self.settings.get("musicbrainz_lookup"):
            self._lookup()

    def _toc_failed(self, message: str) -> None:
        self.stack.setCurrentIndex(0)
        self.statusMessage.emit(message)

    def _eject(self) -> None:
        if self.drive and not self._ripping:
            run_async(lambda: discs.eject(self.drive), lambda _ok: self.refresh_drives())

    def open_folder_or_iso(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "ISO-Abbild öffnen", str(Path.home()),
                                              "Disc-Abbilder (*.iso);;Alle Dateien (*)")
        if not path:
            path = QFileDialog.getExistingDirectory(self, "DVD- oder Blu-ray-Ordner öffnen", str(Path.home()))
        if not path:
            return
        drive = discs.drive_from_folder(path)
        if drive is None:
            QMessageBox.warning(self, "Keine Video-Disc",
                                "Der gewählte Ordner enthält weder VIDEO_TS (DVD) noch BDMV (Blu-ray).")
            return
        self.show_drive(drive)

    # ------------------------------------------------------------------ Video-Disc

    def _play_video_disc(self) -> None:
        if not self.drive:
            return
        title = self.title_spin.value()
        url, opts = self.drive.mpv_url(title - 1 if title > 0 else None)
        kind = "bluray" if self.drive.disc_type == discs.BLURAY else "dvd"
        item = MediaItem(url, title=self.drive.label or self.drive.type_label, kind=kind,
                         album=self.drive.type_label, options=opts)
        self.playRequested.emit([item], 0)

    # ------------------------------------------------------------------ Audio-CD

    def _fill_cd(self) -> None:
        info = self.cd
        if info is None:
            return
        self.album_edit.setText(info.album)
        self.artist_edit.setText(info.artist)
        self.year_edit.setText(str(info.year or ""))
        self.genre_edit.setText(info.genre)
        self.cd_cover.setPixmap(cover_pixmap(str(self.cover_file) if self.cover_file else None, 160, "disc"))
        self.track_table.setRowCount(len(info.tracks))
        for row, t in enumerate(info.tracks):
            num = QTableWidgetItem(str(t.number))
            num.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            num.setCheckState(Qt.Checked)
            self.track_table.setItem(row, 0, num)
            self.track_table.setItem(row, 1, QTableWidgetItem(t.title))
            self.track_table.setItem(row, 2, QTableWidgetItem(t.artist or info.artist))
            dur = QTableWidgetItem(format_duration(t.duration))
            dur.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            dur.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.track_table.setItem(row, 3, dur)
        self.header.subtitle.setText(
            f"Audio-CD · {len(info.tracks)} Titel · {format_duration(info.total_duration)} · Disc-ID {info.disc_id}")

    def _collect_edits(self) -> None:
        info = self.cd
        if info is None:
            return
        info.album = self.album_edit.text().strip()
        info.artist = self.artist_edit.text().strip()
        y = self.year_edit.text().strip()
        info.year = int(y) if y.isdigit() else None
        info.genre = self.genre_edit.text().strip()
        for row, t in enumerate(info.tracks):
            t.title = (self.track_table.item(row, 1).text() or f"Titel {t.number}").strip()
            t.artist = (self.track_table.item(row, 2).text() or info.artist).strip()

    def _lookup(self) -> None:
        if self.cd is None:
            return
        self.mb_button.setEnabled(False)
        self.mb_button.setText("Suche …")
        info = self.cd

        def work():
            found = lookup_musicbrainz(info)
            cover = None
            if found and info.cover_url:
                cover = download_cover(info.cover_url, cover_cache_dir() / f"cd-{info.mb_release_id}.jpg")
            return found, cover

        run_async(work, self._lookup_done, self._lookup_failed)

    def _lookup_done(self, result) -> None:  # noqa: ANN001
        found, cover = result
        self.mb_button.setEnabled(True)
        self.mb_button.setText("Titelinfos suchen (MusicBrainz)")
        if not found:
            self.statusMessage.emit("Diese CD ist bei MusicBrainz nicht bekannt – Titel können manuell eingetragen werden.")
            return
        self.cover_file = cover
        self._fill_cd()
        releases = self.cd.extra_releases if self.cd else []
        self.release_combo.blockSignals(True)
        self.release_combo.clear()
        for r in releases:
            label = r.get("title", "")
            extra = " · ".join(x for x in (r.get("country"), (r.get("date") or "")[:4]) if x)
            self.release_combo.addItem(f"{label} ({extra})" if extra else label)
        self.release_combo.setVisible(len(releases) > 1)
        self.release_combo.blockSignals(False)
        self.statusMessage.emit(f"Titelinformationen gefunden: {self.cd.artist} – {self.cd.album}")

    def _lookup_failed(self, message: str) -> None:
        self.mb_button.setEnabled(True)
        self.mb_button.setText("Titelinfos suchen (MusicBrainz)")
        self.statusMessage.emit(f"MusicBrainz-Abfrage fehlgeschlagen: {message}")

    def _release_chosen(self, idx: int) -> None:
        if self.cd and 0 <= idx < len(self.cd.extra_releases):
            apply_release(self.cd, self.cd.extra_releases[idx])
            self._fill_cd()

    def cd_items(self) -> list[MediaItem]:
        self._collect_edits()
        info, drive = self.cd, self.drive
        if info is None or drive is None:
            return []
        items = []
        first = info.tracks[0].offset
        cover = str(self.cover_file) if self.cover_file else None
        for t in info.tracks:
            if t.source_file:   # macOS
                items.append(MediaItem(t.source_file, t.title, t.artist or info.artist, info.album,
                                       t.duration, cover, "cd"))
            else:
                start = (t.offset - first) / 75.0
                items.append(MediaItem("cdda://", t.title, t.artist or info.artist, info.album, t.duration,
                                       cover, "cd", options={"cdrom-device": drive.device,
                                                             "start": f"{start:.3f}",
                                                             "end": f"{start + t.duration:.3f}"}))
        return items

    def _play_cd(self, row: int) -> None:
        items = self.cd_items()
        if items:
            self.playRequested.emit(items, row)

    # ------------------------------------------------------------------ Rippen

    def _format_changed(self) -> None:
        fmt = FORMATS[self.format_combo.currentData()]
        self.quality_combo.setEnabled(not fmt.lossless)

    def _choose_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Zielordner wählen", self.folder_edit.text())
        if d:
            self.folder_edit.setText(d)

    def _rip_clicked(self) -> None:
        if self._ripping:
            if self._cancel:
                self._cancel.set()
            self.rip_button.setEnabled(False)
            return
        if self.cd is None or self.drive is None:
            return
        self._collect_edits()
        rows = [r for r in range(self.track_table.rowCount())
                if self.track_table.item(r, 0).checkState() == Qt.Checked]
        if not rows:
            self.statusMessage.emit("Keine Titel ausgewählt.")
            return
        fmt_key = self.format_combo.currentData()
        quality = self.quality_combo.currentData()
        folder = Path(self.folder_edit.text() or self.settings.get("rip_folder")).expanduser()
        template = self.template_edit.text() or self.settings.get("rip_template")
        self.settings.set("rip_format", fmt_key, save=False)
        self.settings.set("rip_quality", quality, save=False)
        self.settings.set("rip_folder", str(folder), save=False)
        self.settings.set("rip_template", template)

        info, device = self.cd, self.drive.device
        tracks = [info.tracks[r] for r in rows]
        cover = self.cover_file.read_bytes() if self.cover_file and self.cover_file.exists() else None
        cancel = threading.Event()
        self._cancel = cancel
        self._ripping = True
        self.rip_button.setText("  Abbrechen")
        self.progress.setValue(0)
        add_to_library = bool(self.settings.get("rip_add_to_library"))
        library = self.library

        def work(report):
            written = []
            for i, track in enumerate(tracks):
                target = build_target(folder, template, info, track, FORMATS[fmt_key].ext)
                report((i, len(tracks), 0.0, f"Titel {track.number}: {track.title}"))
                try:
                    rip_track(info, track, device, target, fmt_key, quality, cover,
                              progress=lambda f, i=i: report((i, len(tracks), f, None)), cancel=cancel)
                except RipCancelled:
                    break
                written.append(str(target))
            if add_to_library and written:
                library.add_files(written)
            return written, cancel.is_set()

        run_async(work, self._rip_done, self._rip_failed, self._rip_progress)

    def _rip_progress(self, data) -> None:  # noqa: ANN001
        i, n, frac, message = data
        self.progress.setValue(int(((i + frac) / max(1, n)) * 1000))
        if message:
            self.rip_status.setText(f"Rippe {i + 1}/{n} – {message}")

    def _rip_finished_ui(self) -> None:
        self._ripping = False
        self._cancel = None
        self.rip_button.setEnabled(True)
        self.rip_button.setText("  Ausgewählte Titel rippen")

    def _rip_done(self, result) -> None:  # noqa: ANN001
        written, cancelled = result
        self._rip_finished_ui()
        self.progress.setValue(1000 if not cancelled else self.progress.value())
        if cancelled:
            self.rip_status.setText(f"Abgebrochen – {len(written)} Titel gespeichert.")
        else:
            self.rip_status.setText(f"Fertig – {len(written)} Titel gespeichert in {self.folder_edit.text()}")
            if self.settings.get("rip_eject_when_done") and self.drive:
                discs.eject(self.drive)
        self.ripFinished.emit(written)

    def _rip_failed(self, message: str) -> None:
        self._rip_finished_ui()
        self.rip_status.setText(f"Fehler beim Rippen: {message}")
        QMessageBox.critical(self, "Rippen fehlgeschlagen", message)
