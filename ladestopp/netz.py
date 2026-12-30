"""Alle Netzwerkaufrufe und ihre Ersatzklassen für --dry-run.

Fehlermeldungen von requests enthalten die URL und damit die FIN. Sie werden
deshalb nie weitergereicht, sondern durch eigene Texte ersetzt.
"""

import logging

import requests

LOG = logging.getLogger(__name__)
TIMEOUT_S = 60


class NetzFehler(Exception):
    """Netzwerkfehler mit einem Text ohne FIN und ohne ntfy-Topic."""

    code: int | None = None  # HTTP-Status, wenn es einen gab


class ProgrammeUnbekannt(NetzFehler):
    """Jeder Klimabefehl überschreibt die im Auto gespeicherten Klima-Zeiten, und die sind noch nicht bekannt."""


def _sende(sitzung, methode: str, url: str, ziel: str, **kwargs):
    try:
        antwort = sitzung.request(methode, url, timeout=TIMEOUT_S, **kwargs)
    except requests.Timeout:
        raise NetzFehler(f"{ziel} antwortet nicht (Zeitüberschreitung).") from None
    except requests.ConnectionError:
        raise NetzFehler(f"{ziel} ist nicht erreichbar.") from None
    except requests.RequestException as fehler:
        raise NetzFehler(f"Anfrage an {ziel} gescheitert ({type(fehler).__name__}).") from None
    if not antwort.ok:
        fehler = NetzFehler(f"{ziel} meldet HTTP {antwort.status_code}.")
        fehler.code = antwort.status_code
        raise fehler
    return antwort


class Auto:
    """Die erlaubten Aufrufe an PSA Car Controller, mehr gibt es hier nicht."""

    ZIEL = "PSA Car Controller"
    VERALTET = (f"{ZIEL} kennt diesen Befehl noch nicht. Kopiere psacc\\starten.py neu in seinen Ordner "
                f"und starte ihn neu.")

    def __init__(self, basis_url: str, fin: str, sitzung=None):
        self._basis = basis_url.rstrip("/")
        self._fin = fin
        self._sitzung = sitzung or requests.Session()

    def _get(self, pfad: str):
        antwort = _sende(self._sitzung, "GET", self._basis + pfad, self.ZIEL)
        try:
            return antwort.json()
        except ValueError:
            raise NetzFehler(f"{self.ZIEL} liefert kein gültiges JSON.") from None

    def status(self):
        return self._get(f"/get_vehicleinfo/{self._fin}")

    def stoppe(self) -> None:
        # Die Antwort ist immer "true". Ob der Stopp wirkt, zeigt erst der nächste Abruf.
        self._get(f"/charge_now/{self._fin}/0")

    def lade_ab(self, zeit) -> None:
        """Das Auto wartet und beginnt um diese Uhrzeit von selbst, auch ohne PC."""
        zeit = zeit.astimezone()
        self._get(f"/charge_hour?vin={self._fin}&hour={zeit.hour}&minute={zeit.minute}")

    def starte(self) -> None:
        self._get(f"/charge_now/{self._fin}/1")

    def wecke(self) -> None:
        antwort = self._get(f"/wakeup/{self._fin}")
        # Das Abruflimit kommt als HTTP 200 mit {"error": ...}.
        if isinstance(antwort, dict) and "error" in antwort:
            raise NetzFehler(f"{self.ZIEL} lehnt das Aufwecken ab (Abruflimit erreicht).")

    def _befehl(self, name: str, **daten) -> None:
        """Befehle über die Ergänzung in psacc/starten.py. Sie meldet auch, wenn nichts gesendet wurde."""
        try:
            antwort = _sende(self._sitzung, "POST", f"{self._basis}/ladestopp/{self._fin}/{name}", self.ZIEL,
                             json=daten, headers={"X-Ladestopp": "1"}).json()
        except ValueError:
            raise NetzFehler(f"{self.ZIEL} liefert kein gültiges JSON.") from None
        except NetzFehler as fehler:
            if fehler.code in (404, 405):
                raise NetzFehler(self.VERALTET) from None
            raise
        grund = antwort.get("fehler") if isinstance(antwort, dict) else "unbekannt"
        if grund == "programme_unbekannt":
            raise ProgrammeUnbekannt("Die im Auto gespeicherten Klima-Zeiten sind noch nicht bekannt.")
        if grund == "keine_verbindung":
            raise NetzFehler(f"{self.ZIEL} hat gerade keine Verbindung zum Auto.")
        if grund == "unbekannter_befehl":
            raise NetzFehler(self.VERALTET)
        if grund:
            raise NetzFehler(f"{self.ZIEL} hat den Befehl nicht gesendet.")

    def klima(self, an: bool, trotzdem: bool = False) -> None:
        self._befehl("klima", an=an, trotzdem=trotzdem)

    def blinke(self) -> None:
        self._befehl("licht")

    def hupe(self) -> None:
        self._befehl("hupe")

    def verriegele(self) -> None:
        self._befehl("verriegeln")

    def entriegele(self) -> None:
        self._befehl("entriegeln")


class Ntfy:
    def __init__(self, server: str, topic: str, sitzung=None):
        self._server = server.rstrip("/") + "/"
        self._topic = topic
        self._sitzung = sitzung or requests.Session()

    def sende(self, titel: str, text: str) -> None:
        # Als JSON an die Server-Adresse, damit das Topic nicht in der URL steht.
        _sende(self._sitzung, "POST", self._server, "ntfy",
               json={"topic": self._topic, "title": titel, "message": text})


class TrockenAuto:
    """Liest den Status, sendet aber nie einen Befehl."""

    def __init__(self, lies_status):
        self.status = lies_status

    def stoppe(self) -> None:
        LOG.info("[DRY-RUN] Würde den Befehl 'Laden stoppen' senden.")

    def lade_ab(self, zeit) -> None:
        LOG.info("[DRY-RUN] Würde den Befehl 'Laden ab %s' senden.", zeit.astimezone().strftime("%H:%M"))

    def starte(self) -> None:
        LOG.info("[DRY-RUN] Würde den Befehl 'Laden starten' senden.")

    def wecke(self) -> None:
        LOG.info("[DRY-RUN] Würde den Befehl 'Auto aufwecken' senden.")

    def klima(self, an: bool, trotzdem: bool = False) -> None:
        LOG.info("[DRY-RUN] Würde den Befehl 'Klima %s' senden.", "an" if an else "aus")

    def blinke(self) -> None:
        LOG.info("[DRY-RUN] Würde den Befehl 'Blinken' senden.")

    def hupe(self) -> None:
        LOG.info("[DRY-RUN] Würde den Befehl 'Hupen' senden.")

    def verriegele(self) -> None:
        LOG.info("[DRY-RUN] Würde den Befehl 'Abschließen' senden.")

    def entriegele(self) -> None:
        LOG.info("[DRY-RUN] Würde den Befehl 'Aufschließen' senden.")


class TrockenNtfy:
    def sende(self, titel: str, text: str) -> None:
        LOG.info("[DRY-RUN] Würde melden: %s - %s", titel, text)
