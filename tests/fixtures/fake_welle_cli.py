#!/usr/bin/env python3
"""Nachbildung von welle-cli (Webserver-Modus) für Tests: welle-cli -c KANAL -w PORT."""
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ENSEMBLES = {
    "5C": ("DR Deutschland", [("0xd210", "Deutschlandfunk", "Nachrichten aus aller Welt"),
                              ("0xd220", "Dlf Kultur", "Konzert am Abend"),
                              ("0xe0d0", "EPG-Daten", None)]),
    "11D": ("Antenne Bayern", [("0x1001", "ANTENNE BAYERN", "Queen - Bohemian Rhapsody")]),
}
args = sys.argv[1:]
state = {"channel": args[args.index("-c") + 1]}
port = int(args[args.index("-w") + 1])
MP3 = os.environ.get("FAKE_WELLE_MP3", "")
LOG = os.environ.get("FAKE_WELLE_LOG", "")


def trace(text):
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.monotonic():.2f} {os.getpid()} {text}\n")


trace(f"Start {args}")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        trace(f"GET {self.path}")
        if self.path == "/mux.json":
            name, services = ENSEMBLES.get(state["channel"], ("", []))
            data = {"ensemble": {"label": {"label": name}}, "services": [
                {"sid": sid, "label": {"label": label}, "dls": {"label": dls or ""}, "mode": "DAB+",
                 "url_mp3": f"/mp3/{sid}",
                 "components": [{"transportmode": "audio" if dls is not None else "packetdata"}]}
                for sid, label, dls in services]}
            body = json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith("/mp3/") and MP3:
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.end_headers()
            data = open(MP3, "rb").read()
            try:
                while True:
                    for i in range(0, len(data), 4096):
                        self.wfile.write(data[i:i + 4096])
                        time.sleep(0.02)
            except OSError:
                pass
        else:
            self.send_error(404)

    def do_POST(self):
        trace(f"POST {self.path}")
        if self.path == "/channel":
            state["channel"] = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode().strip()
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self.send_error(404)


class Server(ThreadingHTTPServer):
    def server_bind(self):
        # ohne socket.getfqdn(): die Namensauflösung hängt auf manchen macOS-Rechnern lange
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


server = Server(("127.0.0.1", port), Handler)
trace(f"lauscht auf {server.server_address}")
server.serve_forever()
