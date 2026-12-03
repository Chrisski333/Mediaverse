"""HTTP-Abrufe mit verlässlicher Zertifikatsprüfung auf allen Systemen.

Das Python von python.org unter macOS (und damit auch das gebaute Backend) bringt keine
Stammzertifikate mit: Jede HTTPS-Anfrage scheitert dort mit CERTIFICATE_VERIFY_FAILED.
Deshalb wird der Standard-Kontext (System bzw. SSL_CERT_FILE – wichtig für Firmen-Proxys)
um die Zertifikate aus dem Paket *certifi* ergänzt.
"""

from __future__ import annotations

import ssl
import urllib.request
from functools import lru_cache

from mediaverse import APP_NAME, __version__

USER_AGENT = f"{APP_NAME.replace(' ', '')}/{__version__}"


@lru_cache(maxsize=1)
def ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    try:
        import certifi

        ctx.load_verify_locations(cafile=certifi.where())
    except (ImportError, OSError, ssl.SSLError):
        pass
    return ctx


def urlopen(req: urllib.request.Request | str, timeout: float = 15):
    return urllib.request.urlopen(req, timeout=timeout, context=ssl_context())


def http_get(url: str, headers: dict | None = None, timeout: float = 15) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urlopen(req, timeout) as resp:
        return resp.read()
