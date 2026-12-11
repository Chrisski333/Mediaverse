"""API logic of the backend (without HTTP details).

``Api`` bundles all functions the user interface can call; ``httpserver`` maps the
HTTP routes onto its methods. Long-running work (library scan, ripping, EPG
download) runs in background threads and reports its progress as events
on the ``EventBus`` (delivered to the UI via server-sent events).
"""

from __future__ import annotations

import hashlib
import logging
import json
import sys
import threading
import time
import urllib.parse
from dataclasses import asdict
from pathlib import Path

from mediaverse import APP_NAME, __version__
from mediaverse.core import cdreader, discs, dvdinfo, epg, online, online_search, streams
from mediaverse.core.epg import EpgStore
from mediaverse.core.cd import CdInfo, apply_release, download_cover, lookup_musicbrainz, read_toc
from mediaverse.core.discs import Drive
from mediaverse.core.formats import PLAYLIST_EXTENSIONS, is_stream_url, media_kind
from mediaverse.core.library import Library, Track, read_metadata
from mediaverse.core.media import MediaItem
from mediaverse.core.playlist_files import load_playlist_file
from mediaverse.core.ripper import FORMATS, QUALITY_LABELS, RipCancelled, build_target, rip_track, unique_target
from mediaverse.paths import cover_cache_dir, data_dir
from mediaverse.server.audio import AudioEngine
from mediaverse.server.events import EventBus
from mediaverse.server.converter import Converter
from mediaverse.server.downloader import Downloader
from mediaverse.server.recorder import Recorder
from mediaverse.server.video import TranscodeSessions, probe, thumbnail
from mediaverse.settings import DEFAULTS, Settings

log = logging.getLogger("mediaverse.api")


class ApiError(Exception):
    """Error with a message for the user and the HTTP status code to answer with."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def item_dict(item: MediaItem) -> dict:
    """Queue entry as JSON-compatible dict (including the display title)."""
    d = asdict(item)
    d["display_title"] = item.display_title
    return d


def track_dict(t: Track) -> dict:
    """Library track as dict, with the ready-made queue entry in "item"."""
    d = asdict(t)
    d["item"] = item_dict(t.to_media_item())
    return d


def drive_dict(d: Drive) -> dict:
    """Drive as dict (including the German name of the medium type)."""
    return {**asdict(d), "type_label": d.type_label}


def disc_title_info(drive: Drive) -> dict:
    """Title table of a DVD: ``titles`` (dicts, or None if unreadable), ``main`` (index of
    the main title) and ``key`` (stable identifier of the disc, used to resume playback)."""
    if drive.disc_type != discs.DVD:
        return {"titles": None, "main": None, "key": ""}
    titles = dvdinfo.read_titles(drive.mount or drive.device)
    if not titles:
        return {"titles": None, "main": None, "key": ""}
    main = dvdinfo.main_title(titles)
    # Same disc → same key, also in another drive or as a copied folder
    signature = drive.label + "|" + ",".join(f"{t.length:.0f}/{t.chapters}" for t in titles)
    key = hashlib.sha1(signature.encode("utf-8")).hexdigest()[:16]
    return {"titles": [t.to_dict() for t in titles], "main": main.index if main else None, "key": key}


def disc_media_item(drive: Drive, title: int | None = None) -> MediaItem:
    """Queue entry for a DVD/Blu-ray (``title`` = specific title, else the main title).

    For DVDs whose title table is readable, the main title is chosen here (the longest
    one) instead of leaving it to libmpv: libmpv would have to open every title of the
    disc to find it, which takes minutes on copy-protected discs with many dummy
    titles and was the main cause of timeouts. The title list travels with the item
    (title menu of the player, resuming playback via ``disc_key``).
    """
    info = disc_title_info(drive)
    if title is None:
        title = info["main"]
    url, opts = drive.mpv_url(title)
    kind = "bluray" if drive.disc_type == discs.BLURAY else "dvd"
    item = MediaItem(url, title=drive.label or drive.type_label, album=drive.type_label, kind=kind, options=opts)
    if info["titles"]:
        item.disc_titles = info["titles"]
        item.disc_key = info["key"]
        item.duration = next((t["length"] for t in info["titles"] if t["index"] == title), 0) or None
    return item


def cd_dict(info: CdInfo, device: str) -> dict:
    """Audio CD information for the UI (TOC, metadata, alternative MusicBrainz releases)."""
    return {
        "device": device, "disc_id": info.disc_id, "album": info.album, "artist": info.artist,
        "year": info.year, "genre": info.genre, "cover_url": info.cover_url,
        "cover": getattr(info, "cover_file", None),
        "total_duration": info.total_duration,
        "tracks": [{"number": t.number, "title": t.title, "artist": t.artist, "duration": t.duration,
                    "offset": t.offset} for t in info.tracks],
        "releases": [{"title": r.get("title", ""), "country": r.get("country", ""),
                      "date": r.get("date", "")} for r in info.extra_releases],
    }


class Api:
    """All backend functions offered to the user interface."""

    def __init__(self, settings: Settings, library: Library) -> None:
        self.settings = settings
        self.library = library
        self.bus = EventBus()
        self.audio = AudioEngine(self.bus, settings)
        self.sessions = TranscodeSessions()
        self.radio = streams.RadioBrowser()
        self.cds: dict[str, tuple[CdInfo, Drive]] = {}   # device → (TOC/metadata, drive) of read CDs
        self._scan_lock = threading.Lock()
        self._scanning = False
        self._rip_lock = threading.Lock()
        self._rip_cancel: threading.Event | None = None   # set while a rip is running
        self.epg = EpgStore(data_dir() / "epg")
        self.recorder = Recorder(self.bus, settings, library)
        self.downloads = Downloader(self.bus, settings, library)
        self.converter = Converter(self.bus, library)
        self.epg_playlist_urls: list[str] = []   # EPG addresses from loaded M3U lists
        # Station lists of the DAB+/DVB-T2 support removed in 0.6.0
        for leftover in ("dab.json", "dvb.json", "channels.conf"):
            (data_dir() / leftover).unlink(missing_ok=True)
        self.base_url = ""          # set after the HTTP server has started
        self.token = ""             # access token of the HTTP server (for CD audio URLs)

    # ------------------------------------------------------------------ general

    def state(self) -> dict:
        """Overall state for the UI at startup (version, settings, formats, countries …)."""
        return {
            "app": APP_NAME, "version": __version__, "platform": sys.platform,
            # Version of the Python running the backend (shown in the About dialog)
            "python": sys.version.split()[0],
            "audio": self.audio.status(),
            "settings": {k: self.settings.get(k) for k in DEFAULTS},
            "rip_formats": [{"key": f.key, "label": f.label, "lossless": f.lossless} for f in FORMATS.values()],
            "rip_qualities": QUALITY_LABELS,
            "tv_countries": streams.TV_COUNTRIES, "tv_categories": streams.TV_CATEGORIES,
            "scanning": self._scanning,
            "log_path": str(data_dir() / "mediaverse.log"),
        }

    def set_settings(self, values: dict) -> dict:
        """Stores settings; changed library folders are removed from or added to the library."""
        before = set(self.settings.get("library_folders"))
        for key, value in values.items():
            self.settings.set(key, value, save=False)
        self.settings.save()
        if "library_folders" in values:
            after = set(values["library_folders"])
            for removed in before - after:
                self.library.remove_folder(removed)
            if after - before:
                self.scan()
        return self.state()

    # ------------------------------------------------------------------ media library

    def scan(self) -> bool:
        """Starts a library scan in the background; False if one is already running."""
        with self._scan_lock:
            if self._scanning:
                return False
            self._scanning = True
        folders = self.settings.get("library_folders")

        def work() -> None:
            count = 0
            try:
                self.bus.publish("scan.started", None)
                # Report the progress only every 25 files to limit the number of events
                count = self.library.scan(
                    folders, progress=lambda i, n, _f: (i % 25 == 0 or i == n)
                    and self.bus.publish("scan.progress", {"done": i, "total": n}))
            except Exception as exc:  # pragma: no cover
                self.bus.publish("scan.error", str(exc))
            finally:
                self._scanning = False
                self.bus.publish("scan.finished", {"count": count, "stats": self.library.stats()})

        threading.Thread(target=work, daemon=True).start()
        return True

    def tracks(self, kind="audio", search="", order="artist") -> list[dict]:  # noqa: ANN001
        """Library tracks of a kind (audio/video), filtered and sorted."""
        return [track_dict(t) for t in self.library.tracks(kind, search, order)]

    def album(self, name: str, artist: str) -> list[dict]:
        """Tracks of an album."""
        return [track_dict(t) for t in self.library.album_tracks(name, artist)]

    def albums(self, search: str = "", artist: str | None = None) -> list[dict]:
        """Albums (of an artist, if given)."""
        return [asdict(a) for a in self.library.albums(artist=artist, search=search)]

    def artists(self, search: str = "") -> list[dict]:
        """Artists with their number of tracks."""
        return [{"name": n, "count": c} for n, c in self.library.artists(search)]

    # ------------------------------------------------------------------ opening files

    def items_from_paths(self, paths: list[str]) -> list[dict]:
        """Queue entries for opened/dropped files, folders, playlists and URLs."""
        return [item_dict(i) for i in self._collect(paths)]

    def _collect(self, paths: list[str]) -> list[MediaItem]:
        """Expands paths: URLs, DVD/Blu-ray folders/ISOs, folders (recursively), playlists, files."""
        items: list[MediaItem] = []
        for p in paths:
            if "://" in p:
                low = p.lower()
                # HLS/DASH addresses are usually live TV, others radio or video files
                kind = "tv" if any(x in low for x in (".m3u8", ".mpd", "/hls")) else (
                    "video" if media_kind(low.split("?")[0]) == "video" else "stream")
                items.append(MediaItem(p, kind=kind if is_stream_url(p) else "video"))
                continue
            path = Path(p)
            drive = discs.drive_from_folder(str(path)) if (path.is_dir() or path.suffix.lower() == ".iso") else None
            if drive is not None:
                items.append(disc_media_item(drive))
                continue
            if path.is_dir():
                files = sorted(f for f in path.rglob("*") if f.is_file() and media_kind(f))
                items += self._collect([str(f) for f in files])
                continue
            if path.suffix.lower() in PLAYLIST_EXTENSIONS:
                try:
                    entries = load_playlist_file(path)
                except OSError:
                    continue
                for e in entries:
                    kind = "stream" if is_stream_url(e.url) else (media_kind(e.url) or "audio")
                    items.append(MediaItem(e.url, e.title, duration=e.duration, kind=kind))
                continue
            kind = media_kind(path)
            if kind and path.is_file():
                try:
                    meta = read_metadata(path, cover_cache_dir())
                except Exception:
                    meta = {"title": path.stem, "artist": "", "album": "", "duration": None, "cover": None}
                items.append(MediaItem(str(path), meta["title"], meta["artist"], meta["album"],
                                       meta["duration"], meta["cover"], kind))
        return items

    # ------------------------------------------------------------------ video

    def probe(self, url: str, options: dict | None = None) -> dict:
        """Analyses a video (tracks, duration, chapters, direct playability)."""
        try:
            return probe(url, options)
        except Exception as exc:
            raise ApiError(str(exc), 422) from exc

    def thumbnail(self, path: str, duration: float | None) -> Path | None:
        """Preview image of a video file."""
        return thumbnail(path, duration)

    # ------------------------------------------------------------------ discs

    def drives(self) -> list[dict]:
        """All optical drives with their medium."""
        return [drive_dict(d) for d in discs.list_drives()]

    def drive_from_folder(self, path: str) -> dict:
        """Pseudo drive for a DVD/Blu-ray folder or ISO image."""
        d = discs.drive_from_folder(path)
        if d is None:
            raise ApiError("Der Ordner enthält weder VIDEO_TS (DVD) noch BDMV (Blu-ray).")
        return drive_dict(d)

    @staticmethod
    def _drive_arg(drive: dict) -> Drive:
        """Drive from the dict the UI sends back (as produced by ``drive_dict``)."""
        return Drive(**{k: drive[k] for k in ("device", "name", "mount", "disc_type", "label")})

    def disc_titles(self, drive: dict) -> dict:
        """Titles of a DVD read from its IFO files (``titles`` is None if unreadable)."""
        return disc_title_info(self._drive_arg(drive))

    def disc_item(self, drive: dict, title: int | None = None) -> dict:
        """Queue entry for a DVD/Blu-ray (``title`` = specific title, else the main title)."""
        return item_dict(disc_media_item(self._drive_arg(drive), title))

    def eject(self, device: str) -> bool:
        """Ejects the disc of a drive."""
        drive = next((d for d in discs.list_drives() if d.device == device), None)
        return discs.eject(drive) if drive else False

    def _drive(self, device: str) -> Drive:
        """Current state of a drive (raises ApiError 404 if it is gone)."""
        drive = next((d for d in discs.list_drives() if d.device == device), None)
        if drive is None:
            raise ApiError("Laufwerk nicht gefunden", 404)
        return drive

    def cd_read(self, device: str) -> dict:
        """Reads the TOC of an audio CD."""
        drive = self._drive(device)
        try:
            info = read_toc(drive)
        except OSError as exc:
            raise ApiError(str(exc), 422) from exc
        self.cds[device] = (info, drive)
        return cd_dict(info, device)

    def _cd(self, device: str) -> tuple[CdInfo, Drive]:
        """CD information (read on first use)."""
        if device not in self.cds:
            self.cd_read(device)
        return self.cds[device]

    def cd_lookup(self, device: str) -> dict:
        """Looks the CD up at MusicBrainz and downloads its cover."""
        info, _drive = self._cd(device)
        try:
            found = lookup_musicbrainz(info)
        except Exception as exc:
            raise ApiError(f"MusicBrainz-Abfrage fehlgeschlagen: {exc}", 502) from exc
        if found and info.cover_url:
            cover = download_cover(info.cover_url, cover_cache_dir() / f"cd-{info.mb_release_id}.jpg")
            info.cover_file = str(cover) if cover else None  # type: ignore[attr-defined]
        return {"found": found, "cd": cd_dict(info, device)}

    def cd_release(self, device: str, index: int) -> dict:
        """Switches to another of the MusicBrainz releases found."""
        info, _drive = self._cd(device)
        if 0 <= index < len(info.extra_releases):
            apply_release(info, info.extra_releases[index])
        return cd_dict(info, device)

    def _apply_cd_edits(self, info: CdInfo, edits: dict | None) -> None:
        """Applies the album/track data edited by the user in the CD page."""
        if not edits:
            return
        info.album = edits.get("album", info.album)
        info.artist = edits.get("artist", info.artist)
        year = str(edits.get("year") or "")
        info.year = int(year) if year.isdigit() else None
        info.genre = edits.get("genre", info.genre)
        for t, e in zip(info.tracks, edits.get("tracks", [])):
            t.title = (e.get("title") or f"Titel {t.number}").strip()
            t.artist = (e.get("artist") or info.artist).strip()

    def cd_items(self, device: str, edits: dict | None = None) -> list[dict]:
        """Queue entries for all tracks of a CD, with the best playback method available.

        macOS: the AIFF files of the volume; libmpv with CD support: cdda:// with the
        track's time range; otherwise WAV streamed by our own sector reader.
        """
        info, drive = self._cd(device)
        self._apply_cd_edits(info, edits)
        cover = getattr(info, "cover_file", None)
        first = info.tracks[0].offset
        items = []
        for t in info.tracks:
            if t.source_file:
                items.append(MediaItem(t.source_file, t.title, t.artist or info.artist, info.album,
                                       t.duration, cover, "cd"))
            elif self.audio.cdda_supported:
                start = (t.offset - first) / 75.0
                items.append(MediaItem("cdda://", t.title, t.artist or info.artist, info.album, t.duration,
                                       cover, "cd", options={"cdrom-device": drive.device,
                                                             "start": f"{start:.3f}",
                                                             "end": f"{start + t.duration:.3f}"}))
            elif cdreader.supported():
                # libmpv without CD support (e.g. Windows): the backend reads the sectors itself
                query = urllib.parse.urlencode({"device": drive.device, "lba": t.offset - cdreader.LEAD_IN,
                                                "count": t.length, "token": self.token})
                items.append(MediaItem(f"{self.base_url}/cd/audio.wav?{query}", t.title, t.artist or info.artist,
                                       info.album, t.duration, cover, "cd"))
            else:
                raise ApiError("Audio-CDs können auf diesem System nicht abgespielt werden.")
        return [item_dict(i) for i in items]

    def rip(self, device: str, numbers: list[int], fmt: str, quality: str, folder: str, template: str,
            edits: dict | None = None) -> bool:
        """Starts ripping the chosen tracks in the background (progress via "rip.*" events)."""
        if fmt not in FORMATS:
            raise ApiError("Unbekanntes Format")
        info, drive = self._cd(device)
        self._apply_cd_edits(info, edits)
        tracks = [t for t in info.tracks if t.number in set(numbers)]
        if not tracks:
            raise ApiError("Keine Titel ausgewählt.")
        folder_path = Path(folder or self.settings.get("rip_folder")).expanduser()
        template = template or self.settings.get("rip_template")
        for key, value in (("rip_format", fmt), ("rip_quality", quality), ("rip_folder", str(folder_path)),
                           ("rip_template", template)):
            self.settings.set(key, value, save=False)
        self.settings.save()
        cover_file = getattr(info, "cover_file", None)
        cover = Path(cover_file).read_bytes() if cover_file and Path(cover_file).exists() else None
        cancel = threading.Event()
        # Check and set under a lock: two quick clicks used to be able to start two rips
        with self._rip_lock:
            if self._rip_cancel is not None:
                raise ApiError("Es läuft bereits ein Rip-Vorgang.")
            self._rip_cancel = cancel
        bus = self.bus
        used_targets: set[Path] = set()   # prevents identical titles from overwriting each other

        def work() -> None:
            written: list[str] = []
            error = None
            try:
                for i, track in enumerate(tracks):
                    target = unique_target(build_target(folder_path, template, info, track, FORMATS[fmt].ext),
                                           used_targets)
                    bus.publish("rip.progress", {"index": i, "total": len(tracks), "fraction": 0,
                                                 "title": track.title, "number": track.number})
                    try:
                        rip_track(info, track, drive.device, target, fmt, quality, cover,
                                  direct_read=not self.audio.cdda_supported and cdreader.supported(),
                                  progress=lambda f, i=i, t=track: bus.publish(
                                      "rip.progress", {"index": i, "total": len(tracks), "fraction": f,
                                                       "title": t.title, "number": t.number}),
                                  cancel=cancel)
                    except RipCancelled:
                        break
                    written.append(str(target))
                if written and self.settings.get("rip_add_to_library"):
                    self.library.add_files(written)
                if not cancel.is_set() and self.settings.get("rip_eject_when_done"):
                    discs.eject(drive)
            except Exception as exc:
                error = str(exc)
            finally:
                self._rip_cancel = None
                bus.publish("rip.finished", {"files": written, "cancelled": cancel.is_set(),
                                             "error": error, "folder": str(folder_path)})

        threading.Thread(target=work, daemon=True).start()
        return True

    def rip_cancel(self) -> None:
        """Cancels a running rip (the current track is discarded)."""
        if self._rip_cancel is not None:
            self._rip_cancel.set()

    # ------------------------------------------------------------------ radio & TV

    def _kodinerds_radio(self) -> list:
        """The Kodinerds radio list (kept in memory for 6 hours; empty if unreachable)."""
        cached = getattr(self, "_kn_radio", None)
        if cached and time.time() - cached[0] < 6 * 3600:
            return cached[1]
        try:
            stations = streams.fetch_kodinerds("radio")
        except Exception as exc:  # the radio page still works with radio-browser alone
            log.info("Kodinerds-Radioliste nicht erreichbar: %s", exc)
            return cached[1] if cached else []
        self._kn_radio = (time.time(), stations)
        return stations

    def radio_search(self, name: str = "", country: str = "", tag: str = "") -> list[dict]:
        """Radio stations by search, or the most popular ones without search terms.

        Results of radio-browser are completed with the matching stations of the Kodinerds
        list; all streams of a station are grouped into one entry (radio-browser often
        lists a station several times, e.g. with different bit rates).
        """
        extra = []
        if not tag:   # Kodinerds has no genres
            code = "uk" if country.lower() == "gb" else country.lower()
            needle = streams.normalize_name(name)
            extra = [st for st in self._kodinerds_radio()
                     if (not code or st.country == code) and (not needle or needle in streams.normalize_name(st.name))]
        try:
            if not name and not tag:
                result = self.radio.top(150, country)
            else:
                result = self.radio.search(name=name, country=country, tag=tag)
        except Exception as exc:
            if not extra:
                raise ApiError(str(exc), 502) from exc
            result = []
        return [s.to_dict() for s in streams.group_stations(result, extra)]

    def radio_collections(self) -> list[dict]:
        """Available station collections."""
        return [{"key": c.key, "label": c.label} for c in streams.RADIO_COLLECTIONS.values()]

    def radio_collection(self, key: str) -> list[dict]:
        """Stations of a collection (cached for 6 hours, resolving takes many requests)."""
        col = streams.RADIO_COLLECTIONS.get(key)
        if col is None:
            raise ApiError("Unbekannte Sammlung", 404)
        cache = data_dir() / "cache" / f"radio-{key}.json"
        cached = None
        try:
            cached = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        if cached and time.time() - cached.get("time", 0) < 6 * 3600:
            return cached["stations"]
        try:
            stations = [st.to_dict() for st in streams.fetch_collection(self.radio, col)]
        except Exception as exc:
            if cached:  # offline: use the last known list
                return cached["stations"]
            raise ApiError(str(exc), 502) from exc
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"time": time.time(), "stations": stations}, ensure_ascii=False),
                         encoding="utf-8")
        return stations

    def radio_click(self, uuid: str) -> None:
        """Reports a played station to radio-browser (in the background)."""
        threading.Thread(target=self.radio.count_click, args=(uuid,), daemon=True).start()

    def tv(self, country: str = "", category: str = "", url: str = "") -> list[dict]:
        """TV stations of an M3U address, a category, SRG or a country."""
        try:
            if url:
                result, epg_urls = streams.fetch_m3u_url(url)
                self.epg_playlist_urls = list(dict.fromkeys(self.epg_playlist_urls + epg_urls))
            elif category:
                result = streams.fetch_tv_category(category)
            elif country == "srg":
                result = streams.fetch_srg_livestreams()
            else:
                code = country or self.settings.get("tv_country") or "de"
                self.settings.set("tv_country", code)
                result = streams.fetch_tv_country(code)
        except Exception as exc:
            raise ApiError(str(exc), 502) from exc
        return [s.to_dict() for s in result]

    # ------------------------------------------------------------------ programme guide

    def epg_sources(self, country: str = "") -> list[str]:
        """EPG sources for a country: defaults, own sources and those of loaded M3U lists."""
        if not self.settings.get("epg_enabled"):
            return []
        code = {"gb": "uk", "srg": "ch"}.get(country.lower(), country.lower())
        return list(dict.fromkeys(epg.DEFAULT_SOURCES.get(code, []) + list(self.settings.get("epg_sources") or [])
                                  + self.epg_playlist_urls))

    def epg_now(self, country: str, stations: list[dict]) -> dict:
        """Current/next programme of the given stations; starts loading missing sources."""
        loading = self.epg.ensure(self.epg_sources(country), on_done=lambda url, err: self.bus.publish(
            "epg.updated", {"url": url, "error": err}))
        items = {}
        for st in stations:
            info = self.epg.now_next(st.get("epg_id", ""), st.get("name", ""))
            if info:
                items[st.get("url", "")] = info
        return {"loading": loading, "errors": self.epg.status()["errors"], "items": items,
                "enabled": bool(self.settings.get("epg_enabled"))}

    def record_start(self, url: str, title: str, kind: str, options: dict | None) -> dict:
        """Starts recording a radio/TV stream."""
        if url.startswith("srg:"):
            url = self.resolve_stream(url)["url"]
        if not url.startswith(("http://", "https://", "rtmp://", "rtsp://", "udp://", "rtp://", "mms://", "srt://")):
            raise ApiError("Mitschnitte sind nur für Radio- und TV-Streams möglich.")
        try:
            return self.recorder.start(url, title, kind, options)
        except Exception as exc:
            raise ApiError(f"Mitschnitt konnte nicht gestartet werden: {exc}", 500) from exc

    def record_stop(self, job_id: str) -> dict:
        """Stops a recording."""
        try:
            return self.recorder.stop(job_id)
        except KeyError as exc:
            raise ApiError("Unbekannter Mitschnitt", 404) from exc

    # ------------------------------------------------------------------ downloads (yt-dlp)

    def download_start(self, url: str, mode: str = "video", title: str = "") -> dict:
        """Starts downloading a video or its sound (page address of a portal or a direct address)."""
        try:
            return self.downloads.start(url, mode, title)
        except (RuntimeError, ValueError, OSError) as exc:
            raise ApiError(str(exc)) from exc

    def convert_start(self, paths: list[str], profile: str, quality: str = "medium", height: str = "",
                      folder: str = "", add_to_library: bool = False) -> list[dict]:
        """Queues the conversion of files into another format (see server/converter.py)."""
        try:
            return self.converter.start(paths, profile, quality, height, folder, add_to_library)
        except (RuntimeError, ValueError, OSError) as exc:
            raise ApiError(str(exc)) from exc

    def convert_cancel(self, job_id: str) -> dict:
        try:
            return self.converter.cancel(job_id)
        except KeyError as exc:
            raise ApiError("Unbekannte Umwandlung", 404) from exc

    def download_cancel(self, job_id: str) -> dict:
        try:
            return self.downloads.cancel(job_id)
        except KeyError as exc:
            raise ApiError("Unbekannter Download", 404) from exc

    # ------------------------------------------------------------------ video portals & broadcaster libraries

    def online_portals(self) -> dict:
        """Portal list, yt-dlp availability and search sources."""
        return {"portals": online.PORTALS, "available": online.available(),
                "search_sources": online_search.SOURCES}

    def online_search(self, query: str, sources: list[str] | None = None) -> dict:
        """Combined search in the chosen sources."""
        return online_search.search(query, sources)

    def online_check(self, url: str) -> dict:
        """Whether a page shown in the portal browser is playable via yt-dlp."""
        return {"supported": online.supported_site(url)}

    def online_resolve(self, url: str) -> dict:
        """Resolves a portal page into a queue entry."""
        try:
            return online.resolve(url)
        except online.OnlineError as exc:
            raise ApiError(str(exc), 422) from exc

    def resolve_stream(self, url: str) -> dict:
        """Converts special station addresses (e.g. srg:urn:…) into playable addresses."""
        if url.startswith("srg:"):
            try:
                return {"url": streams.resolve_srg(url[4:])}
            except PermissionError as exc:
                raise ApiError(str(exc), 451) from exc   # 451 = unavailable for legal reasons (geo-block)
            except Exception as exc:
                raise ApiError(f"SRG-Stream nicht verfügbar: {exc}", 502) from exc
        return {"url": url}

    def epg_schedule(self, epg_id: str, name: str) -> dict:
        """Programme schedule of a station."""
        info = self.epg.schedule(epg_id, name)
        if info is None:
            raise ApiError("Für diesen Sender liegen keine Programmdaten vor.", 404)
        return info

    def shutdown(self) -> None:
        """Stops everything running in the background (on exit)."""
        self.recorder.stop_all()
        self.downloads.cancel_all()
        self.converter.cancel_all()
        self.sessions.stop_all()
        self.rip_cancel()
        self.audio.shutdown()

