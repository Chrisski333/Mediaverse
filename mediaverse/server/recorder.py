"""Mitschnitte von Radio- und TV-Streams.

Ein Mitschnitt läuft unabhängig von der Wiedergabe (eigene Verbindung zum Sender), damit
man während der Aufnahme umschalten kann.

* Mit ffmpeg: Der Stream wird ohne Neukodierung gespeichert (``-c copy``) – verlustfrei und
  sparsam. Das Format richtet sich nach dem Inhalt: MP3/AAC/Ogg/FLAC bei Radio, MPEG-TS
  bzw. Matroska bei TV. Alle Formate bleiben auch bei einem Abbruch abspielbar.
* Ohne ffmpeg: libmpv schreibt den Stream mit (``stream-record``) in Matroska (MKA/MKV).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from mediaverse.core.mpv_backend import STREAM_USER_AGENT, load_mpv
from mediaverse.core.proc import NO_WINDOW
from mediaverse.core.ripper import sanitize
from mediaverse.server.events import EventBus

AUDIO_EXT = {"mp3": "mp3", "aac": "aac", "opus": "ogg", "vorbis": "ogg", "flac": "flac"}
TS_VIDEO = {"h264", "hevc", "mpeg2video"}
TS_AUDIO = {"aac", "mp3", "ac3", "eac3", "mp2"}


@dataclass
class Recording:
    id: str
    title: str
    kind: str
    url: str
    path: Path
    started: float
    method: str = ""
    status: str = "recording"           # recording | stopped | failed
    error: str = ""
    _stop: threading.Event = field(default_factory=threading.Event, repr=False)
    _proc: subprocess.Popen | None = field(default=None, repr=False)
    _player: object | None = field(default=None, repr=False)

    def to_dict(self) -> dict:
        size = self.path.stat().st_size if self.path.exists() else 0
        return {"id": self.id, "title": self.title, "kind": self.kind, "url": self.url, "path": str(self.path),
                "started": self.started, "seconds": round(time.time() - self.started, 1),
                "bytes": size, "status": self.status, "error": self.error, "method": self.method}


def _probe_codecs(url: str, headers: dict) -> tuple[str | None, str | None]:
    exe = shutil.which("ffprobe")
    if not exe:
        return None, None
    cmd = [exe, "-v", "error", "-user_agent", headers.get("user-agent") or STREAM_USER_AGENT]
    if headers.get("referrer"):
        cmd += ["-headers", f"Referer: {headers['referrer']}\r\n"]
    cmd += ["-show_entries", "stream=codec_type,codec_name", "-of", "json", url]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL,
                             creationflags=NO_WINDOW).stdout
        streams = json.loads(out or "{}").get("streams", [])
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, None
    video = next((s.get("codec_name") for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s.get("codec_name") for s in streams if s.get("codec_type") == "audio"), None)
    return video, audio


def choose_extension(kind: str, video: str | None, audio: str | None, ffmpeg: bool) -> str:
    if not ffmpeg:
        return "mkv" if kind == "tv" else "mka"
    if video:
        return "ts" if video in TS_VIDEO and (audio is None or audio in TS_AUDIO) else "mkv"
    if kind == "tv" and video is None and audio is None:
        return "ts"                      # unbekannt: MPEG-TS verträgt die üblichen TV-Formate
    return AUDIO_EXT.get(audio or "", "mka")


def readable_title(title: str, url: str) -> str:
    """Für Streams ohne Sendernamen: Dateiname bzw. Host statt der ganzen Adresse."""
    if title and "://" not in title:
        return title
    parsed = urlparse(url)
    stem = Path(parsed.path).stem
    if stem and stem.lower() not in {"index", "playlist", "master", "live", "stream", "listen", "chunklist"}:
        return stem
    return parsed.hostname or "Mitschnitt"


class Recorder:
    def __init__(self, bus: EventBus, settings, library=None) -> None:  # noqa: ANN001
        self.bus = bus
        self.settings = settings
        self.library = library
        self.jobs: dict[str, Recording] = {}
        self._lock = threading.Lock()

    def folder(self) -> Path:
        folder = Path(self.settings.get("record_folder")).expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def list(self) -> list[dict]:
        with self._lock:
            return [j.to_dict() for j in self.jobs.values()]

    def start(self, url: str, title: str, kind: str = "radio", options: dict | None = None) -> dict:
        options = {k.replace("_", "-"): v for k, v in (options or {}).items()}
        headers = {"user-agent": options.get("user-agent", ""), "referrer": options.get("referrer", "")}
        ffmpeg = shutil.which("ffmpeg")
        video, audio = _probe_codecs(url, headers) if ffmpeg else (None, None)
        ext = choose_extension(kind, video, audio, bool(ffmpeg))
        stamp = datetime.now().strftime("%Y-%m-%d %H-%M-%S")
        title = readable_title(title, url)
        name = sanitize(f"{title} {stamp}", "Mitschnitt")
        job = Recording(uuid.uuid4().hex[:12], title or url, kind, url, self.folder() / f"{name}.{ext}", time.time())
        if ffmpeg:
            self._start_ffmpeg(job, ffmpeg, headers, has_video=bool(video))
        else:
            self._start_mpv(job, headers)
        with self._lock:
            self.jobs[job.id] = job
        threading.Thread(target=self._watch, args=(job,), daemon=True).start()
        self.bus.publish("record.started", job.to_dict())
        return job.to_dict()

    def _start_ffmpeg(self, job: Recording, exe: str, headers: dict, has_video: bool) -> None:
        job.method = "ffmpeg"
        cmd = [exe, "-hide_banner", "-loglevel", "error", "-y",
               "-user_agent", headers.get("user-agent") or STREAM_USER_AGENT]
        if headers.get("referrer"):
            cmd += ["-headers", f"Referer: {headers['referrer']}\r\n"]
        if job.url.startswith(("http://", "https://")):
            cmd += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "10"]
        cmd += ["-i", job.url]
        if has_video or job.kind == "tv":
            cmd += ["-map", "0:v:0?", "-map", "0:a:0?"]
        else:
            cmd += ["-map", "0:a:0?", "-vn"]
        cmd += ["-c", "copy", "-sn", "-dn"]
        if job.path.suffix == ".aac":
            cmd += ["-f", "adts"]
        cmd.append(str(job.path))
        job._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, creationflags=NO_WINDOW)

    def _start_mpv(self, job: Recording, headers: dict) -> None:
        mpv_mod = load_mpv()
        if mpv_mod is None:
            raise RuntimeError("Für Mitschnitte wird ffmpeg oder libmpv benötigt.")
        job.method = "mpv"
        opts = {"vo": "null", "ao": "null", "idle": "yes", "ytdl": "no", "stream_record": str(job.path),
                "user_agent": headers.get("user-agent") or STREAM_USER_AGENT, "cache": "yes"}
        if headers.get("referrer"):
            opts["referrer"] = headers["referrer"]
        if job.kind != "tv":
            opts["vid"] = "no"
        player = mpv_mod.MPV(**opts)

        @player.event_callback("end-file")
        def _ended(event):  # noqa: ANN001
            if getattr(getattr(event, "data", None), "reason", 0) == 4:
                job.error = "Stream konnte nicht geöffnet werden"
            job._stop.set()

        player.play(job.url)
        job._player = player

    def _watch(self, job: Recording) -> None:
        """Meldet den Fortschritt und räumt auf, wenn der Mitschnitt endet."""
        while not job._stop.wait(1.0):
            if job._proc is not None and job._proc.poll() is not None:
                if job._proc.returncode not in (0, 255) and not job.error:
                    err = (job._proc.stderr.read() or b"").decode("utf-8", "replace").strip()
                    job.error = err.splitlines()[-1] if err else f"ffmpeg beendet (Code {job._proc.returncode})"
                break
            self.bus.publish("record.progress", job.to_dict())
        self._finish(job)

    def stop(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        job._stop.set()
        self._finish(job)
        return job.to_dict()

    def _finish(self, job: Recording) -> None:
        with self._lock:
            if job.status != "recording":
                return
            job.status = "stopping"
        if job._proc is not None and job._proc.poll() is None:
            try:
                job._proc.stdin.write(b"q")       # ffmpeg schließt die Datei sauber ab
                job._proc.stdin.flush()
                job._proc.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                job._proc.kill()
        if job._player is not None:
            try:
                job._player.terminate()
            except Exception:
                pass
        ok = job.path.exists() and job.path.stat().st_size > 0
        job.status = "stopped" if ok else "failed"
        if not ok and not job.error:
            job.error = "Es wurden keine Daten empfangen."
        if not ok:
            job.path.unlink(missing_ok=True)
        elif self.library is not None:
            try:
                self.library.add_files([job.path])
            except Exception:
                pass
        self.bus.publish("record.stopped", job.to_dict())

    def stop_all(self) -> None:
        for job_id in [j.id for j in self.jobs.values() if j.status == "recording"]:
            self.stop(job_id)
