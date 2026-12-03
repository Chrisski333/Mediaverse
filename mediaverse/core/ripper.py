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
import struct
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

# In Dateinamen unzulässig (Windows ist am strengsten): < > : " / \ | ? * und Steuerzeichen
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}

DEFAULT_TEMPLATE = "{albumartist}/{album}/{title}"


def sanitize(component: str, fallback: str = "Unbekannt") -> str:
    """Macht aus einem Titel einen gültigen Datei- bzw. Ordnernamen.

    Unzulässige Zeichen werden durch ein Leerzeichen ersetzt – außer sie stehen am Anfang
    oder Ende oder neben einem Leerzeichen: dann werden sie ersatzlos entfernt. Doppelte
    Leerzeichen werden zu einem zusammengefasst.
    """
    text = component or ""
    out: list[str] = []
    for i, ch in enumerate(text):
        if not _INVALID.match(ch):
            out.append(ch)
            continue
        at_start_or_after_space = not out or out[-1] == " "
        nxt = text[i + 1] if i + 1 < len(text) else ""
        at_end_or_before_space = nxt == "" or nxt == " "
        if not (at_start_or_after_space or at_end_or_before_space):
            out.append(" ")
    result = re.sub(" {2,}", " ", "".join(out)).strip()
    result = result.rstrip(". ").strip()          # Windows: kein Punkt/Leerzeichen am Ende
    if result.split(".")[0].upper() in _RESERVED:  # Windows: reservierte Gerätenamen
        result = f"{result} (Titel)"
    return result[:150].strip() or fallback


def unique_target(path: Path, used: set[Path]) -> Path:
    """Gleiche Titel auf einer CD überschreiben sich nicht: „Titel (2).mp3“."""
    candidate, n = path, 2
    while candidate in used:
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    used.add(candidate)
    return candidate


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
        rel = (template or DEFAULT_TEMPLATE).format(**values)
    except (KeyError, ValueError, IndexError):
        rel = DEFAULT_TEMPLATE.format(**values)
    # Ordner trennen; jeder Teil wird erneut bereinigt (Vorlagen können eigenen Text enthalten)
    parts = [sanitize(p, "") for p in re.split(r"[/\\]", rel)]
    parts = [p for p in parts if p]
    if not parts:
        return folder / f"{sanitize(track.title, f'Titel {track.number}')}.{ext}"
    # with_suffix() würde bei Titeln mit Punkt („Vol. 2“) den Namensrest abschneiden
    return folder.joinpath(*parts[:-1], f"{parts[-1]}.{ext}")


# --------------------------------------------------------------------------- Tags

def _riff_info_chunk(fields: dict[str, str]) -> bytes:
    """RIFF-LIST/INFO-Block – diese Angaben zeigt z. B. der Windows-Explorer bei WAV-Dateien."""
    body = b"INFO"
    for key, value in fields.items():
        if not value:
            continue
        data = _ansi(value) + b"\0"
        body += key.encode("ascii") + struct.pack("<I", len(data)) + data + (b"\0" if len(data) % 2 else b"")
    return b"LIST" + struct.pack("<I", len(body)) + body


def _ansi(text: str) -> bytes:
    """RIFF-INFO-Texte liest Windows als Windows-1252; fehlende Zeichen werden angenähert."""
    import unicodedata

    out = bytearray()
    for ch in text:
        try:
            out += ch.encode("cp1252")
        except UnicodeEncodeError:
            plain = unicodedata.normalize("NFKD", ch).encode("cp1252", "ignore")
            out += plain or b"?"
    return bytes(out)


def write_wav_info(path: Path, fields: dict[str, str]) -> None:
    """Schreibt einen LIST/INFO-Block direkt hinter den Audiodaten (vorhandener wird ersetzt).

    Der Windows-Explorer wertet INFO-Blöcke nur hinter dem ``data``-Block aus (unter Windows
    geprüft); andere Programme lesen sie an jeder Stelle. Der ID3-Block bleibt dahinter erhalten.
    """
    raw = path.read_bytes()
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        return
    chunks, pos = [], 12
    while pos + 8 <= len(raw):
        cid, size = raw[pos:pos + 4], struct.unpack("<I", raw[pos + 4:pos + 8])[0]
        end = min(len(raw), pos + 8 + size + (size % 2))
        if not (cid == b"LIST" and raw[pos + 8:pos + 12] == b"INFO"):
            chunks.append((cid, raw[pos:end]))
        pos = end
    out = b""
    for cid, chunk in chunks:
        out += chunk
        if cid == b"data":
            out += _riff_info_chunk(fields)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(out) + 4) + b"WAVE" + out)


def write_tags(path: Path, fmt: str, info: CdInfo, track: CdTrack, cover: bytes | None) -> None:
    """Schreibt Titel, Interpret, Album, Jahr, Genre, Tracknummer, Cover usw. in die Datei."""
    total = len(info.tracks)
    artist = track.artist or info.artist
    year = str(info.year) if info.year else ""
    comment = "Gerippt mit Mediaverse"
    if fmt in ("mp3", "wav"):
        from mutagen.id3 import APIC, COMM, ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK, TXXX
        if fmt == "mp3":
            from mutagen.mp3 import MP3
            audio = MP3(str(path))
        else:
            from mutagen.wave import WAVE
            audio = WAVE(str(path))
        if audio.tags is None:
            audio.add_tags()
        tags: ID3 = audio.tags
        tags.add(TIT2(encoding=1, text=track.title))
        tags.add(TPE1(encoding=1, text=artist))
        tags.add(TPE2(encoding=1, text=info.artist))
        tags.add(TALB(encoding=1, text=info.album))
        tags.add(TRCK(encoding=1, text=f"{track.number}/{total}"))
        tags.add(TPOS(encoding=1, text="1/1"))
        tags.add(COMM(encoding=1, lang="deu", desc="", text=comment))
        if year:
            tags.add(TDRC(encoding=1, text=year))
        if info.genre:
            tags.add(TCON(encoding=1, text=info.genre))
        if info.mb_release_id:
            tags.add(TXXX(encoding=1, desc="MusicBrainz Album Id", text=info.mb_release_id))
        if cover:
            tags.add(APIC(encoding=1, mime="image/jpeg", type=3, desc="Cover", data=cover))
        # ID3v2.3 mit UTF-16: wird auch vom Windows-Explorer und älteren Playern gelesen
        audio.save(v2_version=3)
        if fmt == "wav":
            write_wav_info(path, {"INAM": track.title, "IART": artist, "IPRD": info.album,
                                  "ITRK": str(track.number), "ICRD": year, "IGNR": info.genre,
                                  "ICMT": comment})
    elif fmt == "m4a":
        from mutagen.mp4 import MP4, MP4Cover
        audio = MP4(str(path))
        audio["\xa9nam"] = track.title
        audio["\xa9ART"] = artist
        audio["aART"] = info.artist
        audio["\xa9alb"] = info.album
        audio["trkn"] = [(track.number, total)]
        audio["disk"] = [(1, 1)]
        audio["\xa9cmt"] = comment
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
        audio["discnumber"] = "1"
        audio["comment"] = comment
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
