"""Converting media files with ffmpeg ("Konvertieren" page).

Each conversion is a job in its own thread that reports its progress over the event
bus (``convert.started`` / ``convert.progress`` / ``convert.finished``). Jobs run one
after the other (``MAX_PARALLEL``) so that several large videos do not slow each other
down. The source file is never changed: the result is written next to it or into the
chosen folder, under a new name if a file of that name already exists.

Target formats (``PROFILES``):

* audio: MP3, M4A (AAC), FLAC, Ogg Vorbis, Opus, WAV – from audio files and as
  soundtrack of videos ("Ton extrahieren")
* video: MP4 (H.264 or H.265), MKV (H.264), WebM (VP9) with optional downscaling, and
  "Container wechseln" (remux to MP4/MKV without re-encoding, fast and lossless)
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from mediaverse.core.formats import media_kind
from mediaverse.core.proc import NO_WINDOW, StderrTail
from mediaverse.server.events import EventBus

log = logging.getLogger("mediaverse.convert")

MAX_PARALLEL = 1


@dataclass(frozen=True)
class Profile:
    """A target format."""

    key: str
    label: str
    kind: str               # audio | video (what the result is)
    ext: str
    # ffmpeg arguments for the streams; "{abr}" is replaced by the audio bit rate
    args: tuple[str, ...]
    lossless: bool = False  # no quality setting (FLAC, WAV, remux)


PROFILES: dict[str, Profile] = {p.key: p for p in (
    Profile("mp3", "MP3", "audio", "mp3", ("-vn", "-c:a", "libmp3lame", "-b:a", "{abr}")),
    Profile("m4a", "M4A (AAC)", "audio", "m4a", ("-vn", "-c:a", "aac", "-b:a", "{abr}")),
    Profile("ogg", "Ogg Vorbis", "audio", "ogg", ("-vn", "-c:a", "libvorbis", "-b:a", "{abr}")),
    Profile("opus", "Opus", "audio", "opus", ("-vn", "-c:a", "libopus", "-b:a", "{abr}")),
    Profile("flac", "FLAC (verlustfrei)", "audio", "flac", ("-vn", "-c:a", "flac"), lossless=True),
    Profile("wav", "WAV (unkomprimiert)", "audio", "wav", ("-vn", "-c:a", "pcm_s16le"), lossless=True),
    Profile("mp4", "MP4 (H.264/AAC)", "video", "mp4",
            ("-c:v", "libx264", "-preset", "medium", "-crf", "{crf}", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "{abr}", "-movflags", "+faststart")),
    Profile("mp4-h265", "MP4 (H.265/HEVC, kleinere Dateien)", "video", "mp4",
            ("-c:v", "libx265", "-preset", "medium", "-crf", "{crf265}", "-pix_fmt", "yuv420p", "-tag:v", "hvc1",
             "-c:a", "aac", "-b:a", "{abr}", "-movflags", "+faststart")),
    Profile("mkv", "MKV (H.264/AAC)", "video", "mkv",
            ("-c:v", "libx264", "-preset", "medium", "-crf", "{crf}", "-c:a", "aac", "-b:a", "{abr}",
             "-c:s", "copy")),
    Profile("webm", "WebM (VP9/Opus)", "video", "webm",
            ("-c:v", "libvpx-vp9", "-crf", "{crfvp9}", "-b:v", "0", "-row-mt", "1",
             "-c:a", "libopus", "-b:a", "{abr}")),
    Profile("remux-mp4", "MP4 – nur Container wechseln (ohne Neukodierung)", "video", "mp4",
            ("-map", "0:v?", "-map", "0:a?", "-c", "copy", "-movflags", "+faststart"), lossless=True),
    Profile("remux-mkv", "MKV – nur Container wechseln (ohne Neukodierung)", "video", "mkv",
            ("-map", "0", "-c", "copy"), lossless=True),
)}

# Quality levels: audio bit rate and the constant-quality values of the video encoders
QUALITIES = {
    "high": {"label": "Hoch", "abr": "256k", "crf": "19", "crf265": "22", "crfvp9": "28"},
    "medium": {"label": "Mittel", "abr": "192k", "crf": "23", "crf265": "26", "crfvp9": "33"},
    "small": {"label": "Klein", "abr": "128k", "crf": "27", "crf265": "30", "crfvp9": "38"},
}

# Maximum picture height for videos ("" = keep the size)
HEIGHTS = {"": "Originalgröße", "2160": "höchstens 2160p (4K)", "1080": "höchstens 1080p",
           "720": "höchstens 720p", "480": "höchstens 480p"}


class ConvertCancelled(Exception):
    pass


@dataclass
class ConvertJob:
    """A waiting, running or finished conversion."""

    id: str
    source: str
    target: str
    profile: str
    quality: str = "medium"
    height: str = ""
    status: str = "waiting"          # waiting | running | done | failed | cancelled
    progress: float = 0.0            # 0 … 1 (0 while the duration is unknown)
    duration: float = 0.0            # of the source in seconds
    speed: str = ""                  # ffmpeg's speed ("2.3x")
    error: str = ""
    started: float = field(default_factory=time.time)
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _proc: subprocess.Popen | None = field(default=None, repr=False)

    def to_dict(self) -> dict:
        prof = PROFILES.get(self.profile)
        return {"id": self.id, "source": self.source, "target": self.target, "profile": self.profile,
                "label": prof.label if prof else self.profile, "status": self.status,
                "progress": round(self.progress, 4), "duration": self.duration, "speed": self.speed,
                "error": self.error, "name": Path(self.source).name}


def ffmpeg_args(source: str, target: str, profile: Profile, quality: str = "medium", height: str = "") -> list[str]:
    """Command line of a conversion (without the ffmpeg executable; separate for tests)."""
    q = QUALITIES.get(quality, QUALITIES["medium"])
    args = ["-hide_banner", "-nostdin", "-y", "-i", source]
    # leave out cover pictures and data streams unless the profile maps streams itself
    if profile.kind == "audio":
        args += ["-map", "0:a:0"]
    elif not profile.key.startswith("remux"):
        args += ["-map", "0:v:0", "-map", "0:a?"]
        if profile.key == "mkv":
            args += ["-map", "0:s?"]
    args += [a.format(**q) for a in profile.args]
    if profile.kind == "video" and height and not profile.key.startswith("remux"):
        # only shrink (never enlarge); width divisible by 2 as the encoders require
        args += ["-vf", f"scale=-2:'min({int(height)},ih)'"]
    args += ["-map_metadata", "0", "-progress", "pipe:1", "-nostats", target]
    return args


def target_path(source: str, profile: Profile, folder: str = "") -> Path:
    """Free file name for the result: "<name>.<ext>", or "<name> (2).<ext>" etc."""
    src = Path(source)
    base = (Path(folder) if folder else src.parent) / f"{src.stem}.{profile.ext}"
    candidate, n = base, 2
    while candidate.exists() or candidate.resolve() == src.resolve():
        candidate = base.with_name(f"{src.stem} ({n}).{profile.ext}")
        n += 1
    return candidate


def media_duration(path: str) -> float:
    """Duration in seconds via ffprobe (0 if unknown)."""
    exe = shutil.which("ffprobe")
    if not exe:
        return 0.0
    try:
        out = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW).stdout
        return float(out.strip() or 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


class Converter:
    """Manages the conversion jobs."""

    def __init__(self, bus: EventBus, library=None) -> None:  # noqa: ANN001
        self.bus = bus
        self.library = library
        self.jobs: dict[str, ConvertJob] = {}
        self._slots = threading.Semaphore(MAX_PARALLEL)

    @staticmethod
    def available() -> bool:
        return shutil.which("ffmpeg") is not None

    @staticmethod
    def options() -> dict:
        """Formats, qualities and sizes for the page."""
        return {"profiles": [{"key": p.key, "label": p.label, "kind": p.kind, "lossless": p.lossless}
                             for p in PROFILES.values()],
                "qualities": {k: v["label"] for k, v in QUALITIES.items()}, "heights": HEIGHTS,
                "available": Converter.available()}

    def start(self, paths: list[str], profile: str, quality: str = "medium", height: str = "",
              folder: str = "", add_to_library: bool = False) -> list[dict]:
        """Queues conversions of the given files; returns the new jobs."""
        if not self.available():
            raise RuntimeError("ffmpeg ist nicht installiert – ohne ffmpeg ist keine Umwandlung möglich.")
        prof = PROFILES.get(profile)
        if prof is None:
            raise ValueError("Unbekanntes Zielformat")
        if folder:
            Path(folder).mkdir(parents=True, exist_ok=True)
        jobs = []
        reserved: set[Path] = set()
        for p in paths:
            src = Path(p)
            if not src.is_file():
                raise ValueError(f"Datei nicht gefunden: {p}")
            if prof.kind == "video" and media_kind(src.name) == "audio":
                raise ValueError(f"„{src.name}“ ist eine Audiodatei und lässt sich nicht in ein Videoformat umwandeln.")
            target = target_path(p, prof, folder)
            n = 2
            while target in reserved:   # two sources with the same name in one batch
                target = target.with_name(f"{src.stem} ({n}).{prof.ext}")
                n += 1
            reserved.add(target)
            job = ConvertJob(id=uuid.uuid4().hex[:12], source=str(src), target=str(target), profile=prof.key,
                             quality=quality if quality in QUALITIES else "medium",
                             height=height if height in HEIGHTS else "")
            self.jobs[job.id] = job
            self.bus.publish("convert.started", job.to_dict())
            threading.Thread(target=self._run, args=(job, add_to_library), daemon=True).start()
            jobs.append(job.to_dict())
        return jobs

    def cancel(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        job._cancel.set()
        if job._proc is not None and job._proc.poll() is None:
            job._proc.terminate()
        return job.to_dict()

    def cancel_all(self) -> None:
        for job_id in list(self.jobs):
            self.cancel(job_id)

    def clear(self) -> None:
        """Forgets the finished jobs."""
        self.jobs = {k: j for k, j in self.jobs.items() if j.status in ("waiting", "running")}

    def list(self) -> list[dict]:
        return [j.to_dict() for j in self.jobs.values()]

    # ------------------------------------------------------------------ worker
    def _run(self, job: ConvertJob, add_to_library: bool) -> None:
        with self._slots:
            try:
                if job._cancel.is_set():
                    raise ConvertCancelled()
                job.status = "running"
                job.duration = media_duration(job.source)
                self.bus.publish("convert.progress", job.to_dict())
                self._ffmpeg(job)
                job.status, job.progress = "done", 1.0
                if add_to_library and self.library is not None:
                    try:
                        self.library.add_files([job.target])
                    except Exception:  # noqa: BLE001
                        log.warning("Umgewandelte Datei nicht in die Mediathek übernommen", exc_info=True)
            except Exception as exc:  # noqa: BLE001
                if job._cancel.is_set() or isinstance(exc, ConvertCancelled):
                    job.status = "cancelled"
                else:
                    job.status, job.error = "failed", str(exc)
                    log.warning("Umwandlung fehlgeschlagen (%s): %s", job.source, exc)
                Path(job.target).unlink(missing_ok=True)   # no half-written results
        self.bus.publish("convert.finished", job.to_dict())

    def _ffmpeg(self, job: ConvertJob) -> None:
        prof = PROFILES[job.profile]
        cmd = [shutil.which("ffmpeg") or "ffmpeg"] + ffmpeg_args(job.source, job.target, prof, job.quality, job.height)
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                creationflags=NO_WINDOW)
        job._proc = proc
        tail = StderrTail(proc)
        last = 0.0
        for raw in iter(proc.stdout.readline, b""):   # "-progress pipe:1": key=value lines
            key, _, value = raw.decode("utf-8", "replace").strip().partition("=")
            if key == "out_time_us" and job.duration and value.isdigit():
                job.progress = min(0.999, int(value) / 1e6 / job.duration)
            elif key == "speed":
                job.speed = value.strip()
            now = time.monotonic()
            if key == "progress" and now - last > 0.5:
                last = now
                self.bus.publish("convert.progress", job.to_dict())
        code = proc.wait()
        if job._cancel.is_set():
            raise ConvertCancelled()
        if code != 0:
            lines = [ln for ln in tail.lines() if not ln.startswith(("Press [q]", "frame="))]
            raise RuntimeError(lines[-1] if lines else f"ffmpeg beendet mit Code {code}")
