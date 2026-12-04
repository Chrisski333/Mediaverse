"""Media library: SQLite database, folder scan and metadata extraction.

All audio and video files found in the configured folders are stored in the
``media`` table together with their tags (title, artist, album …), duration and
cover. User-defined playlists live in ``playlists``/``playlist_items``.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from mediaverse.core.proc import NO_WINDOW
from mediaverse.core.formats import IMAGE_EXTENSIONS, IMAGE_NAMES, media_kind
from mediaverse.core.media import MediaItem

try:  # mutagen is optional – without it only file names are used as titles
    import mutagen
    from mutagen.flac import Picture
except ImportError:  # pragma: no cover
    mutagen = None
    Picture = None

# Database schema. Only "CREATE … IF NOT EXISTS" so that it can run at every start.
# The "rating" column is no longer used by the app but stays for compatibility with
# existing databases.
SCHEMA = """
CREATE TABLE IF NOT EXISTS media (
    id           INTEGER PRIMARY KEY,
    path         TEXT UNIQUE NOT NULL,
    kind         TEXT NOT NULL,
    title        TEXT,
    artist       TEXT,
    album        TEXT,
    album_artist TEXT,
    genre        TEXT,
    year         INTEGER,
    track_no     INTEGER,
    disc_no      INTEGER,
    duration     REAL,
    cover        TEXT,
    size         INTEGER,
    mtime        REAL,
    added_at     REAL,
    play_count   INTEGER DEFAULT 0,
    last_played  REAL,
    rating       INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_media_kind ON media(kind);
CREATE INDEX IF NOT EXISTS idx_media_album ON media(album_artist, album);
CREATE TABLE IF NOT EXISTS playlists (
    id       INTEGER PRIMARY KEY,
    name     TEXT NOT NULL,
    created  REAL
);
CREATE TABLE IF NOT EXISTS playlist_items (
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    media_id    INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_pl_items ON playlist_items(playlist_id, position);
"""

# Columns of the "media" table in the order of the ``Track`` fields
MEDIA_COLUMNS = (
    "id", "path", "kind", "title", "artist", "album", "album_artist", "genre", "year",
    "track_no", "disc_no", "duration", "cover", "size", "mtime", "added_at",
    "play_count", "last_played", "rating",
)


@dataclass
class Track:
    """One row of the ``media`` table (an audio or video file)."""

    id: int
    path: str
    kind: str
    title: str
    artist: str
    album: str
    album_artist: str
    genre: str
    year: int | None
    track_no: int | None
    disc_no: int | None
    duration: float | None
    cover: str | None
    size: int | None
    mtime: float | None
    added_at: float | None
    play_count: int
    last_played: float | None
    rating: int

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Track":
        """Creates a track from a database row (``SELECT *``)."""
        return cls(**{k: row[k] for k in MEDIA_COLUMNS})

    def to_media_item(self) -> MediaItem:
        """Converts the track into a queue entry."""
        return MediaItem(
            url=self.path,
            title=self.title or Path(self.path).stem,
            artist=self.artist or "",
            album=self.album or "",
            duration=self.duration,
            cover=self.cover,
            kind=self.kind,
            media_id=self.id,
        )


@dataclass
class Album:
    """An album as grouped by name and album artist (result of ``Library.albums``)."""

    name: str
    artist: str
    year: int | None
    cover: str | None
    track_count: int


# --------------------------------------------------------------------------- metadata

def _first(tags, *keys) -> str:
    """First non-empty value of the given tag keys (mutagen "easy" tags) or ``""``."""
    if not tags:
        return ""
    for key in keys:
        try:
            value = tags.get(key)
        except (KeyError, ValueError, TypeError):
            value = None
        if value:
            if isinstance(value, (list, tuple)):   # mutagen returns lists of values
                value = value[0]
            text = str(value).strip()
            if text:
                return text
    return ""


def _parse_int(text: str) -> int | None:
    """Leading number of a tag value: '3/12' → 3, '2004-05-01' → 2004, '' → None."""
    if not text:
        return None
    digits = ""
    for ch in str(text).strip():
        if ch.isdigit():
            digits += ch
        elif digits:
            break
    return int(digits) if digits else None


def _embedded_picture(audio) -> bytes | None:
    """Returns embedded cover data (ID3, MP4, FLAC, Vorbis) or ``None``.

    ``audio`` is a mutagen file object opened *without* ``easy=True``.
    """
    if audio is None:
        return None
    try:
        pics = getattr(audio, "pictures", None)   # FLAC
        if pics:
            return pics[0].data
        tags = audio.tags
        if tags is None:
            return None
        # ID3 (mp3, wav, aiff)
        if hasattr(tags, "getall"):
            apic = tags.getall("APIC")
            if apic:
                return apic[0].data
        # MP4 / M4A
        covr = tags.get("covr") if hasattr(tags, "get") else None
        if covr:
            return bytes(covr[0])
        # Ogg Vorbis / Opus
        blocks = tags.get("metadata_block_picture") if hasattr(tags, "get") else None
        if blocks and Picture is not None:
            import base64

            return Picture(base64.b64decode(blocks[0])).data
    except Exception:  # broken tags must not abort the scan
        return None
    return None


def _folder_image(folder: Path) -> str | None:
    """Cover image lying in the album folder (cover.jpg, folder.png, AlbumArt_….jpg …)."""
    try:
        entries = {p.name.lower(): p for p in folder.iterdir() if p.is_file()}   # case-insensitive
    except OSError:
        return None
    for name in IMAGE_NAMES:
        for ext in IMAGE_EXTENSIONS:
            p = entries.get(name + ext)
            if p:
                return str(p)
    # Windows Media Player names its images e.g. "AlbumArt_{GUID}_Large.jpg"
    for lname, p in entries.items():
        if lname.startswith("albumart") and lname.endswith(IMAGE_EXTENSIONS):
            return str(p)
    return None


def _probe_duration(path: Path) -> float | None:
    """Duration via ffprobe (e.g. for MKV/WebM, which mutagen cannot read)."""
    exe = shutil.which("ffprobe")
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
        ).stdout.strip()
        return float(out) if out and out != "N/A" else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def read_metadata(path: Path, cover_dir: Path | None = None) -> dict:
    """Reads tags, duration and cover of a file.

    Embedded covers are written to ``cover_dir`` (one file per album, or per image
    for tracks without an album) so that the UI can load them by path.
    """
    kind = media_kind(path) or "audio"
    info: dict = {
        "kind": kind, "title": path.stem, "artist": "", "album": "", "album_artist": "",
        "genre": "", "year": None, "track_no": None, "disc_no": None, "duration": None,
        "cover": None,
    }
    easy = raw = None
    if mutagen is not None:
        try:
            easy = mutagen.File(str(path), easy=True)
        except Exception:
            easy = None
        if kind == "audio":
            try:
                raw = mutagen.File(str(path))
            except Exception:
                raw = None
    if easy is not None:
        # "easy" tags unify the key names across the formats (ID3, MP4, Vorbis …)
        tags = easy.tags
        info["title"] = _first(tags, "title") or path.stem
        info["artist"] = _first(tags, "artist", "performer", "composer")
        info["album"] = _first(tags, "album")
        info["album_artist"] = _first(tags, "albumartist", "album artist", "album_artist")
        info["genre"] = _first(tags, "genre")
        info["year"] = _parse_int(_first(tags, "date", "year", "originaldate"))
        info["track_no"] = _parse_int(_first(tags, "tracknumber", "track"))
        info["disc_no"] = _parse_int(_first(tags, "discnumber", "disc"))
        length = getattr(getattr(easy, "info", None), "length", None)
        if length:
            info["duration"] = float(length)
    if info["duration"] is None:
        info["duration"] = _probe_duration(path)
    if kind == "audio":
        # Albums are grouped by album artist; fall back to the track artist
        if not info["album_artist"]:
            info["album_artist"] = info["artist"]
        data = _embedded_picture(raw)
        if data and cover_dir is not None:
            # All tracks of an album share one cover file; without an album the image
            # data itself is the key (SHA-1 is used only as a file name, not for security)
            key = hashlib.sha1(
                f"{info['album_artist']}|{info['album']}".encode() if info["album"] else data
            ).hexdigest()
            target = cover_dir / f"{key}.img"
            if not target.exists():
                try:
                    target.write_bytes(data)
                except OSError:
                    target = None
            info["cover"] = str(target) if target else None
        if not info["cover"]:
            info["cover"] = _folder_image(path.parent)
    return info


# --------------------------------------------------------------------------- database

class Library:
    """Thread-safe media library.

    SQLite connections must not be shared between threads, so every thread gets its
    own connection (``threading.local``). Write access is additionally serialized
    with a lock; WAL mode lets readers continue while a scan is writing.
    """

    def __init__(self, db_path: Path, cover_dir: Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.cover_dir = cover_dir
        self._local = threading.local()
        self._write_lock = threading.RLock()
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        """The connection of the calling thread (opened on first use)."""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.db_path), timeout=30)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            self._local.conn = conn
        return conn

    def close(self) -> None:
        """Closes the connection of the calling thread."""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    # ------------------------------------------------------------------ scanning

    def add_file(self, path: str | Path, conn: sqlite3.Connection | None = None) -> int | None:
        """Adds or updates one file; returns its ID (``None`` for unsupported files).

        Files whose modification time and size are unchanged are not read again.
        The caller commits (``add_files``/``scan`` commit in batches).
        """
        path = Path(path)
        if media_kind(path) is None or not path.is_file():
            return None
        conn = conn or self._conn()
        st = path.stat()
        row = conn.execute("SELECT id, mtime, size FROM media WHERE path = ?", (str(path),)).fetchone()
        if row and row["mtime"] == st.st_mtime and row["size"] == st.st_size:
            return row["id"]
        meta = read_metadata(path, self.cover_dir)
        values = (
            meta["kind"], meta["title"], meta["artist"], meta["album"], meta["album_artist"],
            meta["genre"], meta["year"], meta["track_no"], meta["disc_no"], meta["duration"],
            meta["cover"], st.st_size, st.st_mtime,
        )
        with self._write_lock:
            if row:
                conn.execute(
                    "UPDATE media SET kind=?, title=?, artist=?, album=?, album_artist=?, genre=?,"
                    " year=?, track_no=?, disc_no=?, duration=?, cover=?, size=?, mtime=?"
                    " WHERE id=?",
                    values + (row["id"],),
                )
                return row["id"]
            cur = conn.execute(
                "INSERT INTO media (kind, title, artist, album, album_artist, genre, year,"
                " track_no, disc_no, duration, cover, size, mtime, path, added_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                values + (str(path), time.time()),
            )
            return cur.lastrowid

    def add_files(self, paths: Iterable[str | Path]) -> list[int]:
        """Adds single files (e.g. opened via drag and drop); returns their IDs."""
        conn = self._conn()
        ids = []
        for p in paths:
            try:
                mid = self.add_file(p, conn)
            except (OSError, sqlite3.Error):
                mid = None
            if mid is not None:
                ids.append(mid)
        conn.commit()
        return ids

    def scan(
        self,
        folders: Iterable[str | Path],
        progress: Callable[[int, int, str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
        prune: bool = True,
    ) -> int:
        """Searches folders recursively and returns the number of media files found.

        ``progress(i, total, path)`` is called after each file, ``should_stop()``
        allows cancelling. With ``prune`` entries of deleted files are removed
        afterwards (see ``prune_missing``).
        """
        files: list[Path] = []
        roots = [Path(f) for f in folders]
        for root in roots:
            if not root.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]   # skip hidden folders
                for name in filenames:
                    # "._name" are macOS resource forks on foreign file systems, not media
                    if media_kind(name) is not None and not name.startswith("._"):
                        files.append(Path(dirpath) / name)
        conn = self._conn()
        total = len(files)
        for i, f in enumerate(files, 1):
            if should_stop and should_stop():
                break
            try:
                self.add_file(f, conn)
            except (OSError, sqlite3.Error):
                pass
            if i % 50 == 0:
                conn.commit()   # commit in batches so that the UI sees progress
            if progress:
                progress(i, total, str(f))
        conn.commit()
        if prune:
            self.prune_missing(roots)
        return total

    def prune_missing(self, roots: Iterable[Path] | None = None) -> int:
        """Removes entries whose file no longer exists; returns their number.

        A missing file is only treated as deleted if its location is reachable:
        either it lies below one of the given ``roots`` that currently exists, or
        its parent folder still exists. Files on a disconnected external drive or
        an unreachable network share therefore stay in the library until the drive
        is back (earlier versions removed them on every scan).
        """
        available = [str(Path(r)) for r in (roots or ()) if Path(r).is_dir()]

        def below_available_root(path: str) -> bool:
            return any(path == r or path.startswith(r.rstrip("/\\") + sep)
                       for r in available for sep in ("/", "\\"))

        conn = self._conn()
        removed = 0
        with self._write_lock:
            for row in conn.execute("SELECT id, path FROM media").fetchall():
                path = row["path"]
                if os.path.exists(path):
                    continue
                if below_available_root(path) or os.path.isdir(os.path.dirname(path)):
                    conn.execute("DELETE FROM media WHERE id=?", (row["id"],))
                    removed += 1
            conn.commit()
        return removed

    def remove_folder(self, folder: str | Path) -> None:
        """Removes all entries below ``folder`` (when it is removed from the library folders).

        The comparison is an exact prefix match on the path; LIKE patterns are not
        used because "%" and "_" in folder names would act as wildcards.
        """
        prefix = str(Path(folder)).rstrip("/\\")
        n = len(prefix) + 1
        conn = self._conn()
        with self._write_lock:
            conn.execute(
                "DELETE FROM media WHERE path = ? OR substr(path, 1, ?) IN (?, ?)",
                (prefix, n, prefix + "/", prefix + "\\"),
            )
            conn.commit()

    # ------------------------------------------------------------------ queries

    def tracks(self, kind: str = "audio", search: str = "", order: str = "artist") -> list[Track]:
        """All tracks of a kind, optionally filtered by a search term and sorted.

        ``order`` is one of the keys below; the SQL fragments are fixed strings, so
        no user input ends up in the ORDER BY clause.
        """
        orders = {
            "artist": "LOWER(COALESCE(NULLIF(album_artist,''), artist)), LOWER(album), disc_no, track_no, LOWER(title)",
            "title": "LOWER(title)",
            "added": "added_at DESC",
            "played": "last_played DESC",
            "plays": "play_count DESC",
        }
        sql = "SELECT * FROM media WHERE kind = ?"
        args: list = [kind]
        if search:
            sql += " AND (title LIKE ? OR artist LIKE ? OR album LIKE ? OR genre LIKE ? OR path LIKE ?)"
            args += [f"%{search}%"] * 5
        sql += " ORDER BY " + orders.get(order, orders["artist"])
        return [Track.from_row(r) for r in self._conn().execute(sql, args)]

    def recently_added(self, limit: int = 50) -> list[Track]:
        """The most recently added audio tracks."""
        rows = self._conn().execute(
            "SELECT * FROM media WHERE kind='audio' ORDER BY added_at DESC LIMIT ?", (limit,)
        )
        return [Track.from_row(r) for r in rows]

    def track(self, media_id: int) -> Track | None:
        """One track by ID or ``None``."""
        row = self._conn().execute("SELECT * FROM media WHERE id=?", (media_id,)).fetchone()
        return Track.from_row(row) if row else None

    def albums(self, artist: str | None = None, search: str = "") -> list[Album]:
        """Albums (grouped case-insensitively by name and album artist)."""
        sql = (
            "SELECT album, COALESCE(NULLIF(album_artist,''), artist) AS aa, MAX(year) AS year,"
            " MAX(cover) AS cover, COUNT(*) AS n FROM media WHERE kind='audio' AND album != ''"
        )
        args: list = []
        if artist is not None:
            sql += " AND COALESCE(NULLIF(album_artist,''), artist) = ?"
            args.append(artist)
        if search:
            sql += " AND (album LIKE ? OR artist LIKE ? OR album_artist LIKE ?)"
            args += [f"%{search}%"] * 3
        sql += " GROUP BY LOWER(album), LOWER(aa) ORDER BY LOWER(aa), year, LOWER(album)"
        return [
            Album(r["album"], r["aa"] or "", r["year"], r["cover"], r["n"])
            for r in self._conn().execute(sql, args)
        ]

    def album_tracks(self, album: str, artist: str) -> list[Track]:
        """Tracks of an album in disc/track order."""
        rows = self._conn().execute(
            "SELECT * FROM media WHERE kind='audio' AND LOWER(album)=LOWER(?)"
            " AND LOWER(COALESCE(NULLIF(album_artist,''), artist))=LOWER(?)"
            " ORDER BY disc_no, track_no, LOWER(title)",
            (album, artist),
        )
        return [Track.from_row(r) for r in rows]

    def artists(self, search: str = "") -> list[tuple[str, int]]:
        """(artist, number of tracks) – tracks without artist are grouped as "Unbekannter Interpret"."""
        sql = (
            "SELECT COALESCE(NULLIF(album_artist,''), NULLIF(artist,''), 'Unbekannter Interpret') AS a,"
            " COUNT(*) AS n FROM media WHERE kind='audio'"
        )
        args: list = []
        if search:
            sql += " AND (artist LIKE ? OR album_artist LIKE ?)"
            args += [f"%{search}%"] * 2
        sql += " GROUP BY LOWER(a) ORDER BY LOWER(a)"
        return [(r["a"], r["n"]) for r in self._conn().execute(sql, args)]

    def artist_tracks(self, artist: str) -> list[Track]:
        """All tracks of an artist (same grouping as ``artists``)."""
        rows = self._conn().execute(
            "SELECT * FROM media WHERE kind='audio' AND LOWER(COALESCE(NULLIF(album_artist,''),"
            " NULLIF(artist,''), 'Unbekannter Interpret'))=LOWER(?)"
            " ORDER BY year, LOWER(album), disc_no, track_no",
            (artist,),
        )
        return [Track.from_row(r) for r in rows]

    def stats(self) -> dict[str, int]:
        """Number of entries per kind, e.g. ``{"audio": 1200, "video": 30}``."""
        rows = self._conn().execute("SELECT kind, COUNT(*) AS n FROM media GROUP BY kind")
        return {r["kind"]: r["n"] for r in rows}

    def mark_played(self, media_id: int) -> None:
        """Increments the play counter and stores the time of playback."""
        conn = self._conn()
        with self._write_lock:
            conn.execute(
                "UPDATE media SET play_count = play_count + 1, last_played = ? WHERE id = ?",
                (time.time(), media_id),
            )
            conn.commit()

    def remove(self, media_ids: Iterable[int]) -> None:
        """Removes entries from the library (the files themselves are not touched)."""
        conn = self._conn()
        with self._write_lock:
            conn.executemany("DELETE FROM media WHERE id=?", [(i,) for i in media_ids])
            conn.commit()

    # ------------------------------------------------------------------ playlists

    def playlists(self) -> list[tuple[int, str, int]]:
        """(id, name, number of entries) of all playlists, sorted by name."""
        rows = self._conn().execute(
            "SELECT p.id, p.name, COUNT(i.media_id) AS n FROM playlists p"
            " LEFT JOIN playlist_items i ON i.playlist_id = p.id GROUP BY p.id ORDER BY LOWER(p.name)"
        )
        return [(r["id"], r["name"], r["n"]) for r in rows]

    def create_playlist(self, name: str) -> int:
        """Creates an empty playlist and returns its ID."""
        conn = self._conn()
        with self._write_lock:
            cur = conn.execute("INSERT INTO playlists (name, created) VALUES (?, ?)", (name, time.time()))
            conn.commit()
            return cur.lastrowid

    def rename_playlist(self, playlist_id: int, name: str) -> None:
        """Renames a playlist."""
        conn = self._conn()
        with self._write_lock:
            conn.execute("UPDATE playlists SET name=? WHERE id=?", (name, playlist_id))
            conn.commit()

    def delete_playlist(self, playlist_id: int) -> None:
        """Deletes a playlist with all its entries."""
        conn = self._conn()
        with self._write_lock:
            conn.execute("DELETE FROM playlist_items WHERE playlist_id=?", (playlist_id,))
            conn.execute("DELETE FROM playlists WHERE id=?", (playlist_id,))
            conn.commit()

    def add_to_playlist(self, playlist_id: int, media_ids: Iterable[int]) -> None:
        """Appends tracks to the end of a playlist."""
        conn = self._conn()
        with self._write_lock:
            row = conn.execute(
                "SELECT COALESCE(MAX(position), -1) AS m FROM playlist_items WHERE playlist_id=?",
                (playlist_id,),
            ).fetchone()
            pos = row["m"] + 1
            for mid in media_ids:
                conn.execute(
                    "INSERT INTO playlist_items (playlist_id, position, media_id) VALUES (?,?,?)",
                    (playlist_id, pos, mid),
                )
                pos += 1
            conn.commit()

    def remove_from_playlist(self, playlist_id: int, positions: Iterable[int]) -> None:
        """Removes entries by position and renumbers the rest without gaps (0, 1, 2 …)."""
        conn = self._conn()
        with self._write_lock:
            conn.executemany(
                "DELETE FROM playlist_items WHERE playlist_id=? AND position=?",
                [(playlist_id, p) for p in positions],
            )
            rows = conn.execute(
                "SELECT rowid FROM playlist_items WHERE playlist_id=? ORDER BY position", (playlist_id,)
            ).fetchall()
            for new_pos, r in enumerate(rows):
                conn.execute("UPDATE playlist_items SET position=? WHERE rowid=?", (new_pos, r[0]))
            conn.commit()

    def playlist_tracks(self, playlist_id: int) -> list[Track]:
        """Tracks of a playlist in their order."""
        rows = self._conn().execute(
            "SELECT m.* FROM playlist_items i JOIN media m ON m.id = i.media_id"
            " WHERE i.playlist_id=? ORDER BY i.position",
            (playlist_id,),
        )
        return [Track.from_row(r) for r in rows]

    def export_playlist_m3u(self, playlist_id: int, target: Path) -> None:
        """Writes a playlist as extended M3U file (UTF-8, absolute paths)."""
        lines = ["#EXTM3U"]
        for t in self.playlist_tracks(playlist_id):
            dur = int(t.duration) if t.duration else -1
            lines.append(f"#EXTINF:{dur},{t.artist} - {t.title}")
            lines.append(t.path)
        Path(target).write_text("\n".join(lines) + "\n", encoding="utf-8")
