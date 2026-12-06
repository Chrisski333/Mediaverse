"""Local HTTP server (127.0.0.1 only, with access token) for the Electron interface.

* JSON API: ``/api/...`` routes, mapped onto the methods of ``Api`` (see build_routes)
* Events:   ``/api/events`` as server-sent events
* Media:    ``/media?path=…`` (local files with Range support), ``/api/thumb``,
            ``/cd/audio.wav`` (audio CD tracks), ``/video/stream/<id>`` (live transcoding)

Every request must carry the token (header ``X-Token`` or query parameter ``token``,
the latter for <audio>/<video> elements, which cannot send headers).
"""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import queue
import re
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from mediaverse.core import cdreader
from mediaverse.server.api import Api, ApiError, track_dict
from mediaverse.server.video import stream_transcode

# (HTTP method, compiled path pattern, handler(query, body, *path groups))
Route = tuple[str, re.Pattern, Callable[..., Any]]
log = logging.getLogger("mediaverse.http")


def _redact(url: str) -> str:
    """Removes credentials/tokens from addresses before they are written to the log."""
    return re.sub(r"([?&](token|hdnts|key|auth)[^=]*=)[^&]+", r"\1…", url)


class Server(ThreadingHTTPServer):
    """HTTP server with one thread per connection (SSE and video streams stay open long)."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, api: Api, token: str, port: int = 0) -> None:
        self.api = api
        self.token = token
        self.routes: list[Route] = build_routes(api)
        self.cd_reader_factory = cdreader.CdAudioReader   # replaceable in tests
        super().__init__(("127.0.0.1", port), Handler)

    def server_bind(self) -> None:
        # Like HTTPServer.server_bind, but without socket.getfqdn(): the name lookup can delay
        # the start by many seconds on some computers (especially macOS).
        if self.allow_reuse_address:
            import socket

            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]

    @property
    def port(self) -> int:
        """The port actually bound (a free one is chosen if 0 was requested)."""
        return self.server_address[1]


def _q(query: dict, key: str, default: str = "") -> str:
    """First value of a query parameter."""
    return query.get(key, [default])[0]


def build_routes(api: Api) -> list[Route]:
    """Routing table of the JSON API. Handlers returning ``None`` answer {"ok": true}."""
    lib = api.library
    r: list[tuple[str, str, Callable[..., Any]]] = [
        ("GET", r"/api/state", lambda q, b: api.state()),
        ("POST", r"/api/settings", lambda q, b: api.set_settings(b.get("values", {}))),
        # media library
        ("POST", r"/api/library/scan", lambda q, b: {"started": api.scan()}),
        ("GET", r"/api/library/tracks", lambda q, b: api.tracks(_q(q, "kind", "audio"), _q(q, "search"),
                                                                _q(q, "order", "artist"))),
        ("GET", r"/api/library/recent", lambda q, b: [track_dict(t) for t in lib.recently_added(100)]),
        ("GET", r"/api/library/albums", lambda q, b: api.albums(_q(q, "search"), q.get("artist", [None])[0])),
        ("GET", r"/api/library/album", lambda q, b: api.album(_q(q, "name"), _q(q, "artist"))),
        ("GET", r"/api/library/artists", lambda q, b: api.artists(_q(q, "search"))),
        ("GET", r"/api/library/artist", lambda q, b: [track_dict(t) for t in lib.artist_tracks(_q(q, "name"))]),
        ("GET", r"/api/library/stats", lambda q, b: lib.stats()),
        ("POST", r"/api/library/remove", lambda q, b: lib.remove(b["ids"])),
        ("POST", r"/api/library/played", lambda q, b: lib.mark_played(int(b["id"]))),
        # playlists
        ("GET", r"/api/playlists", lambda q, b: [{"id": i, "name": n, "count": c} for i, n, c in lib.playlists()]),
        ("POST", r"/api/playlists", lambda q, b: _new_playlist(api, b)),
        ("GET", r"/api/playlists/(\d+)", lambda q, b, pid: [track_dict(t) for t in lib.playlist_tracks(int(pid))]),
        ("POST", r"/api/playlists/(\d+)/rename", lambda q, b, pid: lib.rename_playlist(int(pid), b["name"])),
        ("POST", r"/api/playlists/(\d+)/add", lambda q, b, pid: lib.add_to_playlist(int(pid), b["ids"])),
        ("POST", r"/api/playlists/(\d+)/remove", lambda q, b, pid: lib.remove_from_playlist(int(pid), b["positions"])),
        ("POST", r"/api/playlists/(\d+)/delete", lambda q, b, pid: lib.delete_playlist(int(pid))),
        ("POST", r"/api/playlists/(\d+)/export", lambda q, b, pid: lib.export_playlist_m3u(int(pid), Path(b["path"]))),
        # opening files
        ("POST", r"/api/open", lambda q, b: api.items_from_paths(b.get("paths", []))),
        # audio playback
        ("POST", r"/api/audio/load", lambda q, b: {"token": api.audio.load(b["url"], b.get("options"))}),
        ("POST", r"/api/audio/pause", lambda q, b: api.audio.set_pause(b.get("paused", True))),
        ("POST", r"/api/audio/seek", lambda q, b: api.audio.seek(b["position"])),
        ("POST", r"/api/audio/stop", lambda q, b: api.audio.stop()),
        ("POST", r"/api/audio/volume", lambda q, b: api.audio.set_volume(b["volume"])),
        ("POST", r"/api/audio/mute", lambda q, b: api.audio.set_mute(b["mute"])),
        # video
        ("POST", r"/api/video/probe", lambda q, b: api.probe(b["url"], b.get("options"))),
        ("POST", r"/api/video/session", lambda q, b: {"id": api.sessions.create(b)}),
        ("POST", r"/api/video/stop", lambda q, b: api.sessions.stop_all()),
        # discs and audio CDs
        ("GET", r"/api/discs", lambda q, b: api.drives()),
        ("POST", r"/api/discs/folder", lambda q, b: api.drive_from_folder(b["path"])),
        ("POST", r"/api/discs/item", lambda q, b: api.disc_item(b["drive"], b.get("title"))),
        ("POST", r"/api/discs/eject", lambda q, b: {"ok": api.eject(b["device"])}),
        ("POST", r"/api/cd/read", lambda q, b: api.cd_read(b["device"])),
        ("POST", r"/api/cd/lookup", lambda q, b: api.cd_lookup(b["device"])),
        ("POST", r"/api/cd/release", lambda q, b: api.cd_release(b["device"], int(b["index"]))),
        ("POST", r"/api/cd/items", lambda q, b: api.cd_items(b["device"], b.get("edits"))),
        ("POST", r"/api/cd/rip", lambda q, b: {"started": api.rip(
            b["device"], b["tracks"], b["format"], b.get("quality", "high"), b.get("folder", ""),
            b.get("template", ""), b.get("edits"))}),
        ("POST", r"/api/cd/rip/cancel", lambda q, b: api.rip_cancel()),
        # radio & TV, programme guide, antenna, video portals, recordings
        ("GET", r"/api/radio", lambda q, b: api.radio_search(_q(q, "name"), _q(q, "country"), _q(q, "tag"))),
        ("GET", r"/api/radio/collections", lambda q, b: api.radio_collections()),
        ("GET", r"/api/radio/collection", lambda q, b: api.radio_collection(_q(q, "key"))),
        ("POST", r"/api/epg/now", lambda q, b: api.epg_now(b.get("country", ""), b.get("stations", []))),
        ("GET", r"/api/epg/schedule", lambda q, b: api.epg_schedule(_q(q, "epg_id"), _q(q, "name"))),
        ("POST", r"/api/radio/click", lambda q, b: api.radio_click(b.get("uuid", ""))),
        ("GET", r"/api/antenna", lambda q, b: api.antenna_state()),
        ("POST", r"/api/dab/scan", lambda q, b: api.dab_scan(b.get("channels"))),
        ("POST", r"/api/dab/scan/stop", lambda q, b: api.dab.stop_scan()),
        ("POST", r"/api/dab/play", lambda q, b: api.dab_play(b["channel"], b["sid"])),
        ("GET", r"/api/dab/now", lambda q, b: {"text": api.dab.now_playing(_q(q, "sid"))}),
        ("POST", r"/api/dab/stop", lambda q, b: api.dab.stop()),
        ("POST", r"/api/dvb/scan", lambda q, b: api.dvb_scan(b.get("country", ""))),
        ("POST", r"/api/dvb/import", lambda q, b: api.dvb_import(b["path"])),
        ("POST", r"/api/dvb/network", lambda q, b: api.dvb_network(b["kind"], b.get("address", ""))),
        ("POST", r"/api/dvb/remove", lambda q, b: api.dvb_remove(b["key"])),
        ("GET", r"/api/online/portals", lambda q, b: api.online_portals()),
        ("POST", r"/api/online/check", lambda q, b: api.online_check(b.get("url", ""))),
        ("POST", r"/api/online/search", lambda q, b: api.online_search(b.get("query", ""), b.get("sources"))),
        ("POST", r"/api/online/resolve", lambda q, b: api.online_resolve(b["url"])),
        ("GET", r"/api/record", lambda q, b: api.recorder.list()),
        ("POST", r"/api/record/start", lambda q, b: api.record_start(b["url"], b.get("title", ""), b.get("kind", "radio"),
                                                                     b.get("options"))),
        ("POST", r"/api/record/stop", lambda q, b: api.record_stop(b["id"])),
        ("GET", r"/api/download", lambda q, b: api.downloads.list()),
        ("POST", r"/api/download/start", lambda q, b: api.download_start(b["url"], b.get("mode", "video"),
                                                                         b.get("title", ""))),
        ("POST", r"/api/download/cancel", lambda q, b: api.download_cancel(b["id"])),
        ("GET", r"/api/tv/resolve", lambda q, b: api.resolve_stream(_q(q, "url"))),
        ("GET", r"/api/tv", lambda q, b: api.tv(_q(q, "country"), _q(q, "category"), _q(q, "url"))),
    ]
    return [(m, re.compile(p + "$"), f) for m, p, f in r]


def _new_playlist(api: Api, body: dict) -> dict:
    """Creates a playlist, optionally with initial entries."""
    pid = api.library.create_playlist(body["name"].strip() or "Neue Wiedergabeliste")
    if body.get("ids"):
        api.library.add_to_playlist(pid, body["ids"])
    return {"id": pid}


class Handler(BaseHTTPRequestHandler):
    """Handles one HTTP request (keep-alive connections are supported)."""

    server: Server
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # keep the console quiet
        if os.environ.get("MEDIAVERSE_DEBUG"):
            super().log_message(fmt, *args)

    # ------------------------------------------------------------------ helpers

    def _cors(self) -> None:
        """CORS headers: the UI is loaded from file:// and is therefore a foreign origin."""
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Token, Range")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Expose-Headers", "Content-Range, Content-Length")

    def _json(self, data: Any, status: int = 200) -> None:
        """Sends a JSON response."""
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, message: str, status: int) -> None:
        """Sends an error as {"error": message}."""
        self._json({"error": message}, status)

    def _authorized(self, query: dict) -> bool:
        """Checks the Host header and the access token (constant-time comparison)."""
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False   # protection against DNS rebinding
        token = self.headers.get("X-Token") or _q(query, "token")
        return secrets.compare_digest(token, self.server.token)

    # ------------------------------------------------------------------ HTTP methods

    def do_OPTIONS(self) -> None:  # noqa: N802
        """CORS preflight request."""
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def _dispatch(self, method: str) -> None:
        """Authorises the request, handles the special endpoints and then the JSON routes."""
        url = urlparse(self.path)
        query = parse_qs(url.query)
        if not self._authorized(query):
            self._error("Nicht autorisiert", 403)
            return
        try:
            if method == "GET" and url.path == "/api/events":
                return self._events()
            if method == "GET" and url.path == "/media":
                return self._file(Path(_q(query, "path")))
            if method == "GET" and url.path == "/api/thumb":
                dur = _q(query, "duration")
                thumb = self.server.api.thumbnail(_q(query, "path"), float(dur) if dur else None)
                if thumb is None:
                    return self._error("Kein Vorschaubild", 404)
                return self._file(thumb)
            if method == "GET" and url.path == "/cd/audio.wav":
                return self._cd_audio(query)
            m = re.match(r"/video/stream/([0-9a-f]+)$", url.path)
            if method == "GET" and m:
                return self._transcode(m.group(1))
            body: dict = {}
            if method == "POST":
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw or b"{}")
            for rmethod, pattern, fn in self.server.routes:
                if rmethod != method:
                    continue
                match = pattern.match(url.path)
                if match:
                    result = fn(query, body, *match.groups())
                    return self._json(result if result is not None else {"ok": True})
            self._error("Nicht gefunden", 404)
        except ApiError as exc:
            self._error(str(exc), exc.status)
        except (KeyError, ValueError, TypeError) as exc:   # missing/invalid parameters
            self._error(f"Ungültige Anfrage: {exc}", 400)
        except (BrokenPipeError, ConnectionResetError):
            pass   # client went away
        except Exception as exc:  # pragma: no cover - safety net
            log.exception("Fehler bei %s %s", method, url.path)
            try:
                self._error(str(exc) or exc.__class__.__name__, 500)
            except OSError:
                pass

    # ------------------------------------------------------------------ special responses

    def _events(self) -> None:
        """Server-sent events: forwards bus events; a comment line every 15 s keeps the connection alive."""
        bus = self.server.api.bus
        q = bus.subscribe()
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        self.close_connection = True
        try:
            self.wfile.write(b": verbunden\n\n")   # SSE comment ("connected")
            self.wfile.flush()
            while True:
                try:
                    payload = q.get(timeout=15)
                    self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except OSError:
            pass
        finally:
            bus.unsubscribe(q)

    def _file(self, path: Path) -> None:
        """Sends a local file with support for byte ranges (needed for seeking in <audio>/<video>)."""
        if not path.is_file():
            return self._error("Datei nicht gefunden", 404)
        size = path.stat().st_size
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix.lower() == ".img":   # cached cover images (see library.read_metadata)
            ctype = "image/jpeg"
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        status = 200
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):          # "bytes=500-" or "bytes=500-999"
                    start = int(m.group(1))
                    end = int(m.group(2)) if m.group(2) else size - 1
                elif m.group(2):        # "bytes=-500": the last 500 bytes
                    start = max(0, size - int(m.group(2)))
                end = min(end, size - 1)
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
        length = end - start + 1
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "max-age=3600")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with path.open("rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(262144, remaining))   # 256 KB blocks
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def _cd_audio(self, query: dict, factory=None) -> None:  # noqa: ANN001
        """Audio CD track as WAV with Range support (for seeking)."""
        device, lba, count = _q(query, "device"), int(_q(query, "lba")), int(_q(query, "count"))
        if count <= 0 or lba < 0:
            return self._error("Ungültiger Bereich", 400)
        total = cdreader.WAV_HEADER_BYTES + count * cdreader.SECTOR_BYTES
        start, end, status = 0, total - 1, 200
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), total - 1) if m.group(2) else total - 1
            else:
                start = max(0, total - int(m.group(2)))
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            status = 206
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        self.end_headers()
        kwargs = {"factory": factory or self.server.cd_reader_factory}
        for chunk in cdreader.iter_wav(device, lba, count, start, end, **kwargs):
            self.wfile.write(chunk)

    def _transcode(self, session_id: str) -> None:
        """Streams a live transcoding (length unknown, hence chunked transfer encoding)."""
        api = self.server.api
        spec = api.sessions.get(session_id)
        if spec is None:
            return self._error("Unbekannte Sitzung", 404)
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.close_connection = True

        def write(chunk: bytes) -> None:
            # One HTTP chunk: size in hex, CRLF, data, CRLF
            self.wfile.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n")

        try:
            stream_transcode(spec, write, api.sessions, session_id)
            self.wfile.write(b"0\r\n\r\n")   # last chunk
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            log.warning("Umwandlung fehlgeschlagen für %s: %s", _redact(spec.get("url", "")), exc)
            api.bus.publish("video.error", {"session": session_id, "message": str(exc)})
