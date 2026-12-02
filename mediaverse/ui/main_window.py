"""Hauptfenster: Seitenleiste (Mediathek, Geräte, Internet, Wiedergabelisten), Inhalt und Player-Leiste."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QProgressBar, QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from mediaverse import APP_NAME, __version__
from mediaverse.core import discs
from mediaverse.core.formats import (
    PLAYLIST_EXTENSIONS, file_dialog_filter, is_stream_url, media_kind,
)
from mediaverse.core.library import Library
from mediaverse.core.media import MediaItem
from mediaverse.core.playlist_files import load_playlist_file
from mediaverse.player import Player
from mediaverse.ui import icons, theme
from mediaverse.ui.pages.disc_page import DiscPage
from mediaverse.ui.pages.library_pages import (
    AlbumsPage, ArtistsPage, LibraryPage, PlaylistPage, RecentPage, SongsPage, VideosPage,
)
from mediaverse.ui.pages.now_playing import NowPlayingPage
from mediaverse.ui.pages.streams_page import RadioPage, TvPage
from mediaverse.ui.player_bar import PlayerBar
from mediaverse.ui.settings_dialog import SettingsDialog
from mediaverse.ui.workers import run_async

ROLE_PAGE = Qt.UserRole
ROLE_DATA = Qt.UserRole + 1


class MainWindow(QMainWindow):
    def __init__(self, settings, library: Library) -> None:
        super().__init__()
        self.settings = settings
        self.library = library
        self.player = Player(settings, self)
        self._scanning = False
        self._fullscreen = False
        self.setWindowTitle(APP_NAME)
        self.resize(1280, 800)
        self.setMinimumSize(900, 600)
        self.setAcceptDrops(True)

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        body = QHBoxLayout()
        body.setSpacing(0)
        root.addLayout(body, 1)

        # Seitenleiste
        self.sidebar = QWidget(objectName="Sidebar")
        self.sidebar.setAttribute(Qt.WA_StyledBackground, True)
        self.sidebar.setFixedWidth(232)
        sl = QVBoxLayout(self.sidebar)
        sl.setContentsMargins(10, 14, 10, 10)
        self.search = QLineEdit(objectName="SidebarSearch")
        self.search.setPlaceholderText("Suchen")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("search", theme.current().text_dim, 16), QLineEdit.LeadingPosition)
        self._search_timer = QTimer(self, singleShot=True, interval=250)
        self._search_timer.timeout.connect(self._apply_search)
        self.search.textChanged.connect(self._search_timer.start)
        sl.addWidget(self.search)
        self.nav = QTreeWidget()
        self.nav.setHeaderHidden(True)
        self.nav.setIndentation(0)
        self.nav.setIconSize(QSize(18, 18))
        self.nav.setRootIsDecorated(False)
        self.nav.setFocusPolicy(Qt.NoFocus)
        self.nav.setContextMenuPolicy(Qt.CustomContextMenu)
        self.nav.customContextMenuRequested.connect(self._nav_menu)
        self.nav.currentItemChanged.connect(self._nav_changed)
        sl.addWidget(self.nav, 1)
        self.scan_label = QLabel("", objectName="Dim")
        self.scan_label.setWordWrap(True)
        self.scan_bar = QProgressBar()
        self.scan_bar.setTextVisible(False)
        self.scan_bar.setFixedHeight(6)
        self.scan_label.hide()
        self.scan_bar.hide()
        sl.addWidget(self.scan_label)
        sl.addWidget(self.scan_bar)
        body.addWidget(self.sidebar)

        # Seiten
        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)
        self.now_playing = NowPlayingPage(self.player)
        self.recent = RecentPage(library)
        self.songs = SongsPage(library)
        self.albums = AlbumsPage(library)
        self.artists = ArtistsPage(library)
        self.videos = VideosPage(library)
        self.playlist_page = PlaylistPage(library)
        self.disc = DiscPage(settings, library)
        self.radio = RadioPage(settings)
        self.tv = TvPage(settings)
        self.library_pages: list[LibraryPage] = [self.recent, self.songs, self.albums, self.artists,
                                                 self.videos, self.playlist_page]
        for page in (self.now_playing, *self.library_pages, self.disc, self.radio, self.tv):
            self.pages.addWidget(page)
        for page in self.library_pages:
            page.playRequested.connect(self.play)
            page.enqueueRequested.connect(self.player.enqueue)
            page.addToPlaylistRequested.connect(self.add_to_playlist)
            page.addFolderRequested.connect(self.add_library_folder)
        self.playlist_page.renameRequested.connect(self.rename_playlist)
        self.playlist_page.deleteRequested.connect(self.delete_playlist)
        self.playlist_page.exportRequested.connect(self.export_playlist)
        for page in (self.disc, self.radio, self.tv):
            page.playRequested.connect(self.play)
            page.statusMessage.connect(self.show_message)
        self.disc.ripFinished.connect(lambda _files: self.refresh_library())
        self.disc.drivesChanged.connect(self._update_drive_nav)
        self.now_playing.fullscreenRequested.connect(self.toggle_fullscreen)

        # Player-Leiste
        self.bar = PlayerBar(self.player)
        self.bar.nowPlayingClicked.connect(lambda: self.show_page(self.now_playing))
        self.bar.fullscreenClicked.connect(self.toggle_fullscreen)
        root.addWidget(self.bar)
        self.setCentralWidget(central)

        self.player.currentChanged.connect(self._on_current)
        self._dirty: set[QWidget] = set()
        self.pages.currentChanged.connect(self._refresh_on_show)
        self.player.error.connect(self.show_message)

        self._build_nav()
        self._build_menu()
        self._build_shortcuts()
        self._hide_timer = QTimer(self, singleShot=True, interval=2500)
        self._hide_timer.timeout.connect(self._hide_fs_controls)
        self.now_playing.video.mouseMoved.connect(self._fs_mouse)

        geom = settings.get("window_geometry")
        if geom:
            self.restoreGeometry(QByteArray.fromBase64(geom.encode()))

        if not self.player.available:
            QTimer.singleShot(300, lambda: QMessageBox.warning(
                self, "libmpv fehlt", "Die Wiedergabe-Engine konnte nicht geladen werden.\n\n"
                + self.player.unavailable_reason))
        self.refresh_library()
        # Mediathek beim Start im Hintergrund aktualisieren
        QTimer.singleShot(800, self.rescan)

    # ------------------------------------------------------------------ Navigation

    def _section(self, title: str) -> QTreeWidgetItem:
        it = QTreeWidgetItem([title.upper()])
        it.setFlags(Qt.ItemIsEnabled)
        f = it.font(0)
        f.setPointSizeF(f.pointSizeF() * 0.8)
        f.setBold(True)
        it.setFont(0, f)
        it.setForeground(0, self.palette().placeholderText())
        self.nav.addTopLevelItem(it)
        return it

    def _entry(self, parent: QTreeWidgetItem, text: str, icon_name: str, page: QWidget,
               data=None) -> QTreeWidgetItem:  # noqa: ANN001
        it = QTreeWidgetItem([text])
        it.setIcon(0, icons.icon(icon_name, theme.current().accent, 18))
        it.setData(0, ROLE_PAGE, self.pages.indexOf(page))
        it.setData(0, ROLE_DATA, data)
        self.nav.addTopLevelItem(it)
        return it

    def _build_nav(self) -> None:
        self.nav.clear()
        sec = self._section("Wiedergabe")
        self.nav_now = self._entry(sec, "Aktuelle Wiedergabe", "play", self.now_playing)
        sec = self._section("Mediathek")
        self.nav_recent = self._entry(sec, "Zuletzt hinzugefügt", "clock", self.recent)
        self.nav_songs = self._entry(sec, "Titel", "music", self.songs)
        self._entry(sec, "Alben", "album", self.albums)
        self._entry(sec, "Interpreten", "artist", self.artists)
        self._entry(sec, "Videos", "video", self.videos)
        sec = self._section("Geräte")
        self.nav_disc = self._entry(sec, "Disc-Laufwerk", "disc", self.disc)
        sec = self._section("Internet")
        self._entry(sec, "Radio", "radio", self.radio)
        self._entry(sec, "Fernsehen", "tv", self.tv)
        self._section("Wiedergabelisten")
        self._playlist_items: list[QTreeWidgetItem] = []
        self._fill_playlists()
        self.nav.setCurrentItem(self.nav_songs)

    def _fill_playlists(self) -> None:
        for it in self._playlist_items:
            idx = self.nav.indexOfTopLevelItem(it)
            if idx >= 0:
                self.nav.takeTopLevelItem(idx)
        self._playlist_items = []
        for pid, name, _n in self.library.playlists():
            self._playlist_items.append(self._entry(None, name, "playlist", self.playlist_page, pid))
        new = QTreeWidgetItem(["Neue Wiedergabeliste …"])
        new.setIcon(0, icons.icon("add", theme.current().text_dim, 18))
        new.setData(0, ROLE_DATA, "new-playlist")
        new.setForeground(0, self.palette().placeholderText())
        self.nav.addTopLevelItem(new)
        self._playlist_items.append(new)

    def _update_drive_nav(self, drives: list) -> None:
        loaded = [d for d in drives if d.disc_type not in (discs.EMPTY, discs.UNKNOWN)]
        if loaded:
            d = loaded[0]
            self.nav_disc.setText(0, d.label or d.type_label)
        else:
            self.nav_disc.setText(0, "Disc-Laufwerk")

    def _nav_changed(self, item: QTreeWidgetItem | None, _prev=None) -> None:  # noqa: ANN001
        if item is None:
            return
        data = item.data(0, ROLE_DATA)
        if data == "new-playlist":
            self.nav.blockSignals(True)
            self.nav.setCurrentItem(_prev)
            self.nav.blockSignals(False)
            self.new_playlist()
            return
        page_idx = item.data(0, ROLE_PAGE)
        if page_idx is None:
            return
        page = self.pages.widget(page_idx)
        if page is self.playlist_page and data is not None:
            self.playlist_page.show_playlist(int(data))
        self.pages.setCurrentIndex(page_idx)
        if isinstance(page, LibraryPage) and page is not self.playlist_page:
            page.set_search(self.search.text().strip())

    def show_page(self, page: QWidget) -> None:
        for i in range(self.nav.topLevelItemCount()):
            it = self.nav.topLevelItem(i)
            if it.data(0, ROLE_PAGE) == self.pages.indexOf(page) and page is not self.playlist_page:
                self.nav.setCurrentItem(it)
                return
        self.pages.setCurrentWidget(page)

    def _nav_menu(self, pos) -> None:  # noqa: ANN001
        from PySide6.QtWidgets import QMenu

        item = self.nav.itemAt(pos)
        if item is None:
            return
        data = item.data(0, ROLE_DATA)
        if isinstance(data, int) and item.data(0, ROLE_PAGE) == self.pages.indexOf(self.playlist_page):
            menu = QMenu(self)
            menu.addAction("Abspielen", lambda: self.play(
                [t.to_media_item() for t in self.library.playlist_tracks(data)], 0))
            menu.addAction("Umbenennen …", lambda: self.rename_playlist(data))
            menu.addAction("Als M3U exportieren …", lambda: self.export_playlist(data))
            menu.addAction("Löschen", lambda: self.delete_playlist(data))
            menu.exec(self.nav.viewport().mapToGlobal(pos))

    def _apply_search(self) -> None:
        text = self.search.text().strip()
        page = self.pages.currentWidget()
        if not isinstance(page, LibraryPage) or page is self.playlist_page:
            if not text:
                return
            self.nav.setCurrentItem(self.nav_songs)
            page = self.songs
        page.set_search(text)

    # ------------------------------------------------------------------ Menüs & Tastenkürzel

    def _build_menu(self) -> None:
        mb = self.menuBar()
        m = mb.addMenu("&Datei")
        self._action(m, "Dateien öffnen …", self.open_files, QKeySequence.Open)
        self._action(m, "Ordner abspielen …", self.open_folder)
        self._action(m, "Adresse (URL) öffnen …", self.open_url, "Ctrl+U")
        self._action(m, "DVD/Blu-ray-Ordner oder ISO öffnen …", self._open_disc_folder)
        m.addSeparator()
        self._action(m, "Ordner zur Mediathek hinzufügen …", self.add_library_folder)
        self._action(m, "Mediathek aktualisieren", self.rescan, "F5")
        self._action(m, "Neue Wiedergabeliste …", self.new_playlist, "Ctrl+N")
        m.addSeparator()
        self._action(m, "Einstellungen …", self.open_settings, QKeySequence.Preferences)
        m.addSeparator()
        self._action(m, "Beenden", self.close, QKeySequence.Quit)

        m = mb.addMenu("&Wiedergabe")
        self._action(m, "Wiedergabe/Pause", self.player.play_pause)
        self._action(m, "Stopp", self.player.stop, "Ctrl+.")
        self._action(m, "Nächster Titel", self.player.next, "Ctrl+Right")
        self._action(m, "Vorheriger Titel", self.player.previous, "Ctrl+Left")
        m.addSeparator()
        self._action(m, "10 s vorspulen", lambda: self.player.seek_relative(10), "Right")
        self._action(m, "10 s zurückspulen", lambda: self.player.seek_relative(-10), "Left")
        self._action(m, "Lauter", lambda: self.player.set_volume(self.bar.volume.value() + 5), "Ctrl+Up")
        self._action(m, "Leiser", lambda: self.player.set_volume(self.bar.volume.value() - 5), "Ctrl+Down")
        self._action(m, "Stumm", self.player.toggle_mute, "M")
        m.addSeparator()
        self._action(m, "Zufallswiedergabe", lambda: self.bar.shuffle.toggle(), "Ctrl+S")
        self._action(m, "Wiederholen umschalten", self.player.cycle_repeat, "Ctrl+R")

        m = mb.addMenu("&Ansicht")
        self._action(m, "Aktuelle Wiedergabe", lambda: self.show_page(self.now_playing), "Ctrl+1")
        self._action(m, "Mediathek", lambda: self.show_page(self.songs), "Ctrl+2")
        self._action(m, "Disc", lambda: self.show_page(self.disc), "Ctrl+3")
        self._action(m, "Radio", lambda: self.show_page(self.radio), "Ctrl+4")
        self._action(m, "Fernsehen", lambda: self.show_page(self.tv), "Ctrl+5")
        m.addSeparator()
        self._action(m, "Vollbild", self.toggle_fullscreen, "F")
        self._action(m, "Suchen", lambda: self.search.setFocus(), QKeySequence.Find)

        m = mb.addMenu("&Hilfe")
        self._action(m, f"Über {APP_NAME}", self.about)

    def _action(self, menu, text: str, slot, shortcut=None) -> QAction:  # noqa: ANN001
        act = QAction(text, self)
        act.triggered.connect(slot)
        if shortcut is not None:
            act.setShortcut(QKeySequence(shortcut))
        menu.addAction(act)
        return act

    def _build_shortcuts(self) -> None:
        for key, slot in (("Space", self.player.play_pause), ("Escape", self._escape),
                          ("F11", self.toggle_fullscreen), ("Media Play", self.player.play_pause),
                          ("Media Next", self.player.next), ("Media Previous", self.player.previous),
                          ("Media Stop", self.player.stop)):
            act = QAction(self)
            act.setShortcut(QKeySequence(key))
            act.setShortcutContext(Qt.WindowShortcut)
            act.triggered.connect(slot)
            self.addAction(act)

    def keyPressEvent(self, event) -> None:  # noqa: ANN001
        if event.key() == Qt.Key_MediaTogglePlayPause:
            self.player.play_pause()
        else:
            super().keyPressEvent(event)

    # ------------------------------------------------------------------ Wiedergabe

    def play(self, items: list[MediaItem], start: int = 0) -> None:
        if not items:
            return
        target = items[start] if 0 <= start < len(items) else items[0]
        if target.is_video_kind:
            # Videoausgabe muss initialisiert sein, bevor mpv ein Video öffnet
            self.show_page(self.now_playing)
            self.now_playing.stage.setCurrentIndex(1)
            QApplication.processEvents()
        self.player.play_items(items, start)

    def _on_current(self, item: MediaItem | None) -> None:
        for page in self.library_pages:
            page.set_playing(item)
        if item is None:
            self.setWindowTitle(APP_NAME)
            return
        self.setWindowTitle(f"{item.display_title} – {APP_NAME}")
        if item.media_id is not None:
            self.library.mark_played(item.media_id)
        if item.is_video_kind and self.pages.currentWidget() is not self.now_playing:
            self.show_page(self.now_playing)

    def show_message(self, text: str) -> None:
        if not text:
            return
        if not self.statusBar().isVisible():
            self.statusBar().show()
        self.statusBar().showMessage(text, 8000)

    def items_from_paths(self, paths: list[str]) -> list[MediaItem]:
        items: list[MediaItem] = []
        for p in paths:
            if is_stream_url(p) or "://" in p:
                items.append(MediaItem(p, kind="stream" if is_stream_url(p) else "video"))
                continue
            path = Path(p)
            if path.is_dir():
                drive = discs.drive_from_folder(str(path))
                if drive is not None:
                    url, opts = drive.mpv_url()
                    items.append(MediaItem(url, drive.label, kind=drive.disc_type, options=opts))
                    continue
                files = sorted(f for f in path.rglob("*") if f.is_file() and media_kind(f))
                items += self.items_from_paths([str(f) for f in files])
                continue
            if path.suffix.lower() in PLAYLIST_EXTENSIONS:
                try:
                    entries = load_playlist_file(path)
                except OSError:
                    continue
                for e in entries:
                    kind = "stream" if is_stream_url(e.url) else (media_kind(e.url) or "audio")
                    items.append(MediaItem(e.url, e.title, duration=e.duration, kind=kind))
                continue
            if path.suffix.lower() == ".iso":
                drive = discs.drive_from_folder(str(path))
                if drive:
                    url, opts = drive.mpv_url()
                    items.append(MediaItem(url, drive.label, kind=drive.disc_type, options=opts))
                continue
            kind = media_kind(path)
            if kind:
                items.append(self._item_for_file(path, kind))
        return items

    def _item_for_file(self, path: Path, kind: str) -> MediaItem:
        from mediaverse.core.library import read_metadata
        from mediaverse.paths import cover_cache_dir

        try:
            meta = read_metadata(path, cover_cache_dir())
        except Exception:
            meta = {"title": path.stem, "artist": "", "album": "", "duration": None, "cover": None}
        return MediaItem(str(path), meta["title"], meta["artist"], meta["album"], meta["duration"],
                         meta["cover"], kind)

    def open_paths(self, paths: list[str]) -> None:
        items = self.items_from_paths(paths)
        if items:
            self.play(items, 0)
        else:
            self.show_message("Keine abspielbaren Medien gefunden.")

    def open_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Dateien öffnen", str(Path.home()), file_dialog_filter())
        if files:
            self.open_paths(files)

    def open_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Ordner abspielen", str(Path.home()))
        if d:
            self.open_paths([d])

    def open_url(self) -> None:
        url, ok = QInputDialog.getText(self, "Adresse öffnen",
                                       "URL eines Streams (Radio, TV, HLS/m3u8, Video-Datei):")
        if ok and url.strip():
            url = url.strip()
            is_tv = any(x in url.lower() for x in (".m3u8", "/hls", ".mpd"))
            self.play([MediaItem(url, kind="tv" if is_tv else "stream")], 0)

    def _open_disc_folder(self) -> None:
        self.show_page(self.disc)
        self.disc.open_folder_or_iso()

    # ------------------------------------------------------------------ Mediathek

    def refresh_library(self) -> None:
        page = self.pages.currentWidget()
        for p in self.library_pages:
            if p is page or p is self.songs:
                p.refresh()
        # Andere Seiten werden beim Anzeigen aktualisiert
        for p in self.library_pages:
            if p is not page:
                p.search = self.search.text().strip()
        self._dirty = {p for p in self.library_pages if p is not page}
        stats = self.library.stats()
        self.nav_songs.setToolTip(0, f"{stats.get('audio', 0)} Titel")

    def _refresh_on_show(self, idx: int) -> None:
        page = self.pages.widget(idx)
        if page in self._dirty:
            self._dirty.discard(page)
            page.refresh()

    def add_library_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Ordner zur Mediathek hinzufügen", str(Path.home()))
        if not d:
            return
        folders = self.settings.get("library_folders")
        if d not in folders:
            folders.append(d)
            self.settings.set("library_folders", folders)
        self.rescan()

    def rescan(self) -> None:
        folders = self.settings.get("library_folders")
        if self._scanning or not folders:
            return
        self._scanning = True
        self.scan_label.setText("Mediathek wird aktualisiert …")
        self.scan_label.show()
        self.scan_bar.show()
        self.scan_bar.setRange(0, 0)
        library = self.library

        def work(report):
            return library.scan(folders, progress=lambda i, n, f: report((i, n)) if i % 25 == 0 or i == n else None)

        run_async(work, self._scan_done, self._scan_failed, self._scan_progress)

    def _scan_progress(self, data) -> None:  # noqa: ANN001
        i, n = data
        self.scan_bar.setRange(0, n)
        self.scan_bar.setValue(i)
        self.scan_label.setText(f"Mediathek wird aktualisiert … {i}/{n}")

    def _scan_done(self, count: int) -> None:
        self._scanning = False
        self.scan_label.hide()
        self.scan_bar.hide()
        self.refresh_library()
        self.show_message(f"Mediathek aktualisiert – {count} Mediendateien gefunden.")

    def _scan_failed(self, message: str) -> None:
        self._scanning = False
        self.scan_label.setText(f"Fehler: {message}")
        self.scan_bar.hide()

    # ------------------------------------------------------------------ Wiedergabelisten

    def new_playlist(self, media_ids: list[int] | None = None) -> int | None:
        name, ok = QInputDialog.getText(self, "Neue Wiedergabeliste", "Name:")
        if not ok or not name.strip():
            return None
        pid = self.library.create_playlist(name.strip())
        if media_ids:
            self.library.add_to_playlist(pid, media_ids)
        self._fill_playlists()
        return pid

    def add_to_playlist(self, media_ids: list[int], playlist_id: int) -> None:
        if playlist_id == -1:
            self.new_playlist(media_ids)
            return
        self.library.add_to_playlist(playlist_id, media_ids)
        self._fill_playlists()
        if self.playlist_page.playlist_id == playlist_id:
            self.playlist_page.refresh()
        self.show_message(f"{len(media_ids)} Titel zur Wiedergabeliste hinzugefügt.")

    def rename_playlist(self, pid: int) -> None:
        current = next((n for i, n, _c in self.library.playlists() if i == pid), "")
        name, ok = QInputDialog.getText(self, "Wiedergabeliste umbenennen", "Name:", text=current)
        if ok and name.strip():
            self.library.rename_playlist(pid, name.strip())
            self._fill_playlists()
            self.playlist_page.refresh()

    def delete_playlist(self, pid: int) -> None:
        if QMessageBox.question(self, "Wiedergabeliste löschen",
                                "Soll die Wiedergabeliste gelöscht werden? Die Musikdateien bleiben erhalten.") \
                != QMessageBox.Yes:
            return
        self.library.delete_playlist(pid)
        self._fill_playlists()
        if self.pages.currentWidget() is self.playlist_page:
            self.nav.setCurrentItem(self.nav_songs)

    def export_playlist(self, pid: int) -> None:
        name = next((n for i, n, _c in self.library.playlists() if i == pid), "Wiedergabeliste")
        path, _ = QFileDialog.getSaveFileName(self, "Als M3U exportieren", str(Path.home() / f"{name}.m3u"),
                                              "M3U-Wiedergabeliste (*.m3u)")
        if path:
            self.library.export_playlist_m3u(pid, Path(path))

    # ------------------------------------------------------------------ Vollbild

    def toggle_fullscreen(self) -> None:
        if self._fullscreen:
            self._fullscreen = False
            self.showNormal() if not self._was_maximized else self.showMaximized()
            for w in (self.sidebar, self.bar, self.menuBar(), self.now_playing.toolbar):
                w.show()
            self.now_playing.queue_panel.setVisible(self.now_playing.toggle_queue.isChecked())
            self.unsetCursor()
            self._hide_timer.stop()
        else:
            self._fullscreen = True
            self._was_maximized = self.isMaximized()
            self.show_page(self.now_playing)
            for w in (self.sidebar, self.menuBar(), self.now_playing.queue_panel, self.now_playing.toolbar):
                w.hide()
            self.showFullScreen()
            self._hide_timer.start()
        self.bar.fullscreen.setIcon(icons.icon("fullscreen_exit" if self._fullscreen else "fullscreen",
                                               theme.current().text, 20))

    def _escape(self) -> None:
        if self._fullscreen:
            self.toggle_fullscreen()

    def _fs_mouse(self) -> None:
        if self._fullscreen:
            self.bar.show()
            self.now_playing.toolbar.show()
            self.now_playing.video.unsetCursor()
            self._hide_timer.start()

    def _hide_fs_controls(self) -> None:
        if self._fullscreen and not self.bar.underMouse():
            self.bar.hide()
            self.now_playing.toolbar.hide()
            self.now_playing.video.setCursor(Qt.BlankCursor)

    # ------------------------------------------------------------------ Sonstiges

    def open_settings(self) -> None:
        dlg = SettingsDialog(self.settings, self)
        before = list(self.settings.get("library_folders"))
        if dlg.exec():
            dlg.apply()
            after = dlg.folder_list()
            for removed in set(before) - set(after):
                self.library.remove_folder(removed)
            self.refresh_library()
            if set(after) - set(before):
                self.rescan()

    def about(self) -> None:
        QMessageBox.about(
            self, f"Über {APP_NAME}",
            f"<h3>{APP_NAME} {__version__}</h3>"
            "<p>Media-Player für Windows, macOS und Linux.</p>"
            "<p>Wiedergabe: libmpv · Oberfläche: Qt (PySide6) · Tags: mutagen<br>"
            "CD-Daten: MusicBrainz · Radio: radio-browser.info · TV: iptv-org</p>",
        )

    def dragEnterEvent(self, event) -> None:  # noqa: ANN001
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: ANN001
        paths = [u.toLocalFile() if u.isLocalFile() else u.toString() for u in event.mimeData().urls()]
        self.open_paths(paths)

    def showEvent(self, event) -> None:  # noqa: ANN001
        super().showEvent(event)
        if not getattr(self, "_gl_primed", False):
            # OpenGL-Kontext der Videoausgabe einmalig anlegen, damit mpv Videos sofort rendern kann
            self._gl_primed = True
            current = self.pages.currentWidget()
            self.pages.setCurrentWidget(self.now_playing)
            self.now_playing.stage.setCurrentIndex(1)
            QTimer.singleShot(0, lambda: (self.now_playing.stage.setCurrentIndex(0),
                                          self.pages.setCurrentWidget(current)))

    def closeEvent(self, event) -> None:  # noqa: ANN001
        self.settings.set("window_geometry", bytes(self.saveGeometry().toBase64()).decode())
        self.now_playing.video.release()
        self.player.shutdown()
        super().closeEvent(event)
