"""Audio playback (music, audio CD, radio) with libmpv in the backend.

The queue is managed by the user interface; this module plays one entry at a time
and reports position, duration, end of track etc. via the EventBus.
"""

from __future__ import annotations

import os
import threading
from typing import Any

from mediaverse.core.mpv_backend import STREAM_USER_AGENT, import_error, install_hint, load_mpv
from mediaverse.server.events import EventBus


def extra_mpv_options() -> dict[str, str]:
    """Additional mpv options for troubleshooting/tests, e.g. MEDIAVERSE_MPV_OPTS="ao=null"."""
    opts = {}
    for pair in filter(None, os.environ.get("MEDIAVERSE_MPV_OPTS", "").split(",")):
        key, _, value = pair.partition("=")
        opts[key.strip().replace("-", "_")] = value.strip()
    return opts


class AudioEngine:
    """A single libmpv instance without video output, controlled by the API."""

    def __init__(self, bus: EventBus, settings) -> None:  # noqa: ANN001
        self.bus = bus
        self.settings = settings
        self.mpv = None
        self.error: str | None = None   # why libmpv is unavailable (shown in the UI)
        self._lock = threading.RLock()
        self._start = 0.0          # start offset (CD track = section of the whole disc)
        self._end: float | None = None
        self._last_pos_sent = -1.0
        # Incremented per loaded entry. Events carry it so that the UI can ignore
        # late events of the previous entry (e.g. "ended" after skipping).
        self._token = 0
        self.cdda_supported = False  # can this libmpv read audio CDs (cdda://)?
        mpv_mod = load_mpv()
        if mpv_mod is None:
            self.error = f"libmpv konnte nicht geladen werden ({import_error()}). {install_hint()}"
            return
        # No video, no default key bindings, reconnect for network streams; "weak"
        # gapless playback avoids gaps between album tracks with the same format
        opts: dict[str, Any] = {
            "vo": "null", "vid": "no", "audio_display": "no", "idle": "yes", "keep_open": "no",
            "input_default_bindings": "no", "ytdl": "no", "cache": "auto",
            "volume": int(settings.get("volume")), "volume_max": 130,
            "stream_lavf_o": "reconnect=1,reconnect_streamed=1,reconnect_delay_max=5",
            "user_agent": STREAM_USER_AGENT, "gapless_audio": "weak",
        }
        opts.update(extra_mpv_options())
        try:
            self.mpv = mpv_mod.MPV(**opts)
        except Exception as exc:  # pragma: no cover - depends on the libmpv build
            self.error = f"libmpv konnte nicht initialisiert werden: {exc}"
            return
        m = self.mpv
        try:
            m["cdrom-device"]   # only exists if libmpv was built with libcdio
            self.cdda_supported = True
        except Exception:
            self.cdda_supported = False
        # Forward property changes as events to the UI
        m.observe_property("time-pos", self._on_pos)
        m.observe_property("duration", self._on_duration)
        m.observe_property("pause", lambda _n, v: self.bus.publish("audio.paused", bool(v)))
        m.observe_property("volume", lambda _n, v: v is not None and self.bus.publish("audio.volume", int(v)))
        m.observe_property("mute", lambda _n, v: self.bus.publish("audio.mute", bool(v)))
        m.observe_property("media-title", lambda _n, v: v and self.bus.publish("audio.title", str(v)))
        m.observe_property("paused-for-cache", lambda _n, v: self.bus.publish("audio.buffering", bool(v)))
        m.observe_property("track-list", self._on_tracks)

        @m.event_callback("end-file")
        def _end(event):  # noqa: ANN001
            reason = getattr(getattr(event, "data", None), "reason", 0)
            if reason == 0:     # EOF: the UI moves on to the next entry
                self.bus.publish("audio.ended", {"token": self._token})
            elif reason == 4:   # error
                self.bus.publish("audio.error", {"token": self._token,
                                                 "message": "Datei konnte nicht abgespielt werden"})

        @m.event_callback("file-loaded")
        def _loaded(_event):  # noqa: ANN001
            self.bus.publish("audio.loaded", {"token": self._token})

    # ------------------------------------------------------------------ callbacks

    def _on_pos(self, _name, value) -> None:  # noqa: ANN001
        """Playback position relative to the start of the entry (at most 4 events per second)."""
        if value is None:
            return
        pos = max(0.0, float(value) - self._start)
        if abs(pos - self._last_pos_sent) >= 0.25:
            self._last_pos_sent = pos
            self.bus.publish("audio.position", round(pos, 2))

    def _on_duration(self, _name, value) -> None:  # noqa: ANN001
        """Duration of the entry (for CD tracks the length of the section)."""
        dur = (self._end - self._start) if self._end is not None else float(value or 0)
        self.bus.publish("audio.duration", round(dur, 2))

    def _on_tracks(self, _name, tracks) -> None:  # noqa: ANN001
        """Reports whether the entry has a real video track (the UI then switches to video)."""
        has_video = any(t.get("type") == "video" and not t.get("albumart") for t in tracks or [])
        self.bus.publish("audio.hasVideo", has_video)

    # ------------------------------------------------------------------ control

    def status(self) -> dict:
        """Availability, volume and mute state."""
        if self.mpv is None:
            return {"available": False, "error": self.error}
        return {"available": True, "volume": int(self.mpv.volume or 0), "mute": bool(self.mpv.mute)}

    def _require(self) -> None:
        """Raises RuntimeError if libmpv is unavailable."""
        if self.mpv is None:
            raise RuntimeError(self.error or "libmpv nicht verfügbar")

    def load(self, url: str, options: dict | None = None) -> int:
        """Plays ``url`` (replacing the current entry) and returns the new token.

        ``options`` are per-file mpv options; "start"/"end" define a section (CD
        tracks), device options are set globally because loadfile does not accept them.
        """
        self._require()
        options = {k.replace("_", "-"): str(v) for k, v in (options or {}).items()}
        with self._lock:
            self._token += 1
            try:
                self._start = float(options.get("start", 0) or 0)
                self._end = float(options["end"]) if "end" in options else None
            except ValueError:
                self._start, self._end = 0.0, None
            self._last_pos_sent = -1.0
            for key in ("cdrom-device", "dvd-device", "bluray-device"):
                if key in options:
                    value = options.pop(key)
                    try:
                        self.mpv[key] = value
                    except Exception as exc:  # option missing in this libmpv build
                        raise RuntimeError(f"Diese libmpv-Version unterstützt „{key}“ nicht") from exc
            self.mpv.loadfile(url, "replace", **options)
            self.mpv.pause = False
            return self._token

    def set_pause(self, paused: bool) -> None:
        """Pauses or resumes playback."""
        self._require()
        self.mpv.pause = bool(paused)

    def stop(self) -> None:
        """Stops playback (events of the stopped entry are invalidated by the new token)."""
        if self.mpv is not None:
            with self._lock:
                self._token += 1
                self.mpv.command("stop")

    def seek(self, position: float) -> None:
        """Seeks to ``position`` seconds (relative to the start of the entry)."""
        self._require()
        try:
            self.mpv.command("seek", float(position) + self._start, "absolute+exact")
        except Exception:
            pass   # e.g. not seekable (live stream)

    def set_volume(self, volume: int) -> None:
        """Sets the volume (0–130 %) and stores it in the settings."""
        volume = max(0, min(130, int(volume)))
        self.settings.set("volume", volume)
        if self.mpv is not None:
            self.mpv.volume = volume

    def set_mute(self, mute: bool) -> None:
        """Mutes or unmutes."""
        self._require()
        self.mpv.mute = bool(mute)

    def shutdown(self) -> None:
        """Terminates libmpv (on exit)."""
        if self.mpv is not None:
            try:
                self.mpv.terminate()
            except Exception:
                pass
            self.mpv = None
