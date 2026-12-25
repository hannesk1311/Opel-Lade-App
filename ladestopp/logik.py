"""Auslesen des Fahrzeugstatus und Entscheidungslogik. Kein Netzwerk, keine Uhr."""

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

MAX_STOPP_VERSUCHE = 3
MAX_FEHLER_IN_FOLGE = 3
VERALTET_NACH = timedelta(minutes=20)
WECKPAUSE = timedelta(hours=1)
PRUEFPAUSE = timedelta(minutes=3)  # so lange nach einem Stopp zählt "lädt noch" nicht als Fehlschlag
ZIEL_TOLERANZ = timedelta(minutes=10)
PROGNOSE_FENSTER = timedelta(minutes=90)
MAX_VERLAUF = 20

LAEDT = "InProgress"
ABGESTECKT = "Disconnected"
# Werte aus charging_status_enum.py von PSA Car Controller
LADEZUSTAENDE = {LAEDT, ABGESTECKT, "Stopped", "Finished", "Failure"}

# Zustand des Stopps im aktuellen Ladevorgang
OFFEN = "offen"
BESTAETIGT = "bestaetigt"
GESCHEITERT = "gescheitert"

# Arten von Meldungen
STOPP_BESTAETIGT = "stopp_bestaetigt"
STOPP_FEHLGESCHLAGEN = "stopp_fehlgeschlagen"
ABRUF_FEHLGESCHLAGEN = "abruf_fehlgeschlagen"
ZIEL_GEFAEHRDET = "ziel_gefaehrdet"


class FeldFehler(Exception):
    """In der Statusantwort fehlt ein Feld, oder es hat einen unerwarteten Wert."""


# --- Status auslesen -------------------------------------------------------


@dataclass(frozen=True)
class Fahrzeugstatus:
    ladestand: float
    ladezustand: str
    eingesteckt: bool | None = None
    stand: datetime | None = None  # Zeitpunkt der Messung im Auto

    @property
    def laedt(self) -> bool:
        return self.ladezustand == LAEDT

    @property
    def abgesteckt(self) -> bool:
        return self.ladezustand == ABGESTECKT or (self.eingesteckt is False and not self.laedt)

    def alter(self, jetzt: datetime) -> timedelta | None:
        return None if self.stand is None else jetzt - self.stand


def lese_status(daten) -> Fahrzeugstatus:
    """Einzige Stelle, die den Aufbau von /get_vehicleinfo kennt."""
    if not isinstance(daten, dict):
        raise FeldFehler("Die Statusantwort ist kein JSON-Objekt.")
    energien = daten.get("energy")
    if not isinstance(energien, list):
        raise FeldFehler("Feld 'energy' fehlt in der Statusantwort.")
    strom = next((e for e in energien if isinstance(e, dict) and e.get("type") == "Electric"), None)
    if strom is None:
        raise FeldFehler("In 'energy' fehlt der Eintrag mit type 'Electric'.")

    ladestand = strom.get("level")
    if isinstance(ladestand, bool) or not isinstance(ladestand, (int, float)):
        raise FeldFehler("Feld 'energy[Electric].level' (Ladestand) fehlt oder ist keine Zahl.")
    if not 0 <= ladestand <= 100:
        raise FeldFehler("Feld 'energy[Electric].level' (Ladestand) liegt nicht zwischen 0 und 100.")

    laden = strom.get("charging")
    if not isinstance(laden, dict):
        raise FeldFehler("Feld 'energy[Electric].charging' fehlt.")
    ladezustand = laden.get("status")
    if ladezustand is None:
        raise FeldFehler("Feld 'energy[Electric].charging.status' fehlt.")
    if not isinstance(ladezustand, str) or ladezustand not in LADEZUSTAENDE:
        raise FeldFehler("Feld 'energy[Electric].charging.status' hat einen unbekannten Wert.")

    eingesteckt = laden.get("plugged")
    return Fahrzeugstatus(
        ladestand=ladestand,
        ladezustand=ladezustand,
        eingesteckt=eingesteckt if isinstance(eingesteckt, bool) else None,
        stand=_lese_zeit(strom.get("updated_at")) or _lese_zeit(strom.get("created_at")),
    )


def _lese_zeit(wert) -> datetime | None:
    if not isinstance(wert, str):
        return None
    try:
        zeit = datetime.fromisoformat(wert)
    except ValueError:
        return None
    return zeit if zeit.tzinfo else zeit.replace(tzinfo=timezone.utc)


# --- Entscheiden -----------------------------------------------------------


@dataclass(frozen=True)
class Stoppen:
    versuch: int


@dataclass(frozen=True)
class Wecken:
    pass


@dataclass(frozen=True)
class Melden:
    art: str
    titel: str
    text: str


@dataclass
class Zustand:
    """Gedächtnis zwischen zwei Abrufen. Enthält weder FIN noch ntfy-Topic."""

    stopp: str = OFFEN
    versuche: int = 0
    gemeldet: list[str] = field(default_factory=list)
    fehler_in_folge: int = 0
    letztes_wecken: datetime | None = None
    letzter_abruf: datetime | None = None
    letzter_stopp: datetime | None = None
    stopp_auftrag: bool = False  # "Jetzt stoppen" aus der App, unabhängig vom Limit
    eingesteckt: bool = False

    # Vorgabe aus der App, gilt für den aktuellen oder den nächsten Ladevorgang
    ziel: int | None = None
    bis: datetime | None = None

    # Letzter bekannter Status, für die Anzeige in der App
    ladestand: float | None = None
    ladezustand: str | None = None
    stand: datetime | None = None
    fehler: str | None = None
    messpunkte: list = field(default_factory=list)  # [ISO-Zeit, Ladestand] während des Ladens
    verlauf: list = field(default_factory=list)  # Meldungen, neueste zuletzt

    def neuer_ladevorgang(self) -> None:
        self.stopp = OFFEN
        self.versuche = 0
        self.stopp_auftrag = False
        self.gemeldet = []
        self.messpunkte = []

    def limit(self, tageslimit: int) -> int:
        return tageslimit if self.ziel is None else self.ziel


def nach_status(alt: Zustand, status: Fahrzeugstatus, tageslimit: int, jetzt: datetime):
    """Entscheidet nach einem erfolgreichen Abruf. Liefert (neuer Zustand, Aktionen)."""
    neu = deepcopy(alt)
    neu.fehler_in_folge = 0
    neu.fehler = None
    neu.ladestand, neu.ladezustand, neu.stand = status.ladestand, status.ladezustand, status.stand
    aktionen = []

    if status.abgesteckt:
        # Hinweis "umparken" wäre jetzt überflüssig: Es steht schon jemand am Auto.
        # Eine Vorgabe, die vor dem Anstecken gesetzt wurde, muss erhalten bleiben.
        if neu.eingesteckt or (neu.bis is not None and jetzt > neu.bis):
            neu.ziel = neu.bis = None
        neu.eingesteckt = False
        neu.neuer_ladevorgang()
        return neu, aktionen

    neu.eingesteckt = True
    limit = neu.limit(tageslimit)
    _merke_messpunkt(neu, status)
    aktionen += _pruefe_zielzeit(neu, status, limit, jetzt)

    if not status.laedt:
        if neu.versuche > 0:
            neu.stopp = BESTAETIGT
            neu.stopp_auftrag = False
        if neu.stopp == BESTAETIGT and STOPP_BESTAETIGT not in neu.gemeldet:
            aktionen.append(Melden(
                STOPP_BESTAETIGT,
                "Laden gestoppt",
                f"Das Laden ist bei {status.ladestand:g} % beendet. Bitte Auto umparken.",
            ))
        return neu, aktionen

    # Ab hier lädt das Auto.
    soll_stoppen = neu.stopp_auftrag or (limit < 100 and status.ladestand >= limit)
    wird_geprueft = neu.letzter_stopp is not None and timedelta(0) <= jetzt - neu.letzter_stopp < PRUEFPAUSE
    if neu.stopp == OFFEN and not soll_stoppen and not wird_geprueft:
        neu.versuche = 0  # Limit wurde inzwischen erhöht, der alte Stopp ist erledigt.
    if neu.stopp == OFFEN and soll_stoppen and not wird_geprueft:
        if neu.versuche < MAX_STOPP_VERSUCHE:
            neu.versuche += 1
            neu.letzter_stopp = jetzt
            aktionen.append(Stoppen(neu.versuche))
        else:
            neu.stopp = GESCHEITERT
            neu.stopp_auftrag = False

    alter = status.alter(jetzt)
    veraltet = alter is not None and alter > VERALTET_NACH

    if neu.stopp == GESCHEITERT and STOPP_FEHLGESCHLAGEN not in neu.gemeldet:
        text = (
            f"Das Auto lädt nach {MAX_STOPP_VERSUCHE} Stopp-Versuchen laut Status weiter "
            f"({status.ladestand:g} %). Bitte am Auto prüfen."
        )
        if veraltet:
            text += f" Achtung: Der Status ist {alter.total_seconds() // 60:.0f} Minuten alt."
        aktionen.append(Melden(STOPP_FEHLGESCHLAGEN, "Ladestopp fehlgeschlagen", text))

    if veraltet and (neu.letztes_wecken is None or jetzt - neu.letztes_wecken >= WECKPAUSE):
        neu.letztes_wecken = jetzt
        aktionen.append(Wecken())

    return neu, aktionen


def nach_fehler(alt: Zustand, grund: str):
    """Entscheidet nach einem fehlgeschlagenen Abruf. Liefert (neuer Zustand, Aktionen)."""
    neu = deepcopy(alt)
    neu.fehler_in_folge += 1
    neu.fehler = grund
    aktionen = []
    if neu.fehler_in_folge >= MAX_FEHLER_IN_FOLGE and ABRUF_FEHLGESCHLAGEN not in neu.gemeldet:
        aktionen.append(Melden(
            ABRUF_FEHLGESCHLAGEN,
            "Statusabruf fehlgeschlagen",
            f"{neu.fehler_in_folge} Abrufe in Folge sind fehlgeschlagen. "
            f"Der Ladestopp ist nicht sichergestellt. Grund: {grund}",
        ))
    return neu, aktionen


# --- Zielzeit und Prognose -------------------------------------------------


def _merke_messpunkt(z: Zustand, status: Fahrzeugstatus) -> None:
    if not status.laedt:
        z.messpunkte = []
    elif status.stand is not None:
        punkt = [status.stand.isoformat(), status.ladestand]
        if not z.messpunkte or z.messpunkte[-1][0] != punkt[0]:
            z.messpunkte.append(punkt)
        aeltester = status.stand - PROGNOSE_FENSTER
        z.messpunkte = [p for p in z.messpunkte if datetime.fromisoformat(p[0]) >= aeltester]


def prognose(z: Zustand, limit: int) -> datetime | None:
    """Voraussichtlicher Zeitpunkt, zu dem das Limit erreicht ist. None: noch zu wenig Daten."""
    if len(z.messpunkte) < 2 or z.messpunkte[-1][1] >= limit:
        return None
    (zeit_a, level_a), (zeit_b, level_b) = z.messpunkte[0], z.messpunkte[-1]
    ende = datetime.fromisoformat(zeit_b)
    dauer = ende - datetime.fromisoformat(zeit_a)
    if dauer < timedelta(minutes=10) or level_b - level_a < 2:
        return None
    return ende + dauer * ((limit - level_b) / (level_b - level_a))


def _pruefe_zielzeit(z: Zustand, status: Fahrzeugstatus, limit: int, jetzt: datetime) -> list:
    if z.bis is None or status.ladestand >= limit or ZIEL_GEFAEHRDET in z.gemeldet:
        return []
    fertig = prognose(z, limit)
    if jetzt < z.bis and (fertig is None or fertig <= z.bis + ZIEL_TOLERANZ):
        return []
    text = f"{limit} % bis {z.bis.astimezone(jetzt.tzinfo):%H:%M} Uhr werden nicht erreicht. Aktuell {status.ladestand:g} %."
    if fertig is not None:
        text += f" Voraussichtlich fertig um {fertig.astimezone(jetzt.tzinfo):%H:%M} Uhr."
    return [Melden(ZIEL_GEFAEHRDET, "Zielzeit wird nicht erreicht", text)]


# --- Aufträge aus der App --------------------------------------------------


class Abgelehnt(Exception):
    """Der Auftrag ist gerade nicht möglich. Der Text ist für die App bestimmt."""


def stopp_von_hand(alt: Zustand, jetzt: datetime):
    """'Jetzt stoppen': gilt als erster Versuch und wird beim nächsten Abruf geprüft."""
    if alt.ladezustand is not None and not alt.eingesteckt:
        raise Abgelehnt("Das Auto ist nicht angesteckt.")
    if alt.stopp_auftrag:
        raise Abgelehnt("Der Stopp ist schon gesendet und wird beim nächsten Abruf geprüft.")
    neu = deepcopy(alt)
    neu.stopp = OFFEN
    neu.stopp_auftrag = True
    neu.versuche = 1
    neu.letzter_stopp = jetzt
    neu.gemeldet = [a for a in neu.gemeldet if a not in (STOPP_BESTAETIGT, STOPP_FEHLGESCHLAGEN)]
    return neu, [Stoppen(1)]


def setze_ziel(alt: Zustand, ziel: int | None, bis: datetime | None):
    """Vorgabe für diesen oder den nächsten Ladevorgang. ziel=None löscht sie."""
    neu = deepcopy(alt)
    neu.ziel, neu.bis = ziel, bis
    neu.gemeldet = [a for a in neu.gemeldet if a != ZIEL_GEFAEHRDET]
    if ziel is not None:
        neu.stopp_auftrag = False
        if neu.stopp != OFFEN:  # Eine neue Vorgabe soll nach eigenem Neustart wieder greifen.
            neu.stopp = OFFEN
            neu.versuche = 0
            neu.gemeldet = [a for a in neu.gemeldet if a not in (STOPP_BESTAETIGT, STOPP_FEHLGESCHLAGEN)]
    return neu, []


def merke_meldung(z: Zustand, meldung: Melden, jetzt: datetime, gesendet: bool) -> None:
    """Verlauf für die App. Ein Eintrag je Meldung, auch wenn ntfy mehrere Anläufe braucht."""
    offen = next((e for e in z.verlauf if e["art"] == meldung.art and not e["gesendet"]), None)
    if offen:
        z.verlauf.remove(offen)
    z.verlauf.append({"zeit": jetzt.isoformat(), "art": meldung.art, "titel": meldung.titel,
                      "text": meldung.text, "gesendet": gesendet})
    del z.verlauf[:-MAX_VERLAUF]
