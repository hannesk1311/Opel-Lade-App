"""Auslesen des Fahrzeugstatus und Entscheidungslogik. Kein Netzwerk, keine Uhr."""

import re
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

# Späteres Laden: Reserve vor der Zielzeit, denn nahe am Ziel lädt das Auto oft langsamer.
RESERVE = timedelta(minutes=30)
RESERVE_FAKTOR = 1.1
ANLAUF = timedelta(minutes=3)  # so lange nach dem Ladestart ist die Restzeit des Autos unbrauchbar
MIN_WARTEN = timedelta(minutes=30)  # für weniger lohnt sich das Unterbrechen nicht
ABFRAGEPAUSE = timedelta(minutes=5)  # Mindestabstand für "Jetzt abfragen" in der App
STARTFRIST = timedelta(minutes=10)  # so lange nach der Startzeit darf das Auto von selbst beginnen
MAX_START_VERSUCHE = 3

# Ein echtes "Aus" kennt das Auto nicht, nur "laden ab". Nach einem Stopp muss diese Ladezeit fern bleiben.
VORLAUF = timedelta(hours=1)  # so lange vor der Ladezeit wird sie weggeschoben
ZURUECK = timedelta(hours=2)  # auf eine Uhrzeit, die vor 2 Stunden war: Sie kommt erst morgen wieder
SELBSTSTART_FENSTER = timedelta(minutes=25)
TAG = 24 * 60

LAEDT = "InProgress"
ABGESTECKT = "Disconnected"
# Werte aus charging_status_enum.py von PSA Car Controller
LADEZUSTAENDE = {LAEDT, ABGESTECKT, "Stopped", "Finished", "Failure"}

# Zustand des Stopps im aktuellen Ladevorgang
OFFEN = "offen"
BESTAETIGT = "bestaetigt"
GESCHEITERT = "gescheitert"

# Späteres Laden im aktuellen Ladevorgang. Hat nichts mit dem Stopp am Limit zu tun.
KEINE = "keine"
GESENDET = "gesendet"  # Startzeit ans Auto geschickt, noch nicht bestätigt
WARTET = "wartet"
VORBEI = "vorbei"  # lädt wieder oder nicht nötig: in diesem Ladevorgang nicht noch einmal warten

# Arten von Meldungen
STOPP_BESTAETIGT = "stopp_bestaetigt"
STOPP_FEHLGESCHLAGEN = "stopp_fehlgeschlagen"
ABRUF_FEHLGESCHLAGEN = "abruf_fehlgeschlagen"
ZIEL_GEFAEHRDET = "ziel_gefaehrdet"
SPAETER_LADEN = "spaeter_laden"
WARTEN_FEHLGESCHLAGEN = "warten_fehlgeschlagen"
START_FEHLGESCHLAGEN = "start_fehlgeschlagen"


class FeldFehler(Exception):
    """In der Statusantwort fehlt ein Feld, oder es hat einen unerwarteten Wert."""


# --- Status auslesen -------------------------------------------------------


@dataclass(frozen=True)
class Fahrzeugstatus:
    ladestand: float
    ladezustand: str
    eingesteckt: bool | None = None
    stand: datetime | None = None  # Zeitpunkt der Messung im Auto
    restdauer: timedelta | None = None  # bis 100 %, nur während des Ladens
    ladezeit: int | None = None  # im Auto programmierte Uhrzeit in Minuten seit Mitternacht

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
    ladezeit = _lese_dauer(laden.get("next_delayed_time"))
    return Fahrzeugstatus(
        ladestand=ladestand,
        ladezustand=ladezustand,
        eingesteckt=eingesteckt if isinstance(eingesteckt, bool) else None,
        stand=_lese_zeit(strom.get("updated_at")) or _lese_zeit(strom.get("created_at")),
        restdauer=_lese_dauer(laden.get("remaining_time")) or None,
        ladezeit=None if ladezeit is None else int(ladezeit.total_seconds() // 60) % TAG,
    )


def _lese_dauer(wert) -> timedelta | None:
    """'PT3H20M' -> 3:20 Stunden. None: fehlt oder ist unverständlich."""
    treffer = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", wert) if isinstance(wert, str) else None
    if not treffer:
        return None
    tage, stunden, minuten, sekunden = (int(teil or 0) for teil in treffer.groups())
    return timedelta(days=tage, hours=stunden, minutes=minuten, seconds=sekunden)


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
class Pausieren:
    """Das Auto soll warten und um diese Zeit von selbst laden."""

    start: datetime


@dataclass(frozen=True)
class Verschieben:
    """Die Ladezeit im Auto nach einem Stopp auf diese Uhrzeit legen, damit es nicht von selbst weiterlädt."""

    auf: datetime


@dataclass(frozen=True)
class Starten:
    versuch: int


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
    letzte_abfrage: datetime | None = None  # "Jetzt abfragen" aus der App
    letzter_stopp: datetime | None = None
    stopp_auftrag: bool = False  # "Jetzt stoppen" aus der App, unabhängig vom Limit
    eingesteckt: bool = False

    # Vorgabe aus der App, gilt für den aktuellen oder den nächsten Ladevorgang
    ziel: int | None = None
    bis: datetime | None = None

    # Späteres Laden, damit das Ziel erst kurz vor 'bis' erreicht ist
    warten: str = KEINE
    start_um: datetime | None = None
    letztes_warten: datetime | None = None
    warte_versuche: int = 0
    letzter_start: datetime | None = None
    start_versuche: int = 0
    gleiche_abrufe: int = 0  # so viele Abrufe in Folge mit demselben Ladezustand
    minuten_pro_prozent: float | None = None

    # Ladezeit, die unser Stopp oder Warten im Auto hinterlassen hat. None: keine oder am Auto geändert
    ladezeit: int | None = None
    ladezeit_neu: int | None = None  # verschickt, vom Auto noch nicht bestätigt
    ladezeit_versuche: int = 0
    ladezeit_fremd: bool = False
    ladebeginn: datetime | None = None  # Zeitstempel der ersten Meldung "lädt"
    weiterladen: bool = False  # neues Ziel nach unserem Stopp: Das Auto soll wieder starten

    # Letzter bekannter Status, für die Anzeige in der App
    ladestand: float | None = None
    ladezustand: str | None = None
    stand: datetime | None = None
    fehler: str | None = None

    # Klimatisierung
    klima_an: bool | None = None  # letzter Befehl, None: noch keiner oder schon geprüft und gescheitert
    klima_befehl: datetime | None = None
    klima_zum_ziel: bool = False  # zur Zielzeit 'bis' soll das Auto auch klimatisiert sein
    klima_fuer: datetime | None = None  # diese Abfahrt ist schon erledigt

    messpunkte: list = field(default_factory=list)  # [ISO-Zeit, Ladestand] während des Ladens
    verlauf: list = field(default_factory=list)  # Meldungen, neueste zuletzt

    def neuer_ladevorgang(self) -> None:
        self.stopp = OFFEN
        self.versuche = 0
        self.stopp_auftrag = False
        self.gemeldet = []
        self.messpunkte = []
        self.minuten_pro_prozent = None  # die nächste Säule kann schneller oder langsamer sein
        self.gleiche_abrufe = 0
        # self.ladezeit bleibt: Das Auto wartet damit auch beim nächsten Anstecken.
        self.ladezeit_neu, self.ladezeit_versuche, self.ladezeit_fremd = None, 0, False
        self.weiterladen = False
        self.plane_neu()

    def plane_neu(self) -> None:
        self.warten = KEINE
        self.start_um = self.letztes_warten = self.letzter_start = None
        self.warte_versuche = self.start_versuche = 0
        self.gemeldet = [a for a in self.gemeldet
                         if a not in (SPAETER_LADEN, WARTEN_FEHLGESCHLAGEN, START_FEHLGESCHLAGEN)]

    def limit(self, tageslimit: int) -> int:
        return tageslimit if self.ziel is None else self.ziel


def nach_status(alt: Zustand, status: Fahrzeugstatus, tageslimit: int, jetzt: datetime):
    """Entscheidet nach einem erfolgreichen Abruf. Liefert (neuer Zustand, Aktionen)."""
    neu = deepcopy(alt)
    neu.fehler_in_folge = 0
    neu.fehler = None
    neu.gleiche_abrufe = neu.gleiche_abrufe + 1 if status.ladezustand == alt.ladezustand else 1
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
    if not status.laedt:
        neu.ladebeginn = None
    elif alt.ladezustand != LAEDT:
        neu.ladebeginn = status.stand
    _merke_tempo(neu, status)
    aktionen += _pruefe_zielzeit(neu, status, limit, jetzt)
    if neu.weiterladen and status.laedt:
        # Kurz nach dem Stopp kann der Status noch den alten Zustand zeigen.
        neu.weiterladen = neu.letzter_stopp is not None and timedelta(0) <= jetzt - neu.letzter_stopp < PRUEFPAUSE
    elif neu.weiterladen and status.ladestand < limit:
        neu.versuche = 0  # Der Stopp galt dem alten Ziel.
    aktionen += _plane_start(neu, status, limit, jetzt)

    if not status.laedt:
        if neu.versuche > 0:
            neu.stopp = BESTAETIGT
            neu.stopp_auftrag = False
        if neu.stopp == BESTAETIGT:
            aktionen += _halte_stopp(neu, status, jetzt)
        if neu.stopp == BESTAETIGT and STOPP_BESTAETIGT not in neu.gemeldet:
            aktionen.append(Melden(
                STOPP_BESTAETIGT,
                "Laden gestoppt",
                f"Das Laden ist bei {status.ladestand:g} % beendet. Bitte Auto umparken.",
            ))
        return neu, aktionen

    if neu.stopp == BESTAETIGT and alt.ladezustand != LAEDT and _von_selbst_gestartet(neu, jetzt):
        neu.stopp, neu.versuche, neu.stopp_auftrag = OFFEN, 0, True
    elif neu.stopp == OFFEN and neu.versuche == 0 and (neu.warten == KEINE or neu.start_versuche > 0):
        neu.ladezeit = None  # Das Auto lädt wieder sofort, die alte Ladezeit gilt nicht mehr.

    # Ab hier lädt das Auto. Den Ladestand meldet es dabei nicht von selbst, nur nach dem Aufwecken.
    alter = status.alter(jetzt)
    veraltet = alter is not None and alter > VERALTET_NACH
    darf_wecken = veraltet and (neu.letztes_wecken is None or jetzt - neu.letztes_wecken >= WECKPAUSE)
    bis_limit = _dauer_bis(neu, status, limit, jetzt) if limit < 100 else None
    # Geschätzt am Limit: lieber nachfragen. Geht das gerade nicht, zählt die Schätzung.
    geschaetzt_am_limit = bis_limit is not None and bis_limit <= timedelta(0) and not darf_wecken
    soll_stoppen = neu.stopp_auftrag or (limit < 100 and status.ladestand >= limit) or geschaetzt_am_limit
    wird_geprueft = neu.letzter_stopp is not None and timedelta(0) <= jetzt - neu.letzter_stopp < PRUEFPAUSE
    if neu.stopp == OFFEN and not soll_stoppen and not wird_geprueft:
        neu.versuche = 0  # Limit wurde inzwischen erhöht, der alte Stopp ist erledigt.
    if neu.stopp == OFFEN and soll_stoppen and not wird_geprueft:
        if neu.versuche < MAX_STOPP_VERSUCHE:
            neu.versuche += 1
            neu.letzter_stopp = jetzt
            neu.ladezeit = neu.ladezeit_neu = None
            neu.ladezeit_versuche, neu.ladezeit_fremd, neu.weiterladen = 0, False, False
            aktionen.append(Stoppen(neu.versuche))
        else:
            neu.stopp = GESCHEITERT
            neu.stopp_auftrag = False

    if neu.stopp == GESCHEITERT and STOPP_FEHLGESCHLAGEN not in neu.gemeldet:
        text = (
            f"Das Auto lädt nach {MAX_STOPP_VERSUCHE} Stopp-Versuchen laut Status weiter "
            f"({status.ladestand:g} %). Bitte am Auto prüfen."
        )
        if veraltet:
            text += f" Achtung: Der Status ist {alter.total_seconds() // 60:.0f} Minuten alt."
        aktionen.append(Melden(STOPP_FEHLGESCHLAGEN, "Ladestopp fehlgeschlagen", text))

    # Wird das Limit in der nächsten Stunde erreicht, das einzige Wecken bis dahin aufheben.
    lohnt_warten = bis_limit is not None and timedelta(0) < bis_limit < WECKPAUSE and neu.stopp == OFFEN
    if darf_wecken and not lohnt_warten:
        neu.letztes_wecken = jetzt
        aktionen.append(Wecken())

    return neu, aktionen


def _minuten(zeit: datetime) -> int:
    return zeit.hour * 60 + zeit.minute


def _halte_stopp(z: Zustand, status: Fahrzeugstatus, jetzt: datetime) -> list:
    """Schiebt die Ladezeit im Auto weg, bevor es von selbst weiterlädt."""
    if status.ladezeit is None or z.ladezeit_fremd:
        return []
    if z.ladezeit_neu is not None and status.ladezeit == z.ladezeit_neu:
        z.ladezeit, z.ladezeit_neu, z.ladezeit_versuche = z.ladezeit_neu, None, 0
    elif z.ladezeit is None:
        z.ladezeit = status.ladezeit
    elif status.ladezeit != z.ladezeit:
        # Jemand hat am Auto oder in der Opel-App eine eigene Zeit eingestellt: nicht einmischen.
        z.ladezeit = z.ladezeit_neu = None
        z.ladezeit_fremd = True
        return []
    faellig = timedelta(minutes=(z.ladezeit - _minuten(jetzt)) % TAG) <= VORLAUF
    if not faellig or z.ladezeit_versuche >= MAX_STOPP_VERSUCHE:
        return []
    auf = jetzt - ZURUECK
    z.ladezeit_neu = _minuten(auf)
    z.ladezeit_versuche += 1
    return [Verschieben(auf)]


def _von_selbst_gestartet(z: Zustand, jetzt: datetime) -> bool:
    """Hat das Auto zur programmierten Zeit begonnen? Sonst war es ein Neustart von Hand, und der bleibt."""
    return any(zeit is not None and timedelta(minutes=(_minuten(jetzt) - zeit) % TAG) <= SELBSTSTART_FENSTER
               for zeit in (z.ladezeit, z.ladezeit_neu))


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


def _dauer_bis(z: Zustand, status: Fahrzeugstatus, limit: int, jetzt: datetime) -> timedelta | None:
    """Geschätzte Restzeit bis zum Limit, 0 oder negativ: vermutlich erreicht. None: unbekannt."""
    if z.minuten_pro_prozent is None or status.stand is None:
        return None
    return status.stand + timedelta(minutes=z.minuten_pro_prozent * (limit - status.ladestand)) - jetzt


def prognose(z: Zustand, limit: int) -> datetime | None:
    """Voraussichtlicher Zeitpunkt, zu dem das Limit erreicht ist. None: noch zu wenig Daten."""
    if gemessen := _gemessene_prognose(z, limit):
        return gemessen
    if z.minuten_pro_prozent is None or z.stand is None or z.ladestand >= limit:
        return None
    return z.stand + timedelta(minutes=z.minuten_pro_prozent * (limit - z.ladestand))


def _gemessene_prognose(z: Zustand, limit: int) -> datetime | None:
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


# --- Späteres Laden --------------------------------------------------------


def _merke_tempo(z: Zustand, status: Fahrzeugstatus) -> None:
    """Minuten je Prozent aus der Angabe des Autos und der eigenen Messung, die langsamere zählt."""
    if not status.laedt or status.ladestand >= 100:
        return
    werte = []
    # Gleich nach dem Start nannte das echte Auto 10,5 statt 3 Stunden. Ein bekanntes Tempo ist besser.
    anlauf = z.ladebeginn is not None and status.stand is not None and status.stand - z.ladebeginn < ANLAUF
    if status.restdauer and not (anlauf and z.minuten_pro_prozent):
        werte.append(status.restdauer.total_seconds() / 60 / (100 - status.ladestand))
    if ende := _gemessene_prognose(z, 100):
        dauer = ende - datetime.fromisoformat(z.messpunkte[-1][0])
        werte.append(dauer.total_seconds() / 60 / (100 - z.messpunkte[-1][1]))
    if werte:
        z.minuten_pro_prozent = max(werte)


def _startzeit(z: Zustand, ladestand: float, limit: int) -> datetime:
    dauer = timedelta(minutes=z.minuten_pro_prozent * (limit - ladestand))
    return (z.bis - dauer * RESERVE_FAKTOR - RESERVE).replace(second=0, microsecond=0)


def _plane_start(z: Zustand, status: Fahrzeugstatus, limit: int, jetzt: datetime) -> list:
    """Lässt das Auto warten, wenn bis zur Zielzeit genug Luft ist. Im Zweifel wird sofort geladen."""
    if z.stopp != OFFEN or z.versuche > 0 or z.stopp_auftrag:
        return []
    if z.warten == GESENDET:
        return _pruefe_warten(z, status, jetzt)
    if z.warten == WARTET:
        if status.laedt:  # geplant oder von Hand gestartet
            z.warten, z.start_um = VORBEI, None
            return []
        selbst_gestartet = z.letzter_start is not None and z.letzter_start >= z.start_um
        if not selbst_gestartet and jetzt < z.start_um + STARTFRIST:
            return []  # Das Auto soll zur programmierten Zeit von allein beginnen.
        return _starte(z, status, jetzt)
    wegen_stopp = z.weiterladen or (z.ladezeit is not None and status.ladezeit == z.ladezeit)
    if z.bis is None and z.warten == KEINE and wegen_stopp \
            and status.ladezustand == "Stopped" and z.gleiche_abrufe >= 2 and status.ladestand < limit:
        return _starte(z, status, jetzt)  # Das Auto wartet nur noch wegen unseres letzten Stopps.
    if z.warten == VORBEI or z.bis is None or jetzt >= z.bis or status.ladestand >= limit:
        return []

    # Erst planen, wenn der Zustand zweimal gleich war: Kurz nach dem Anstecken schwankt er noch.
    if status.ladezustand not in (LAEDT, "Stopped") or z.gleiche_abrufe < 2:
        return []
    if z.minuten_pro_prozent is None:
        # Ohne Tempo keine Startzeit. Wartet das Auto schon, muss es zum Messen kurz laden.
        return [] if status.laedt else _starte(z, status, jetzt)
    start = _startzeit(z, status.ladestand, limit)
    if start - jetzt < MIN_WARTEN:
        if status.laedt:
            z.warten = VORBEI
            return []
        z.warten, z.start_um = WARTET, jetzt
        return _starte(z, status, jetzt)
    z.warten, z.start_um = GESENDET, start
    z.letztes_warten, z.warte_versuche = jetzt, 1
    return [Pausieren(start)]


def _pruefe_warten(z: Zustand, status: Fahrzeugstatus, jetzt: datetime) -> list:
    if not status.laedt:
        z.warten, z.ladezeit = WARTET, _minuten(z.start_um.astimezone(jetzt.tzinfo))
        if SPAETER_LADEN in z.gemeldet:
            return []
        return [Melden(SPAETER_LADEN, "Auto lädt später",
                       f"Das Laden beginnt um {z.start_um.astimezone(jetzt.tzinfo):%H:%M} Uhr, damit "
                       f"{z.ziel} % bis {z.bis.astimezone(jetzt.tzinfo):%H:%M} Uhr erreicht sind.")]
    if timedelta(0) <= jetzt - z.letztes_warten < PRUEFPAUSE:
        return []
    if z.warte_versuche < MAX_STOPP_VERSUCHE and z.start_um - jetzt >= PRUEFPAUSE:
        z.warte_versuche += 1
        z.letztes_warten = jetzt
        return [Pausieren(z.start_um)]
    z.warten, z.start_um = VORBEI, None
    return [Melden(WARTEN_FEHLGESCHLAGEN, "Auto lädt schon jetzt",
                   "Das spätere Laden ließ sich nicht einstellen. Am Limit wird trotzdem gestoppt.")]


def _starte(z: Zustand, status: Fahrzeugstatus, jetzt: datetime) -> list:
    if z.letzter_start is not None and timedelta(0) <= jetzt - z.letzter_start < PRUEFPAUSE:
        return []
    if z.start_versuche < MAX_START_VERSUCHE:
        z.start_versuche += 1
        z.letzter_start = jetzt
        return [Starten(z.start_versuche)]
    if START_FEHLGESCHLAGEN in z.gemeldet:
        return []
    return [Melden(START_FEHLGESCHLAGEN, "Laden hat nicht begonnen",
                   f"Das Auto lädt nach {MAX_START_VERSUCHE} Startversuchen laut Status nicht "
                   f"({status.ladestand:g} %). Bitte am Auto prüfen.")]


# --- Aufträge aus der App --------------------------------------------------


class Abgelehnt(Exception):
    """Der Auftrag ist gerade nicht möglich. Der Text ist für die App bestimmt."""


def stopp_von_hand(alt: Zustand, jetzt: datetime):
    """'Jetzt stoppen': gilt als erster Versuch und wird beim nächsten Abruf geprüft."""
    if alt.ladezustand is not None and not alt.eingesteckt:
        raise Abgelehnt("Das Auto ist nicht angesteckt.")
    if alt.warten == WARTET:
        raise Abgelehnt("Das Auto lädt gerade nicht. Soll es gar nicht laden, stecke es bitte ab.")
    if alt.stopp_auftrag:
        raise Abgelehnt("Der Stopp ist schon gesendet und wird beim nächsten Abruf geprüft.")
    neu = deepcopy(alt)
    neu.stopp = OFFEN
    neu.stopp_auftrag = True
    neu.warten, neu.start_um = VORBEI, None
    neu.versuche = 1
    neu.ladezeit = neu.ladezeit_neu = None
    neu.ladezeit_versuche, neu.ladezeit_fremd, neu.weiterladen = 0, False, False
    neu.letzter_stopp = jetzt
    neu.gemeldet = [a for a in neu.gemeldet if a not in (STOPP_BESTAETIGT, STOPP_FEHLGESCHLAGEN)]
    return neu, [Stoppen(1)]


def frage_ab(alt: Zustand, jetzt: datetime):
    """'Jetzt abfragen': weckt das Auto auf, damit es frische Werte meldet."""
    if alt.letzte_abfrage is not None and timedelta(0) <= jetzt - alt.letzte_abfrage < ABFRAGEPAUSE:
        minuten = -((jetzt - alt.letzte_abfrage - ABFRAGEPAUSE) // timedelta(minutes=1))
        raise Abgelehnt(f"Gerade erst abgefragt. Wieder möglich in {minuten} Min.")
    neu = deepcopy(alt)
    neu.letzte_abfrage = neu.letztes_wecken = jetzt
    return neu, [Wecken()]


def setze_ziel(alt: Zustand, ziel: int | None, bis: datetime | None, jetzt: datetime | None = None,
               tageslimit: int = 100, klima: bool = False):
    """Vorgabe für diesen oder den nächsten Ladevorgang. ziel=None löscht sie.

    Mit Uhrzeit wird beim nächsten Abruf neu geplant. Ohne Uhrzeit lädt ein wartendes Auto sofort.
    """
    neu = deepcopy(alt)
    neu.ziel, neu.bis, neu.klima_zum_ziel = ziel, bis, klima and bis is not None
    neu.gemeldet = [a for a in neu.gemeldet if a != ZIEL_GEFAEHRDET]
    if ziel is not None:
        neu.weiterladen = alt.weiterladen or (not alt.ladezeit_fremd and (alt.stopp == BESTAETIGT or alt.versuche > 0))
        neu.stopp_auftrag = False
        if neu.stopp != OFFEN:  # Eine neue Vorgabe soll nach eigenem Neustart wieder greifen.
            neu.stopp = OFFEN
            neu.versuche = 0
            neu.gemeldet = [a for a in neu.gemeldet if a not in (STOPP_BESTAETIGT, STOPP_FEHLGESCHLAGEN)]
    neu.plane_neu()
    if bis is None and alt.warten in (GESENDET, WARTET) and (alt.ladestand or 0) < neu.limit(tageslimit):
        neu.warten, neu.start_um = WARTET, jetzt
        neu.start_versuche, neu.letzter_start = 1, jetzt
        return neu, [Starten(1)]
    if bis is None and neu.weiterladen and alt.eingesteckt and alt.ladezustand == "Stopped" \
            and (alt.ladestand or 0) < neu.limit(tageslimit):
        if alt.letzter_start is not None and timedelta(0) <= jetzt - alt.letzter_start < PRUEFPAUSE:
            neu.start_versuche, neu.letzter_start = alt.start_versuche, alt.letzter_start
            return neu, []  # Der letzte Start wird noch geprüft.
        neu.start_versuche, neu.letzter_start = 1, jetzt
        return neu, [Starten(1)]
    return neu, []


def merke_meldung(z: Zustand, meldung: Melden, jetzt: datetime, gesendet: bool) -> None:
    """Verlauf für die App. Ein Eintrag je Meldung, auch wenn ntfy mehrere Anläufe braucht."""
    offen = next((e for e in z.verlauf if e["art"] == meldung.art and not e["gesendet"]), None)
    if offen:
        z.verlauf.remove(offen)
    z.verlauf.append({"zeit": jetzt.isoformat(), "art": meldung.art, "titel": meldung.titel,
                      "text": meldung.text, "gesendet": gesendet})
    del z.verlauf[:-MAX_VERLAUF]
