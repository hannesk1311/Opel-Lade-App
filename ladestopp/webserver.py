"""Liefert die App aus und nimmt ihre Aufträge an. Hört nur auf 127.0.0.1.

Vom Handy aus geht der Weg über 'tailscale serve' (HTTPS, nur eigene Geräte).
"""

import json
import logging
import os
import re
import sqlite3
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from .einstellungen import AppEinstellungen, ist_limit
from .fahrtenbuch import ORTSARTEN, ZWECKE, Unbekannt
from .steuerung import BEFEHLE, Auftrag, Steuerung

LOG = logging.getLogger(__name__)
APP = Path(__file__).resolve().parent / "app"
# Typen fest eintragen: Unter Windows kämen sie sonst aus der Registry und wären manchmal falsch.
DATEIEN = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/fahrten.js": ("fahrten.js", "text/javascript; charset=utf-8"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    **{f"/{name}": (name, "font/woff2") for name in ("barlow-400.woff2", "barlow-600.woff2", "barlow-schmal-600.woff2")},
}


# Aufträge für den Hauptthread und Änderungen am Fahrtenbuch, die sofort ausgeführt werden.
AUFTRAEGE = {"/api/stopp", "/api/abfrage", "/api/ziel", "/api/limits", "/api/einstellungen", "/api/klima",
             *(f"/api/{name}" for name in BEFEHLE)}
BUCH = {"/api/fahrt", "/api/fahrt-verbinden", "/api/ladung", "/api/ort", "/api/ort-loeschen"}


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
    if pfad == "/api/einstellungen":
        try:
            return Auftrag("einstellungen", {"einstellungen": AppEinstellungen.lies(daten)})
        except ValueError as fehler:
            raise Ungueltig(str(fehler)) from None
    if pfad == "/api/klima":
        an, trotzdem = daten.get("an"), daten.get("trotzdem", False)
        if not isinstance(an, bool) or not isinstance(trotzdem, bool):
            raise Ungueltig("Klima an oder aus erwartet.")
        return Auftrag("klima", {"an": an, "trotzdem": trotzdem})
    if pfad.removeprefix("/api/") in BEFEHLE:
        return Auftrag(pfad.removeprefix("/api/"))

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
    return Auftrag("ziel", {"ziel": ziel, "bis": (stunde, minute), "klima": daten.get("klima") is True})


def _text(daten: dict, name: str, hoechstens: int) -> str:
    wert = daten.get(name)
    if not isinstance(wert, str) or len(wert) > hoechstens:
        raise Ungueltig(f"'{name}' muss ein Text mit höchstens {hoechstens} Zeichen sein.")
    return " ".join(wert.split())


def _zahl(daten: dict, name: str, von: float, bis: float) -> float:
    wert = daten.get(name)
    if isinstance(wert, bool) or not isinstance(wert, (int, float)) or not von <= wert <= bis:
        raise Ungueltig(f"'{name}' muss zwischen {von} und {bis} liegen.")
    return wert


def _nummer(daten: dict) -> int:
    nr = daten.get("id")
    if isinstance(nr, bool) or not isinstance(nr, int):
        raise Ungueltig("Nummer des Eintrags fehlt.")
    return nr


def aendere_buch(buch, pfad: str, daten, jetzt: datetime) -> None:
    if not isinstance(daten, dict):
        raise Ungueltig("JSON-Objekt erwartet.")
    if pfad == "/api/ort":
        name = _text(daten, "name", 60)
        if not name or daten.get("art") not in ORTSARTEN:
            raise Ungueltig("Der Ort braucht einen Namen und eine Art.")
        buch.benenne_ort(name, daten["art"], _zahl(daten, "breite", -90, 90), _zahl(daten, "laenge", -180, 180))
    elif pfad == "/api/ort-loeschen":
        buch.loesche_ort(_nummer(daten))
    elif pfad == "/api/ladung":
        kosten = daten.get("kosten")
        buch.setze_kosten(_nummer(daten), None if kosten is None else _zahl(daten, "kosten", 0, 10_000))
    elif pfad == "/api/fahrt-verbinden":
        buch.verbinde_mit_voriger(_nummer(daten), jetzt)
    else:
        neu = {}
        if "zweck" in daten:
            if daten["zweck"] is not None and daten["zweck"] not in ZWECKE:
                raise Ungueltig("Unbekannte Art der Fahrt.")
            neu["zweck"] = daten["zweck"]
        if "notiz" in daten:
            neu["notiz"] = _text(daten, "notiz", 300)
        buch.aendere_fahrt(_nummer(daten), jetzt, **neu)


def lese_monat(text: str) -> tuple[datetime, datetime]:
    """'2026-12' -> Beginn dieses und des nächsten Monats, '2026' -> dasselbe für das Jahr (Ortszeit)."""
    treffer = re.fullmatch(r"(20\d\d)(?:-(0[1-9]|1[0-2]))?", text)
    if not treffer:
        raise Ungueltig("Monat im Format 2026-12 erwartet.")
    jahr, monat = int(treffer[1]), int(treffer[2] or 1)
    ende = (jahr + 1, 1) if treffer[2] is None or monat == 12 else (jahr, monat + 1)
    return datetime(jahr, monat, 1).astimezone(), datetime(*ende, 1).astimezone()


class Anfrage(BaseHTTPRequestHandler):
    steuerung: Steuerung
    timeout = 15
    server_version, sys_version = "ladestopp", ""

    def _antworte(self, code: int, inhalt: bytes, typ: str, datei: str | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(inhalt)))
        if datei:
            self.send_header("Content-Disposition", f'attachment; filename="{datei}"')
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
        pfad, _, abfrage = self.path.partition("?")
        abfrage = {name: werte[0] for name, werte in parse_qs(abfrage).items()}
        if pfad == "/api/status":
            self._json(200, self.steuerung.ansicht())
        elif pfad in ("/api/monat", "/api/fahrt", "/api/orte", "/api/fahrten.csv", "/api/ladungen.csv"):
            self._lies_buch(pfad, abfrage)
        elif pfad in DATEIEN:
            name, typ = DATEIEN[pfad]
            self._antworte(200, (APP / name).read_bytes(), typ)
        else:
            self._json(404, {"fehler": "Nicht gefunden."})

    def _lies_buch(self, pfad: str, abfrage: dict) -> None:
        buch, e = self.steuerung.buch, self.steuerung.einstellungen
        try:
            if pfad == "/api/orte":
                self._json(200, {"orte": buch.orte()})
            elif pfad == "/api/fahrt":
                nr = abfrage.get("id", "")
                if not re.fullmatch(r"\d{1,9}", nr):
                    raise Ungueltig("Nummer der Fahrt fehlt.")
                self._json(200, buch.fahrt(int(nr), e.akku_kwh))
            else:
                zeitraum = abfrage.get("zeit", "")
                von, bis = lese_monat(zeitraum)
                if pfad == "/api/monat":
                    self._json(200, {"fahrten": buch.fahrten(von, bis, e.akku_kwh), "ladungen": buch.ladungen(von, bis, e),
                                     "beginn": buch.beginn()})
                elif pfad == "/api/fahrten.csv":
                    self._antworte(200, buch.fahrten_csv(von, bis, e.akku_kwh), "text/csv; charset=utf-8",
                                   f"Fahrtenbuch-{zeitraum}.csv")
                else:
                    self._antworte(200, buch.ladungen_csv(von, bis, e), "text/csv; charset=utf-8",
                                   f"Ladevorgaenge-{zeitraum}.csv")
        except Ungueltig as fehler:
            self._json(400, {"fehler": str(fehler)})
        except Unbekannt as fehler:
            self._json(404, {"fehler": str(fehler)})
        except sqlite3.Error:
            LOG.exception("Das Fahrtenbuch ist nicht lesbar.")
            self._json(500, {"fehler": "Das Fahrtenbuch ist nicht lesbar, siehe Log auf dem PC."})

    def do_POST(self):
        if not self._erlaubt():
            return
        # Diesen Header kann eine fremde Webseite nicht mitschicken.
        if self.headers.get("X-Ladestopp") != "1":
            self._json(403, {"fehler": "Nur aus der App erlaubt."})
            return
        if self.path not in AUFTRAEGE | BUCH:
            self._json(404, {"fehler": "Nicht gefunden."})
            return
        try:
            laenge = int(self.headers.get("Content-Length", 0))
            if not 0 <= laenge <= 2000:
                raise ValueError
            daten = json.loads(self.rfile.read(laenge) or b"{}")
            if self.path in BUCH:
                aendere_buch(self.steuerung.buch, self.path, daten, self.steuerung.uhr())
                self._json(200, {"fertig": True, "fehler": None, "status": self.steuerung.ansicht()})
                return
            auftrag = lese_auftrag(self.path, daten)
        except Ungueltig as fehler:
            self._json(400, {"fehler": str(fehler)})
            return
        except ValueError:
            self._json(400, {"fehler": "Ungültige Anfrage."})
            return
        except Unbekannt as fehler:
            self._json(404, {"fehler": str(fehler)})
            return
        except sqlite3.Error:
            LOG.exception("Das Fahrtenbuch konnte nicht geändert werden.")
            self._json(500, {"fehler": "Die Änderung konnte nicht gespeichert werden, siehe Log auf dem PC."})
            return
        fertig = self.steuerung.beauftrage(auftrag)
        self._json(200 if fertig else 202, {"fertig": fertig, "fehler": auftrag.fehler, "code": auftrag.code,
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
