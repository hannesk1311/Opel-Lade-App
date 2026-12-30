"""Erfundenes Auto und erfundenes Fahrtenbuch für --demo. Die Orte liegen rund um Rüsselsheim."""

import logging
import math
import random
from datetime import datetime, timedelta

from .fahrtenbuch import Fahrtenbuch
from .umfeld import Umfeld

LOG = logging.getLogger(__name__)
AKKU_KWH = 46
ORTE = {
    "Zuhause": ("zuhause", 49.9895, 8.4146), "Arbeit": ("arbeit", 50.1052, 8.6621),
    "Supermarkt": ("sonst", 50.0012, 8.4389), "Oma": ("sonst", 49.8728, 8.6512), "Sport": ("sonst", 50.0247, 8.3611),
    None: ("", 50.0782, 8.2398),
}


def _km(a, b) -> float:
    (_, ba, la), (_, bb, lb) = ORTE[a], ORTE[b]
    return round(1.3 * math.hypot((bb - ba) * 111.2, (lb - la) * 71.5), 1)


def _zwischen(a, b, anteil: float) -> tuple[float, float]:
    (_, ba, la), (_, bb, lb) = ORTE[a], ORTE[b]
    bogen = math.sin(anteil * math.pi) * .18 + math.sin(anteil * 3 * math.pi) * .05
    return ba + (bb - ba) * anteil + (lb - la) * bogen * .6, la + (lb - la) * anteil - (bb - ba) * bogen * 1.6


class DemoAuto:
    """Lädt, stoppt auf Befehl, fährt danach zur Arbeit oder nach Hause und lädt dort weiter."""

    PROZENT_PRO_STUNDE = 16  # etwa 7,4 kW bei 46 kWh
    FAHRZEIT_S = 40 * 60

    def __init__(self, uhr, km: float = 18_204.0):
        self._uhr = uhr
        self._level, self._laden, self._seit = 62.0, "InProgress", uhr()
        self._gerechnet = uhr()
        self._ab = None
        self._km, self._von, self._nach = km, "Arbeit", "Zuhause"
        self._klima_seit = None
        self._zu = True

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
        elif self._laden == "Disconnected" and self._dauer(jetzt) > self.FAHRZEIT_S + 1200:
            self._km += _km(self._von, self._nach)
            self._wechsle("InProgress")
        elif self._laden != "Disconnected" and not self._ab and self._dauer(jetzt) > 2 * 3600:
            self._von, self._nach = self._nach, self._von
            self._wechsle("Disconnected")
            self._klima_seit, self._zu, self._abfahrt_level = None, True, self._level
        anteil = min(self._dauer(jetzt) / self.FAHRZEIT_S, 1) if self._laden == "Disconnected" else 1
        gefahren = _km(self._von, self._nach) * anteil if self._laden == "Disconnected" else 0
        if gefahren:
            self._level = self._abfahrt_level - gefahren * .17 / AKKU_KWH * 100
        if self._klima_seit and (jetzt - self._klima_seit).total_seconds() > 30 * 60:
            self._klima_seit = None
        breite, laenge = _zwischen(self._von, self._nach, anteil)
        rest = int((100 - self._level) / self.PROZENT_PRO_STUNDE * 60)
        return {
            "energy": [{"type": "Electric", "level": int(self._level), "updated_at": str(jetzt),
                        "autonomy": int(self._level * 2.9),
                        "charging": {"status": self._laden, "plugged": self._laden != "Disconnected",
                                     "charging_mode": "Slow", "remaining_time": f"PT{rest // 60}H{rest % 60}M"}}],
            "timed_odometer": {"mileage": round(self._km + gefahren, 1), "updated_at": str(jetzt)},
            "last_position": {"geometry": {"coordinates": [laenge, breite, 90]}, "properties": {"updated_at": str(jetzt)}},
            "environment": {"air": {"temp": 3.5}},
            "kinetic": {"moving": anteil < 1},
            "ignition": {"type": "Start" if anteil < 1 else "Stop"},
            "doors_state": {"locked_state": ["Locked" if self._zu else "Unlocked"],
                            "opening": [{"identifier": n, "state": "Closed"} for n in ("Driver", "Passenger", "Trunk")]},
            "preconditionning": {"air_conditioning": {"status": "Enabled" if self._klima_seit else "Disabled",
                                                      "updated_at": str(jetzt)}},
        }

    def _dauer(self, jetzt) -> float:
        return (jetzt - self._seit).total_seconds()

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

    def klima(self, an: bool, trotzdem: bool = False) -> None:
        LOG.info("[DEMO] Klima %s.", "an" if an else "aus")
        self._klima_seit = self._uhr() if an else None

    def blinke(self) -> None:
        LOG.info("[DEMO] Auto blinkt.")

    def hupe(self) -> None:
        LOG.info("[DEMO] Auto hupt.")

    def verriegele(self) -> None:
        LOG.info("[DEMO] Auto abgeschlossen.")
        self._zu = True

    def entriegele(self) -> None:
        LOG.info("[DEMO] Auto aufgeschlossen.")
        self._zu = False


def baue_fahrtenbuch(jetzt: datetime, tage: int = 100) -> tuple[Fahrtenbuch, float]:
    """Füllt ein Fahrtenbuch im Speicher. Liefert es mit dem Kilometerstand von heute."""
    zufall = random.Random(5)
    buch = Fahrtenbuch()
    for name, (art, breite, laenge) in ORTE.items():
        if name:
            buch.benenne_ort(name, art, breite, laenge)
    km, level, hier = 14_350.0, 80.0, "Zuhause"

    def melde(zeit, faehrt=False, stelle=None, laden="Disconnected"):
        _, breite, laenge = ORTE[hier]
        breite, laenge = stelle or (breite, laenge)
        buch.nimm_auf(Umfeld(km=round(km, 1), km_zeit=zeit, breite=breite, laenge=laenge, ort_zeit=zeit,
                             level=int(level), level_zeit=zeit, laden=laden, eingesteckt=laden != "Disconnected",
                             schnellladen=False, temperatur=round(9 + 6 * math.sin(zeit.timestamp() / 9e5), 1),
                             faehrt=faehrt, zuendung="Start" if faehrt else "Stop"), zeit)

    def fahre(zeit, ziel):
        nonlocal km, level, hier
        strecke, start_km, start_level = _km(hier, ziel) * zufall.uniform(.98, 1.05), km, level
        schritte = max(2, round(strecke / 1.5))
        verbrauch = zufall.uniform(.15, .2)
        melde(zeit - timedelta(minutes=5))
        for i in range(schritte):
            anteil = i / schritte
            km, level = start_km + strecke * anteil, start_level - strecke * anteil * verbrauch / AKKU_KWH * 100
            melde(zeit + timedelta(minutes=2 * i), True, _zwischen(hier, ziel, anteil))
        km, level, hier = start_km + strecke, start_level - strecke * verbrauch / AKKU_KWH * 100, ziel
        melde(zeit + timedelta(minutes=2 * schritte))
        melde(zeit + timedelta(minutes=2 * schritte + 12))

    def lade(zeit, bis):
        nonlocal level
        melde(zeit - timedelta(minutes=5))
        while level < bis:
            melde(zeit, laden="InProgress")
            level, zeit = level + 4, zeit + timedelta(minutes=15)
        level = float(bis)
        melde(zeit, laden="Stopped")

    for zurueck in range(tage, 0, -1):
        tag = (jetzt - timedelta(days=zurueck)).replace(hour=0, minute=0, second=0, microsecond=0)

        def um(stunde, streuung=14):
            return tag + timedelta(hours=stunde, minutes=zufall.randint(-streuung, streuung))

        if tag.weekday() < 5 and zufall.random() < .85:
            fahre(um(7.4), "Arbeit")
            if zufall.random() < .12:
                fahre(um(12.2), None)
                fahre(um(14.5), "Arbeit")
            fahre(um(16.8), "Zuhause")
            if zufall.random() < .3:
                fahre(um(18.6), "Sport")
                fahre(um(20.4), "Zuhause")
        elif zufall.random() < .7:
            ziel = zufall.choice(["Supermarkt", "Supermarkt", "Oma"])
            fahre(um(10.5), ziel)
            fahre(um(13 if ziel == "Supermarkt" else 17), "Zuhause")
        if level < 60 and hier == "Zuhause":
            lade(um(21.5), 80)
    level = 62.0
    for fahrt in buch.fahrten(jetzt - timedelta(days=tage + 1), jetzt, AKKU_KWH):
        if fahrt["zweck"] is None and fahrt["nach"] and fahrt["start"] < (jetzt - timedelta(days=4)).timestamp():
            buch.aendere_fahrt(fahrt["id"], jetzt, zweck="privat")
        elif fahrt["nach"] is None:
            buch.aendere_fahrt(fahrt["id"], jetzt, zweck="dienstlich", notiz="Termin bei Kunde Weber, Angebot")
    return buch, round(km, 1)
