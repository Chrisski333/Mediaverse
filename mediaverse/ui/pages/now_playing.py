"""„Aktuelle Wiedergabe“: Videoausgabe bzw. großes Cover, Disc-Steuerung und Warteschlange."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu, QPushButton,
    QSizePolicy, QSplitter, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from mediaverse.core.formats import format_duration
from mediaverse.core.media import MediaItem
from mediaverse.ui import icons, theme
from mediaverse.ui.video_widget import VideoWidget
from mediaverse.ui.widgets import cover_pixmap


def _lang_label(track: dict) -> str:
    bits = []
    if track.get("title"):
        bits.append(track["title"])
    if track.get("lang"):
        bits.append(f"[{track['lang']}]")
    if track.get("codec"):
        bits.append(f"({track['codec']})")
    return " ".join(bits) or f"Spur {track.get('id')}"


class NowPlayingPage(QWidget):
    fullscreenRequested = Signal()

    def __init__(self, player, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.player = player
        self._tracks: list[dict] = []
        self._chapters: list[dict] = []
        self._disc_titles = (0, -1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # Werkzeugleiste für Spuren/Kapitel/Titel (DVD, Blu-ray, Videos)
        self.toolbar = QWidget()
        tb = QHBoxLayout(self.toolbar)
        tb.setContentsMargins(12, 6, 12, 6)
        self.btn_title = self._menu_button("Titel", "disc")
        self.btn_chapter = self._menu_button("Kapitel", "queue")
        self.btn_audio = self._menu_button("Audio", "volume")
        self.btn_sub = self._menu_button("Untertitel", "subtitles")
        self.btn_speed = self._menu_button("Tempo 1×", "clock")
        speed_menu = QMenu(self.btn_speed)
        for s in (0.5, 0.75, 1.0, 1.25, 1.5, 2.0):
            speed_menu.addAction(f"{s:g}×", lambda s=s: self._set_speed(s))
        self.btn_speed.setMenu(speed_menu)
        shot = QToolButton()
        shot.setText("Bildschirmfoto")
        shot.setToolTip("Bildschirmfoto auf dem Schreibtisch speichern")
        shot.clicked.connect(player.screenshot)
        for b in (self.btn_title, self.btn_chapter, self.btn_audio, self.btn_sub, self.btn_speed):
            tb.addWidget(b)
        tb.addWidget(shot)
        tb.addStretch(1)
        self.toggle_queue = QToolButton()
        self.toggle_queue.setCheckable(True)
        self.toggle_queue.setChecked(True)
        self.toggle_queue.setIcon(icons.icon("queue", theme.current().text_dim, 20, theme.current().accent))
        self.toggle_queue.setToolTip("Warteschlange ein-/ausblenden")
        tb.addWidget(self.toggle_queue)
        lay.addWidget(self.toolbar)

        self.split = QSplitter(Qt.Horizontal)
        self.stage = QStackedWidget()
        # Seite 0: Audio-Ansicht mit großem Cover
        audio = QWidget()
        al = QVBoxLayout(audio)
        al.addStretch(1)
        self.big_cover = QLabel()
        self.big_cover.setAlignment(Qt.AlignCenter)
        self.big_title = QLabel(objectName="PageTitle")
        self.big_title.setAlignment(Qt.AlignCenter)
        self.big_title.setWordWrap(True)
        self.big_artist = QLabel()
        self.big_artist.setAlignment(Qt.AlignCenter)
        self.big_artist.setStyleSheet(f"font-size: 17px; color: {theme.current().accent};")
        self.big_album = QLabel(objectName="Dim")
        self.big_album.setAlignment(Qt.AlignCenter)
        al.addWidget(self.big_cover)
        al.addSpacing(16)
        al.addWidget(self.big_title)
        al.addWidget(self.big_artist)
        al.addWidget(self.big_album)
        al.addStretch(1)
        self.stage.addWidget(audio)
        # Seite 1: Video
        self.video = VideoWidget(player)
        self.video.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.video.doubleClicked.connect(self.fullscreenRequested)
        self.video.clicked.connect(player.play_pause)
        self.stage.addWidget(self.video)
        self.split.addWidget(self.stage)

        # Warteschlange
        qw = QWidget()
        ql = QVBoxLayout(qw)
        ql.setContentsMargins(12, 8, 12, 8)
        head = QHBoxLayout()
        head.addWidget(QLabel("Als Nächstes", objectName="SectionTitle"))
        head.addStretch(1)
        clear = QPushButton("Leeren")
        clear.clicked.connect(player.clear_queue)
        head.addWidget(clear)
        ql.addLayout(head)
        self.queue = QListWidget()
        self.queue.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.queue.itemDoubleClicked.connect(lambda it: player.jump_to(self.queue.row(it)))
        self.queue.setContextMenuPolicy(Qt.CustomContextMenu)
        self.queue.customContextMenuRequested.connect(self._queue_menu)
        ql.addWidget(self.queue, 1)
        qw.setMinimumWidth(240)
        self.queue_panel = qw
        self.split.addWidget(qw)
        self.split.setStretchFactor(0, 1)
        self.split.setSizes([900, 300])
        self.toggle_queue.toggled.connect(qw.setVisible)
        lay.addWidget(self.split, 1)

        player.currentChanged.connect(self._current)
        player.queueChanged.connect(self._fill_queue)
        player.hasVideoChanged.connect(self._video_mode)
        player.tracksChanged.connect(self._on_tracks)
        player.chaptersChanged.connect(self._on_chapters)
        player.discTitlesChanged.connect(self._on_titles)
        player.mediaTitleChanged.connect(self._on_media_title)
        self._current(None)
        self._update_buttons()

    def _menu_button(self, text: str, icon_name: str) -> QToolButton:
        b = QToolButton()
        b.setText(text)
        b.setIcon(icons.icon(icon_name, theme.current().text_dim, 16))
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        b.setPopupMode(QToolButton.InstantPopup)
        b.setMenu(QMenu(b))
        return b

    # ------------------------------------------------------------------ Anzeige

    def _current(self, item: MediaItem | None) -> None:
        self.big_cover.setPixmap(cover_pixmap(item.cover if item else None, 340,
                                              _kind_icon(item.kind) if item else "music"))
        self.big_title.setText(item.display_title if item else "Nichts wird abgespielt")
        self.big_artist.setText(item.artist if item else "")
        self.big_album.setText(item.album if item else "Wähle Musik, ein Video, eine Disc oder einen Sender.")
        self._video_mode(bool(item and item.is_video_kind))

    def _on_media_title(self, title: str) -> None:
        item = self.player.current
        if item and item.kind in ("stream", "radio") and title and title != item.title:
            self.big_artist.setText(title)

    def _video_mode(self, on: bool) -> None:
        self.stage.setCurrentIndex(1 if on else 0)

    def _fill_queue(self) -> None:
        self.queue.clear()
        for i, item in enumerate(self.player.queue):
            text = item.display_title
            if item.artist:
                text += f"\n{item.artist}"
            it = QListWidgetItem(icons.icon("play" if i == self.player.index else _kind_icon(item.kind),
                                            theme.current().accent if i == self.player.index
                                            else theme.current().text_dim, 18), text)
            if item.duration:
                it.setToolTip(format_duration(item.duration))
            self.queue.addItem(it)
        if 0 <= self.player.index < self.queue.count():
            self.queue.scrollToItem(self.queue.item(self.player.index))

    def _queue_menu(self, pos) -> None:  # noqa: ANN001
        rows = sorted({self.queue.row(i) for i in self.queue.selectedItems()})
        if not rows:
            return
        menu = QMenu(self)
        menu.addAction("Abspielen", lambda: self.player.jump_to(rows[0]))
        menu.addAction("Aus Warteschlange entfernen", lambda: self.player.remove_from_queue(rows))
        menu.exec(self.queue.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------ Spuren & Kapitel

    def _on_tracks(self, tracks: list) -> None:
        self._tracks = tracks
        for kind, button, none_label in (("audio", self.btn_audio, None), ("sub", self.btn_sub, "Aus")):
            menu = button.menu()
            menu.clear()
            entries = [t for t in tracks if t.get("type") == kind]
            if none_label:
                act = menu.addAction(none_label, lambda k=kind: self.player.set_track(k, "no"))
                act.setCheckable(True)
                act.setChecked(not any(t.get("selected") for t in entries))
            for t in entries:
                act = menu.addAction(_lang_label(t), lambda k=kind, i=t["id"]: self.player.set_track(k, i))
                act.setCheckable(True)
                act.setChecked(bool(t.get("selected")))
        self._update_buttons()

    def _on_chapters(self, chapters: list) -> None:
        self._chapters = chapters
        menu = self.btn_chapter.menu()
        menu.clear()
        for i, ch in enumerate(chapters):
            label = ch.get("title") or f"Kapitel {i + 1}"
            menu.addAction(f"{label}  ({format_duration(ch.get('time'))})",
                           lambda i=i: self.player.set_chapter(i))
        self._update_buttons()

    def _on_titles(self, count: int, current: int) -> None:
        self._disc_titles = (count, current)
        menu = self.btn_title.menu()
        menu.clear()
        lengths = {}
        try:
            for t in self.player.mpv["disc-title-list"] or []:
                lengths[int(t.get("id", -1))] = t.get("length")
        except Exception:
            pass
        for i in range(count):
            label = f"Titel {i + 1}"
            if lengths.get(i):
                label += f"  ({format_duration(lengths[i])})"
            act = menu.addAction(label, lambda i=i: self.player.set_disc_title(i))
            act.setCheckable(True)
            act.setChecked(i == current)
        self._update_buttons()

    def _set_speed(self, speed: float) -> None:
        self.player.set_speed(speed)
        self.btn_speed.setText(f"Tempo {speed:g}×")

    def _update_buttons(self) -> None:
        self.btn_title.setVisible(self._disc_titles[0] > 1)
        self.btn_chapter.setVisible(len(self._chapters) > 1)
        self.btn_audio.setVisible(sum(1 for t in self._tracks if t.get("type") == "audio") > 1)
        self.btn_sub.setVisible(any(t.get("type") == "sub" for t in self._tracks))


def _kind_icon(kind: str) -> str:
    return {"video": "video", "dvd": "disc", "bluray": "disc", "cd": "disc", "tv": "tv",
            "radio": "radio", "stream": "radio"}.get(kind, "music")
