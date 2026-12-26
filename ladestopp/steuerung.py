"""Verbindet Logik, Netzwerk und App. Nur der Hauptthread ändert den Zustand."""

import logging
import queue
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from . import netz
from .logik import (WARTET, Abgelehnt, FeldFehler, Melden, Pausieren, Starten, Stoppen,
                    Verschieben, Wecken, Zustand, frage_ab, lese_status, merke_meldung, nach_fehler, nach_status, prognose, setze_ziel, stopp_von_hand)

LOG = logging.getLogger(__name__)
ANTWORTZEIT_S = 40  # so lange braucht das Auto nach dem Aufwecken für frische Werte
KONTROLLE_S = 45  # so lange nach einem Befehl wird nachgesehen, ob er gewirkt hat
TAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def zyklus(auto, ntfy, zustand: Zustand, konfig, jetzt: datetime, speichern) -> Zustand:
    """Ein Abruf mit allen Folgen. Liefert den neuen Zustand."""
    try:
        status = lese_status(auto.status())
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

    art: str  # "stopp", "ziel", "limits" oder "abfrage"
    daten: dict = field(default_factory=dict)
    fertig: threading.Event = field(default_factory=threading.Event)
    fehler: str | None = None


class Steuerung:
    def __init__(self, auto, ntfy, zustand, konfig, speichern, speichere_limits,
                 uhr=lambda: datetime.now().astimezone(), modus=None):
        self.auto, self.ntfy, self.zustand, self.konfig = auto, ntfy, zustand, konfig
        self.speichern, self.speichere_limits = speichern, speichere_limits
        self.uhr = uhr
        self.modus = modus  # None, "dry-run" oder "demo"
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
            if rest <= 0:
                self._abfrage_offen = False
                befehl = self._letzter_befehl()
                try:
                    self.zustand = zyklus(self.auto, self.ntfy, self.zustand, self.konfig,
                                          self.uhr(), self.speichern)
                    self._aktualisiere_ansicht()
                except Exception:  # Das Programm soll auch unerwartete Fehler überleben.
                    LOG.exception("Unerwarteter Fehler, nächster Versuch beim nächsten Abruf.")
                naechster = monoton() + self.konfig.intervall_s
                if self._letzter_befehl() != befehl:
                    naechster = min(naechster, monoton() + KONTROLLE_S)
            elif auftrag := hole(rest):
                befehl = self._letzter_befehl()
                self.bearbeite(auftrag)
                if self._letzter_befehl() != befehl:
                    naechster = min(naechster, monoton() + KONTROLLE_S)
                if auftrag.art == "abfrage" and self._abfrage_offen:
                    naechster = min(naechster, monoton() + min(ANTWORTZEIT_S, self.konfig.intervall_s))

    def _letzter_befehl(self):
        return self.zustand.letzter_stopp, self.zustand.letztes_warten, self.zustand.letzter_start

    def bearbeite(self, auftrag: Auftrag) -> None:
        try:
            jetzt = self.uhr()
            if auftrag.art == "limits":
                self.konfig = replace(self.konfig, limits=tuple(auftrag.daten["limits"]))
                self.speichere_limits(list(self.konfig.limits))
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
                                                        self.konfig.limit(jetzt))
                fehler = fuehre_aus(self.auto, self.ntfy, self.zustand, aktionen, jetzt, self.speichern)
                if fehler and auftrag.art == "abfrage":
                    auftrag.fehler = fehler[0] + " Der letzte bekannte Stand wird trotzdem gleich gelesen."
                elif fehler:
                    auftrag.fehler = fehler[0] + " Beim nächsten Abruf wird es noch einmal versucht."
            self._aktualisiere_ansicht()
        except Abgelehnt as grund:
            auftrag.fehler = str(grund)
        except Exception:
            LOG.exception("Unerwarteter Fehler bei einem Auftrag aus der App.")
            auftrag.fehler = "Unerwarteter Fehler, siehe Log auf dem PC."
        finally:
            auftrag.fertig.set()

    def _aktualisiere_ansicht(self) -> None:
        # Tauscht das ganze Paar auf einmal aus. Der Webserver liest nur dieses.
        z = self.zustand
        self._ansicht = (replace(z, verlauf=list(z.verlauf), messpunkte=list(z.messpunkte)), self.konfig)

    # --- Threads des Webservers ---

    def beauftrage(self, auftrag: Auftrag, warte_s: float = 10) -> bool:
        """Reiht den Auftrag ein. True, wenn er innerhalb der Wartezeit ausgeführt wurde."""
        self._auftraege.put(auftrag)
        return auftrag.fertig.wait(warte_s)

    def ansicht(self) -> dict:
        """Daten für App und Widget. Löst nie einen Abruf aus und enthält weder FIN noch Topic."""
        z, konfig = self._ansicht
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

        return {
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
            "fertig": zeitpunkt(prognose(z, limit)) if z.ladezustand == "InProgress" else None,
            "laedt_ab": zeitpunkt(z.start_um) if z.warten == WARTET and z.start_um > jetzt else None,
            "stopp": z.stopp,
            "stopp_wird_geprueft": z.versuche > 0 and z.stopp == "offen",
            "limits": list(konfig.limits),
            "wochentag": jetzt.weekday(),
            "verlauf": [{"zeit": zeitpunkt(datetime.fromisoformat(e["zeit"])), "titel": e["titel"],
                         "text": e["text"], "gesendet": e["gesendet"]} for e in reversed(z.verlauf)],
        }
