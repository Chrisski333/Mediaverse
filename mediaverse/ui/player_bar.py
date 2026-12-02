"""Steuerleiste am unteren Fensterrand (Cover, Titel, Transport, Zeitleiste, Lautstärke)."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QSizePolicy, QSlider, QStyle, QToolButton, QVBoxLayout, QWidget,
)

from mediaverse.core.formats import format_duration
from mediaverse.core.media import MediaItem
from mediaverse.ui import icons, theme
from mediaverse.ui.widgets import cover_pixmap


class SeekSlider(QSlider):
    """Schieberegler, der direkt an die angeklickte Stelle springt."""

    def mousePressEvent(self, event) -> None:  # noqa: ANN001
        if event.button() == Qt.LeftButton:
            value = QStyle.sliderValueFromPosition(self.minimum(), self.maximum(),
                                                   int(event.position().x()), self.width())
            self.setValue(value)
            self.sliderMoved.emit(value)
        super().mousePressEvent(event)


class PlayerBar(QWidget):
    nowPlayingClicked = Signal()
    fullscreenClicked = Signal()

    def __init__(self, player, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.player = player
        self.setObjectName("PlayerBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(84)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 8, 14, 8)
        lay.setSpacing(12)

        # Links: Cover + Titel
        left = QHBoxLayout()
        left.setSpacing(10)
        self.cover = QToolButton()
        self.cover.setIconSize(QSize(60, 60))
        self.cover.setFixedSize(64, 64)
        self.cover.setToolTip("Aktuelle Wiedergabe anzeigen")
        self.cover.clicked.connect(self.nowPlayingClicked)
        left.addWidget(self.cover)
        info = QVBoxLayout()
        info.setSpacing(1)
        info.addStretch(1)
        self.title = QLabel("Mediaverse Player", objectName="NowTitle")
        self.artist = QLabel("", objectName="NowArtist")
        for lbl in (self.title, self.artist):
            lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        info.addWidget(self.title)
        info.addWidget(self.artist)
        info.addStretch(1)
        left.addLayout(info, 1)
        left_w = QWidget()
        left_w.setLayout(left)
        left_w.setMinimumWidth(200)
        lay.addWidget(left_w, 3)

        # Mitte: Transport + Zeitleiste
        center = QVBoxLayout()
        center.setSpacing(2)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        self.shuffle = self._button("shuffle", "Zufallswiedergabe", 18, checkable=True)
        self.prev = self._button("prev", "Vorheriger Titel", 26)
        self.play = self._button("play", "Wiedergabe/Pause (Leertaste)", 34)
        self.play.setObjectName("PlayButton")
        self.next = self._button("next", "Nächster Titel", 26)
        self.repeat = self._button("repeat", "Wiederholen", 18, checkable=True)
        self.stop = self._button("stop", "Stopp", 20)
        for b in (self.shuffle, self.prev, self.play, self.next, self.repeat):
            buttons.addWidget(b)
        buttons.addStretch(1)
        center.addLayout(buttons)
        seek_row = QHBoxLayout()
        self.pos_label = QLabel("0:00", objectName="TimeLabel")
        self.pos_label.setMinimumWidth(44)
        self.pos_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.seek = SeekSlider(Qt.Horizontal)
        self.seek.setRange(0, 0)
        self.dur_label = QLabel("0:00", objectName="TimeLabel")
        self.dur_label.setMinimumWidth(44)
        seek_row.addWidget(self.pos_label)
        seek_row.addWidget(self.seek, 1)
        seek_row.addWidget(self.dur_label)
        center.addLayout(seek_row)
        lay.addLayout(center, 5)

        # Rechts: Lautstärke, Warteschlange, Vollbild
        right = QHBoxLayout()
        right.addStretch(1)
        right.addWidget(self.stop)
        self.mute = self._button("volume", "Stumm (M)", 20)
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 130)
        self.volume.setFixedWidth(110)
        self.volume.setValue(int(player.settings.get("volume")))
        self.fullscreen = self._button("fullscreen", "Vollbild (F)", 20)
        self.queue = self._button("queue", "Aktuelle Wiedergabe & Warteschlange", 20)
        right.addWidget(self.mute)
        right.addWidget(self.volume)
        right.addWidget(self.queue)
        right.addWidget(self.fullscreen)
        lay.addLayout(right, 3)

        # Verbindungen
        self.play.clicked.connect(player.play_pause)
        self.prev.clicked.connect(player.previous)
        self.next.clicked.connect(player.next)
        self.stop.clicked.connect(player.stop)
        self.shuffle.toggled.connect(player.set_shuffle)
        self.repeat.clicked.connect(self._cycle_repeat)
        self.mute.clicked.connect(player.toggle_mute)
        self.volume.valueChanged.connect(player.set_volume)
        self.queue.clicked.connect(self.nowPlayingClicked)
        self.fullscreen.clicked.connect(self.fullscreenClicked)
        self.seek.sliderMoved.connect(self._seek_preview)
        self.seek.sliderReleased.connect(lambda: player.seek(self.seek.value()))

        player.positionChanged.connect(self._pos)
        player.durationChanged.connect(self._dur)
        player.pausedChanged.connect(self._paused)
        player.stateChanged.connect(lambda s: self._paused(s != "playing"))
        player.currentChanged.connect(self._current)
        player.volumeChanged.connect(self._volume)
        player.muteChanged.connect(self._muted)
        player.mediaTitleChanged.connect(self._media_title)
        player.repeatChanged.connect(self._repeat_icon)

        self.shuffle.blockSignals(True)
        self.shuffle.setChecked(player.shuffle)
        self.shuffle.blockSignals(False)
        self._repeat_icon(player.repeat)
        self._current(None)
        self._muted(False)

    def _button(self, name: str, tip: str, size: int, checkable: bool = False) -> QToolButton:
        c = theme.current()
        b = QToolButton()
        b.setIcon(icons.icon(name, c.text, size, c.accent if checkable else None))
        b.setIconSize(QSize(size, size))
        b.setToolTip(tip)
        b.setCheckable(checkable)
        b.setAutoRaise(True)
        return b

    # ------------------------------------------------------------------ Aktualisierung

    def _pos(self, pos: float) -> None:
        if not self.seek.isSliderDown():
            self.seek.setValue(int(pos))
            self.pos_label.setText(format_duration(pos))

    def _dur(self, dur: float) -> None:
        live = dur <= 0
        self.seek.setEnabled(not live)
        self.seek.setRange(0, max(0, int(dur)))
        self.dur_label.setText("LIVE" if live and self.player.current else format_duration(dur))

    def _seek_preview(self, value: int) -> None:
        self.pos_label.setText(format_duration(value))

    def _paused(self, paused: bool) -> None:
        c = theme.current()
        self.play.setIcon(icons.icon("play" if paused else "pause", c.text, 34))

    def _current(self, item: MediaItem | None) -> None:
        kind = {"video": "video", "tv": "tv", "radio": "radio", "dvd": "disc", "bluray": "disc",
                "cd": "disc"}.get(item.kind, "music") if item else "music"
        self.cover.setIcon(cover_pixmap(item.cover if item else None, 120, kind))
        self.title.setText(item.display_title if item else "Mediaverse Player")
        bits = [b for b in ((item.artist, item.album) if item else ()) if b]
        self.artist.setText(" — ".join(bits))
        self.title.setToolTip(self.title.text())

    def _media_title(self, text: str) -> None:
        item = self.player.current
        if item and item.kind in ("radio", "tv", "stream") and text and text != item.title:
            self.artist.setText(text)   # z. B. aktueller Song beim Radio (ICY-Metadaten)
        elif item and not item.title and text:
            self.title.setText(text)

    def _volume(self, value: int) -> None:
        if not self.volume.isSliderDown():
            self.volume.blockSignals(True)
            self.volume.setValue(value)
            self.volume.blockSignals(False)

    def _muted(self, muted: bool) -> None:
        c = theme.current()
        self.mute.setIcon(icons.icon("volume_off" if muted else "volume", c.text, 20))

    def _cycle_repeat(self) -> None:
        self.player.cycle_repeat()

    def _repeat_icon(self, mode: str) -> None:
        c = theme.current()
        self.repeat.setChecked(mode != "off")
        self.repeat.setIcon(icons.icon("repeat_one" if mode == "one" else "repeat", c.text, 18, c.accent))
        self.repeat.setToolTip({"off": "Wiederholen: aus", "all": "Alle wiederholen",
                                "one": "Titel wiederholen"}[mode])
