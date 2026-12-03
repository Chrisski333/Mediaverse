"""Video für die Electron-Oberfläche: Analyse, Direktwiedergabe oder Live-Umwandlung.

Chromium (und damit Electron) spielt nur wenige Formate selbst ab (MP4/WebM mit
H.264/VP9/AV1, AAC/MP3/Opus). Alles andere – MKV/AVI/WMV, AC3/DTS-Ton, MPEG-2,
DVDs (dvd://), Blu-rays (bd://), Untertitel – wird hier mit libmpv (bzw. ffmpeg
für reines Umpacken) live in fragmentiertes MP4 (H.264/AAC) umgewandelt.
"""

from __future__ import annotations

import hashlib
import logging
from functools import lru_cache
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from mediaverse.core.mpv_backend import STREAM_USER_AGENT, load_mpv
from mediaverse.core.proc import NO_WINDOW
from mediaverse.paths import data_dir
from mediaverse.server.audio import extra_mpv_options

log = logging.getLogger("mediaverse.video")

DIRECT_VIDEO = {"h264", "vp8", "vp9", "av1"}
DIRECT_AUDIO = {"aac", "mp3", "opus", "vorbis", "flac"}
MP4_FORMATS = {"mov,mp4,m4a,3gp,3g2,mj2", "mp4", "mov"}
WEBM_FORMATS = {"matroska,webm", "webm"}
MP4_EXTS = {".mp4", ".m4v", ".mov"}
WEBM_EXTS = {".webm"}

FRAG_MP4 = "movflags=+frag_keyframe+empty_moov+default_base_moof"


# --------------------------------------------------------------------------- Analyse

def probe(url: str, options: dict | None = None, timeout: float = 25.0) -> dict:
    """Liest Spuren, Dauer, Kapitel und Disc-Titel mit libmpv."""
    mpv_mod = load_mpv()
    if mpv_mod is None:
        raise RuntimeError("libmpv nicht verfügbar")
    opts = {"vo": "null", "ao": "null", "pause": "yes", "ytdl": "no", "idle": "yes",
            "user_agent": STREAM_USER_AGENT}
    for key, value in (options or {}).items():
        opts[key.replace("-", "_")] = str(value)
    loaded = threading.Event()
    failed: list[str] = []
    log: list[str] = []
    player = mpv_mod.MPV(log_handler=lambda level, prefix, text: level in ("error", "fatal")
                         and log.append(f"{prefix}: {text.strip()}"), loglevel="error", **opts)
    try:
        @player.event_callback("file-loaded")
        def _ok(_e):  # noqa: ANN001
            loaded.set()

        @player.event_callback("end-file")
        def _end(event):  # noqa: ANN001
            if getattr(getattr(event, "data", None), "reason", 0) == 4:
                failed.append("Medium konnte nicht geöffnet werden")
            loaded.set()

        player.play(url)
        if not loaded.wait(timeout):
            raise TimeoutError("Zeitüberschreitung beim Öffnen des Mediums")
        if failed:
            raise RuntimeError(failed[0] + (f" ({" | ".join(log[-4:])})" if log else ""))

        def get(name, default=None):  # noqa: ANN001, ANN202
            try:
                value = getattr(player, name.replace("-", "_"))
                return default if value is None else value
            except Exception:
                return default

        tracks = [
            {k: t.get(k) for k in ("id", "type", "lang", "title", "codec", "default", "external",
                                   "albumart", "demux-w", "demux-h", "demux-channel-count")}
            for t in get("track-list", [])
        ]
        titles = []
        for t in get("disc-title-list", []) or []:
            titles.append({"id": t.get("id"), "length": t.get("length")})
        info = {
            "duration": get("duration"),
            "format": get("file-format", ""),
            "tracks": tracks,
            "chapters": [{"title": c.get("title"), "time": c.get("time")} for c in get("chapter-list", [])],
            "disc_titles": int(get("disc-titles", 0) or 0),
            "disc_title": get("disc-title"),
            "disc_title_list": titles,
            "seekable": bool(get("seekable", False)),
        }
    finally:
        try:
            player.terminate()
        except Exception:
            pass
    info["direct"] = direct_playable(url, info)
    video = [t for t in info["tracks"] if t["type"] == "video" and not t.get("albumart")]
    info["has_video"] = bool(video)
    info["video_codec"] = video[0]["codec"] if video else None
    return info


def direct_playable(url: str, info: dict) -> bool:
    """True, wenn Chromium die Quelle ohne Umwandlung abspielen kann."""
    if url.startswith(("dvd://", "bd://", "cdda://")):
        return False
    ext = Path(url.split("?", 1)[0]).suffix.lower()
    fmt = (info.get("format") or "").lower()
    video = [t for t in info["tracks"] if t["type"] == "video" and not t.get("albumart")]
    audio = [t for t in info["tracks"] if t["type"] == "audio"]
    if len(video) != 1 or len(audio) > 1:
        return False  # mehrere Tonspuren lassen sich nur über die Umwandlung wählen
    vcodec = (video[0].get("codec") or "").lower()
    acodec = (audio[0].get("codec") or "").lower() if audio else ""
    if vcodec not in DIRECT_VIDEO or (acodec and acodec not in DIRECT_AUDIO):
        return False
    if ext in MP4_EXTS or fmt in MP4_FORMATS:
        return vcodec in {"h264", "av1", "vp9"}
    if ext in WEBM_EXTS or (fmt in WEBM_FORMATS and ext == ".webm"):
        return vcodec in {"vp8", "vp9", "av1"} and acodec in {"", "opus", "vorbis"}
    return False


# --------------------------------------------------------------------------- Umwandlung

class TranscodeSessions:
    """Merkt sich angeforderte Umwandlungen; der Stream startet beim Abruf."""

    def __init__(self) -> None:
        self._specs: dict[str, dict] = {}
        self._active: dict[str, Callable[[], None]] = {}
        self._lock = threading.Lock()

    def create(self, spec: dict) -> str:
        sid = uuid.uuid4().hex
        with self._lock:
            self._specs[sid] = spec
            if len(self._specs) > 50:
                for old in list(self._specs)[:-50]:
                    self._specs.pop(old, None)
        return sid

    def get(self, sid: str) -> dict | None:
        with self._lock:
            return self._specs.get(sid)

    def stop_all(self) -> None:
        with self._lock:
            stoppers = list(self._active.values())
        for stop in stoppers:
            stop()

    def register(self, sid: str, stop: Callable[[], None]) -> None:
        with self._lock:
            self._active[sid] = stop

    def unregister(self, sid: str) -> None:
        with self._lock:
            self._active.pop(sid, None)


def _spec_headers(spec: dict) -> dict:
    """Anfrage-Header aus der Senderliste (Optionen) bzw. von yt-dlp (headers)."""
    headers = {k.lower(): v for k, v in (spec.get("headers") or {}).items()}
    opts = spec.get("options") or {}
    for key, header in (("user-agent", "user-agent"), ("user_agent", "user-agent"), ("referrer", "referer")):
        if opts.get(key):
            headers[header] = opts[key]
    return headers


def _ffmpeg_remux_cmd(spec: dict, encoder: tuple[str, str] | None = None) -> list[str] | None:
    """H.264-Video unverändert übernehmen, nur den Ton umwandeln (spart viel Rechenzeit).

    Mit ``audio_url`` (z. B. YouTube: Bild und Ton getrennt) werden beide Quellen zusammengeführt.
    """
    exe = shutil.which("ffmpeg")
    url = spec["url"]
    if not exe or spec.get("sid") not in (None, "no"):
        return None
    if encoder is None and spec.get("video_codec") != "h264":
        return None   # Umpacken nur bei H.264; sonst mit Encoder umwandeln
    if url.startswith(("dvd://", "bd://", "cdda://")):
        return None
    headers = _spec_headers(spec)

    def source(u: str) -> list[str]:
        args: list[str] = []
        if u.startswith(("http://", "https://")):
            args += ["-user_agent", headers.get("user-agent") or STREAM_USER_AGENT]
            extra = "".join(f"{k.title()}: {v}\r\n" for k, v in headers.items() if k != "user-agent")
            if extra:
                args += ["-headers", extra]
        if spec.get("start"):
            args += ["-ss", f"{float(spec['start']):.3f}"]
        return args + ["-i", u]

    cmd = [exe, "-nostdin", "-loglevel", "error"] + source(url)
    audio_url = spec.get("audio_url")
    if audio_url:
        cmd += source(audio_url) + ["-map", "0:v:0", "-map", "1:a:0"]
    else:
        cmd += ["-map", "0:v:0"]
        aid = spec.get("aid")
        cmd += ["-map", f"0:a:{int(aid) - 1}?" if aid not in (None, "no", "auto") else "0:a:0?"]
    if encoder is None:
        cmd += ["-c:v", "copy"]
    else:
        cmd += ["-c:v", encoder[0], "-pix_fmt", "yuv420p", "-vf", "scale='min(iw,1920)':-2"]
        for opt in encoder[1].split(","):
            key, _, value = opt.partition("=")
            cmd += [f"-{key}", value]
    cmd += ["-c:a", "aac", "-b:a", "192k", "-ac", "2", "-sn", "-dn",
            "-f", "mp4", "-movflags", "+frag_keyframe+empty_moov+default_base_moof", "pipe:1"]
    return cmd


# H.264-Encoder in der Reihenfolge der Bevorzugung (Software, dann Hardware der Plattformen)
H264_ENCODERS = [
    ("libx264", "preset=veryfast,crf=21,profile=high"),
    ("h264_videotoolbox", "b=5000k,profile=high,realtime=1"),   # macOS
    ("h264_mf", "b=5000k"),                                      # Windows (Media Foundation)
    ("h264_nvenc", "preset=p4,b=5000k"),                         # NVIDIA
    ("h264_qsv", "b=5000k"),                                     # Intel
    ("h264_amf", "b=5000k"),                                     # AMD
]


@lru_cache(maxsize=1)
def mpv_encoders() -> frozenset[str]:
    """Encoder, die in der verwendeten libmpv (bzw. deren FFmpeg) enthalten sind."""
    mpv_mod = load_mpv()
    if mpv_mod is None:
        return frozenset()
    player = mpv_mod.MPV(vo="null", ao="null", idle="yes")
    try:
        return frozenset(e.get("driver", "") for e in player.encoder_list or [])
    except Exception:
        return frozenset()
    finally:
        player.terminate()


@lru_cache(maxsize=1)
def ffmpeg_encoders() -> frozenset[str]:
    exe = shutil.which("ffmpeg")
    if not exe:
        return frozenset()
    try:
        out = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=15,
                             stdin=subprocess.DEVNULL, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    return frozenset(line.split()[1] for line in out.splitlines() if line.startswith(" V") and len(line.split()) > 1)


def h264_encoders(available: frozenset[str]) -> list[tuple[str, str]]:
    return [(name, opts) for name, opts in H264_ENCODERS if name in available]


def _probe_video_codec(spec: dict) -> str | None:
    """Videoformat eines Netz-Streams per ffprobe (für das günstige Umpacken bei H.264)."""
    exe = shutil.which("ffprobe")
    url = spec["url"]
    if not exe or not url.startswith(("http://", "https://")):
        return None
    headers = _spec_headers(spec)
    cmd = [exe, "-v", "error", "-user_agent", headers.get("user-agent") or STREAM_USER_AGENT]
    extra = "".join(f"{k.title()}: {v}\r\n" for k, v in headers.items() if k != "user-agent")
    if extra:
        cmd += ["-headers", extra]
    cmd += ["-select_streams", "v:0", "-show_entries", "stream=codec_name", "-of", "csv=p=0", url]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL,
                             creationflags=NO_WINDOW).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return out.splitlines()[0] if out else None


def _mpv_encode_options(spec: dict, port: int, encoder: tuple[str, str] = H264_ENCODERS[0]) -> dict:
    opts = {
        "o": f"tcp://127.0.0.1:{port}",
        "of": "mp4",
        "ofopts": FRAG_MP4,
        "ovc": encoder[0],
        "ovcopts": encoder[1],
        "oac": "aac",
        "oacopts": "b=192k",
        "audio_channels": "stereo",
        "audio_samplerate": "48000",
        "ytdl": "no",
        "idle": "once",        # nach dem Titel beendet sich mpv und schließt die Ausgabe sauber ab
        "vf": "lavfi=[scale=w='min(iw,1920)':h=-2:flags=bicubic,format=yuv420p]",
        "user_agent": STREAM_USER_AGENT,
        "sub_auto": "fuzzy",
    }
    for key, value in (spec.get("options") or {}).items():
        if key in ("start", "end"):
            continue
        opts[key.replace("-", "_")] = str(value)
    headers = _spec_headers(spec)
    if headers.get("user-agent"):
        opts["user_agent"] = headers["user-agent"]
    extra = [f"{k.title()}: {v}" for k, v in headers.items() if k != "user-agent" and "," not in v]
    if extra:
        opts["http_header_fields"] = ",".join(extra)
    if spec.get("audio_url"):
        # getrennte Tonspur (z. B. YouTube); wird per „change-list … append“ gesetzt, weil die Option
        # „audio-files“ eine Pfadliste ist, deren Trenner „:“ URLs zerlegen würde
        opts["_audio_url"] = spec["audio_url"]
    if spec.get("start"):
        opts["start"] = f"{float(spec['start']):.3f}"
    if spec.get("chapter") is not None:
        opts["start"] = f"#{int(spec['chapter']) + 1}"
    opts["aid"] = str(spec.get("aid") or "auto")
    opts["sid"] = str(spec.get("sid") or "no")
    if spec.get("kind") in ("dvd", "bluray", "tv"):
        opts["deinterlace"] = "yes"
    opts.update({k: v for k, v in extra_mpv_options().items() if k not in ("ao", "vo")})
    return opts


class _VideoGate:
    """Hält den Anfang der MP4-Ausgabe zurück, bis der Kopf (``moov``) vollständig ist.

    Manche libmpv-Versionen schreiben bei einem unbrauchbaren Video-Encoder still nur den Ton.
    Fehlt die Videospur, gilt der Versuch als gescheitert und der nächste Weg wird probiert.
    """

    LIMIT = 4_000_000

    def __init__(self, write: Callable[[bytes], None]) -> None:
        self._write = write
        self._buf = bytearray()
        self.open = False
        self.rejected = False

    def _moov(self) -> bytes | None:
        pos, buf = 0, self._buf
        while pos + 8 <= len(buf):
            size = int.from_bytes(buf[pos:pos + 4], "big")
            kind = bytes(buf[pos + 4:pos + 8])
            if size == 1 and pos + 16 <= len(buf):
                size = int.from_bytes(buf[pos + 8:pos + 16], "big")
            if size < 8:
                return b""                      # kein MP4-Aufbau: nicht prüfbar
            if kind == b"moov":
                return bytes(buf[pos:pos + size]) if pos + size <= len(buf) else None
            pos += size
        return None

    def __call__(self, chunk: bytes) -> bool:
        """Gibt Daten weiter; ``False``, wenn die Ausgabe keine Videospur enthält."""
        if self.open:
            self._write(chunk)
            return True
        self._buf += chunk
        moov = self._moov()
        if moov is None and len(self._buf) < self.LIMIT:
            return True
        if moov and b"vide" not in moov:
            self.rejected = True
            return False
        self.open = True
        self._write(bytes(self._buf))
        self._buf.clear()
        return True


def _run_ffmpeg(cmd: list[str], write: Callable[[bytes], None], sessions: TranscodeSessions,
                session_id: str, stop_event: threading.Event) -> tuple[int, str]:
    """Führt ffmpeg aus; liefert (geschriebene Bytes, Fehlermeldung)."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            creationflags=NO_WINDOW)

    def kill() -> None:
        if proc.poll() is None:
            proc.kill()

    def cancel() -> None:          # Abbruch von außen (Client, neue Umwandlung)
        stop_event.set()
        kill()

    sessions.register(session_id, cancel)
    gate = _VideoGate(write)
    written = 0
    try:
        while not stop_event.is_set():
            chunk = proc.stdout.read(65536)
            if not chunk or not gate(chunk):
                break
            written += len(chunk)
    finally:
        kill()
        sessions.unregister(session_id)
    err = (proc.stderr.read() or b"").decode("utf-8", "replace").strip().splitlines()
    if gate.rejected:
        return 0, "Ausgabe ohne Bild"
    if written and not gate.open:
        gate.open = True
        write(bytes(gate._buf))     # kurzer Stream: Rest ungeprüft weitergeben
    return written, (err[-1] if err else "")


def _run_mpv(spec: dict, encoder: tuple[str, str], write: Callable[[bytes], None], sessions: TranscodeSessions,
             session_id: str, stop_event: threading.Event) -> tuple[int, str]:
    """Wandelt mit libmpv um; liefert (geschriebene Bytes, Fehlermeldung)."""
    mpv_mod = load_mpv()
    if mpv_mod is None:
        return 0, "libmpv nicht verfügbar"
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(0.3)
    port = server.getsockname()[1]
    opts = _mpv_encode_options(spec, port, encoder)
    audio_url = opts.pop("_audio_url", None)
    log: list[str] = []
    player = mpv_mod.MPV(log_handler=lambda level, prefix, text: level in ("error", "fatal")
                         and log.append(f"{prefix}: {text.strip()}"), loglevel="error", **opts)
    if audio_url:
        player.command("change-list", "audio-files", "append", audio_url)
    conn: socket.socket | None = None
    ended = threading.Event()
    written = 0

    def terminate() -> None:
        try:
            player.terminate()
        except Exception:
            pass

    def cancel() -> None:          # Abbruch von außen (Client, neue Umwandlung)
        stop_event.set()
        terminate()

    @player.event_callback("end-file")
    def _ended(_event):  # noqa: ANN001
        ended.set()

    sessions.register(session_id, cancel)
    gate = _VideoGate(write)
    try:
        player.play(spec["url"])
        deadline = time.monotonic() + 60
        while conn is None:
            try:
                conn, _ = server.accept()
            except socket.timeout:
                if ended.is_set() or stop_event.is_set():
                    break
                if time.monotonic() > deadline:
                    log.append("Zeitüberschreitung beim Öffnen des Streams")
                    break
        if conn is not None:
            conn.settimeout(1.0)
            while not stop_event.is_set():
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    if getattr(player, "core_shutdown", False):
                        break
                    continue
                if not chunk or not gate(chunk):
                    break
                written += len(chunk)
    finally:
        for sock in (conn, server):
            try:
                if sock is not None:
                    sock.close()
            except OSError:
                pass
        terminate()
        sessions.unregister(session_id)
    if gate.rejected:
        return 0, f"{encoder[0]} lieferte kein Bild"
    if written and not gate.open:
        write(bytes(gate._buf))
    return written, (log[-1] if log else "")


def stream_transcode(spec: dict, write: Callable[[bytes], None], sessions: TranscodeSessions,
                     session_id: str) -> None:
    """Schreibt den umgewandelten Datenstrom über ``write``, bis der Client trennt.

    Reihenfolge: H.264 nur umpacken (ffmpeg) → mit libmpv umwandeln (verfügbarer H.264-Encoder,
    auf dem Mac notfalls VideoToolbox) → mit ffmpeg umwandeln. Ein Weg gilt als gescheitert,
    wenn er keine Daten geliefert hat; die Fehlermeldung nennt die Ursache.
    """
    sessions.stop_all()   # nur eine Umwandlung gleichzeitig (z. B. nach dem Spulen)
    spec = dict(spec)
    disc = spec["url"].startswith(("dvd://", "bd://", "cdda://"))
    if not spec.get("video_codec") and not disc and shutil.which("ffmpeg"):
        spec["video_codec"] = _probe_video_codec(spec)   # H.264-Streams nur umpacken
    errors: list[str] = []
    attempts: list[tuple[str, Callable[[threading.Event], tuple[int, str]]]] = []
    remux = _ffmpeg_remux_cmd(spec)
    if remux:
        attempts.append(("ffmpeg (umpacken)", lambda ev: _run_ffmpeg(remux, write, sessions, session_id, ev)))
    for enc in h264_encoders(mpv_encoders()):
        attempts.append((f"libmpv ({enc[0]})", lambda ev, enc=enc: _run_mpv(spec, enc, write, sessions,
                                                                             session_id, ev)))
    if not disc:
        for enc in h264_encoders(ffmpeg_encoders()):
            cmd = _ffmpeg_remux_cmd(spec, enc)
            if cmd:
                attempts.append((f"ffmpeg ({enc[0]})", lambda ev, cmd=cmd: _run_ffmpeg(cmd, write, sessions,
                                                                                       session_id, ev)))
    if not attempts:
        raise RuntimeError("Umwandlung nicht möglich: Weder libmpv noch ffmpeg enthalten einen H.264-Encoder.")
    for name, run in attempts:
        stop_event = threading.Event()
        log.info("Umwandlung: %s (Videocodec %s)", name, spec.get("video_codec") or "?")
        written, error = run(stop_event)
        log.info("Umwandlung: %s beendet, %d Bytes%s", name, written, f", {error}" if error else "")
        if written > 0:
            return            # geliefert (bis zum Ende oder bis der Client getrennt hat)
        if stop_event.is_set():
            return            # von außen beendet (Client getrennt bzw. neue Umwandlung)
        errors.append(f"{name}: {error or 'keine Daten'}")
    raise RuntimeError("Umwandlung konnte nicht gestartet werden (" + "; ".join(errors[:3]) + ")")


# --------------------------------------------------------------------------- Vorschaubilder

def thumbnail(video: str, duration: float | None) -> Path | None:
    d = data_dir() / "thumbs"
    d.mkdir(exist_ok=True)
    target = d / (hashlib.sha1(video.encode("utf-8")).hexdigest() + ".jpg")
    if target.exists():
        return target
    pos = min(30.0, (duration or 0) * 0.1)
    exe = shutil.which("ffmpeg")
    if exe:
        try:
            subprocess.run([exe, "-loglevel", "error", "-y", "-ss", f"{pos:.1f}", "-i", video,
                            "-frames:v", "1", "-vf", "scale=384:-2", str(target)],
                           timeout=30, check=True, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            pass
        return target if target.exists() else None
    mpv_mod = load_mpv()
    if mpv_mod is None:
        return None
    with tempfile.TemporaryDirectory(prefix="mediaverse-thumb-") as tmp:
        try:
            player = mpv_mod.MPV(vo="image", ao="null", frames="1", start=f"{pos:.1f}",
                                 vo_image_outdir=tmp, vo_image_format="jpg", vf="scale=384:-2",
                                 audio="no", sid="no")
            player.play(video)
            player.wait_for_playback(timeout=30)
            player.terminate()
        except Exception:
            return None
        files = sorted(Path(tmp).glob("*.jpg"))
        if files:
            shutil.copy(files[0], target)
            return target
    return None
