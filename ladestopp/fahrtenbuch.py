"""Fahrten, Ladevorgänge und Orte in einer SQLite-Datei auf diesem PC. Kein Netzwerk.

Eine Fahrt entsteht aus dem Kilometerstand: Er ist lückenlos, auch wenn der PC zwischendurch aus war.
Zeiten sind Sekunden seit 1970 (UTC).
"""

import csv
import io
import math
import sqlite3
import threading
from datetime import datetime

from .umfeld import Umfeld

PAUSE_S = 10 * 60  # so lange muss das Auto stehen, bis eine Fahrt zu Ende ist
STAU_S = 60 * 60  # dasselbe, solange die Zündung an ist oder das Auto gar nichts mehr meldet
LUECKE_S = 30 * 60  # so lange ohne Abruf: Dazwischen können mehrere Fahrten liegen
KLEIN_KM = 0.05
VERBINDEN_S = 3 * 60 * 60  # so lang darf der Halt zwischen zwei Fahrten sein, die man verbindet
ORT_RADIUS_M = 200
ZWECKE = ("privat", "arbeitsweg", "dienstlich")
ZWECK_TEXT = {"privat": "Privat", "arbeitsweg": "Arbeitsweg", "dienstlich": "Dienstlich", None: ""}
ORTSARTEN = ("zuhause", "arbeit", "sonst")

SCHEMA = """
CREATE TABLE IF NOT EXISTS messpunkte (
    id INTEGER PRIMARY KEY, zeit INTEGER NOT NULL, km REAL, level REAL, breite REAL, laenge REAL,
    temperatur REAL, faehrt INTEGER, zuendung TEXT, laden TEXT, eingesteckt INTEGER);
CREATE INDEX IF NOT EXISTS messpunkte_zeit ON messpunkte (zeit);
CREATE TABLE IF NOT EXISTS fahrten (
    id INTEGER PRIMARY KEY AUTOINCREMENT, offen INTEGER NOT NULL DEFAULT 1,
    start INTEGER NOT NULL, ende INTEGER NOT NULL, km_start REAL NOT NULL, km_ende REAL NOT NULL,
    level_start REAL, level_ende REAL, breite_start REAL, laenge_start REAL, breite_ende REAL, laenge_ende REAL,
    temperatur REAL, geschaetzt INTEGER NOT NULL DEFAULT 0, luecke INTEGER NOT NULL DEFAULT 0,
    zweck TEXT, notiz TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS fahrten_start ON fahrten (start);
CREATE TABLE IF NOT EXISTS ladungen (
    id INTEGER PRIMARY KEY AUTOINCREMENT, offen INTEGER NOT NULL DEFAULT 1,
    start INTEGER NOT NULL, ende INTEGER NOT NULL, level_start REAL NOT NULL, level_ende REAL NOT NULL,
    km REAL, breite REAL, laenge REAL, schnell INTEGER, luecke INTEGER NOT NULL DEFAULT 0, kosten REAL);
CREATE INDEX IF NOT EXISTS ladungen_start ON ladungen (start);
CREATE TABLE IF NOT EXISTS orte (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, art TEXT NOT NULL DEFAULT 'sonst',
    breite REAL NOT NULL, laenge REAL NOT NULL);
CREATE TABLE IF NOT EXISTS aenderungen (
    id INTEGER PRIMARY KEY, zeit INTEGER NOT NULL, fahrt INTEGER NOT NULL, feld TEXT NOT NULL, alt TEXT, neu TEXT);
CREATE TABLE IF NOT EXISTS merker (name TEXT PRIMARY KEY, wert INTEGER);
"""


class Unbekannt(Exception):
    """Den Eintrag gibt es nicht, oder die Änderung ist nicht möglich. Text für die App."""


def abstand_m(breite_a, laenge_a, breite_b, laenge_b) -> float:
    x = math.radians(laenge_b - laenge_a) * math.cos(math.radians((breite_a + breite_b) / 2))
    return math.hypot(x, math.radians(breite_b - breite_a)) * 6_371_000


def _fahrzeit_s(km: float) -> float:
    """Grobe Schätzung, wenn das Auto den Beginn nicht gemeldet hat."""
    return km / (35 if km < 10 else 60 if km < 50 else 90) * 3600


def _sekunden(zeit: datetime | None) -> int | None:
    return None if zeit is None else int(zeit.timestamp())


class Fahrtenbuch:
    def __init__(self, pfad=":memory:"):
        self._sperre = threading.RLock()
        self._db = sqlite3.connect(pfad, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)

    def schliesse(self) -> None:
        with self._sperre:
            self._db.close()

    def _eine(self, sql, *werte):
        return self._db.execute(sql, werte).fetchone()

    def _alle(self, sql, *werte):
        return self._db.execute(sql, werte).fetchall()

    def _setze(self, tabelle: str, nr: int, **werte) -> None:
        self._db.execute(f"UPDATE {tabelle} SET {', '.join(f'{n}=?' for n in werte)} WHERE id=?",
                         (*werte.values(), nr))

    def _neu(self, tabelle: str, **werte) -> int:
        return self._db.execute(f"INSERT INTO {tabelle} ({', '.join(werte)}) VALUES ({', '.join('?' * len(werte))})",
                                tuple(werte.values())).lastrowid

    # --- Aufzeichnen -------------------------------------------------------

    def nimm_auf(self, u: Umfeld, jetzt: datetime) -> None:
        """Verarbeitet einen erfolgreichen Abruf."""
        t = _sekunden(jetzt)
        with self._sperre, self._db:
            vor = self._eine("SELECT * FROM messpunkte ORDER BY id DESC LIMIT 1")
            gesehen = self._eine("SELECT wert FROM merker WHERE name='gesehen'")
            luecke = gesehen is not None and t - gesehen["wert"] > LUECKE_S
            punkt = self._messpunkt(u, vor)
            if vor is None or any(punkt[n] != vor[n] for n in punkt if n != "temperatur"):
                gefahren = vor is not None and punkt["km"] is not None and vor["km"] is not None \
                    and punkt["km"] - vor["km"] > KLEIN_KM
                punkt["zeit"] = self._zeitpunkt(u, vor, gefahren, t)
                self._fahrt(punkt, vor, gefahren, luecke)
                self._ladung(punkt, vor, gefahren, luecke, u.schnellladen)
                self._neu("messpunkte", **punkt)
            self._beende_fahrt(punkt, t)
            self._db.execute("INSERT OR REPLACE INTO merker VALUES ('gesehen', ?)", (t,))

    @staticmethod
    def _messpunkt(u: Umfeld, vor) -> dict:
        """Fehlende Werte gelten als unverändert, ein sinkender Kilometerstand als Messfehler."""
        punkt = {"km": u.km, "level": u.level, "breite": u.breite, "laenge": u.laenge,
                 "temperatur": u.temperatur, "laden": u.laden,
                 "eingesteckt": None if u.eingesteckt is None else int(u.eingesteckt)}
        if vor is not None:
            punkt = {n: vor[n] if w is None else w for n, w in punkt.items()}
            if vor["km"] is not None and punkt["km"] < vor["km"]:
                punkt["km"] = vor["km"]
        punkt["faehrt"] = None if u.faehrt is None else int(u.faehrt)
        punkt["zuendung"] = u.zuendung
        return punkt

    @staticmethod
    def _zeitpunkt(u: Umfeld, vor, gefahren: bool, t: int) -> int:
        """Die Uhrzeit der Messung im Auto, sonst die des Abrufs. Läuft nie rückwärts."""
        frueher = vor["zeit"] if vor is not None else 0
        for quelle in ((u.km_zeit, u.ort_zeit), (u.km_zeit, u.ort_zeit, u.level_zeit)):
            zeiten = [z for z in map(_sekunden, quelle) if z is not None and frueher < z <= t]
            if zeiten and (gefahren or len(quelle) == 3):
                return max(zeiten)
        return max(t, frueher)

    def _fahrt(self, p: dict, vor, gefahren: bool, luecke: bool) -> None:
        offen = self._eine("SELECT * FROM fahrten WHERE offen=1")
        if offen and luecke and gefahren:
            self._schliesse_ab(offen)
            offen = None
        bewegt = gefahren or p["faehrt"] == 1
        if offen is None:
            if p["km"] is None or not bewegt:
                return
            start, geschaetzt = p["zeit"], 0
            if gefahren:
                start = max(vor["zeit"], int(p["zeit"] - _fahrzeit_s(p["km"] - vor["km"])))
                geschaetzt = 1
            alt = vor if vor is not None and vor["km"] is not None else p
            self._neu("fahrten", start=start, ende=p["zeit"], km_start=alt["km"], km_ende=p["km"],
                      level_start=alt["level"], level_ende=p["level"],
                      breite_start=alt["breite"], laenge_start=alt["laenge"],
                      breite_ende=p["breite"], laenge_ende=p["laenge"], temperatur=p["temperatur"],
                      geschaetzt=geschaetzt, luecke=int(luecke and gefahren))
            return
        neu = {"breite_ende": p["breite"], "laenge_ende": p["laenge"]}
        if bewegt:
            neu |= {"ende": p["zeit"], "km_ende": p["km"], "level_ende": p["level"], "temperatur": p["temperatur"]}
        elif vor["faehrt"] == 1 and p["zeit"] - offen["ende"] <= PAUSE_S:
            neu |= {"ende": p["zeit"], "level_ende": p["level"]}  # gerade angekommen
        self._setze("fahrten", offen["id"], **neu)

    def _beende_fahrt(self, p: dict, t: int) -> None:
        offen = self._eine("SELECT * FROM fahrten WHERE offen=1")
        if offen is None:
            return
        faehrt = p["faehrt"] == 1
        steckt = p["eingesteckt"] == 1 or p["laden"] == "InProgress"
        frist = STAU_S if faehrt or p["zuendung"] in ("Start", "StartUp") else PAUSE_S
        if t - offen["ende"] >= frist or (steckt and not faehrt):
            self._schliesse_ab(offen)

    def _schliesse_ab(self, fahrt) -> None:
        if fahrt["km_ende"] - fahrt["km_start"] <= KLEIN_KM:
            self._db.execute("DELETE FROM fahrten WHERE id=?", (fahrt["id"],))  # nur rangiert
        else:
            self._setze("fahrten", fahrt["id"], offen=0)

    def _ladung(self, p: dict, vor, gefahren: bool, luecke: bool, schnell: bool | None) -> None:
        offen = self._eine("SELECT * FROM ladungen WHERE offen=1")
        laedt = p["laden"] == "InProgress"
        if offen and (gefahren or not (laedt or p["eingesteckt"] == 1)):
            if not gefahren and p["level"] is not None and p["level"] > offen["level_ende"]:
                self._setze("ladungen", offen["id"], level_ende=p["level"], ende=p["zeit"])
            if self._eine("SELECT level_ende - level_start AS d FROM ladungen WHERE id=?", offen["id"])["d"] < 1:
                self._db.execute("DELETE FROM ladungen WHERE id=?", (offen["id"],))
            else:
                self._setze("ladungen", offen["id"], offen=0)
            offen = None
        if p["level"] is None:
            return
        ort = {"km": p["km"], "breite": p["breite"], "laenge": p["laenge"]}
        art = None if schnell is None else int(schnell)
        if offen:
            if laedt or vor["laden"] == "InProgress" or p["level"] > offen["level_ende"]:
                self._setze("ladungen", offen["id"], ende=p["zeit"], level_ende=max(p["level"], offen["level_ende"]),
                            schnell=offen["schnell"] if art is None else art)
        elif laedt:
            vorher = vor["level"] if vor is not None and not gefahren else None
            self._neu("ladungen", start=vor["zeit"] if luecke and vorher is not None else p["zeit"], ende=p["zeit"],
                      level_start=min(p["level"], p["level"] if vorher is None else vorher),
                      level_ende=p["level"], schnell=art, luecke=int(luecke), **ort)
        elif vor is not None and vor["level"] is not None and p["level"] - vor["level"] >= 2 \
                and (luecke or not gefahren):
            # Geladen, während niemand zugesehen hat.
            self._neu("ladungen", offen=0, start=vor["zeit"], ende=p["zeit"], level_start=vor["level"],
                      level_ende=p["level"], schnell=art, luecke=1, **ort)

    @property
    def unterwegs(self) -> bool:
        with self._sperre:
            return self._eine("SELECT 1 FROM fahrten WHERE offen=1") is not None

    # --- Orte --------------------------------------------------------------

    def orte(self) -> list[dict]:
        with self._sperre:
            return [dict(o) for o in self._alle("SELECT * FROM orte ORDER BY name COLLATE NOCASE")]

    @staticmethod
    def _finde_ort(orte: list[dict], breite, laenge) -> dict | None:
        if breite is None or laenge is None:
            return None
        nah = [(abstand_m(breite, laenge, o["breite"], o["laenge"]), o["id"], o) for o in orte]
        return min(nah)[2] if nah and min(nah)[0] <= ORT_RADIUS_M else None

    def standort(self) -> dict | None:
        """Wo das Auto steht und seit wann."""
        with self._sperre:
            p = self._eine("SELECT * FROM messpunkte ORDER BY id DESC LIMIT 1")
            if p is None or p["breite"] is None:
                return None
            fahrt = self._eine("SELECT ende FROM fahrten WHERE offen=0 ORDER BY id DESC LIMIT 1")
            ort = self._finde_ort(self.orte(), p["breite"], p["laenge"])
            return {"breite": p["breite"], "laenge": p["laenge"], "ort": ort and ort["name"],
                    "ort_id": ort and ort["id"], "seit": fahrt and fahrt["ende"]}

    def benenne_ort(self, name: str, art: str, breite: float, laenge: float) -> None:
        """Benennt den Ort an dieser Stelle. Gibt es dort schon einen, bekommt er den neuen Namen."""
        with self._sperre, self._db:
            ort = self._finde_ort(self.orte(), breite, laenge)
            if ort:
                self._setze("orte", ort["id"], name=name, art=art)
            else:
                self._neu("orte", name=name, art=art, breite=breite, laenge=laenge)

    def loesche_ort(self, nr: int) -> None:
        with self._sperre, self._db:
            self._db.execute("DELETE FROM orte WHERE id=?", (nr,))

    # --- Ändern ------------------------------------------------------------

    def aendere_fahrt(self, nr: int, jetzt: datetime, **neu) -> None:
        """Zweck und Notiz. Jede Änderung wird mit Zeit und altem Wert festgehalten."""
        with self._sperre, self._db:
            fahrt = self._eine("SELECT * FROM fahrten WHERE id=?", nr)
            if fahrt is None:
                raise Unbekannt("Diese Fahrt gibt es nicht mehr.")
            for feld, wert in neu.items():
                if fahrt[feld] != wert:
                    self._setze("fahrten", nr, **{feld: wert})
                    self._neu("aenderungen", zeit=_sekunden(jetzt), fahrt=nr, feld=feld, alt=fahrt[feld], neu=wert)

    def verbinde_mit_voriger(self, nr: int, jetzt: datetime) -> int:
        """Macht aus dieser und der vorigen Fahrt eine, zum Beispiel nach einem kurzen Halt."""
        with self._sperre, self._db:
            fahrt = self._eine("SELECT * FROM fahrten WHERE id=? AND offen=0", nr)
            vorige = fahrt and self._vorige(fahrt)
            if not vorige:
                raise Unbekannt("Kurz vor dieser Fahrt gibt es keine, mit der sie sich verbinden lässt.")
            notiz = ", ".join(n for n in (vorige["notiz"], fahrt["notiz"]) if n)[:300]
            self._setze("fahrten", vorige["id"], **{n: fahrt[n] for n in (
                "ende", "km_ende", "level_ende", "breite_ende", "laenge_ende", "temperatur")},
                luecke=max(vorige["luecke"], fahrt["luecke"]), zweck=vorige["zweck"] or fahrt["zweck"], notiz=notiz)
            self._db.execute("DELETE FROM fahrten WHERE id=?", (nr,))
            self._neu("aenderungen", zeit=_sekunden(jetzt), fahrt=vorige["id"], feld="verbunden",
                      alt=f"Ende bei {vorige['km_ende']:.1f} km", neu=f"Ende bei {fahrt['km_ende']:.1f} km")
            return vorige["id"]

    def _vorige(self, fahrt):
        return self._eine("SELECT * FROM fahrten WHERE offen=0 AND km_start<? AND ende>=? ORDER BY km_start DESC",
                          fahrt["km_start"], fahrt["start"] - VERBINDEN_S)

    def setze_kosten(self, nr: int, kosten: float | None) -> None:
        with self._sperre, self._db:
            if self._eine("SELECT 1 FROM ladungen WHERE id=?", nr) is None:
                raise Unbekannt("Diesen Ladevorgang gibt es nicht mehr.")
            self._setze("ladungen", nr, kosten=kosten)

    # --- Auswerten ---------------------------------------------------------

    def _fahrt_ansicht(self, f, orte, akku_kwh: float) -> dict:
        von = self._finde_ort(orte, f["breite_start"], f["laenge_start"])
        nach = self._finde_ort(orte, f["breite_ende"], f["laenge_ende"])
        vorschlag = "arbeitsweg" if von and nach and {von["art"], nach["art"]} == {"zuhause", "arbeit"} else None
        km = round(f["km_ende"] - f["km_start"], 1)
        kwh = None
        if f["level_start"] is not None and f["level_ende"] is not None and not f["luecke"] \
                and f["level_start"] >= f["level_ende"]:
            kwh = (f["level_start"] - f["level_ende"]) / 100 * akku_kwh
        # Der Ladestand kommt in ganzen Prozent. Auf kurzen Strecken wäre der Verbrauch nur geraten.
        genau = kwh is not None and f["level_start"] - f["level_ende"] >= 3 and km > 0
        return {
            "id": f["id"], "offen": bool(f["offen"]), "start": f["start"], "ende": f["ende"],
            "km": km, "km_start": f["km_start"], "km_ende": f["km_ende"],
            "von": von and von["name"], "nach": nach and nach["name"],
            "von_ort": None if f["breite_start"] is None else [f["breite_start"], f["laenge_start"]],
            "nach_ort": None if f["breite_ende"] is None else [f["breite_ende"], f["laenge_ende"]],
            "level_start": f["level_start"], "level_ende": f["level_ende"], "temperatur": f["temperatur"],
            "kwh": None if kwh is None else round(kwh, 1),
            "verbrauch": round(kwh / km * 100, 1) if genau else None,
            "geschaetzt": bool(f["geschaetzt"]), "luecke": bool(f["luecke"]),
            "zweck": f["zweck"] or vorschlag, "zweck_automatisch": f["zweck"] is None and vorschlag is not None,
            "notiz": f["notiz"],
        }

    @staticmethod
    def _ladung_ansicht(l, ort: dict | None, e) -> dict:
        kwh = (l["level_ende"] - l["level_start"]) / 100 * e.akku_kwh
        kosten = l["kosten"]
        if kosten is None:
            kosten = kwh / (1 - e.ladeverlust / 100) * e.strompreis / 100
        return {"id": l["id"], "offen": bool(l["offen"]), "start": l["start"], "ende": l["ende"],
                "level_start": l["level_start"], "level_ende": l["level_ende"], "kwh": round(kwh, 1),
                "kosten": round(kosten, 2), "kosten_eigene": l["kosten"] is not None,
                "schnell": None if l["schnell"] is None else bool(l["schnell"]), "luecke": bool(l["luecke"]),
                "ort": ort and ort["name"]}

    def fahrten(self, von: datetime, bis: datetime, akku_kwh: float) -> list[dict]:
        with self._sperre:
            orte = self.orte()
            return [self._fahrt_ansicht(f, orte, akku_kwh) for f in self._alle(
                "SELECT * FROM fahrten WHERE start>=? AND start<? ORDER BY km_start DESC", _sekunden(von), _sekunden(bis))]

    def ladungen(self, von: datetime, bis: datetime, e) -> list[dict]:
        with self._sperre:
            orte = self.orte()
            return [self._ladung_ansicht(l, self._finde_ort(orte, l["breite"], l["laenge"]), e) for l in self._alle(
                "SELECT * FROM ladungen WHERE start>=? AND start<? ORDER BY start DESC", _sekunden(von), _sekunden(bis))]

    def laufende_fahrt(self, akku_kwh: float) -> dict | None:
        with self._sperre:
            f = self._eine("SELECT * FROM fahrten WHERE offen=1")
            return f and self._fahrt_ansicht(f, self.orte(), akku_kwh)

    def fahrt(self, nr: int, akku_kwh: float) -> dict:
        """Eine Fahrt mit Strecke und Änderungen."""
        with self._sperre:
            f = self._eine("SELECT * FROM fahrten WHERE id=?", nr)
            if f is None:
                raise Unbekannt("Diese Fahrt gibt es nicht mehr.")
            punkte = [[f["breite_start"], f["laenge_start"]]]
            punkte += [[p["breite"], p["laenge"]] for p in self._alle(
                "SELECT breite, laenge FROM messpunkte WHERE zeit>? AND zeit<? ORDER BY id", f["start"], f["ende"])]
            punkte.append([f["breite_ende"], f["laenge_ende"]])
            strecke = [p for i, p in enumerate(punkte) if p[0] is not None and (i == 0 or p != punkte[i - 1])]
            return self._fahrt_ansicht(f, self.orte(), akku_kwh) | {
                "strecke": strecke, "verbindbar": not f["offen"] and self._vorige(f) is not None,
                "aenderungen": [dict(a) for a in self._alle(
                    "SELECT zeit, feld, alt, neu FROM aenderungen WHERE fahrt=? ORDER BY id DESC", nr)]}

    def beginn(self) -> int | None:
        """Zeitpunkt der ersten Aufzeichnung."""
        with self._sperre:
            return self._eine("SELECT min(zeit) AS z FROM messpunkte")["z"]

    # --- Export ------------------------------------------------------------

    def _tabelle(self, kopf: list[str], zeilen) -> bytes:
        """Mit Semikolon, Komma und BOM öffnet ein deutsches Excel die Datei richtig."""
        def zelle(wert):
            if isinstance(wert, (int, float)):
                return f"{wert:.2f}".rstrip("0").rstrip(".").replace(".", ",")
            text = "" if wert is None else str(wert)
            return "'" + text if text[:1] in ("=", "+", "-", "@") else text  # sonst wäre es in Excel eine Formel

        aus = io.StringIO()
        schreiber = csv.writer(aus, delimiter=";", lineterminator="\r\n")
        schreiber.writerow(kopf)
        schreiber.writerows([zelle(w) for w in z] for z in zeilen)
        return aus.getvalue().encode("utf-8-sig")

    def fahrten_csv(self, von: datetime, bis: datetime, akku_kwh: float) -> bytes:
        def ort(name, stelle):
            return name or (f"{stelle[0]:.5f}, {stelle[1]:.5f}" if stelle else "")

        zeilen = []
        with self._sperre:
            geaendert = {a["fahrt"]: a["z"] for a in self._alle(
                "SELECT fahrt, max(zeit) AS z FROM aenderungen GROUP BY fahrt")}
            for f in reversed(self.fahrten(von, bis, akku_kwh)):
                if f["offen"]:
                    continue
                start, ende = (datetime.fromtimestamp(f[n]) for n in ("start", "ende"))
                hinweis = "PC war aus, Zeiten geschätzt, evtl. mehrere Fahrten" if f["luecke"] \
                    else "Beginn geschätzt" if f["geschaetzt"] else ""
                aenderung = geaendert.get(f["id"])
                zeilen.append([
                    f"{start:%d.%m.%Y}", f"{start:%H:%M}", f"{ende:%d.%m.%Y}", f"{ende:%H:%M}",
                    float(f["km_start"]), float(f["km_ende"]), float(f["km"]),
                    ort(f["von"], f["von_ort"]), ort(f["nach"], f["nach_ort"]), ZWECK_TEXT[f["zweck"]], f["notiz"],
                    f["kwh"], f["temperatur"], hinweis,
                    f"{datetime.fromtimestamp(aenderung):%d.%m.%Y %H:%M}" if aenderung else ""])
        return self._tabelle(["Datum", "Beginn", "Datum Ende", "Ende", "km-Stand Beginn", "km-Stand Ende", "Strecke km",
                              "Start", "Ziel", "Art", "Reisezweck / Notiz", "Verbrauch kWh", "Außentemperatur °C",
                              "Hinweis", "Zuletzt geändert"], zeilen)

    def ladungen_csv(self, von: datetime, bis: datetime, e) -> bytes:
        zeilen = []
        for l in reversed(self.ladungen(von, bis, e)):
            start, ende = (datetime.fromtimestamp(l[n]) for n in ("start", "ende"))
            zeilen.append([f"{start:%d.%m.%Y}", f"{start:%H:%M}", f"{ende:%d.%m.%Y}", f"{ende:%H:%M}", l["ort"],
                           float(l["level_start"]), float(l["level_ende"]), l["kwh"], l["kosten"],
                           "eingetragen" if l["kosten_eigene"] else "berechnet"])
        return self._tabelle(["Datum", "Beginn", "Datum Ende", "Ende", "Ort", "Ladestand Beginn %", "Ladestand Ende %",
                              "In den Akku geladen kWh", "Kosten €", "Kosten sind"], zeilen)
