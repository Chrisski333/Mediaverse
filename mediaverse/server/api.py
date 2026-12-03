"""API-Logik des Backends (ohne HTTP-Details)."""

from __future__ import annotations

import sys
import json
import threading
import time
import urllib.parse
from dataclasses import asdict
from pathlib import Path

from mediaverse import APP_NAME, __version__
from mediaverse.core import antenna, cdreader, discs, epg, online, online_search, streams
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
from mediaverse.server.recorder import Recorder
from mediaverse.server.video import TranscodeSessions, probe, thumbnail
from mediaverse.settings import DEFAULTS, Settings


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def item_dict(item: MediaItem) -> dict:
    d = asdict(item)
    d["display_title"] = item.display_title
    return d


def track_dict(t: Track) -> dict:
    d = asdict(t)
    d["item"] = item_dict(t.to_media_item())
    return d


def drive_dict(d: Drive) -> dict:
    return {**asdict(d), "type_label": d.type_label}


def cd_dict(info: CdInfo, device: str) -> dict:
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
    def __init__(self, settings: Settings, library: Library) -> None:
        self.settings = settings
        self.library = library
        self.bus = EventBus()
        self.audio = AudioEngine(self.bus, settings)
        self.sessions = TranscodeSessions()
        self.radio = streams.RadioBrowser()
        self.cds: dict[str, tuple[CdInfo, Drive]] = {}
        self._scan_lock = threading.Lock()
        self._scanning = False
        self._rip_cancel: threading.Event | None = None
        self.epg = EpgStore(data_dir() / "epg")
        self.recorder = Recorder(self.bus, settings, library)
        self.epg_playlist_urls: list[str] = []   # EPG-Adressen aus geladenen M3U-Listen
        self.dab = antenna.DabReceiver(data_dir() / "dab.json", lambda k, d="": self.settings.get(k) or d)
        self.dvb = antenna.DvbTuner(data_dir())
        self.base_url = ""          # wird nach dem Start des HTTP-Servers gesetzt
        self.token = ""

    # ------------------------------------------------------------------ Allgemein

    def state(self) -> dict:
        return {
            "app": APP_NAME, "version": __version__, "platform": sys.platform,
            "audio": self.audio.status(),
            "settings": {k: self.settings.get(k) for k in DEFAULTS if k != "window_geometry"},
            "rip_formats": [{"key": f.key, "label": f.label, "lossless": f.lossless} for f in FORMATS.values()],
            "rip_qualities": QUALITY_LABELS,
            "tv_countries": streams.TV_COUNTRIES, "tv_categories": streams.TV_CATEGORIES,
            "scanning": self._scanning,
            "log_path": str(data_dir() / "mediaverse.log"),
        }

    def set_settings(self, values: dict) -> dict:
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

    # ------------------------------------------------------------------ Mediathek

    def scan(self) -> bool:
        with self._scan_lock:
            if self._scanning:
                return False
            self._scanning = True
        folders = self.settings.get("library_folders")

        def work() -> None:
            count = 0
            try:
                self.bus.publish("scan.started", None)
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
        return [track_dict(t) for t in self.library.tracks(kind, search, order)]

    def album(self, name: str, artist: str) -> list[dict]:
        return [track_dict(t) for t in self.library.album_tracks(name, artist)]

    def albums(self, search: str = "", artist: str | None = None) -> list[dict]:
        return [asdict(a) for a in self.library.albums(artist=artist, search=search)]

    def artists(self, search: str = "") -> list[dict]:
        return [{"name": n, "count": c} for n, c in self.library.artists(search)]

    # ------------------------------------------------------------------ Öffnen

    def items_from_paths(self, paths: list[str]) -> list[dict]:
        return [item_dict(i) for i in self._collect(paths)]

    def _collect(self, paths: list[str]) -> list[MediaItem]:
        items: list[MediaItem] = []
        for p in paths:
            if "://" in p:
                low = p.lower()
                kind = "tv" if any(x in low for x in (".m3u8", ".mpd", "/hls")) else (
                    "video" if media_kind(low.split("?")[0]) == "video" else "stream")
                items.append(MediaItem(p, kind=kind if is_stream_url(p) else "video"))
                continue
            path = Path(p)
            drive = discs.drive_from_folder(str(path)) if (path.is_dir() or path.suffix.lower() == ".iso") else None
            if drive is not None:
                url, opts = drive.mpv_url()
                items.append(MediaItem(url, drive.label, kind=drive.disc_type, options=opts,
                                       album=drive.type_label))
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

    # ------------------------------------------------------------------ Video

    def probe(self, url: str, options: dict | None = None) -> dict:
        try:
            return probe(url, options)
        except Exception as exc:
            raise ApiError(str(exc), 422) from exc

    def thumbnail(self, path: str, duration: float | None) -> Path | None:
        return thumbnail(path, duration)

    # ------------------------------------------------------------------ Discs

    def drives(self) -> list[dict]:
        return [drive_dict(d) for d in discs.list_drives()]

    def drive_from_folder(self, path: str) -> dict:
        d = discs.drive_from_folder(path)
        if d is None:
            raise ApiError("Der Ordner enthält weder VIDEO_TS (DVD) noch BDMV (Blu-ray).")
        return drive_dict(d)

    def disc_item(self, drive: dict, title: int | None = None) -> dict:
        d = Drive(**{k: drive[k] for k in ("device", "name", "mount", "disc_type", "label")})
        url, opts = d.mpv_url(title)
        kind = "bluray" if d.disc_type == discs.BLURAY else "dvd"
        return item_dict(MediaItem(url, title=d.label or d.type_label, album=d.type_label, kind=kind,
                                   options=opts))

    def eject(self, device: str) -> bool:
        drive = next((d for d in discs.list_drives() if d.device == device), None)
        return discs.eject(drive) if drive else False

    def _drive(self, device: str) -> Drive:
        drive = next((d for d in discs.list_drives() if d.device == device), None)
        if drive is None:
            raise ApiError("Laufwerk nicht gefunden", 404)
        return drive

    def cd_read(self, device: str) -> dict:
        drive = self._drive(device)
        try:
            info = read_toc(drive)
        except OSError as exc:
            raise ApiError(str(exc), 422) from exc
        self.cds[device] = (info, drive)
        return cd_dict(info, device)

    def _cd(self, device: str) -> tuple[CdInfo, Drive]:
        if device not in self.cds:
            self.cd_read(device)
        return self.cds[device]

    def cd_lookup(self, device: str) -> dict:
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
        info, _drive = self._cd(device)
        if 0 <= index < len(info.extra_releases):
            apply_release(info, info.extra_releases[index])
        return cd_dict(info, device)

    def _apply_cd_edits(self, info: CdInfo, edits: dict | None) -> None:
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
                # libmpv ohne CD-Unterstützung (z. B. Windows): Backend liest die Sektoren selbst
                query = urllib.parse.urlencode({"device": drive.device, "lba": t.offset - cdreader.LEAD_IN,
                                                "count": t.length, "token": self.token})
                items.append(MediaItem(f"{self.base_url}/cd/audio.wav?{query}", t.title, t.artist or info.artist,
                                       info.album, t.duration, cover, "cd"))
            else:
                raise ApiError("Audio-CDs können auf diesem System nicht abgespielt werden.")
        return [item_dict(i) for i in items]

    def rip(self, device: str, numbers: list[int], fmt: str, quality: str, folder: str, template: str,
            edits: dict | None = None) -> bool:
        if self._rip_cancel is not None:
            raise ApiError("Es läuft bereits ein Rip-Vorgang.")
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
        self._rip_cancel = cancel
        bus = self.bus
        used_targets: set[Path] = set()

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
        if self._rip_cancel is not None:
            self._rip_cancel.set()

    # ------------------------------------------------------------------ Radio & TV

    def radio_search(self, name: str = "", country: str = "", tag: str = "") -> list[dict]:
        try:
            if not name and not tag:
                result = self.radio.top(150, country)
            else:
                result = self.radio.search(name=name, country=country, tag=tag)
        except Exception as exc:
            raise ApiError(str(exc), 502) from exc
        return [s.to_dict() for s in result]

    def radio_collections(self) -> list[dict]:
        return [{"key": c.key, "label": c.label} for c in streams.RADIO_COLLECTIONS.values()]

    def radio_collection(self, key: str) -> list[dict]:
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
            if cached:  # ohne Netz: letzte bekannte Liste verwenden
                return cached["stations"]
            raise ApiError(str(exc), 502) from exc
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"time": time.time(), "stations": stations}, ensure_ascii=False),
                         encoding="utf-8")
        return stations

    def radio_click(self, uuid: str) -> None:
        threading.Thread(target=self.radio.count_click, args=(uuid,), daemon=True).start()

    def tv(self, country: str = "", category: str = "", url: str = "") -> list[dict]:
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

    # ------------------------------------------------------------------ Programmführer

    def epg_sources(self, country: str = "") -> list[str]:
        if not self.settings.get("epg_enabled"):
            return []
        code = {"gb": "uk", "srg": "ch"}.get(country.lower(), country.lower())
        return list(dict.fromkeys(epg.DEFAULT_SOURCES.get(code, []) + list(self.settings.get("epg_sources") or [])
                                  + self.epg_playlist_urls))

    def epg_now(self, country: str, stations: list[dict]) -> dict:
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
        if url.startswith("srg:"):
            url = self.resolve_stream(url)["url"]
        if not url.startswith(("http://", "https://", "rtmp://", "rtsp://", "udp://", "rtp://", "mms://", "srt://")):
            raise ApiError("Mitschnitte sind nur für Radio- und TV-Streams möglich.")
        try:
            return self.recorder.start(url, title, kind, options)
        except Exception as exc:
            raise ApiError(f"Mitschnitt konnte nicht gestartet werden: {exc}", 500) from exc

    def record_stop(self, job_id: str) -> dict:
        try:
            return self.recorder.stop(job_id)
        except KeyError as exc:
            raise ApiError("Unbekannter Mitschnitt", 404) from exc

    # ------------------------------------------------------------------ Antenne: DAB+ und DVB-T2

    def antenna_state(self) -> dict:
        tool = self.dab.tool()
        return {
            "dab": {"tool": tool, "running": self.dab.running(), "channel": self.dab.channel,
                    "stations": self.dab.stations, "scan": dict(self.dab.scan_state),
                    "channels": antenna.DAB_CHANNELS},
            "dvb": self.dvb.state(),
        }

    def dab_scan(self, channels: list[str] | None = None) -> dict:
        if not self.dab.tool():
            raise ApiError("welle-cli wurde nicht gefunden. Bitte welle.io installieren "
                           "(bzw. den Pfad in den Einstellungen angeben).", 404)
        self.dab.scan(channels)
        return self.antenna_state()

    def dab_play(self, channel: str, sid: str) -> dict:
        try:
            return {"url": self.dab.play_url(channel, sid)}
        except RuntimeError as exc:
            raise ApiError(str(exc), 409) from exc

    def dvb_scan(self, country: str) -> dict:
        try:
            self.dvb.scan(country or self.settings.get("dvb_country") or "DE")
        except RuntimeError as exc:
            raise ApiError(str(exc), 404) from exc
        return self.antenna_state()

    def dvb_import(self, path: str) -> dict:
        try:
            self.dvb.import_conf(path)
        except (OSError, ValueError) as exc:
            raise ApiError(f"Kanalliste konnte nicht gelesen werden: {exc}") from exc
        return self.antenna_state()

    def dvb_network(self, kind: str, address: str) -> dict:
        try:
            self.dvb.add_network(kind, address)
        except (OSError, ValueError, RuntimeError) as exc:
            raise ApiError(f"Tuner nicht erreichbar: {exc}", 502) from exc
        for src in self.dvb.sources:      # Programmführer von Tvheadend übernehmen
            if src.get("epg") and src["epg"] not in self.epg_playlist_urls:
                self.epg_playlist_urls.append(src["epg"])
        return self.antenna_state()

    def dvb_remove(self, key: str) -> dict:
        self.dvb.remove_source(key)
        return self.antenna_state()

    # ------------------------------------------------------------------ Videoportale & Mediatheken

    def online_portals(self) -> dict:
        return {"portals": online.PORTALS, "available": online.available(),
                "search_sources": online_search.SOURCES}

    def online_search(self, query: str, sources: list[str] | None = None) -> dict:
        return online_search.search(query, sources)

    def online_check(self, url: str) -> dict:
        return {"supported": online.supported_site(url)}

    def online_resolve(self, url: str) -> dict:
        try:
            return online.resolve(url)
        except online.OnlineError as exc:
            raise ApiError(str(exc), 422) from exc

    def resolve_stream(self, url: str) -> dict:
        """Wandelt besondere Sender-Adressen (z. B. srg:urn:…) in abspielbare Adressen um."""
        if url.startswith("srg:"):
            try:
                return {"url": streams.resolve_srg(url[4:])}
            except PermissionError as exc:
                raise ApiError(str(exc), 451) from exc
            except Exception as exc:
                raise ApiError(f"SRG-Stream nicht verfügbar: {exc}", 502) from exc
        return {"url": url}

    def epg_schedule(self, epg_id: str, name: str) -> dict:
        info = self.epg.schedule(epg_id, name)
        if info is None:
            raise ApiError("Für diesen Sender liegen keine Programmdaten vor.", 404)
        return info

    def shutdown(self) -> None:
        self.dab.stop()
        self.recorder.stop_all()
        self.sessions.stop_all()
        self.rip_cancel()
        self.audio.shutdown()

