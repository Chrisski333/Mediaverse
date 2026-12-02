"""Seiten der Mediathek: Titel, Alben, Interpreten, Videos, Zuletzt hinzugefügt, Wiedergabelisten."""

from __future__ import annotations

import hashlib
import random
import shutil
import subprocess
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu, QPushButton, QSplitter,
    QStackedWidget, QVBoxLayout, QWidget,
)

from mediaverse.core.proc import NO_WINDOW
from mediaverse.core.formats import format_duration
from mediaverse.core.library import Album, Library
from mediaverse.core.media import MediaItem
from mediaverse.paths import data_dir
from mediaverse.ui import icons, theme
from mediaverse.ui.widgets import CoverGrid, EmptyState, PageHeader, TrackTable, cover_pixmap
from mediaverse.ui.workers import run_async


class LibraryPage(QWidget):
    """Basisklasse: liefert Wiedergabe-Signale an das Hauptfenster."""

    playRequested = Signal(list, int)
    enqueueRequested = Signal(list, bool)
    addToPlaylistRequested = Signal(list, int)
    addFolderRequested = Signal()

    def __init__(self, library: Library, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.library = library
        self.search = ""

    def connect_table(self, table: TrackTable) -> None:
        table.playRequested.connect(self.playRequested)
        table.enqueueRequested.connect(self.enqueueRequested)
        table.addToPlaylistRequested.connect(self.addToPlaylistRequested)
        table.playlists_provider = self.library.playlists

    def set_search(self, text: str) -> None:
        self.search = text
        self.refresh()

    def refresh(self) -> None:  # pragma: no cover - in Unterklassen
        pass

    def set_playing(self, item: MediaItem | None) -> None:
        for table in self.findChildren(TrackTable):
            table.set_playing(item)

    def _empty_library(self) -> EmptyState:
        e = EmptyState("music", "Deine Mediathek ist leer",
                       "Füge Ordner mit Musik und Videos hinzu – Mediaverse durchsucht sie automatisch.")
        e.add_button("Ordner hinzufügen …", self.addFolderRequested.emit)
        return e


def _shuffled(items: list[MediaItem]) -> list[MediaItem]:
    items = list(items)
    random.shuffle(items)
    return items


# --------------------------------------------------------------------------- Titel

class SongsPage(LibraryPage):
    def __init__(self, library: Library, parent: QWidget | None = None) -> None:
        super().__init__(library, parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.header = PageHeader("Titel")
        self.header.add_button("Abspielen", "play", True, self._play_all)
        self.header.add_button("Zufällig", "shuffle", False, self._shuffle_all)
        lay.addWidget(self.header)
        self.stack = QStackedWidget()
        self.table = TrackTable()
        self.table.removable_label = "Aus der Mediathek entfernen"
        self.table.removeRequested.connect(self._remove)
        self.connect_table(self.table)
        self.stack.addWidget(self.table)
        self.stack.addWidget(self._empty_library())
        lay.addWidget(self.stack, 1)

    def refresh(self) -> None:
        rows = self.library.tracks("audio", self.search)
        self.table.set_rows(rows)
        total = sum(t.duration or 0 for t in rows)
        self.header.subtitle.setText(f"{len(rows)} Titel · {format_duration(total)}")
        self.stack.setCurrentIndex(0 if rows or self.search else 1)

    def _play_all(self) -> None:
        self.playRequested.emit(self.table.items(), 0)

    def _shuffle_all(self) -> None:
        self.playRequested.emit(_shuffled(self.table.items()), 0)

    def _remove(self, rows: list[int]) -> None:
        ids = [self.table.model_.rows[r].id for r in rows]
        self.library.remove(ids)
        self.refresh()


class RecentPage(SongsPage):
    def __init__(self, library: Library, parent: QWidget | None = None) -> None:
        super().__init__(library, parent)
        self.header.title.setText("Zuletzt hinzugefügt")
        self.table.setSortingEnabled(False)

    def refresh(self) -> None:
        rows = self.library.recently_added(100)
        if self.search:
            s = self.search.lower()
            rows = [r for r in rows if s in f"{r.title} {r.artist} {r.album}".lower()]
        self.table.set_rows(rows)
        self.header.subtitle.setText(f"Die {len(rows)} neuesten Titel deiner Mediathek")
        self.stack.setCurrentIndex(0 if rows or self.search else 1)


# --------------------------------------------------------------------------- Album-Detail

class AlbumDetail(QWidget):
    back = Signal()

    def __init__(self, page: LibraryPage) -> None:
        super().__init__()
        self.page = page
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 12, 24, 0)
        back = QPushButton("‹ Zurück")
        back.setFlat(True)
        back.setStyleSheet("QPushButton { border: none; background: transparent; color: %s; }"
                           % theme.current().accent)
        back.clicked.connect(self.back.emit)
        lay.addWidget(back, 0, Qt.AlignLeft)
        top = QHBoxLayout()
        top.setSpacing(24)
        self.cover = QLabel()
        self.cover.setFixedSize(220, 220)
        top.addWidget(self.cover, 0, Qt.AlignTop)
        info = QVBoxLayout()
        info.addStretch(1)
        self.title = QLabel(objectName="PageTitle")
        self.title.setWordWrap(True)
        self.artist = QLabel()
        self.artist.setStyleSheet(f"font-size: 20px; color: {theme.current().accent};")
        self.meta = QLabel(objectName="Dim")
        info.addWidget(self.title)
        info.addWidget(self.artist)
        info.addWidget(self.meta)
        btns = QHBoxLayout()
        play = QPushButton("  Abspielen", objectName="Primary")
        play.setIcon(icons.icon("play", "#ffffff", 16))
        play.clicked.connect(lambda: self.page.playRequested.emit(self.table.items(), 0))
        shuf = QPushButton("  Zufällig")
        shuf.setIcon(icons.icon("shuffle", theme.current().text, 16))
        shuf.clicked.connect(lambda: self.page.playRequested.emit(_shuffled(self.table.items()), 0))
        btns.addWidget(play)
        btns.addWidget(shuf)
        btns.addStretch(1)
        info.addSpacing(10)
        info.addLayout(btns)
        top.addLayout(info, 1)
        lay.addLayout(top)
        lay.addSpacing(12)
        self.table = TrackTable(["track_no", "title", "artist", "duration"])
        page.connect_table(self.table)
        lay.addWidget(self.table, 1)

    def show_album(self, album: Album) -> None:
        tracks = self.page.library.album_tracks(album.name, album.artist)
        self.cover.setPixmap(cover_pixmap(album.cover, 220, "album"))
        self.title.setText(album.name)
        self.artist.setText(album.artist)
        total = sum(t.duration or 0 for t in tracks)
        genre = next((t.genre for t in tracks if t.genre), "")
        bits = [b for b in (genre, str(album.year) if album.year else "") if b]
        self.meta.setText(" · ".join(bits + [f"{len(tracks)} Titel, {format_duration(total)}"]))
        self.table.set_rows(tracks)


class AlbumsPage(LibraryPage):
    def __init__(self, library: Library, parent: QWidget | None = None) -> None:
        super().__init__(library, parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        grid_page = QWidget()
        gl = QVBoxLayout(grid_page)
        gl.setContentsMargins(0, 0, 0, 0)
        self.header = PageHeader("Alben")
        gl.addWidget(self.header)
        self.grid = CoverGrid("album")
        self.grid.activatedPayload.connect(self.open_album)
        self.grid.contextRequested.connect(self._ctx)
        gl.addWidget(self.grid, 1)
        self.detail = AlbumDetail(self)
        self.detail.back.connect(lambda: self.stack.setCurrentIndex(0))
        self.stack.addWidget(grid_page)
        self.stack.addWidget(self.detail)
        self.stack.addWidget(self._empty_library())
        lay.addWidget(self.stack)

    def refresh(self) -> None:
        albums = self.library.albums(search=self.search)
        self.grid.set_items([(a.name, a.artist, a.cover, a) for a in albums])
        self.header.subtitle.setText(f"{len(albums)} Alben")
        if self.stack.currentIndex() != 1:
            self.stack.setCurrentIndex(0 if albums or self.search else 2)

    def open_album(self, album: Album) -> None:
        self.detail.show_album(album)
        self.stack.setCurrentIndex(1)

    def _ctx(self, album: Album, pos) -> None:  # noqa: ANN001
        items = [t.to_media_item() for t in self.library.album_tracks(album.name, album.artist)]
        menu = QMenu(self)
        menu.addAction("Abspielen", lambda: self.playRequested.emit(items, 0))
        menu.addAction("Zufällig abspielen", lambda: self.playRequested.emit(_shuffled(items), 0))
        menu.addAction("Als Nächstes abspielen", lambda: self.enqueueRequested.emit(items, True))
        menu.addAction("Zur Warteschlange hinzufügen", lambda: self.enqueueRequested.emit(items, False))
        menu.exec(pos)


# --------------------------------------------------------------------------- Interpreten

class ArtistsPage(LibraryPage):
    def __init__(self, library: Library, parent: QWidget | None = None) -> None:
        super().__init__(library, parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        split = QSplitter()
        self.list = QListWidget()
        self.list.setIconSize(QSize(22, 22))
        self.list.currentItemChanged.connect(self._select)
        self.list.setMinimumWidth(220)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(PageHeader("Interpreten"))
        ll.addWidget(self.list, 1)
        split.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.header = PageHeader("")
        self.header.add_button("Abspielen", "play", True,
                               lambda: self.playRequested.emit(self.table.items(), 0))
        self.header.add_button("Zufällig", "shuffle", False,
                               lambda: self.playRequested.emit(_shuffled(self.table.items()), 0))
        rl.addWidget(self.header)
        self.albums = CoverGrid("album", cover=130)
        self.albums.setMaximumHeight(215)
        self.albums.setFlow(CoverGrid.LeftToRight)
        self.albums.setWrapping(False)
        self.albums.activatedPayload.connect(self._play_album)
        rl.addWidget(self.albums)
        self.table = TrackTable(["track_no", "title", "album", "duration", "year"])
        self.connect_table(self.table)
        rl.addWidget(self.table, 1)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([260, 800])
        lay.addWidget(split)

    def refresh(self) -> None:
        current = self.list.currentItem().text() if self.list.currentItem() else None
        self.list.blockSignals(True)
        self.list.clear()
        for name, count in self.library.artists(self.search):
            it = QListWidgetItem(icons.icon("artist", theme.current().text_dim), name)
            it.setToolTip(f"{count} Titel")
            self.list.addItem(it)
        self.list.blockSignals(False)
        if self.list.count():
            match = self.list.findItems(current, Qt.MatchExactly) if current else []
            self.list.setCurrentItem(match[0] if match else self.list.item(0))
            self._select(self.list.currentItem())
        else:
            self.header.title.setText("")
            self.header.subtitle.setText("")
            self.table.set_rows([])
            self.albums.set_items([])

    def _select(self, item, _prev=None) -> None:  # noqa: ANN001
        if item is None:
            return
        name = item.text()
        tracks = self.library.artist_tracks(name)
        self.header.title.setText(name)
        albums = self.library.albums(artist=name)
        self.header.subtitle.setText(f"{len(albums)} Alben · {len(tracks)} Titel")
        self.albums.set_items([(a.name, str(a.year or ""), a.cover, a) for a in albums])
        self.albums.setVisible(bool(albums))
        self.table.set_rows(tracks)

    def _play_album(self, album: Album) -> None:
        items = [t.to_media_item() for t in self.library.album_tracks(album.name, album.artist)]
        self.playRequested.emit(items, 0)


# --------------------------------------------------------------------------- Videos

def _thumb_path(video: str) -> Path:
    d = data_dir() / "thumbs"
    d.mkdir(exist_ok=True)
    return d / (hashlib.sha1(video.encode("utf-8")).hexdigest() + ".jpg")


def _make_thumbnail(video: str, duration: float | None) -> str | None:
    target = _thumb_path(video)
    if target.exists():
        return str(target)
    exe = shutil.which("ffmpeg")
    if not exe:
        return None
    pos = min(30.0, (duration or 0) * 0.1)
    try:
        subprocess.run([exe, "-loglevel", "error", "-y", "-ss", f"{pos:.1f}", "-i", video, "-frames:v", "1",
                        "-vf", "scale=384:-2", str(target)], timeout=30, check=True,
                       stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        return str(target) if target.exists() else None
    except (OSError, subprocess.SubprocessError):
        return None


class VideosPage(LibraryPage):
    def __init__(self, library: Library, parent: QWidget | None = None) -> None:
        super().__init__(library, parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.header = PageHeader("Videos")
        lay.addWidget(self.header)
        self.stack = QStackedWidget()
        self.grid = CoverGrid("video", cover=240, aspect=9 / 16)
        self.grid.activatedPayload.connect(lambda t: self.playRequested.emit([t.to_media_item()], 0))
        self.grid.contextRequested.connect(self._ctx)
        self.stack.addWidget(self.grid)
        empty = EmptyState("video", "Keine Videos", "Füge Ordner mit Videos zur Mediathek hinzu.")
        empty.add_button("Ordner hinzufügen …", self.addFolderRequested.emit)
        self.stack.addWidget(empty)
        lay.addWidget(self.stack, 1)
        self._thumbs: dict[int, str | None] = {}

    def refresh(self) -> None:
        videos = self.library.tracks("video", self.search, order="title")
        self._videos = videos
        self._fill()
        self.header.subtitle.setText(f"{len(videos)} Videos")
        self.stack.setCurrentIndex(0 if videos or self.search else 1)
        missing = [v for v in videos if v.id not in self._thumbs]
        if missing:
            for v in missing:
                self._thumbs[v.id] = None

            def work():
                return {v.id: _make_thumbnail(v.path, v.duration) for v in missing}

            run_async(work, self._thumbs_ready)

    def _fill(self) -> None:
        self.grid.set_items([
            (v.title, format_duration(v.duration) if v.duration else "", self._thumbs.get(v.id), v)
            for v in self._videos
        ])

    def _thumbs_ready(self, result: dict) -> None:
        self._thumbs.update(result)
        self._fill()

    def _ctx(self, track, pos) -> None:  # noqa: ANN001
        from mediaverse.ui.widgets import reveal_in_file_manager

        item = track.to_media_item()
        menu = QMenu(self)
        menu.addAction("Abspielen", lambda: self.playRequested.emit([item], 0))
        menu.addAction("Zur Warteschlange hinzufügen", lambda: self.enqueueRequested.emit([item], False))
        menu.addAction("Im Dateimanager anzeigen", lambda: reveal_in_file_manager(track.path))
        menu.exec(pos)


# --------------------------------------------------------------------------- Wiedergabeliste

class PlaylistPage(LibraryPage):
    renameRequested = Signal(int)
    deleteRequested = Signal(int)
    exportRequested = Signal(int)

    def __init__(self, library: Library, parent: QWidget | None = None) -> None:
        super().__init__(library, parent)
        self.playlist_id: int | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.header = PageHeader("Wiedergabeliste")
        self.header.add_button("Abspielen", "play", True, lambda: self.playRequested.emit(self.table.items(), 0))
        self.header.add_button("Zufällig", "shuffle", False,
                               lambda: self.playRequested.emit(_shuffled(self.table.items()), 0))
        more = self.header.add_button("…")
        menu = QMenu(more)
        menu.addAction("Umbenennen …", lambda: self.renameRequested.emit(self.playlist_id))
        menu.addAction("Als M3U exportieren …", lambda: self.exportRequested.emit(self.playlist_id))
        menu.addSeparator()
        menu.addAction("Löschen", lambda: self.deleteRequested.emit(self.playlist_id))
        more.setMenu(menu)
        lay.addWidget(self.header)
        self.table = TrackTable(["title", "artist", "album", "duration"], sortable=False)
        self.table.removable_label = "Aus Wiedergabeliste entfernen"
        self.table.removeRequested.connect(self._remove)
        self.connect_table(self.table)
        lay.addWidget(self.table, 1)

    def show_playlist(self, playlist_id: int) -> None:
        self.playlist_id = playlist_id
        self.refresh()

    def refresh(self) -> None:
        if self.playlist_id is None:
            return
        name = next((n for pid, n, _c in self.library.playlists() if pid == self.playlist_id), "")
        tracks = self.library.playlist_tracks(self.playlist_id)
        self.header.title.setText(name)
        total = sum(t.duration or 0 for t in tracks)
        self.header.subtitle.setText(f"{len(tracks)} Titel · {format_duration(total)}")
        self.table.set_rows(tracks)

    def _remove(self, rows: list[int]) -> None:
        if self.playlist_id is not None:
            self.library.remove_from_playlist(self.playlist_id, rows)
            self.refresh()
