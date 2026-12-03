"""Netzwerkzugriffe: Zertifikate (macOS) und Serversuche für radio-browser."""

import json
import os
import subprocess
import sys
from pathlib import Path

from mediaverse.core import streams

ROOT = Path(__file__).resolve().parents[1]


def test_certificates_available_without_system_store():
    """Wie das python.org-Python unter macOS: keine System-Zertifikate → certifi springt ein."""
    env = {**os.environ, "SSL_CERT_FILE": "/nonexistent", "SSL_CERT_DIR": "/nonexistent", "PYTHONPATH": str(ROOT)}
    code = ("import ssl; from mediaverse.core.net import ssl_context; "
            "print(ssl.create_default_context().cert_store_stats()['x509_ca'], ssl_context().cert_store_stats()['x509_ca'])")
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True).stdout
    without, with_certifi = map(int, out.split())
    if sys.platform != "win32":   # Windows nutzt den Windows-Zertifikatspeicher, nicht SSL_CERT_FILE
        assert without == 0
    assert with_certifi > 100 and with_certifi >= without


def test_radio_browser_uses_server_list_and_reports_all_errors(monkeypatch):
    calls = []

    def fake_get(url, timeout=15):
        calls.append(url)
        if url.endswith("/json/servers"):
            return json.dumps([{"name": "de2.api.radio-browser.info"}, {"name": "kaputt.example"}]).encode()
        if "kaputt.example" in url or "all.api" in url:
            raise OSError("[Errno 8] nodename nor servername provided, or not known")
        return json.dumps([{"name": "Sender", "url_resolved": "https://s/1", "clickcount": 3}]).encode()

    monkeypatch.setattr(streams, "_get", fake_get)
    rb = streams.RadioBrowser()
    assert [s.name for s in rb.search(name="Sender")] == ["Sender"]
    assert rb.servers()[:2] == ["de2.api.radio-browser.info", "kaputt.example"] or \
        rb.servers()[:2] == ["kaputt.example", "de2.api.radio-browser.info"]
    assert rb.servers()[2:] == [h for h in streams.RADIO_BROWSER_FALLBACK if h != "de2.api.radio-browser.info"]

    def always_fail(url, timeout=15):
        raise OSError("keine Verbindung")

    monkeypatch.setattr(streams, "_get", always_fail)
    rb2 = streams.RadioBrowser()
    try:
        rb2.search(name="x")
    except ConnectionError as exc:
        msg = str(exc)
    assert "all.api.radio-browser.info: keine Verbindung" in msg and "weitere" in msg


def test_dns_names_that_do_not_resolve_are_skipped(monkeypatch):
    import socket

    monkeypatch.setattr(streams, "_get", lambda url, timeout=15: (_ for _ in ()).throw(OSError("aus")))
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: (
        [(0, 0, 0, "", ("1.2.3.4", 443))] if host == "all.api.radio-browser.info"
        else (_ for _ in ()).throw(socket.gaierror(8, "nodename nor servername provided"))))
    monkeypatch.setattr(socket, "gethostbyaddr", lambda ip: ("1-2-3-4.reverse.invalid", [], [ip]))
    assert streams.RadioBrowser().servers() == streams.RADIO_BROWSER_FALLBACK
