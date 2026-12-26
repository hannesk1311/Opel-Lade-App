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
        raise NetzFehler(f"{ziel} meldet HTTP {antwort.status_code}.")
    return antwort


class Auto:
    """Die fünf erlaubten Aufrufe an PSA Car Controller, mehr gibt es hier nicht."""

    ZIEL = "PSA Car Controller"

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


class TrockenNtfy:
    def sende(self, titel: str, text: str) -> None:
        LOG.info("[DRY-RUN] Würde melden: %s - %s", titel, text)


class DemoAuto:
    """Erfundenes Auto für --demo: lädt, stoppt auf Befehl und fährt danach weg."""

    PROZENT_PRO_STUNDE = 16  # etwa 7,4 kW bei 46 kWh

    def __init__(self, uhr):
        self._uhr = uhr
        self._level, self._laden, self._seit = 62.0, "InProgress", uhr()
        self._gerechnet = uhr()
        self._ab = None

    def status(self):
        jetzt = self._uhr()
        stunden = (jetzt - self._gerechnet).total_seconds() / 3600
        self._gerechnet = jetzt
        if self._ab and jetzt >= self._ab:
            self.starte()
        if self._laden == "InProgress":
            self._level = min(100.0, self._level + stunden * self.PROZENT_PRO_STUNDE)
            if self._level == 100:
                self._wechsle("Finished")
        elif self._laden == "Disconnected" and (jetzt - self._seit).total_seconds() > 3600:
            self._level = 60.0
            self._wechsle("InProgress")
        elif self._laden != "Disconnected" and not self._ab and (jetzt - self._seit).total_seconds() > 2 * 3600:
            self._wechsle("Disconnected")
        rest = int((100 - self._level) / self.PROZENT_PRO_STUNDE * 60)
        return {"energy": [{"type": "Electric", "level": int(self._level), "updated_at": str(jetzt),
                            "charging": {"status": self._laden, "plugged": self._laden != "Disconnected",
                                         "remaining_time": f"PT{rest // 60}H{rest % 60}M"}}]}

    def _wechsle(self, laden: str) -> None:
        self._laden, self._seit = laden, self._uhr()

    def stoppe(self) -> None:
        LOG.info("[DEMO] Laden wird gestoppt.")
        if self._laden == "InProgress":
            self._wechsle("Stopped")

    def lade_ab(self, zeit) -> None:
        LOG.info("[DEMO] Auto wartet und lädt ab %s.", zeit.strftime("%H:%M"))
        self._ab = zeit
        self._wechsle("Stopped")

    def starte(self) -> None:
        LOG.info("[DEMO] Laden beginnt.")
        self._ab = None
        self._wechsle("InProgress")

    def wecke(self) -> None:
        LOG.info("[DEMO] Auto wird aufgeweckt.")
