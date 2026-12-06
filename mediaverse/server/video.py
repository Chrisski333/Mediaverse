"""Video for the Electron interface: analysis, direct playback or live transcoding.

Chromium (and therefore Electron) plays only a few formats itself (MP4/WebM with
H.264/VP9/AV1, AAC/MP3/Opus). Everything else – MKV/AVI/WMV, AC3/DTS audio, MPEG-2,
DVDs (dvd://), Blu-rays (bd://), subtitles – is transcoded here live into
fragmented MP4 (H.264/AAC) with libmpv (or ffmpeg, also for plain remuxing).
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Callable

from mediaverse.core.mpv_backend import STREAM_USER_AGENT, load_mpv
from mediaverse.core.proc import NO_WINDOW, StderrTail
from mediaverse.paths import data_dir
from mediaverse.server.audio import extra_mpv_options

log = logging.getLogger("mediaverse.video")

# Codecs and containers Chromium can play without transcoding
DIRECT_VIDEO = {"h264", "vp8", "vp9", "av1"}
DIRECT_AUDIO = {"aac", "mp3", "opus", "vorbis", "flac"}
MP4_FORMATS = {"mov,mp4,m4a,3gp,3g2,mj2", "mp4", "mov"}   # names of libavformat's demuxers
WEBM_FORMATS = {"matroska,webm", "webm"}
MP4_EXTS = {".mp4", ".m4v", ".mov"}
WEBM_EXTS = {".webm"}

# Fragmented MP4 can be written to a pipe/socket (no seeking back to write the index)
# and played by Chromium while it is still being produced.
FRAG_MP4 = "movflags=+frag_keyframe+empty_moov+default_base_moof"

# Opening a physical DVD/Blu-ray can take far longer than a file: the drive has to spin
# up, and on the first access libdvdcss determines the CSS keys of the disc. Earlier
# versions allowed 25 s (analysis) and 60 s (start of the conversion), which often
# ran out with real discs.
DISC_PREFIXES = ("dvd://", "bd://", "cdda://")
OPEN_TIMEOUT = 25.0
DISC_OPEN_TIMEOUT = 120.0


def is_disc_url(url: str) -> bool:
    """True for disc URLs of libmpv (dvd://, bd://, cdda://)."""
    return url.startswith(DISC_PREFIXES)


# --------------------------------------------------------------------------- analysis

def probe(url: str, options: dict | None = None, timeout: float | None = None) -> dict:
    """Reads tracks, duration, chapters and disc titles with libmpv.

    The file is opened paused with null outputs; the information is read as soon
    as mpv reports "file-loaded". ``options`` are additional mpv options (e.g. the
    DVD device). Raises RuntimeError/TimeoutError if the medium cannot be opened.
    """
    mpv_mod = load_mpv()
    if mpv_mod is None:
        raise RuntimeError("libmpv nicht verfügbar")
    if timeout is None:
        timeout = DISC_OPEN_TIMEOUT if is_disc_url(url) else OPEN_TIMEOUT
    opts = {"vo": "null", "ao": "null", "pause": "yes", "ytdl": "no", "idle": "yes",
            "user_agent": STREAM_USER_AGENT}
    for key, value in (options or {}).items():
        opts[key.replace("-", "_")] = str(value)
    loaded = threading.Event()
    failed: list[str] = []
    # Error messages of mpv (for the error text). Named "mpv_log" so that it does not
    # shadow the module logger "log".
    mpv_log: list[str] = []
    player = mpv_mod.MPV(log_handler=lambda level, prefix, text: level in ("error", "fatal")
                         and mpv_log.append(f"{prefix}: {text.strip()}"), loglevel="error", **opts)
    try:
        @player.event_callback("file-loaded")
        def _ok(_e):  # noqa: ANN001
            loaded.set()

        @player.event_callback("end-file")
        def _end(event):  # noqa: ANN001
            if getattr(getattr(event, "data", None), "reason", 0) == 4:   # MPV_END_FILE_REASON_ERROR
                failed.append("Medium konnte nicht geöffnet werden")
            loaded.set()

        player.play(url)
        if not loaded.wait(timeout):
            raise TimeoutError("Zeitüberschreitung beim Öffnen des Mediums")
        if failed:
            # Note: no nested quotes of the same kind inside the f-string – that is only
            # valid from Python 3.12 on and was a syntax error on older versions.
            details = " | ".join(mpv_log[-4:])
            raise RuntimeError(failed[0] + (f" ({details})" if details else ""))

        def get(name, default=None):  # noqa: ANN001, ANN202
            """Property value or ``default`` if it is unavailable."""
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
        titles = []   # DVD/Blu-ray titles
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
    # Embedded cover images appear as video tracks with "albumart" – they are not video
    video = [t for t in info["tracks"] if t["type"] == "video" and not t.get("albumart")]
    info["has_video"] = bool(video)
    info["video_codec"] = video[0]["codec"] if video else None
    return info


def direct_playable(url: str, info: dict) -> bool:
    """True if Chromium can play the source without transcoding."""
    if is_disc_url(url):
        return False
    ext = Path(url.split("?", 1)[0]).suffix.lower()
    fmt = (info.get("format") or "").lower()
    video = [t for t in info["tracks"] if t["type"] == "video" and not t.get("albumart")]
    audio = [t for t in info["tracks"] if t["type"] == "audio"]
    if len(video) != 1 or len(audio) > 1:
        return False  # several audio tracks can only be selected via transcoding
    vcodec = (video[0].get("codec") or "").lower()
    acodec = (audio[0].get("codec") or "").lower() if audio else ""
    if vcodec not in DIRECT_VIDEO or (acodec and acodec not in DIRECT_AUDIO):
        return False
    if ext in MP4_EXTS or fmt in MP4_FORMATS:
        return vcodec in {"h264", "av1", "vp9"}
    if ext in WEBM_EXTS or (fmt in WEBM_FORMATS and ext == ".webm"):
        return vcodec in {"vp8", "vp9", "av1"} and acodec in {"", "opus", "vorbis"}
    return False


# --------------------------------------------------------------------------- transcoding

class TranscodeSessions:
    """Remembers requested transcodings; the stream starts when its URL is fetched.

    The UI first registers a transcoding (``create`` → ID) and then points the
    <video> element at /api/video/stream/<ID>. Running transcodings register a
    stop function so that a new one (e.g. after seeking) can end the old one.
    """

    def __init__(self) -> None:
        self._specs: dict[str, dict] = {}                     # ID → transcoding parameters
        self._active: dict[str, Callable[[], None]] = {}      # ID → stop function
        self._lock = threading.Lock()

    def create(self, spec: dict) -> str:
        """Stores a transcoding request and returns its ID (only the newest 50 are kept)."""
        sid = uuid.uuid4().hex
        with self._lock:
            self._specs[sid] = spec
            if len(self._specs) > 50:
                for old in list(self._specs)[:-50]:
                    self._specs.pop(old, None)
        return sid

    def get(self, sid: str) -> dict | None:
        """Parameters of a transcoding request."""
        with self._lock:
            return self._specs.get(sid)

    def stop_all(self) -> None:
        """Stops all running transcodings."""
        with self._lock:
            stoppers = list(self._active.values())
        for stop in stoppers:
            stop()

    def register(self, sid: str, stop: Callable[[], None]) -> None:
        """Registers the stop function of a running transcoding."""
        with self._lock:
            self._active[sid] = stop

    def unregister(self, sid: str) -> None:
        """Removes a finished transcoding."""
        with self._lock:
            self._active.pop(sid, None)


def _spec_headers(spec: dict) -> dict:
    """Request headers from the station list (options) or from yt-dlp (headers), lower-case keys."""
    headers = {k.lower(): v for k, v in (spec.get("headers") or {}).items()}
    opts = spec.get("options") or {}
    for key, header in (("user-agent", "user-agent"), ("user_agent", "user-agent"), ("referrer", "referer")):
        if opts.get(key):
            headers[header] = opts[key]
    return headers


def _ffmpeg_remux_cmd(spec: dict, encoder: tuple[str, str] | None = None) -> list[str] | None:
    """ffmpeg command line for the transcoding into fragmented MP4 on stdout.

    Without ``encoder``: copy H.264 video unchanged and only convert the audio
    (saves a lot of CPU time). With ``encoder`` (name, "key=value,…"): re-encode the
    video with that H.264 encoder. With ``audio_url`` (e.g. YouTube: picture and
    sound separate) both sources are combined. Returns ``None`` if ffmpeg cannot
    handle the request (no ffmpeg, subtitles requested, disc URLs …).
    """
    exe = shutil.which("ffmpeg")
    url = spec["url"]
    if not exe or spec.get("sid") not in (None, "no"):
        return None   # burning in subtitles is done by libmpv
    if encoder is None and spec.get("video_codec") != "h264":
        return None   # remux only H.264; otherwise transcode with an encoder
    if is_disc_url(url):
        return None
    headers = _spec_headers(spec)

    def source(u: str) -> list[str]:
        """Input arguments for one source (headers for HTTP, start position)."""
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
        # mpv counts audio tracks from 1, ffmpeg from 0; "?" = optional (video without audio)
        aid = spec.get("aid")
        cmd += ["-map", f"0:a:{int(aid) - 1}?" if aid not in (None, "no", "auto") else "0:a:0?"]
    if encoder is None:
        cmd += ["-c:v", "copy"]
    else:
        # yuv420p and max. 1920 px width: what Chromium's H.264 decoder reliably supports
        cmd += ["-c:v", encoder[0], "-pix_fmt", "yuv420p", "-vf", "scale='min(iw,1920)':-2"]
        for opt in encoder[1].split(","):
            key, _, value = opt.partition("=")
            cmd += [f"-{key}", value]
    cmd += ["-c:a", "aac", "-b:a", "192k", "-ac", "2", "-sn", "-dn",
            "-f", "mp4", "-movflags", "+frag_keyframe+empty_moov+default_base_moof", "pipe:1"]
    return cmd


# H.264 encoders in order of preference (software, then the hardware encoders of the platforms)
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
    """Encoders contained in the libmpv in use (i.e. in its FFmpeg); cached."""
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
    """Video encoders of the installed ffmpeg (from "ffmpeg -encoders"); cached."""
    exe = shutil.which("ffmpeg")
    if not exe:
        return frozenset()
    try:
        out = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=15,
                             stdin=subprocess.DEVNULL, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    # Lines look like " V....D libx264   libx264 H.264 / AVC …"
    return frozenset(line.split()[1] for line in out.splitlines() if line.startswith(" V") and len(line.split()) > 1)


def h264_encoders(available: frozenset[str]) -> list[tuple[str, str]]:
    """The entries of H264_ENCODERS contained in ``available``, in order of preference."""
    return [(name, opts) for name, opts in H264_ENCODERS if name in available]


def _mpv_encode_options(spec: dict, port: int, encoder: tuple[str, str] = H264_ENCODERS[0]) -> dict:
    """mpv options for transcoding ``spec`` into fragmented MP4, sent to a local TCP port.

    libmpv cannot write to a pipe of this process, so the output goes to a TCP
    socket that ``_run_mpv`` listens on.
    """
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
        "idle": "once",        # mpv ends after the title and finalises the output cleanly
        "vf": "lavfi=[scale=w='min(iw,1920)':h=-2:flags=bicubic,format=yuv420p]",
        "user_agent": STREAM_USER_AGENT,
        "sub_auto": "fuzzy",   # also load external subtitles with similar names
    }
    for key, value in (spec.get("options") or {}).items():
        if key in ("start", "end"):
            continue   # handled below (relative to the requested position)
        opts[key.replace("-", "_")] = str(value)
    headers = _spec_headers(spec)
    if headers.get("user-agent"):
        opts["user_agent"] = headers["user-agent"]
    # http-header-fields is a comma-separated list: values containing commas cannot be passed
    extra = [f"{k.title()}: {v}" for k, v in headers.items() if k != "user-agent" and "," not in v]
    if extra:
        opts["http_header_fields"] = ",".join(extra)
    if spec.get("audio_url"):
        # Separate audio track (e.g. YouTube); added via "change-list … append" because the
        # option "audio-files" is a path list whose separator ":" would split URLs
        opts["_audio_url"] = spec["audio_url"]
    if spec.get("start"):
        opts["start"] = f"{float(spec['start']):.3f}"
    if spec.get("chapter") is not None:
        opts["start"] = f"#{int(spec['chapter']) + 1}"   # "#N" = start at chapter N (1-based)
    opts["aid"] = str(spec.get("aid") or "auto")
    opts["sid"] = str(spec.get("sid") or "no")
    if spec.get("kind") in ("dvd", "bluray", "tv"):
        opts["deinterlace"] = "yes"   # broadcast and disc video is often interlaced
    # User-defined mpv options (MEDIAVERSE_MPV_OPTS), except the output drivers
    opts.update({k: v for k, v in extra_mpv_options().items() if k not in ("ao", "vo")})
    return opts


class _VideoGate:
    """Holds back the start of the MP4 output until its header (``moov``) is complete.

    Some libmpv versions silently write only the audio when the video encoder is
    unusable. If the video track is missing, the attempt counts as failed and the
    next method is tried – before anything has been sent to the client.
    """

    LIMIT = 4_000_000   # give up looking for the header after 4 MB and pass the data on

    def __init__(self, write: Callable[[bytes], None]) -> None:
        self._write = write
        self._buf = bytearray()
        self.open = False        # header checked, data is passed on directly
        self.rejected = False    # output had no video track

    def _moov(self) -> bytes | None:
        """The complete "moov" box, ``None`` if not complete yet, ``b""`` if the data is not MP4."""
        pos, buf = 0, self._buf
        while pos + 8 <= len(buf):
            size = int.from_bytes(buf[pos:pos + 4], "big")
            kind = bytes(buf[pos + 4:pos + 8])
            if size == 1 and pos + 16 <= len(buf):   # 64-bit "largesize"
                size = int.from_bytes(buf[pos + 8:pos + 16], "big")
            if size < 8:
                return b""                      # no MP4 structure: cannot be checked
            if kind == b"moov":
                return bytes(buf[pos:pos + size]) if pos + size <= len(buf) else None
            pos += size
        return None

    def __call__(self, chunk: bytes) -> bool:
        """Passes data on; returns ``False`` if the output contains no video track."""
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
    """Runs ffmpeg and passes its output to ``write``; returns (bytes written, error message)."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            creationflags=NO_WINDOW)
    # Read stderr in the background: if ffmpeg reports many errors (e.g. a broken stream
    # with "-loglevel error"), a full pipe would block it and the video would freeze.
    stderr = StderrTail(proc, max_lines=20)

    def kill() -> None:
        if proc.poll() is None:
            proc.kill()

    def cancel() -> None:          # stop from outside (client gone, new transcoding)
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
    err = stderr.last()
    if gate.rejected:
        return 0, "Ausgabe ohne Bild"
    if written and not gate.open:
        gate.open = True
        write(bytes(gate._buf))     # short stream: pass the rest on unchecked
    return written, err


def _run_mpv(spec: dict, encoder: tuple[str, str], write: Callable[[bytes], None], sessions: TranscodeSessions,
             session_id: str, stop_event: threading.Event) -> tuple[int, str]:
    """Transcodes with libmpv; returns (bytes written, error message).

    mpv writes to a TCP socket on localhost which this function reads and passes on.
    """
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
    mpv_log: list[str] = []   # mpv's error messages (not named "log": that is the module logger)
    player = mpv_mod.MPV(log_handler=lambda level, prefix, text: level in ("error", "fatal")
                         and mpv_log.append(f"{prefix}: {text.strip()}"), loglevel="error", **opts)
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

    def cancel() -> None:          # stop from outside (client gone, new transcoding)
        stop_event.set()
        terminate()

    @player.event_callback("end-file")
    def _ended(_event):  # noqa: ANN001
        ended.set()

    sessions.register(session_id, cancel)
    gate = _VideoGate(write)
    try:
        player.play(spec["url"])
        # Wait until mpv has opened the source and connects to our socket
        deadline = time.monotonic() + (DISC_OPEN_TIMEOUT if is_disc_url(spec["url"]) else 60)
        while conn is None:
            try:
                conn, _ = server.accept()
            except socket.timeout:
                if ended.is_set() or stop_event.is_set():
                    break
                if time.monotonic() > deadline:
                    mpv_log.append("Zeitüberschreitung beim Öffnen des Streams")
                    break
        if conn is not None:
            conn.settimeout(1.0)
            while not stop_event.is_set():
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    if getattr(player, "core_shutdown", False):   # mpv has ended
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
        write(bytes(gate._buf))     # short stream: pass the rest on unchecked
    return written, (mpv_log[-1] if mpv_log else "")


def stream_transcode(spec: dict, write: Callable[[bytes], None], sessions: TranscodeSessions,
                     session_id: str) -> None:
    """Writes the transcoded data stream via ``write`` until the client disconnects.

    Order: only remux H.264 (ffmpeg; only if the video format is already known, e.g.
    from the analysis by libmpv) → transcode with libmpv (available H.264 encoder, on
    the Mac VideoToolbox if necessary) → transcode with ffmpeg. With ``encode`` the
    video is never just remuxed (used when the browser could not play the remuxed
    video). A method counts as failed if it delivered no data (or no picture); the
    error message names the cause.
    """
    sessions.stop_all()   # only one transcoding at a time (e.g. after seeking)
    spec = dict(spec)
    disc = is_disc_url(spec["url"])
    errors: list[str] = []
    attempts: list[tuple[str, Callable[[threading.Event], tuple[int, str]]]] = []
    remux = None if spec.get("encode") else _ffmpeg_remux_cmd(spec)
    if remux:
        attempts.append(("ffmpeg (umpacken)", lambda ev: _run_ffmpeg(remux, write, sessions, session_id, ev)))
    # Encoder list not available (older libmpv): try libx264 as before
    mpv_list = h264_encoders(mpv_encoders()) or ([H264_ENCODERS[0]] if load_mpv() is not None else [])
    for enc in mpv_list:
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
            return            # delivered (until the end or until the client disconnected)
        if stop_event.is_set():
            return            # stopped from outside (client disconnected or new transcoding)
        errors.append(f"{name}: {error or 'keine Daten'}")
    raise RuntimeError("Umwandlung konnte nicht gestartet werden (" + "; ".join(errors[:3]) + ")")


# --------------------------------------------------------------------------- thumbnails

def thumbnail(video: str, duration: float | None) -> Path | None:
    """Preview image of a video (cached in the data folder); ``None`` if none can be created.

    The frame is taken at 10 % of the duration (at most at 30 s) to skip black
    intros. ffmpeg is preferred; libmpv's image output is the fallback.
    """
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
            # Do not keep a partially written image: it would be served from the cache forever
            target.unlink(missing_ok=True)
        return target if target.exists() else None
    mpv_mod = load_mpv()
    if mpv_mod is None:
        return None
    with tempfile.TemporaryDirectory(prefix="mediaverse-thumb-") as tmp:
        player = None
        try:
            # vo=image writes each frame as image file; frames=1 stops after the first one
            player = mpv_mod.MPV(vo="image", ao="null", frames="1", start=f"{pos:.1f}",
                                 vo_image_outdir=tmp, vo_image_format="jpg", vf="scale=384:-2",
                                 audio="no", sid="no")
            player.play(video)
            player.wait_for_playback(timeout=30)
        except Exception:
            return None
        finally:
            # Earlier versions did not terminate the player on errors (e.g. timeout),
            # leaving an mpv instance with its threads behind.
            if player is not None:
                try:
                    player.terminate()
                except Exception:
                    pass
        files = sorted(Path(tmp).glob("*.jpg"))
        if files:
            shutil.copy(files[0], target)
            return target
    return None
