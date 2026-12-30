"""Verbindet Logik, Netzwerk und App. Nur der Hauptthread ändert den Zustand."""

import logging
import queue
import threading
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta

from . import klima, netz
from .einstellungen import AppEinstellungen
from .fahrtenbuch import Fahrtenbuch
from .logik import (WARTET, Abgelehnt, FeldFehler, Melden, Pausieren, Starten, Stoppen,
                    Verschieben, Wecken, Zustand, frage_ab, lese_status, merke_meldung, nach_fehler, nach_status,
                    prognose, setze_ziel, stopp_von_hand)
from .umfeld import TUEREN, Umfeld, lese_umfeld

LOG = logging.getLogger(__name__)
ANTWORTZEIT_S = 40  # so lange braucht das Auto nach dem Aufwecken für frische Werte
KONTROLLE_S = 45  # so lange nach einem Befehl wird nachgesehen, ob er gewirkt hat
FAHRT_S = 120  # Abstand der Abrufe während einer Fahrt, wie der Standard von PSA Car Controller
KLIMA_PAUSE_S = 60  # Abstand zwischen zwei Startversuchen nach Plan
MAX_KLIMA_VERSUCHE = 5
TAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def zyklus(auto, ntfy, zustand: Zustand, konfig, jetzt: datetime, speichern, mitlesen=lambda daten: None) -> Zustand:
    """Ein Abruf mit allen Folgen. Liefert den neuen Zustand. 'mitlesen' bekommt die ganze Antwort."""
    try:
        daten = auto.status()
        mitlesen(daten)
        status = lese_status(daten)
    except (netz.NetzFehler, FeldFehler) as fehler:
        LOG.warning("Abruf fehlgeschlagen: %s", fehler)
        zustand, aktionen = nach_fehler(zustand, str(fehler))
    else:
        tageslimit = konfig.limit(jetzt)
        LOG.info("Ladestand %g %%, Zustand %s, Limit %d %%",
                 status.ladestand, status.ladezustand, zustand.limit(tageslimit))
        if status.laedt and status.stand is None:
            LOG.warning("Felder 'updated_at' und 'created_at' fehlen: Alter des Ladestands "
                        "unbekannt, das Auto wird nicht aufgeweckt.")
        zustand, aktionen = nach_status(zustand, status, tageslimit, jetzt)

    zustand.letzter_abruf = jetzt
    fuehre_aus(auto, ntfy, zustand, aktionen, jetzt, speichern)
    return zustand


def fuehre_aus(auto, ntfy, zustand: Zustand, aktionen, jetzt: datetime, speichern) -> list[str]:
    """Sendet Befehle und Meldungen. Liefert die Fehlertexte."""
    # Vor dem Senden speichern: Auch nach einem Absturz bleiben es höchstens 3 Versuche.
    speichern(zustand)
    fehlertexte = []
    for aktion in aktionen:
        try:
            match aktion:
                case Stoppen(versuch):
                    LOG.info("Sende Stopp (Versuch %d).", versuch)
                    auto.stoppe()
                case Pausieren(start):
                    LOG.info("Auto soll warten und ab %s laden.", start.astimezone(jetzt.tzinfo).strftime("%H:%M"))
                    auto.lade_ab(start)
                case Verschieben(auf):
                    LOG.info("Halte den Stopp: Ladezeit im Auto auf %s verschoben.",
                             auf.astimezone(jetzt.tzinfo).strftime("%H:%M"))
                    auto.lade_ab(auf)
                case Starten(versuch):
                    LOG.info("Starte das Laden (Versuch %d).", versuch)
                    auto.starte()
                case Wecken():
                    LOG.info("Wecke das Auto auf, damit es frische Werte meldet.")
                    auto.wecke()
                case Melden():
                    # Erst nach Erfolg merken, sonst ginge die Meldung bei einem Fehler verloren.
                    merke_meldung(zustand, aktion, jetzt, gesendet=False)
                    ntfy.sende(aktion.titel, aktion.text)
                    merke_meldung(zustand, aktion, jetzt, gesendet=True)
                    zustand.gemeldet.append(aktion.art)
                    LOG.info("Meldung erledigt: %s", aktion.titel)
        except netz.NetzFehler as fehler:
            LOG.warning("%s", fehler)
            fehlertexte.append(str(fehler))
    if any(isinstance(a, Melden) for a in aktionen):
        speichern(zustand)
    return fehlertexte


def wartezeit(letzter_abruf: datetime | None, jetzt: datetime, intervall_s: float) -> float:
    """Restzeit bis zum nächsten erlaubten Abruf, auch über einen Neustart hinweg."""
    if letzter_abruf is None:
        return 0
    return min(max(intervall_s - (jetzt - letzter_abruf).total_seconds(), 0), intervall_s)


def naechster_zeitpunkt(stunde: int, minute: int, jetzt: datetime) -> datetime:
    """Heute um diese Uhrzeit oder, wenn sie vorbei ist, morgen (Ortszeit des PCs)."""
    ziel = datetime(jetzt.year, jetzt.month, jetzt.day, stunde, minute)
    if ziel.astimezone() <= jetzt:
        ziel += timedelta(days=1)
    return ziel.astimezone()


@dataclass
class Auftrag:
    """Ein Auftrag aus der App. Der Webserver wartet auf 'fertig'."""

    art: str  # "stopp", "ziel", "limits", "abfrage", "einstellungen", "klima" oder ein Name aus BEFEHLE
    daten: dict = field(default_factory=dict)
    fertig: threading.Event = field(default_factory=threading.Event)
    fehler: str | None = None
    code: str | None = None  # "trotzdem": Die App darf nachfragen, ob der Befehl trotzdem gesendet werden soll


BEFEHLE = {"licht": "blinke", "hupe": "hupe", "verriegeln": "verriegele", "entriegeln": "entriegele"}
SCHLOSS = {"verriegeln", "entriegeln"}  # Danach wird bald nachgesehen, ob das Auto zu oder offen ist.


class Steuerung:
    def __init__(self, auto, ntfy, zustand, konfig, speichern, speichere_limits,
                 uhr=lambda: datetime.now().astimezone(), modus=None, buch=None,
                 einstellungen=AppEinstellungen(), speichere_einstellungen=lambda e: None):
        self.auto, self.ntfy, self.zustand, self.konfig = auto, ntfy, zustand, konfig
        self.speichern, self.speichere_limits = speichern, speichere_limits
        self.uhr = uhr
        self.modus = modus  # None, "dry-run" oder "demo"
        self.buch = buch or Fahrtenbuch()
        self.einstellungen, self.speichere_einstellungen = einstellungen, speichere_einstellungen
        self.umfeld: Umfeld | None = None
        self._programme_gefragt = None  # wann das Auto nach seinen Klima-Zeiten gefragt wurde
        self._klima_versuche, self._klima_pause_bis = 0, None
        self._auftraege = queue.Queue()
        self._abfrage_offen = False
        self._ansicht = None
        self._aktualisiere_ansicht()

    # --- Hauptthread ---

    def _hole_auftrag(self, hoechstens_s: float) -> Auftrag | None:
        try:
            # In kurzen Scheiben warten, damit Strg+C auch unter Windows sofort wirkt.
            return self._auftraege.get(timeout=min(hoechstens_s, 1))
        except queue.Empty:
            return None

    def laufe(self, monoton=time.monotonic, hole=None) -> None:
        """Endlosschleife: Status im festen Abstand abrufen, dazwischen Aufträge ausführen."""
        hole = hole or self._hole_auftrag
        naechster = monoton() + wartezeit(self.zustand.letzter_abruf, self.uhr(), self.konfig.intervall_s)
        while True:
            rest = naechster - monoton()
            klima_rest = self._bis_klima()
            if rest <= 0:
                self._abfrage_offen = False
                befehl = self._letzter_befehl()
                try:
                    self.zustand = zyklus(self.auto, self.ntfy, self.zustand, self.konfig,
                                          self.uhr(), self.speichern, self._lies_mit)
                    self._pruefe_klima()
                    self._aktualisiere_ansicht()
                except Exception:  # Das Programm soll auch unerwartete Fehler überleben.
                    LOG.exception("Unerwarteter Fehler, nächster Versuch beim nächsten Abruf.")
                naechster = monoton() + self._abstand()
                if self._letzter_befehl() != befehl:
                    naechster = min(naechster, monoton() + KONTROLLE_S)
            elif klima_rest <= 0:
                befehl = self._letzter_befehl()
                self._klimatisiere_nach_plan()
                if self._letzter_befehl() != befehl:
                    naechster = min(naechster, monoton() + KONTROLLE_S)
            elif auftrag := hole(min(rest, klima_rest)):
                befehl = self._letzter_befehl()
                self.bearbeite(auftrag)
                if self._letzter_befehl() != befehl or (auftrag.art in SCHLOSS and not auftrag.fehler):
                    naechster = min(naechster, monoton() + KONTROLLE_S)
                if auftrag.art == "abfrage" and self._abfrage_offen:
                    naechster = min(naechster, monoton() + min(ANTWORTZEIT_S, self.konfig.intervall_s))

    def _letzter_befehl(self):
        z = self.zustand
        return z.letzter_stopp, z.letztes_warten, z.letzter_start, z.klima_befehl

    def _abstand(self) -> float:
        """Zeit bis zum nächsten Abruf. Kürzer während einer Fahrt und solange ein Klimabefehl geprüft wird."""
        try:
            eilig = self.buch.unterwegs or (self.zustand.klima_an and self.zustand.klima_befehl)
        except Exception:
            LOG.exception("Das Fahrtenbuch ist nicht lesbar.")
            eilig = False
        return min(FAHRT_S, self.konfig.intervall_s) if eilig else self.konfig.intervall_s

    def _lies_mit(self, daten) -> None:
        """Fahrtenbuch und Anzeige. Ein Fehler hier darf den Ladestopp nie aufhalten."""
        try:
            self.umfeld = lese_umfeld(daten)
            self.buch.nimm_auf(self.umfeld, self.uhr())
        except Exception:
            LOG.exception("Das Fahrtenbuch konnte diesen Abruf nicht aufzeichnen.")

    def _faehrt_gerade(self, jetzt: datetime) -> bool:
        """Eine alte Meldung "fährt" zählt nicht, sonst wären die Befehle nach dem Parken gesperrt."""
        u = self.umfeld
        if u is None or not u.faehrt:
            return False
        zeiten = [z for z in (u.km_zeit, u.ort_zeit, u.level_zeit) if z is not None]
        return not zeiten or jetzt - max(zeiten) < timedelta(minutes=10)

    # --- Klimatisieren ---

    def _pruefe_klima(self) -> None:
        if self.umfeld is not None and self.zustand.fehler is None:
            aktionen = klima.pruefe(self.zustand, self.umfeld, self.uhr())
            fuehre_aus(self.auto, self.ntfy, self.zustand, aktionen, self.uhr(), self.speichern)

    def _bis_klima(self) -> float:
        """Sekunden bis zum nächsten Klimatisieren nach Plan."""
        jetzt = self.uhr()
        termin = klima.naechster_start(self.zustand, self.einstellungen, jetzt)
        if termin is None:
            return float("inf")
        start = max(termin[0], self._klima_pause_bis or termin[0])
        return (start - jetzt).total_seconds()

    def _klimatisiere_nach_plan(self) -> None:
        jetzt = self.uhr()
        termin = klima.naechster_start(self.zustand, self.einstellungen, jetzt)
        if termin is None:
            return
        _, abfahrt = termin
        fertig, fehler = True, None
        if self._faehrt_gerade(jetzt):
            LOG.info("Das Auto fährt schon, es wird nicht klimatisiert.")
        else:
            try:
                LOG.info("Klimatisiere für die Abfahrt um %s.", abfahrt.strftime("%H:%M"))
                self._sende_klima(True, False, jetzt)
            except netz.NetzFehler as grund:
                LOG.warning("%s", grund)
                self._klima_versuche += 1
                fertig, fehler = self._klima_versuche >= MAX_KLIMA_VERSUCHE, str(grund)
            except Exception:
                LOG.exception("Unerwarteter Fehler beim Klimatisieren.")
                fehler = "Unerwarteter Fehler, siehe Log auf dem PC."
        if fertig:
            self.zustand.klima_fuer = abfahrt
            self._klima_versuche, self._klima_pause_bis = 0, None
            aktionen = [klima.melde_fehler(fehler)] if fehler else []
            fuehre_aus(self.auto, self.ntfy, self.zustand, aktionen, jetzt, self.speichern)
        else:
            self._klima_pause_bis = jetzt + timedelta(seconds=KLIMA_PAUSE_S)
        self._aktualisiere_ansicht()

    def _sende_klima(self, an: bool, trotzdem: bool, jetzt: datetime) -> None:
        self.auto.klima(an, trotzdem)
        self.zustand.klima_an, self.zustand.klima_befehl = an, jetzt
        self._programme_gefragt = None
        self.speichern(self.zustand)

    def _klima_von_hand(self, auftrag: Auftrag, jetzt: datetime) -> None:
        try:
            self._sende_klima(auftrag.daten["an"], auftrag.daten.get("trotzdem", False), jetzt)
        except netz.ProgrammeUnbekannt:
            gefragt = self._programme_gefragt
            if gefragt is not None and jetzt - gefragt >= timedelta(seconds=KLIMA_PAUSE_S):
                auftrag.code = "trotzdem"
                auftrag.fehler = "Das Auto hat seine gespeicherten Klima-Zeiten nicht gemeldet."
            else:
                self._programme_gefragt = gefragt or jetzt
                auftrag.fehler = ("Das Auto wird gerade nach seinen gespeicherten Klima-Zeiten gefragt, damit sie "
                                  "erhalten bleiben. Tippe in einer Minute noch einmal.")

    def bearbeite(self, auftrag: Auftrag) -> None:
        try:
            jetzt = self.uhr()
            if auftrag.art == "limits":
                self.konfig = replace(self.konfig, limits=tuple(auftrag.daten["limits"]))
                self.speichere_limits(list(self.konfig.limits))
            elif auftrag.art == "einstellungen":
                self.einstellungen = auftrag.daten["einstellungen"]
                self._klima_versuche, self._klima_pause_bis = 0, None
                self.speichere_einstellungen(self.einstellungen)
            elif auftrag.art == "klima" or auftrag.art in BEFEHLE:
                if self._faehrt_gerade(jetzt):
                    raise Abgelehnt("Das Auto fährt gerade.")
                if auftrag.art == "klima":
                    self._klima_von_hand(auftrag, jetzt)
                else:
                    LOG.info("Sende Befehl: %s.", auftrag.art)
                    getattr(self.auto, BEFEHLE[auftrag.art])()
            else:
                if auftrag.art == "abfrage":
                    self.zustand, aktionen = frage_ab(self.zustand, jetzt)
                    self._abfrage_offen = True
                elif auftrag.art == "stopp":
                    self.zustand, aktionen = stopp_von_hand(self.zustand, jetzt)
                else:
                    uhrzeit = auftrag.daten.get("bis")
                    bis = naechster_zeitpunkt(*uhrzeit, jetzt) if uhrzeit else None
                    self.zustand, aktionen = setze_ziel(self.zustand, auftrag.daten["ziel"], bis, jetzt,
                                                        self.konfig.limit(jetzt), auftrag.daten.get("klima", False))
                fehler = fuehre_aus(self.auto, self.ntfy, self.zustand, aktionen, jetzt, self.speichern)
                if fehler and auftrag.art == "abfrage":
                    auftrag.fehler = fehler[0] + " Der letzte bekannte Stand wird trotzdem gleich gelesen."
                elif fehler:
                    auftrag.fehler = fehler[0] + " Beim nächsten Abruf wird es noch einmal versucht."
            self._aktualisiere_ansicht()
        except (Abgelehnt, netz.NetzFehler) as grund:
            auftrag.fehler = str(grund)
        except Exception:
            LOG.exception("Unerwarteter Fehler bei einem Auftrag aus der App.")
            auftrag.fehler = "Unerwarteter Fehler, siehe Log auf dem PC."
        finally:
            auftrag.fertig.set()

    def _aktualisiere_ansicht(self) -> None:
        # Tauscht das ganze Paar auf einmal aus. Der Webserver liest nur dieses.
        z = self.zustand
        self._ansicht = (replace(z, verlauf=list(z.verlauf), messpunkte=list(z.messpunkte)), self.konfig,
                         self.umfeld, self.einstellungen)

    # --- Threads des Webservers ---

    def beauftrage(self, auftrag: Auftrag, warte_s: float = 10) -> bool:
        """Reiht den Auftrag ein. True, wenn er innerhalb der Wartezeit ausgeführt wurde."""
        self._auftraege.put(auftrag)
        return auftrag.fertig.wait(warte_s)

    def ansicht(self) -> dict:
        """Daten für App und Widget. Löst nie einen Abruf aus und enthält weder FIN noch Topic."""
        z, konfig, umfeld, einstellungen = self._ansicht
        jetzt = self.uhr()
        limit = z.limit(konfig.limit(jetzt))

        def minuten(zeit):
            return None if zeit is None else max(0, int((jetzt - zeit).total_seconds() // 60))

        def zeitpunkt(zeit):
            if zeit is None:
                return None
            zeit = zeit.astimezone(jetzt.tzinfo)
            tage = (zeit.date() - jetzt.date()).days
            vorn = {0: "", 1: "morgen ", -1: "gestern "}.get(tage, f"{TAGE[zeit.weekday()]} ")
            return f"{vorn}{zeit:%H:%M}"

        return self._auto_ansicht(z, umfeld, einstellungen, jetzt, zeitpunkt) | {
            "modus": self.modus,
            "ladestand": z.ladestand,
            "ladezustand": z.ladezustand,
            "eingesteckt": z.eingesteckt,
            "alter_min": minuten(z.stand),
            "abruf_vor_min": minuten(z.letzter_abruf),
            "abrufabstand_min": round(konfig.intervall_s / 60),
            "abfrage_laeuft": self._abfrage_offen,
            "fehler": z.fehler,
            "limit": limit,
            "tageslimit": konfig.limit(jetzt),
            "ziel": z.ziel,
            "bis": zeitpunkt(z.bis),
            "klima_zum_ziel": z.klima_zum_ziel,
            "fertig": zeitpunkt(prognose(z, limit)) if z.ladezustand == "InProgress" else None,
            "laedt_ab": zeitpunkt(z.start_um) if z.warten == WARTET and z.start_um > jetzt else None,
            "stopp": z.stopp,
            "stopp_wird_geprueft": z.versuche > 0 and z.stopp == "offen",
            "limits": list(konfig.limits),
            "wochentag": jetzt.weekday(),
            "verlauf": [{"zeit": zeitpunkt(datetime.fromisoformat(e["zeit"])), "titel": e["titel"],
                         "text": e["text"], "gesendet": e["gesendet"]} for e in reversed(z.verlauf)],
        }

    def _auto_ansicht(self, z: Zustand, u: Umfeld | None, e: AppEinstellungen, jetzt: datetime, zeitpunkt) -> dict:
        """Alles über das Auto selbst. Ein Fehler im Fahrtenbuch lässt nur dessen Teil weg."""
        try:
            standort, fahrt = self.buch.standort(), self.buch.laufende_fahrt(e.akku_kwh)
        except Exception:
            LOG.exception("Das Fahrtenbuch ist nicht lesbar.")
            standort = fahrt = None
        termin = klima.naechster_start(z, e, jetzt)
        u = u or Umfeld()
        return {
            "auto": {
                "km": u.km, "reichweite": u.reichweite, "temperatur": u.temperatur, "verriegelt": u.verriegelt,
                "offen": None if u.offen is None else [{"teil": o, "name": TUEREN[o]} for o in u.offen],
                "faehrt": bool(u.faehrt), "standort": standort, "fahrt": fahrt,
            },
            "klima": {
                "zustand": klima.laeuft(z, u, jetzt), "grund": klima.grund(u),
                "start": termin and zeitpunkt(termin[0]), "abfahrt": termin and zeitpunkt(termin[1]),
            },
            "einstellungen": asdict(e),
        }
