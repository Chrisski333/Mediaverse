"""Rippen von Audio-CDs nach WAV, MP3, M4A (AAC), OGA (Ogg Vorbis) und FLAC.

Ablauf pro Titel:
1. Quelle bestimmen – AIFF-Datei (macOS), cdparanoia (Linux, optional) oder
   direkt ``cdda://`` über libmpv (alle Plattformen).
2. Mit dem Encoding-Modus von libmpv ins Zielformat kodieren. Falls libmpv den
   Encoder nicht enthält, wird – sofern vorhanden – ffmpeg genutzt.
3. Tags und Cover mit mutagen schreiben.
"""

from __future__ import annotations

import base64
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from mediaverse.core.proc import NO_WINDOW
from mediaverse.core.cd import CdInfo, CdTrack
from mediaverse.core.mpv_backend import load_mpv


@dataclass(frozen=True)
class RipFormat:
    key: str
    label: str
    ext: str
    muxer: str
    codec: str
    ffmpeg_codec: str
    lossless: bool
    qualities: dict[str, str]  # Name → Bitrate (leer bei verlustfrei)
    # Ersatz, falls der bevorzugte Encoder fehlt (z. B. libvorbis in Homebrew-Builds):
    # FFmpegs eingebauter, als experimentell markierter Vorbis-Encoder
    fallback_codec: str = ""

    def codecs(self) -> list[str]:
        return [self.codec] + ([self.fallback_codec] if self.fallback_codec else [])


FORMATS: dict[str, RipFormat] = {
    "mp3": RipFormat("mp3", "MP3 (.mp3)", "mp3", "mp3", "libmp3lame", "libmp3lame", False,
                     {"low": "128k", "medium": "192k", "high": "256k", "best": "320k"}),
    "m4a": RipFormat("m4a", "AAC (.m4a)", "m4a", "ipod", "aac", "aac", False,
                     {"low": "128k", "medium": "192k", "high": "256k", "best": "320k"}),
    "oga": RipFormat("oga", "Ogg Vorbis (.oga)", "oga", "ogg", "libvorbis", "libvorbis", False,
                     {"low": "128k", "medium": "192k", "high": "256k", "best": "320k"}, "vorbis"),
    "flac": RipFormat("flac", "FLAC – verlustfrei (.flac)", "flac", "flac", "flac", "flac", True, {}),
    "wav": RipFormat("wav", "WAV – unkomprimiert (.wav)", "wav", "wav", "pcm_s16le", "pcm_s16le", True, {}),
}

QUALITY_LABELS = {"low": "Niedrig (128 kbit/s)", "medium": "Mittel (192 kbit/s)",
                  "high": "Hoch (256 kbit/s)", "best": "Beste (320 kbit/s)"}

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize(component: str, fallback: str = "Unbekannt") -> str:
    text = _INVALID.sub("_", component or "").strip().rstrip(". ")
    if text.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                        *(f"LPT{i}" for i in range(1, 10))}:
        text = "_" + text
    return text[:120] or fallback


def build_target(folder: Path, template: str, info: CdInfo, track: CdTrack, ext: str) -> Path:
    values = {
        "albumartist": sanitize(info.artist, "Unbekannter Interpret"),
        "artist": sanitize(track.artist or info.artist, "Unbekannter Interpret"),
        "album": sanitize(info.album, "Unbekanntes Album"),
        "title": sanitize(track.title, f"Titel {track.number}"),
        "track": track.number,
        "year": info.year or "",
        "genre": sanitize(info.genre, ""),
    }
    try:
        rel = template.format(**values)
    except (KeyError, ValueError, IndexError):
        rel = "{albumartist}/{album}/{track:02d} {title}".format(**values)
    parts = [p for p in re.split(r"[/\\]", rel) if p.strip()]
    return folder.joinpath(*parts).with_suffix("." + ext) if parts else folder / f"{track.number:02d}.{ext}"


# --------------------------------------------------------------------------- Tags

def write_tags(path: Path, fmt: str, info: CdInfo, track: CdTrack, cover: bytes | None) -> None:
    total = len(info.tracks)
    artist = track.artist or info.artist
    year = str(info.year) if info.year else ""
    try:
        if fmt in ("mp3", "wav"):
            from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TRCK
            if fmt == "mp3":
                from mutagen.mp3 import MP3
                audio = MP3(str(path))
            else:
                from mutagen.wave import WAVE
                audio = WAVE(str(path))
            if audio.tags is None:
                audio.add_tags()
            tags: ID3 = audio.tags
            tags.add(TIT2(encoding=3, text=track.title))
            tags.add(TPE1(encoding=3, text=artist))
            tags.add(TPE2(encoding=3, text=info.artist))
            tags.add(TALB(encoding=3, text=info.album))
            tags.add(TRCK(encoding=3, text=f"{track.number}/{total}"))
            if year:
                tags.add(TDRC(encoding=3, text=year))
            if info.genre:
                tags.add(TCON(encoding=3, text=info.genre))
            if cover:
                tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover))
            audio.save()
        elif fmt == "m4a":
            from mutagen.mp4 import MP4, MP4Cover
            audio = MP4(str(path))
            audio["\xa9nam"] = track.title
            audio["\xa9ART"] = artist
            audio["aART"] = info.artist
            audio["\xa9alb"] = info.album
            audio["trkn"] = [(track.number, total)]
            if year:
                audio["\xa9day"] = year
            if info.genre:
                audio["\xa9gen"] = info.genre
            if cover:
                audio["covr"] = [MP4Cover(cover, imageformat=MP4Cover.FORMAT_JPEG)]
            audio.save()
        elif fmt in ("oga", "flac"):
            from mutagen.flac import FLAC, Picture
            from mutagen.oggvorbis import OggVorbis
            audio = OggVorbis(str(path)) if fmt == "oga" else FLAC(str(path))
            audio["title"] = track.title
            audio["artist"] = artist
            audio["albumartist"] = info.artist
            audio["album"] = info.album
            audio["tracknumber"] = str(track.number)
            audio["tracktotal"] = str(total)
            if year:
                audio["date"] = year
            if info.genre:
                audio["genre"] = info.genre
            if info.mb_release_id:
                audio["musicbrainz_albumid"] = info.mb_release_id
            if cover:
                pic = Picture()
                pic.type, pic.mime, pic.desc, pic.data = 3, "image/jpeg", "Cover", cover
                if fmt == "flac":
                    audio.clear_pictures()
                    audio.add_picture(pic)
                else:
                    audio["metadata_block_picture"] = [base64.b64encode(pic.write()).decode("ascii")]
            audio.save()
    except ImportError:
        pass


# --------------------------------------------------------------------------- Kodierung

class RipCancelled(Exception):
    pass


def encode_with_mpv(source: str, target: Path, fmt: RipFormat, bitrate: str,
                    options: dict | None = None,
                    progress: Callable[[float], None] | None = None,
                    cancel: threading.Event | None = None,
                    expected_duration: float | None = None,
                    codec: str | None = None) -> None:
    mpv = load_mpv()
    if mpv is None:
        raise RuntimeError("libmpv ist nicht verfügbar")
    opts = {
        "vo": "null", "vid": "no", "sid": "no", "o": str(target), "of": fmt.muxer,
        "oac": codec or fmt.codec, "ocopy_metadata": "no", "audio_display": "no",
    }
    encoder_opts = [f"b={bitrate}"] if bitrate else []
    if (codec or fmt.codec) == fmt.fallback_codec:
        encoder_opts.append("strict=-2")   # experimenteller Encoder
    if encoder_opts:
        opts["oacopts"] = ",".join(encoder_opts)
    if options:
        opts.update(options)
    player = mpv.MPV(**opts)
    start = 0.0
    if options and isinstance(options.get("start"), (int, float)):
        start = float(options["start"])
    errors: list[str] = []
    done = threading.Event()

    @player.event_callback("end-file")
    def _end(event):  # noqa: ANN001
        data = getattr(event, "data", None)
        if data is not None and getattr(data, "reason", 0) == 4:  # ERROR
            errors.append("mpv konnte die Quelle nicht kodieren")
        done.set()

    def _time(_name, value):  # noqa: ANN001
        if progress and value is not None and expected_duration:
            progress(max(0.0, min(1.0, (value - start) / expected_duration)))

    player.observe_property("time-pos", _time)
    try:
        player.play(source)
        while not done.wait(0.3):
            if cancel is not None and cancel.is_set():
                raise RipCancelled()
            if getattr(player, "core_shutdown", False):
                break
    finally:
        try:
            player.terminate()
        except Exception:
            pass
    if errors or not target.exists() or target.stat().st_size < 1024:
        raise RuntimeError(errors[0] if errors else "Kodierung fehlgeschlagen")


def encode_with_ffmpeg(source: Path, target: Path, fmt: RipFormat, bitrate: str) -> None:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("ffmpeg nicht gefunden")
    last_error: Exception | None = None
    for codec in [fmt.ffmpeg_codec] + ([fmt.fallback_codec] if fmt.fallback_codec else []):
        cmd = [exe, "-y", "-loglevel", "error", "-i", str(source), "-vn", "-c:a", codec]
        if codec == fmt.fallback_codec:
            cmd += ["-strict", "-2"]
        if bitrate:
            cmd += ["-b:a", bitrate]
        cmd += ["-f", fmt.muxer, str(target)]
        try:
            subprocess.run(cmd, check=True, timeout=3600, creationflags=NO_WINDOW)
            return
        except subprocess.CalledProcessError as exc:
            last_error = exc
    raise RuntimeError(f"ffmpeg konnte nicht nach {fmt.label} kodieren") from last_error


def _extract_cdparanoia(device: str, number: int, target: Path, cancel: threading.Event | None) -> bool:
    exe = shutil.which("cdparanoia")
    if not exe:
        return False
    proc = subprocess.Popen([exe, "-q", "-d", device, str(number), str(target)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while proc.poll() is None:
        if cancel is not None and cancel.is_set():
            proc.kill()
            raise RipCancelled()
        try:
            proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            pass
    return proc.returncode == 0 and target.exists()


def rip_track(
    info: CdInfo,
    track: CdTrack,
    device: str,
    target: Path,
    fmt_key: str,
    quality: str = "high",
    cover: bytes | None = None,
    use_paranoia: bool = True,
    progress: Callable[[float], None] | None = None,
    cancel: threading.Event | None = None,
    direct_read: bool = False,
) -> Path:
    fmt = FORMATS[fmt_key]
    bitrate = "" if fmt.lossless else fmt.qualities.get(quality, fmt.qualities.get("high", ""))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_target = target.with_name(target.stem + ".part." + fmt.ext)
    with tempfile.TemporaryDirectory(prefix="mediaverse-rip-") as tmpdir:
        tmp = Path(tmpdir)
        source: str
        options: dict = {}
        enc_progress = progress
        if track.source_file:  # macOS: Track liegt als AIFF vor
            source = track.source_file
        elif use_paranoia and shutil.which("cdparanoia") and _extract_cdparanoia(
                device, track.number, tmp / "track.wav", cancel):
            source = str(tmp / "track.wav")
            if progress:
                progress(0.5)
                enc_progress = lambda f: progress(0.5 + 0.5 * f)  # noqa: E731
        elif direct_read:
            # libmpv ohne cdda://: Sektoren direkt lesen (Windows/Linux)
            from mediaverse.core import cdreader

            wav = tmp / "track.wav"
            try:
                cdreader.extract_wav(device, track.offset - cdreader.LEAD_IN, track.length, wav,
                                     progress=(lambda f: progress(f * 0.7)) if progress else None,
                                     cancel=cancel)
            except InterruptedError:
                raise RipCancelled() from None
            source = str(wav)
            if progress:
                enc_progress = lambda f: progress(0.7 + 0.3 * f)  # noqa: E731
        else:
            source = "cdda://"
            start = (track.offset - info.tracks[0].offset) / 75.0
            options = {"cdrom_device": device, "start": start, "end": start + track.duration}
        try:
            encoded = False
            for i, codec in enumerate(fmt.codecs()):
                try:
                    encode_with_mpv(source, tmp_target, fmt, bitrate, options, enc_progress, cancel,
                                    track.duration, codec=codec)
                    encoded = True
                    break
                except RuntimeError:
                    if i == len(fmt.codecs()) - 1:
                        raise
            if not encoded:
                raise RuntimeError("Kodierung fehlgeschlagen")
        except RipCancelled:
            tmp_target.unlink(missing_ok=True)
            raise
        except RuntimeError:
            # Fallback: verlustfrei nach WAV, dann mit ffmpeg kodieren
            if not shutil.which("ffmpeg"):
                raise
            wav = tmp / "fallback.wav"
            if not source.startswith("cdda://") and source.lower().endswith(".wav"):
                wav = Path(source)
            else:
                encode_with_mpv(source, wav, FORMATS["wav"], "", options, enc_progress, cancel, track.duration)
            encode_with_ffmpeg(wav, tmp_target, fmt, bitrate)
    write_tags(tmp_target, fmt.key, info, track, cover)
    tmp_target.replace(target)
    if progress:
        progress(1.0)
    return target
