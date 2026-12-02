"""Wiedergabe-Steuerung: Warteschlange, Zufall/Wiederholen und libmpv-Anbindung."""

from __future__ import annotations

import os
import random
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from mediaverse.core.media import MediaItem
from mediaverse.core.mpv_backend import import_error, install_hint, load_mpv


class Player(QObject):
    # Signale werden aus dem mpv-Ereignis-Thread ausgelöst und von Qt automatisch
    # in den GUI-Thread übertragen (Queued Connection).
    positionChanged = Signal(float)
    durationChanged = Signal(float)
    pausedChanged = Signal(bool)
    stateChanged = Signal(str)                 # playing | paused | stopped
    currentChanged = Signal(object)            # MediaItem | None
    queueChanged = Signal()
    volumeChanged = Signal(int)
    muteChanged = Signal(bool)
    mediaTitleChanged = Signal(str)            # z. B. ICY-Titel bei Radiostreams
    tracksChanged = Signal(list)               # mpv track-list
    chaptersChanged = Signal(list)
    chapterChanged = Signal(int)
    discTitlesChanged = Signal(int, int)       # Anzahl, aktueller Titel
    hasVideoChanged = Signal(bool)
    shuffleChanged = Signal(bool)
    repeatChanged = Signal(str)
    error = Signal(str)
    bufferingChanged = Signal(bool)
    _endFile = Signal(int)
    _fileLoaded = Signal()

    def __init__(self, settings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.queue: list[MediaItem] = []
        self.index = -1
        self._order: list[int] = []
        self.shuffle = bool(settings.get("shuffle"))
        self.repeat = settings.get("repeat") or "off"
        self.paused = True
        self.duration = 0.0
        self.position = 0.0
        self.has_video = False
        self.mpv = None
        self.render_ready = False

        mpv_mod = load_mpv()
        if mpv_mod is None:
            self.available = False
            self.unavailable_reason = f"libmpv konnte nicht geladen werden ({import_error()}).\n{install_hint()}"
            return
        self.available = True
        self.unavailable_reason = ""
        opts: dict[str, Any] = {
            "vo": "libmpv",
            "hwdec": "auto-safe" if settings.get("hwdec") else "no",
            "keep_open": "no",
            "idle": "yes",
            "audio_display": "no",
            "input_default_bindings": "no",
            "input_vo_keyboard": "no",
            "osc": "no",
            "ytdl": "no",
            "volume": int(settings.get("volume")),
            "volume_max": 130,
            "cache": "auto",
            "demuxer_max_bytes": "64MiB",
            "stream_lavf_o": "reconnect=1,reconnect_streamed=1,reconnect_delay_max=5",
            "user_agent": "Mediaverse Player",
            "sub_auto": "fuzzy",
            "slang": "de,deu,ger,en,eng",
            "alang": "de,deu,ger,en,eng",
            "screenshot_directory": "~~desktop/",
        }
        # Zusätzliche mpv-Optionen zur Fehlersuche, z. B. MEDIAVERSE_MPV_OPTS="ao=null,msg-level=all=v"
        for pair in filter(None, os.environ.get("MEDIAVERSE_MPV_OPTS", "").split(",")):
            key, _, value = pair.partition("=")
            opts[key.strip().replace("-", "_")] = value.strip()
        try:
            self.mpv = mpv_mod.MPV(**opts)
        except Exception as exc:  # pragma: no cover - abhängig von libmpv-Build
            self.available = False
            self.unavailable_reason = f"libmpv konnte nicht initialisiert werden: {exc}"
            return

        m = self.mpv
        m.observe_property("time-pos", lambda _n, v: v is not None and self._set_pos(v))
        m.observe_property("duration", lambda _n, v: self._set_dur(v))
        m.observe_property("pause", lambda _n, v: self._set_pause(bool(v)))
        m.observe_property("volume", lambda _n, v: v is not None and self.volumeChanged.emit(int(v)))
        m.observe_property("mute", lambda _n, v: self.muteChanged.emit(bool(v)))
        m.observe_property("media-title", lambda _n, v: v and self.mediaTitleChanged.emit(str(v)))
        m.observe_property("track-list", lambda _n, v: self._tracks(v))
        m.observe_property("chapter-list", lambda _n, v: self.chaptersChanged.emit(list(v or [])))
        m.observe_property("chapter", lambda _n, v: self.chapterChanged.emit(-1 if v is None else int(v)))
        m.observe_property("disc-titles", lambda _n, v: self._disc_titles())
        m.observe_property("disc-title", lambda _n, v: self._disc_titles())
        m.observe_property("paused-for-cache", lambda _n, v: self.bufferingChanged.emit(bool(v)))

        @m.event_callback("end-file")
        def _on_end(event):  # noqa: ANN001
            reason = getattr(getattr(event, "data", None), "reason", 0)
            self._endFile.emit(int(reason))

        @m.event_callback("file-loaded")
        def _on_loaded(_event):  # noqa: ANN001
            self._fileLoaded.emit()

        self._endFile.connect(self._on_end_file)
        self._fileLoaded.connect(self._on_file_loaded)

    # ------------------------------------------------------------------ mpv-Rückrufe

    def _offset(self) -> tuple[float, float | None]:
        """Start/Ende des aktuellen Eintrags (bei CD-Titeln Ausschnitt der gesamten Disc)."""
        item = self.current
        if item is None:
            return 0.0, None
        try:
            start = float(item.options.get("start", 0) or 0)
            end = item.options.get("end")
            return start, (float(end) if end is not None else None)
        except (TypeError, ValueError):
            return 0.0, None

    def _set_pos(self, value: float) -> None:
        start, _end = self._offset()
        self.position = max(0.0, float(value) - start)
        self.positionChanged.emit(self.position)

    def _set_dur(self, value) -> None:  # noqa: ANN001
        start, end = self._offset()
        self.duration = (end - start) if end is not None else float(value or 0.0)
        self.durationChanged.emit(self.duration)

    def _set_pause(self, paused: bool) -> None:
        self.paused = paused
        self.pausedChanged.emit(paused)
        if self.current is not None:
            self.stateChanged.emit("paused" if paused else "playing")

    def _tracks(self, tracks) -> None:  # noqa: ANN001
        tracks = list(tracks or [])
        has_video = any(t.get("type") == "video" and not t.get("albumart") for t in tracks)
        if has_video != self.has_video:
            self.has_video = has_video
            self.hasVideoChanged.emit(has_video)
        self.tracksChanged.emit(tracks)

    def _disc_titles(self) -> None:
        try:
            count = int(self.mpv.disc_titles or 0)
            cur = self.mpv.disc_title
            self.discTitlesChanged.emit(count, int(cur) if cur is not None else -1)
        except Exception:
            pass

    @Slot(int)
    def _on_end_file(self, reason: int) -> None:
        if reason == 0:      # EOF → nächster Titel
            self._advance(auto=True)
        elif reason == 4:    # Fehler
            item = self.current
            name = item.display_title if item else ""
            self.error.emit(f"„{name}“ konnte nicht abgespielt werden.")
            # bei Fehlern in längeren Listen weiterspringen
            if len(self.queue) > 1 and self.index < len(self.queue) - 1:
                QTimer.singleShot(500, lambda: self._advance(auto=True))
            else:
                self._stopped()

    @Slot()
    def _on_file_loaded(self) -> None:
        self.stateChanged.emit("paused" if self.paused else "playing")

    # ------------------------------------------------------------------ Warteschlange

    @property
    def current(self) -> MediaItem | None:
        if 0 <= self.index < len(self.queue):
            return self.queue[self.index]
        return None

    def _rebuild_order(self, keep_current: bool = True) -> None:
        n = len(self.queue)
        if self.shuffle:
            rest = [i for i in range(n) if not (keep_current and i == self.index)]
            random.shuffle(rest)
            self._order = ([self.index] if keep_current and 0 <= self.index < n else []) + rest
        else:
            self._order = list(range(n))

    def play_items(self, items: list[MediaItem], start: int = 0) -> None:
        if not items:
            return
        self.queue = list(items)
        self.index = max(0, min(start, len(items) - 1))
        self._rebuild_order()
        self.queueChanged.emit()
        self._load_current()

    def play_item(self, item: MediaItem) -> None:
        self.play_items([item])

    def enqueue(self, items: list[MediaItem], next_up: bool = False) -> None:
        if not items:
            return
        if not self.queue:
            self.play_items(items)
            return
        if next_up:
            pos = self.index + 1
            self.queue[pos:pos] = items
        else:
            self.queue.extend(items)
        self._rebuild_order()
        self.queueChanged.emit()

    def remove_from_queue(self, rows: list[int]) -> None:
        for r in sorted(set(rows), reverse=True):
            if r == self.index or not 0 <= r < len(self.queue):
                continue
            del self.queue[r]
            if r < self.index:
                self.index -= 1
        self._rebuild_order()
        self.queueChanged.emit()

    def clear_queue(self) -> None:
        cur = self.current
        self.queue = [cur] if cur else []
        self.index = 0 if cur else -1
        self._rebuild_order()
        self.queueChanged.emit()

    def jump_to(self, row: int) -> None:
        if 0 <= row < len(self.queue):
            self.index = row
            self._rebuild_order()
            self._load_current()

    def _load_current(self) -> None:
        item = self.current
        if item is None or self.mpv is None:
            if self.mpv is None:
                self.error.emit(self.unavailable_reason)
            return
        opts = {k.replace("_", "-"): str(v) for k, v in item.options.items()}
        try:
            # Geräteoptionen (dvd-device usw.) global setzen, Rest pro Datei
            for key in ("dvd-device", "bluray-device", "cdrom-device"):
                if key in opts:
                    self.mpv[key] = opts.pop(key)
            self.mpv.loadfile(item.url, "replace", **opts)
            self.mpv.pause = False
        except Exception as exc:
            self.error.emit(f"Wiedergabe fehlgeschlagen: {exc}")
            return
        self.has_video = item.is_video_kind
        self.hasVideoChanged.emit(self.has_video)
        self.currentChanged.emit(item)
        self.queueChanged.emit()

    def _advance(self, auto: bool = False, step: int = 1) -> None:
        if not self.queue:
            return
        if auto and self.repeat == "one":
            self._load_current()
            return
        try:
            pos = self._order.index(self.index)
        except ValueError:
            pos = 0
        new_pos = pos + step
        if new_pos >= len(self._order):
            if self.repeat == "all":
                if self.shuffle:
                    self._rebuild_order(keep_current=False)
                new_pos = 0
            elif auto:
                self._stopped()
                return
            else:
                return
        elif new_pos < 0:
            new_pos = len(self._order) - 1 if self.repeat == "all" else 0
        self.index = self._order[new_pos]
        self._load_current()

    def _stopped(self) -> None:
        self.paused = True
        self.stateChanged.emit("stopped")
        self.hasVideoChanged.emit(False)
        self.has_video = False

    # ------------------------------------------------------------------ Transport

    def play_pause(self) -> None:
        if self.mpv is None:
            self.error.emit(self.unavailable_reason)
            return
        if self.current is None:
            return
        if self.mpv.idle_active:
            self._load_current()
        else:
            self.mpv.pause = not self.mpv.pause

    def pause(self) -> None:
        if self.mpv is not None:
            self.mpv.pause = True

    def stop(self) -> None:
        if self.mpv is None:
            return
        self.mpv.command("stop")
        self.position = 0
        self.positionChanged.emit(0.0)
        self._stopped()

    def next(self) -> None:
        self._advance(auto=False, step=1)

    def previous(self) -> None:
        if self.position > 3 and self.mpv is not None:
            self.seek(0)
            return
        self._advance(auto=False, step=-1)

    def seek(self, seconds: float) -> None:
        if self.mpv is not None and not self.mpv.idle_active:
            try:
                self.mpv.command("seek", float(seconds) + self._offset()[0], "absolute+exact")
            except Exception:
                pass

    def seek_relative(self, seconds: float) -> None:
        if self.mpv is not None and not self.mpv.idle_active:
            try:
                self.mpv.command("seek", float(seconds), "relative")
            except Exception:
                pass

    def set_volume(self, volume: int) -> None:
        volume = max(0, min(130, int(volume)))
        if self.mpv is not None:
            self.mpv.volume = volume
        self.settings.set("volume", volume)

    def toggle_mute(self) -> None:
        if self.mpv is not None:
            self.mpv.mute = not self.mpv.mute

    def set_shuffle(self, on: bool) -> None:
        self.shuffle = on
        self._rebuild_order()
        self.settings.set("shuffle", on)
        self.shuffleChanged.emit(on)

    def cycle_repeat(self) -> str:
        self.repeat = {"off": "all", "all": "one", "one": "off"}[self.repeat]
        self.settings.set("repeat", self.repeat)
        self.repeatChanged.emit(self.repeat)
        return self.repeat

    # ------------------------------------------------------------------ Spuren / Disc

    def set_track(self, kind: str, track_id) -> None:  # noqa: ANN001
        if self.mpv is None:
            return
        prop = {"audio": "aid", "sub": "sid", "video": "vid"}[kind]
        self.mpv[prop] = "no" if track_id in (None, False, "no") else track_id

    def set_chapter(self, index: int) -> None:
        if self.mpv is not None:
            try:
                self.mpv.chapter = index
            except Exception:
                pass

    def set_disc_title(self, index: int) -> None:
        if self.mpv is not None:
            try:
                self.mpv["disc-title"] = index
            except Exception:
                pass

    def set_speed(self, speed: float) -> None:
        if self.mpv is not None:
            self.mpv.speed = speed

    def screenshot(self) -> None:
        if self.mpv is not None:
            try:
                self.mpv.command("screenshot")
            except Exception as exc:
                self.error.emit(str(exc))

    def shutdown(self) -> None:
        if self.mpv is not None:
            try:
                self.mpv.terminate()
            except Exception:
                pass
            self.mpv = None
