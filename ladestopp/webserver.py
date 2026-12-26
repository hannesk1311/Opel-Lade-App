"""Liefert die App aus und nimmt ihre Aufträge an. Hört nur auf 127.0.0.1.

Vom Handy aus geht der Weg über 'tailscale serve' (HTTPS, nur eigene Geräte).
"""

import json
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .einstellungen import ist_limit
from .steuerung import Auftrag, Steuerung

LOG = logging.getLogger(__name__)
APP = Path(__file__).resolve().parent / "app"
# Typen fest eintragen: Unter Windows kämen sie sonst aus der Registry und wären manchmal falsch.
DATEIEN = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/icon-192.png": ("icon-192.png", "image/png"),
}


class Ungueltig(Exception):
    """Die Anfrage der App ist falsch aufgebaut."""


def lese_auftrag(pfad: str, daten) -> Auftrag:
    if not isinstance(daten, dict):
        raise Ungueltig("JSON-Objekt erwartet.")
    if pfad == "/api/stopp":
        return Auftrag("stopp")
    if pfad == "/api/abfrage":
        return Auftrag("abfrage")
    if pfad == "/api/limits":
        limits = daten.get("limits")
        if not isinstance(limits, list) or len(limits) != 7 or not all(map(ist_limit, limits)):
            raise Ungueltig("Sieben Limits von 1 bis 100 erwartet.")
        return Auftrag("limits", {"limits": limits})

    ziel, bis = daten.get("ziel"), daten.get("bis")
    if ziel is None:
        return Auftrag("ziel", {"ziel": None})
    if not ist_limit(ziel):
        raise Ungueltig("Das Ziel muss zwischen 1 und 100 % liegen.")
    if bis is None:
        return Auftrag("ziel", {"ziel": ziel})
    try:
        stunde, minute = (int(teil) for teil in bis.split(":"))
        if not (0 <= stunde < 24 and 0 <= minute < 60):
            raise ValueError
    except (AttributeError, ValueError):
        raise Ungueltig("Uhrzeit im Format 15:30 erwartet.") from None
    return Auftrag("ziel", {"ziel": ziel, "bis": (stunde, minute)})


class Anfrage(BaseHTTPRequestHandler):
    steuerung: Steuerung
    timeout = 15
    server_version, sys_version = "ladestopp", ""

    def _antworte(self, code: int, inhalt: bytes, typ: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(inhalt)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(inhalt)

    def _json(self, code: int, daten) -> None:
        self._antworte(code, json.dumps(daten, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _erlaubt(self) -> bool:
        """Nur dieser PC und eigene Tailscale-Geräte, keine fremden Webseiten, kein Funnel."""
        host = self.headers.get("Host", "").rsplit(":", 1)[0].lower()
        lokal = host in ("localhost", "127.0.0.1")
        weitergeleitet = not lokal or any(n.lower().startswith("x-forwarded-") for n in self.headers)
        if not lokal and not host.endswith(".ts.net"):
            grund = "Unbekannter Host."
        elif weitergeleitet and not self.headers.get("Tailscale-User-Login"):
            # Diesen Header setzt Tailscale nur bei Zugriffen angemeldeter Geräte.
            grund = "Nur über das eigene Tailscale-Netz erreichbar."
        else:
            return True
        self._json(403, {"fehler": grund})
        return False

    def do_GET(self):
        if not self._erlaubt():
            return
        pfad = self.path.split("?", 1)[0]
        if pfad == "/api/status":
            self._json(200, self.steuerung.ansicht())
        elif pfad in DATEIEN:
            name, typ = DATEIEN[pfad]
            self._antworte(200, (APP / name).read_bytes(), typ)
        else:
            self._json(404, {"fehler": "Nicht gefunden."})

    def do_POST(self):
        if not self._erlaubt():
            return
        # Diesen Header kann eine fremde Webseite nicht mitschicken.
        if self.headers.get("X-Ladestopp") != "1":
            self._json(403, {"fehler": "Nur aus der App erlaubt."})
            return
        if self.path not in ("/api/stopp", "/api/abfrage", "/api/ziel", "/api/limits"):
            self._json(404, {"fehler": "Nicht gefunden."})
            return
        try:
            laenge = int(self.headers.get("Content-Length", 0))
            if not 0 <= laenge <= 2000:
                raise ValueError
            auftrag = lese_auftrag(self.path, json.loads(self.rfile.read(laenge) or b"{}"))
        except Ungueltig as fehler:
            self._json(400, {"fehler": str(fehler)})
            return
        except ValueError:
            self._json(400, {"fehler": "Ungültige Anfrage."})
            return
        fertig = self.steuerung.beauftrage(auftrag)
        self._json(200 if fertig else 202, {"fertig": fertig, "fehler": auftrag.fehler,
                                            "status": self.steuerung.ansicht()})

    def log_message(self, *args):
        pass  # Die App fragt alle paar Sekunden, das würde das Log fluten.


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Unter Windows könnten sonst zwei Instanzen denselben Port belegen und doppelt abfragen.
    allow_reuse_address = os.name != "nt"

    def handle_error(self, request, client_address):
        LOG.debug("Verbindung zur App abgebrochen.")


def starte(steuerung: Steuerung, port: int) -> Server:
    """Startet den Server im Hintergrund. OSError, wenn der Port belegt ist."""
    server = Server(("127.0.0.1", port), type("Handler", (Anfrage,), {"steuerung": steuerung}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
