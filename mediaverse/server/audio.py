"""Audio-Wiedergabe (Musik, Audio-CD, Radio) mit libmpv im Backend.

Die Warteschlange verwaltet die Oberfläche; dieses Modul spielt jeweils einen
Eintrag und meldet Position, Dauer, Titelende usw. über den EventBus.
"""

from __future__ import annotations

import os
import threading
from typing import Any

from mediaverse.core.mpv_backend import STREAM_USER_AGENT, import_error, install_hint, load_mpv
from mediaverse.server.events import EventBus


def extra_mpv_options() -> dict[str, str]:
    """Zusätzliche Optionen zur Fehlersuche, z. B. MEDIAVERSE_MPV_OPTS="ao=null"."""
    opts = {}
    for pair in filter(None, os.environ.get("MEDIAVERSE_MPV_OPTS", "").split(",")):
        key, _, value = pair.partition("=")
        opts[key.strip().replace("-", "_")] = value.strip()
    return opts


class AudioEngine:
    def __init__(self, bus: EventBus, settings) -> None:  # noqa: ANN001
        self.bus = bus
        self.settings = settings
        self.mpv = None
        self.error: str | None = None
        self._lock = threading.RLock()
        self._start = 0.0          # Startversatz (CD-Titel = Ausschnitt der gesamten Disc)
        self._end: float | None = None
        self._last_pos_sent = -1.0
        self._token = 0            # erhöht sich pro geladenem Eintrag
        self.cdda_supported = False  # kann diese libmpv Audio-CDs (cdda://) lesen?
        mpv_mod = load_mpv()
        if mpv_mod is None:
            self.error = f"libmpv konnte nicht geladen werden ({import_error()}). {install_hint()}"
            return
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
        except Exception as exc:  # pragma: no cover - abhängig vom libmpv-Build
            self.error = f"libmpv konnte nicht initialisiert werden: {exc}"
            return
        m = self.mpv
        try:
            m["cdrom-device"]   # existiert nur, wenn libmpv mit libcdio gebaut wurde
            self.cdda_supported = True
        except Exception:
            self.cdda_supported = False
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
            if reason == 0:
                self.bus.publish("audio.ended", {"token": self._token})
            elif reason == 4:
                self.bus.publish("audio.error", {"token": self._token,
                                                 "message": "Datei konnte nicht abgespielt werden"})

        @m.event_callback("file-loaded")
        def _loaded(_event):  # noqa: ANN001
            self.bus.publish("audio.loaded", {"token": self._token})

    # ------------------------------------------------------------------ Rückrufe

    def _on_pos(self, _name, value) -> None:  # noqa: ANN001
        if value is None:
            return
        pos = max(0.0, float(value) - self._start)
        if abs(pos - self._last_pos_sent) >= 0.25:
            self._last_pos_sent = pos
            self.bus.publish("audio.position", round(pos, 2))

    def _on_duration(self, _name, value) -> None:  # noqa: ANN001
        dur = (self._end - self._start) if self._end is not None else float(value or 0)
        self.bus.publish("audio.duration", round(dur, 2))

    def _on_tracks(self, _name, tracks) -> None:  # noqa: ANN001
        has_video = any(t.get("type") == "video" and not t.get("albumart") for t in tracks or [])
        self.bus.publish("audio.hasVideo", has_video)

    # ------------------------------------------------------------------ Steuerung

    def status(self) -> dict:
        if self.mpv is None:
            return {"available": False, "error": self.error}
        return {"available": True, "volume": int(self.mpv.volume or 0), "mute": bool(self.mpv.mute)}

    def _require(self) -> None:
        if self.mpv is None:
            raise RuntimeError(self.error or "libmpv nicht verfügbar")

    def load(self, url: str, options: dict | None = None) -> int:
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
                    except Exception as exc:  # Option fehlt in diesem libmpv-Build
                        raise RuntimeError(f"Diese libmpv-Version unterstützt „{key}“ nicht") from exc
            self.mpv.loadfile(url, "replace", **options)
            self.mpv.pause = False
            return self._token

    def set_pause(self, paused: bool) -> None:
        self._require()
        self.mpv.pause = bool(paused)

    def stop(self) -> None:
        if self.mpv is not None:
            self._token += 1
            self.mpv.command("stop")

    def seek(self, position: float) -> None:
        self._require()
        try:
            self.mpv.command("seek", float(position) + self._start, "absolute+exact")
        except Exception:
            pass

    def set_volume(self, volume: int) -> None:
        volume = max(0, min(130, int(volume)))
        self.settings.set("volume", volume)
        if self.mpv is not None:
            self.mpv.volume = volume

    def set_mute(self, mute: bool) -> None:
        self._require()
        self.mpv.mute = bool(mute)

    def shutdown(self) -> None:
        if self.mpv is not None:
            try:
                self.mpv.terminate()
            except Exception:
                pass
            self.mpv = None
