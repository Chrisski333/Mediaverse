"""Downloads of videos and audio from portals and media libraries with yt-dlp.

A download runs in its own thread and reports its progress over the event bus
(``download.started`` / ``download.progress`` / ``download.finished``). Video is saved
as MP4 (picture and sound merged by ffmpeg when they come separately), audio as M4A/MP3
(converted by ffmpeg when needed). Without ffmpeg yt-dlp picks a format that needs no
merging. Live streams are refused – they can be recorded instead (key R).
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from mediaverse.core import online
from mediaverse.server.events import EventBus

log = logging.getLogger("mediaverse.download")

# Prefer H.264/AAC (plays everywhere, also directly in Mediaverse), at most 1080p
VIDEO_FORMAT = ("bv*[vcodec^=avc1][height<=1080]+ba[acodec^=mp4a]/bv*[height<=1080]+ba"
                "/b[height<=1080]/bv*+ba/b")
VIDEO_FORMAT_SINGLE = "b[height<=1080]/b"           # without ffmpeg: no merging possible
AUDIO_FORMAT = "ba[acodec^=mp4a]/ba/b"


class DownloadCancelled(Exception):
    pass


@dataclass
class Download:
    """A running or finished download."""

    id: str
    url: str
    title: str
    mode: str                               # video | audio
    folder: Path
    status: str = "starting"                # starting | downloading | processing | done | failed | cancelled
    progress: float = 0.0                   # 0 … 1
    speed: float = 0.0                      # bytes per second
    eta: float | None = None
    path: str = ""
    error: str = ""
    started: float = field(default_factory=time.time)
    _before: set = field(default_factory=set, repr=False)     # files in the folder before the start
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _last_event: float = field(default=0.0, repr=False)

    def to_dict(self) -> dict:
        return {"id": self.id, "url": self.url, "title": self.title, "mode": self.mode, "status": self.status,
                "progress": round(self.progress, 4), "speed": self.speed, "eta": self.eta, "path": self.path,
                "error": self.error, "folder": str(self.folder)}


def ydl_options(mode: str, folder: Path, has_ffmpeg: bool) -> dict:
    """yt-dlp options for a download (separate for testing)."""
    opts = online.ydl_params(
        skip_download=False, noplaylist=True, windowsfilenames=True, continuedl=True, overwrites=False,
        outtmpl={"default": str(folder / "%(title).150B.%(ext)s")},
        paths={"home": str(folder), "temp": str(folder)},
    )
    if mode == "audio":
        opts["format"] = AUDIO_FORMAT
        if has_ffmpeg:
            # M4A stays AAC without re-encoding; other codecs become MP3
            opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "m4a", "preferredquality": "0"},
                                      {"key": "FFmpegMetadata"}]
    else:
        opts["format"] = VIDEO_FORMAT if has_ffmpeg else VIDEO_FORMAT_SINGLE
        if has_ffmpeg:
            opts["merge_output_format"] = "mp4"
            opts["postprocessors"] = [{"key": "FFmpegMetadata"}]
    return opts


class Downloader:
    """Manages downloads (several at the same time)."""

    def __init__(self, bus: EventBus, settings, library=None, ydl_factory=None) -> None:  # noqa: ANN001
        self.bus = bus
        self.settings = settings
        self.library = library
        self.jobs: dict[str, Download] = {}
        self._ydl_factory = ydl_factory      # replaceable in tests

    def folder(self) -> Path:
        return Path(self.settings.get("download_folder"))

    def start(self, url: str, mode: str = "video", title: str = "") -> dict:
        if not online.available() and self._ydl_factory is None:
            raise RuntimeError("yt-dlp ist nicht installiert.")
        if not url.startswith(("http://", "https://")):
            raise ValueError("Nur Adressen aus dem Internet lassen sich herunterladen.")
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        job = Download(id=uuid.uuid4().hex[:12], url=url, title=title or url, mode="audio" if mode == "audio" else "video",
                       folder=folder)
        self.jobs[job.id] = job
        self.bus.publish("download.started", job.to_dict())
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return job.to_dict()

    def cancel(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        job._cancel.set()
        return job.to_dict()

    def cancel_all(self) -> None:
        for job in self.jobs.values():
            job._cancel.set()

    def list(self) -> list[dict]:
        return [j.to_dict() for j in self.jobs.values()]

    # ------------------------------------------------------------------ worker
    def _hook(self, job: Download, d: dict) -> None:
        if job._cancel.is_set():
            raise DownloadCancelled()
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            frag = d.get("fragment_count")
            if total:
                job.progress = min(1.0, (d.get("downloaded_bytes") or 0) / total)
            elif frag:
                job.progress = min(1.0, (d.get("fragment_index") or 0) / frag)
            job.speed = d.get("speed") or 0.0
            job.eta = d.get("eta")
            job.status = "downloading"
        elif d.get("status") == "finished":
            job.status = "processing"
        now = time.monotonic()
        if now - job._last_event > 0.5:
            job._last_event = now
            self.bus.publish("download.progress", job.to_dict())

    def _postprocess_hook(self, job: Download, d: dict) -> None:
        if job._cancel.is_set():
            raise DownloadCancelled()
        if d.get("status") == "finished":
            path = (d.get("info_dict") or {}).get("filepath")
            if path:
                job.path = path

    def _run(self, job: Download) -> None:
        has_ffmpeg = bool(shutil.which("ffmpeg"))
        job._before = set(job.folder.iterdir())
        try:
            factory = self._ydl_factory
            if factory is None:
                from yt_dlp import YoutubeDL as factory  # noqa: N813
            opts = ydl_options(job.mode, job.folder, has_ffmpeg)
            opts["progress_hooks"] = [lambda d: self._hook(job, d)]
            opts["postprocessor_hooks"] = [lambda d: self._postprocess_hook(job, d)]
            with factory(opts) as ydl:
                info = ydl.extract_info(job.url, download=False)
                if info.get("_type") in ("playlist", "multi_video") or info.get("entries") is not None:
                    raise RuntimeError("Bitte eine einzelne Sendung bzw. ein einzelnes Video öffnen.")
                if info.get("is_live"):
                    raise RuntimeError("Livestreams lassen sich nicht herunterladen – dafür gibt es den "
                                       "Mitschnitt (Taste R).")
                job.title = info.get("title") or job.title
                self.bus.publish("download.progress", job.to_dict())
                info = ydl.process_ie_result(info, download=True)
                if not job.path:
                    requested = info.get("requested_downloads") or [{}]
                    job.path = requested[-1].get("filepath") or info.get("filepath") or ydl.prepare_filename(info)
            if not job.path or not Path(job.path).exists():
                raise RuntimeError("Die heruntergeladene Datei wurde nicht gefunden.")
            job.status, job.progress = "done", 1.0
            if self.library is not None and self.settings.get("download_add_to_library"):
                try:
                    self.library.add_files([job.path])
                except Exception:  # noqa: BLE001
                    log.warning("Download konnte nicht in die Mediathek übernommen werden", exc_info=True)
        except Exception as exc:  # noqa: BLE001
            msg = str(exc).replace("ERROR: ", "")
            if job._cancel.is_set() or isinstance(exc, DownloadCancelled):
                job.status = "cancelled"
                self._remove_partial(job)
            else:
                if "DRM" in msg:
                    msg = "Dieser Inhalt ist kopiergeschützt (DRM) und kann nicht heruntergeladen werden."
                job.status, job.error = "failed", msg
                log.warning("Download fehlgeschlagen (%s): %s", job.url, msg)
        self.bus.publish("download.finished", job.to_dict())

    @staticmethod
    def _remove_partial(job: Download) -> None:
        """Deletes the unfinished files a cancelled download left behind (``*.part`` etc.)."""
        for f in set(job.folder.iterdir()) - job._before:
            if f.suffix in (".part", ".ytdl", ".temp") or ".part-Frag" in f.name:
                f.unlink(missing_ok=True)
