"""HTTP requests with reliable certificate verification on all systems.

The python.org build of Python for macOS (and therefore the bundled backend) ships
without root certificates: every HTTPS request would fail there with
CERTIFICATE_VERIFY_FAILED. The default context (system store or ``SSL_CERT_FILE`` –
important behind corporate proxies) is therefore extended with the certificates from
the *certifi* package.
"""

from __future__ import annotations

import ssl
import urllib.request
from functools import lru_cache

from mediaverse import APP_NAME, __version__

# Identifies the app towards web services (radio-browser, MediathekViewWeb, EPG sources …)
USER_AGENT = f"{APP_NAME.replace(' ', '')}/{__version__}"


@lru_cache(maxsize=1)
def ssl_context() -> ssl.SSLContext:
    """Default SSL context plus the certifi CA bundle (created once and shared)."""
    ctx = ssl.create_default_context()
    try:
        import certifi

        ctx.load_verify_locations(cafile=certifi.where())
    except (ImportError, OSError, ssl.SSLError):
        pass
    return ctx


def urlopen(req: urllib.request.Request | str, timeout: float = 15):
    """``urllib.request.urlopen`` with the shared SSL context."""
    return urllib.request.urlopen(req, timeout=timeout, context=ssl_context())


def http_get(url: str, headers: dict | None = None, timeout: float = 15) -> bytes:
    """GET request with the app's user agent; returns the response body.

    Additional ``headers`` are merged over the default ones (they may also replace
    the user agent). Raises ``urllib.error.URLError``/``OSError`` on failure.
    """
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urlopen(req, timeout) as resp:
        return resp.read()
