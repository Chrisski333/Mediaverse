"""Empfang über Antenne: DAB/DAB+ (Digitalradio) und DVB-T2 (Fernsehen).

DAB+
    Mit einem RTL-SDR-Stick (RTL2832U, z. B. die früheren DVB-T-Sticks) und dem freien Programm
    welle.io: ``welle-cli`` dekodiert einen DAB-Kanal (Ensemble) und stellt dessen Sender über
    einen eingebauten Webserver als MP3-Streams bereit. Mediaverse startet welle-cli, sucht die
    Kanäle 5A–13F ab und spielt die Sender über die normale Audio-Wiedergabe ab.

DVB-T2
    * USB-Tuner unter Linux: libmpv spielt ``dvb://Sendername`` mit einer Kanalliste
      (``channels.conf`` im VDR-Format, erzeugt mit ``w_scan2``). macOS und Windows bieten
      libmpv keinen Zugriff auf DVB-Tuner.
    * Netzwerk-Tuner (alle Systeme): HDHomeRun (Senderliste über ``lineup.json``) und
      Tvheadend (M3U-Senderliste, z. B. auf einem Raspberry Pi mit dem USB-Stick).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from mediaverse.core import net
from mediaverse.core.proc import NO_WINDOW

log = logging.getLogger("mediaverse.antenna")

# Band-III-Kanäle für DAB (Europa)
DAB_CHANNELS = [f"{n}{c}" for n in range(5, 14) for c in "ABCD"] + ["13E", "13F"]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _http(url: str, data: bytes | None = None, timeout: float = 5.0) -> bytes:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "Mediaverse"})
    if url.startswith("http://127.0.0.1"):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # lokal: nie über einen Proxy
        with opener.open(req, timeout=timeout) as resp:
            return resp.read()
    with net.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _save_json(path: Path, data) -> None:  # noqa: ANN001
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def _load_json(path: Path, default):  # noqa: ANN001, ANN201
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# =========================================================================== DAB+

def find_welle_cli(configured: str = "") -> str | None:
    """Pfad zu welle-cli (Einstellung, PATH oder übliche Installationsorte)."""
    candidates = [configured] if configured else []
    candidates += [shutil.which("welle-cli") or ""]
    if sys.platform == "darwin":
        candidates += ["/Applications/welle.io.app/Contents/MacOS/welle-cli", "/opt/homebrew/bin/welle-cli",
                       "/usr/local/bin/welle-cli"]
    elif sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
            if base:
                candidates.append(str(Path(base) / "welle.io" / "welle-cli.exe"))
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return None


def parse_mux(data: dict, channel: str) -> list[dict]:
    """Sender aus der ``mux.json`` von welle-cli."""
    ensemble = data.get("ensemble") or {}
    ens_label = ensemble.get("label")
    ens_name = (ens_label.get("label") if isinstance(ens_label, dict) else ens_label) or ""
    stations = []
    for s in data.get("services") or []:
        sid = str(s.get("sid") or "")
        label = s.get("label")
        name = ((label.get("label") if isinstance(label, dict) else label) or "").strip()
        if not sid or not name:
            continue
        dls = s.get("dls")
        components = s.get("components") or []
        audio = any((c.get("transportmode") or "audio").lower().startswith("audio") for c in components) \
            if components else True
        if not audio:
            continue   # reine Datendienste (z. B. EPG, Verkehrsinfo)
        stations.append({
            "name": name, "sid": sid, "channel": channel, "ensemble": ens_name.strip(),
            "mode": s.get("mode") or "", "genre": s.get("ptystring") or "",
            "text": (dls.get("label") if isinstance(dls, dict) else dls) or "",
            "path": s.get("url_mp3") or f"/mp3/{sid}",
        })
    return stations


class DabReceiver:
    """Steuert welle-cli: Kanal einstellen, Sendersuchlauf, MP3-Adressen der Sender."""

    def __init__(self, data_file: Path, settings_get: Callable[[str, str], str],
                 popen: Callable[..., subprocess.Popen] = subprocess.Popen, http: Callable[..., bytes] = _http,
                 wait: float | None = None) -> None:
        self.data_file = data_file
        self.settings_get = settings_get
        self._popen = popen
        self._http = http
        # Sekunden je Kanal beim Suchlauf (für Tests über MEDIAVERSE_DAB_WAIT verkürzbar)
        self.wait = wait if wait is not None else float(os.environ.get("MEDIAVERSE_DAB_WAIT") or 6.0)
        self.proc: subprocess.Popen | None = None
        self.port = 0
        self.channel = ""
        self.lock = threading.RLock()
        self.scan_state = {"running": False, "progress": 0.0, "channel": "", "found": 0, "error": ""}
        self._scan_stop = threading.Event()
        self.stations: list[dict] = _load_json(data_file, [])

    # ------------------------------------------------------------------ welle-cli
    def tool(self) -> str | None:
        return find_welle_cli(self.settings_get("welle_cli_path", ""))

    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, channel: str) -> None:
        with self.lock:
            if self.running():
                if channel == self.channel:
                    return
                try:
                    self._http(self.base() + "/channel", channel.encode("ascii"))
                    self.channel = channel
                    return
                except OSError:
                    self.stop()          # Kanalwechsel nicht möglich → welle-cli neu starten
            exe = self.tool()
            if not exe:
                raise RuntimeError("welle-cli wurde nicht gefunden. Bitte welle.io installieren "
                                   "(bzw. den Pfad in den Einstellungen angeben).")
            self.port = _free_port()
            cmd = [exe, "-c", channel, "-w", str(self.port)]
            extra = self.settings_get("dab_input", "").strip()
            if extra:
                cmd += ["-F", extra]          # z. B. rtl_tcp,192.168.1.10:1234 oder soapysdr
            log.info("DAB: starte %s", " ".join(cmd))
            self.proc = self._popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE, creationflags=NO_WINDOW)
            self.channel = channel
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if not self.running():
                    err = (self.proc.stderr.read() or b"").decode("utf-8", "replace").strip().splitlines()
                    self.proc = None
                    raise RuntimeError("welle-cli wurde beendet" + (f": {err[-1]}" if err else "") +
                                       " – ist der DAB-Stick angeschlossen?")
                try:
                    self._http(self.base() + "/mux.json", timeout=2)
                    return
                except OSError:
                    time.sleep(0.3)
            proc = self.proc
            self.stop()
            err = ""
            try:
                err = (proc.stderr.read() or b"").decode("utf-8", "replace").strip().splitlines()[-1]
            except (OSError, ValueError, IndexError, AttributeError):
                pass
            raise RuntimeError("welle-cli antwortet nicht" + (f" ({err})" if err else "") + ".")

    def stop(self) -> None:
        with self.lock:
            if self.proc is not None and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            self.proc = None
            self.channel = ""

    def mux(self) -> dict:
        return json.loads(self._http(self.base() + "/mux.json").decode("utf-8", "replace"))

    # ------------------------------------------------------------------ Suchlauf
    def scan(self, channels: list[str] | None = None) -> None:
        """Sucht die Kanäle ab (im Hintergrund); Fortschritt in ``scan_state``."""
        if self.scan_state["running"]:
            return
        self._scan_stop.clear()
        self.scan_state.update(running=True, progress=0.0, channel="", found=0, error="")
        threading.Thread(target=self._scan, args=(channels or DAB_CHANNELS,), daemon=True).start()

    def stop_scan(self) -> None:
        self._scan_stop.set()

    def _scan(self, channels: list[str]) -> None:
        found: list[dict] = []
        try:
            for i, ch in enumerate(channels):
                if self._scan_stop.is_set():
                    break
                self.scan_state.update(channel=ch, progress=i / len(channels))
                self.start(ch)
                stations: list[dict] = []
                deadline = time.monotonic() + self.wait
                stable = 0
                while time.monotonic() < deadline and not self._scan_stop.is_set():
                    time.sleep(min(1.0, self.wait / 4))
                    try:
                        now = parse_mux(self.mux(), ch)
                    except (OSError, ValueError):
                        continue
                    stable = stable + 1 if now and len(now) == len(stations) else 0
                    stations = now
                    if stable >= 2:
                        break        # Senderliste vollständig
                found += stations
                self.scan_state["found"] = len(found)
            if not self._scan_stop.is_set() or found:
                found.sort(key=lambda s: s["name"].lower())
                self.stations = found
                _save_json(self.data_file, found)
        except Exception as exc:  # noqa: BLE001
            log.warning("DAB-Suchlauf: %s", exc)
            self.scan_state["error"] = str(exc)
        finally:
            self.stop()
            self.scan_state.update(running=False, progress=1.0, channel="")

    # ------------------------------------------------------------------ Wiedergabe
    def play_url(self, channel: str, sid: str) -> str:
        """Stellt den Kanal ein und liefert die MP3-Adresse des Senders."""
        if self.scan_state["running"]:
            raise RuntimeError("Bitte warten, bis der Sendersuchlauf beendet ist.")
        self.start(channel)
        path = next((s.get("path") for s in self.stations if s["sid"] == sid and s["channel"] == channel), None)
        return self.base() + (path or f"/mp3/{sid}")

    def now_playing(self, sid: str) -> str:
        """Begleittext (DLS) des Senders, z. B. Interpret und Titel."""
        if not self.running():
            return ""
        try:
            for s in parse_mux(self.mux(), self.channel):
                if s["sid"] == sid:
                    return s["text"]
        except (OSError, ValueError):
            pass
        return ""


# =========================================================================== DVB-T2

def parse_channels_conf(text: str, conf_path: str) -> list[dict]:
    """Kanalliste im VDR-Format (w_scan2) oder im zap-Format (dvbv5-scan -O ZAP, szap/tzap)."""
    stations = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", ":")):
            continue
        fields = line.split(":")
        name = fields[0].split(";")[0].strip()
        if not name:
            continue
        if len(fields) >= 13 and fields[3] in ("T", "C", "S"):        # VDR
            vpid, apid, ca = fields[5], fields[6], fields[8]
            tv = vpid.split("=")[0].split("+")[0] not in ("0", "")
            encrypted = ca.strip() not in ("0", "")
            provider = fields[0].split(";")[1].strip() if ";" in fields[0] else ""
        elif len(fields) >= 4:                                         # zap: NAME:FREQ:…:VPID:APID:SID
            vpid = fields[-3] if len(fields) >= 3 else "0"
            tv = vpid not in ("0", "")
            encrypted = False
            provider = ""
            apid = fields[-2]
        else:
            continue
        if not apid and not tv:
            continue
        stations.append({
            "name": name, "url": f"dvb://{name}", "kind": "tv" if tv else "radio", "source": "dvb",
            "group": provider, "encrypted": encrypted, "options": {"dvbin-file": conf_path},
        })
    return stations


def dvb_supported() -> bool:
    """libmpv kann DVB-Tuner nur unter Linux ansprechen."""
    return sys.platform.startswith("linux")


def find_scanner() -> str | None:
    return shutil.which("w_scan2") or shutil.which("w_scan")


def hdhomerun_lineup(base: str, http: Callable[..., bytes] = _http) -> list[dict]:
    """Senderliste eines HDHomeRun-Netzwerktuners."""
    base = base.rstrip("/")
    if not base.startswith(("http://", "https://")):
        base = f"http://{base}"
    data = json.loads(http(f"{base}/lineup.json", timeout=8).decode("utf-8", "replace"))
    stations = []
    for c in data:
        url = c.get("URL")
        if not url:
            continue
        name = c.get("GuideName") or c.get("GuideNumber") or url
        stations.append({
            "name": name, "url": url, "kind": "radio" if c.get("AudioOnly") else "tv", "source": "hdhomerun",
            "group": f"HDHomeRun {c.get('GuideNumber', '')}".strip(), "encrypted": bool(c.get("DRM")),
            "options": {},
        })
    return stations


def tvheadend_playlist(base: str) -> str:
    """M3U-Adresse eines Tvheadend-Servers (Benutzer/Passwort ggf. in der Adresse)."""
    base = base.strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        base = f"http://{base}"
    parts = urllib.parse.urlsplit(base)
    if not parts.port and "/" not in parts.path.strip("/"):
        base = f"{parts.scheme}://{parts.netloc}:9981{parts.path}"
    if "/playlist" not in base:
        base += "/playlist/channels.m3u"
    return base


class DvbTuner:
    """Sender aus DVB-T2-Quellen: lokaler Tuner (Linux) und Netzwerk-Tuner."""

    def __init__(self, data_dir: Path, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> None:
        self.dir = data_dir
        self.conf = data_dir / "channels.conf"
        self.data_file = data_dir / "dvb.json"
        self._run = run
        data = _load_json(self.data_file, {})
        self.stations: list[dict] = data.get("stations", [])
        self.sources: list[dict] = data.get("sources", [])
        self.scan_state = {"running": False, "error": "", "found": 0}

    def save(self) -> None:
        _save_json(self.data_file, {"stations": self.stations, "sources": self.sources})

    def _replace(self, source_key: str, stations: list[dict]) -> None:
        self.stations = [s for s in self.stations if s.get("source_key") != source_key]
        for s in stations:
            s["source_key"] = source_key
        self.stations += stations
        self.stations.sort(key=lambda s: (s["kind"] != "tv", s["name"].lower()))
        self.save()

    # ------------------------------------------------------------------ lokaler Tuner (Linux)
    def import_conf(self, path: str) -> int:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        if Path(path).resolve() != self.conf.resolve():
            self.conf.write_text(text, encoding="utf-8")
        stations = parse_channels_conf(text, str(self.conf))
        if not stations:
            raise ValueError("Die Datei enthält keine Sender im VDR- oder zap-Format.")
        self._replace("dvb", stations)
        return len(stations)

    def scan(self, country: str = "DE") -> None:
        if self.scan_state["running"]:
            return
        exe = find_scanner()
        if not exe:
            raise RuntimeError("Für den Suchlauf wird w_scan2 benötigt (z. B. sudo apt install w-scan2).")
        self.scan_state.update(running=True, error="", found=0)

        def work() -> None:
            try:
                # -ft: terrestrisch (DVB-T/T2), Ausgabe im VDR-Format (enthält die DVB-T2-Parameter)
                res = self._run([exe, "-ft", "-c", country.upper()],
                                capture_output=True, text=True, timeout=1800, stdin=subprocess.DEVNULL)
                if not res.stdout.strip():
                    lines = (res.stderr or "").strip().splitlines()
                    raise RuntimeError(lines[-1] if lines else "Keine Sender gefunden.")
                self.conf.write_text(res.stdout, encoding="utf-8")
                self.scan_state["found"] = self.import_conf(str(self.conf))
            except Exception as exc:  # noqa: BLE001
                log.warning("DVB-Suchlauf: %s", exc)
                self.scan_state["error"] = str(exc)
            finally:
                self.scan_state["running"] = False

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ Netzwerk-Tuner
    def add_network(self, kind: str, address: str, http: Callable[..., bytes] = _http,
                    fetch_m3u: Callable[[str], tuple[list, list]] | None = None) -> int:
        address = address.strip()
        if not address:
            raise ValueError("Bitte die Adresse des Tuners angeben.")
        key = f"{kind}:{address}"
        if kind == "hdhomerun":
            stations = hdhomerun_lineup(address, http)
        elif kind == "tvheadend":
            from mediaverse.core import streams

            url = tvheadend_playlist(address)
            found, _epg = (fetch_m3u or (lambda u: streams.fetch_m3u_url(u, "tv")))(url)
            stations = [{"name": st.name, "url": st.url, "kind": st.kind, "source": "tvheadend", "group": st.group,
                         "encrypted": False, "options": {}, "epg_id": st.epg_id, "logo": st.logo} for st in found]
            if not any(src.get("key") == key for src in self.sources):
                self.sources.append({"key": key, "kind": kind, "address": address,
                                     "epg": url.split("/playlist")[0] + "/xmltv/channels"})
        else:
            raise ValueError(f"Unbekannter Tuner-Typ: {kind}")
        if not stations:
            raise RuntimeError("Der Tuner meldet keine Sender.")
        if not any(src.get("key") == key for src in self.sources):
            self.sources.append({"key": key, "kind": kind, "address": address})
        self._replace(key, stations)
        return len(stations)

    def remove_source(self, key: str) -> None:
        self.sources = [s for s in self.sources if s.get("key") != key]
        self._replace(key, [])

    def state(self) -> dict:
        return {"supported": dvb_supported(), "scanner": bool(find_scanner()), "conf": str(self.conf),
                "stations": self.stations, "sources": self.sources, "scan": dict(self.scan_state)}
