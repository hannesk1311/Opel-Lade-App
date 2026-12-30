"""Tests zum Fahrtenbuch: Fahrten, Ladevorgänge, Orte, Auswertung und Export."""

import json
from datetime import timedelta

import pytest

from ladestopp import demo, netz, umfeld
from ladestopp.einstellungen import AppEinstellungen
from ladestopp.fahrtenbuch import Fahrtenbuch, Unbekannt, abstand_m
from ladestopp.steuerung import Steuerung
from ladestopp.umfeld import Umfeld, lese_umfeld
from ladestopp.webserver import Ungueltig, lese_monat
from ladestopp.logik import Zustand
from test_app import app  # noqa: F401
from test_ladestopp import KONFIG, MITTWOCH, Fahrt, antwort, netzwerk_gesperrt  # noqa: F401

ZUHAUSE, ARBEIT, LADEN = (49.99, 8.41), (50.10, 8.66), (50.00, 8.44)
ALLES = (MITTWOCH - timedelta(days=400), MITTWOCH + timedelta(days=400))
E = AppEinstellungen()


class Auto:
    """Meldet dem Fahrtenbuch Messungen. Ohne eigene Uhrzeit gilt die des Abrufs."""

    def __init__(self, pfad=":memory:"):
        self.buch, self.jetzt = Fahrtenbuch(pfad), MITTWOCH
        self.werte = dict(km=1000.0, level=80, breite=ZUHAUSE[0], laenge=ZUHAUSE[1], faehrt=False, zuendung="Stop",
                          laden="Disconnected", eingesteckt=False)

    def melde(self, nach_min=5, ort=None, **neu):
        self.jetzt += timedelta(minutes=nach_min)
        if ort:
            neu |= {"breite": ort[0], "laenge": ort[1]}
        self.werte |= neu
        self.buch.nimm_auf(Umfeld(**self.werte), self.jetzt)

    def stehe(self, minuten=15):
        for _ in range(minuten // 5):
            self.melde()

    def pendle(self):
        """Eine vollständig gemeldete Fahrt von 30 km in 40 Minuten."""
        self.melde()
        self.melde(faehrt=True, zuendung="Start")
        for i in range(1, 20):
            self.melde(2, km=1000 + 1.5 * i, level=80 - i * .5, ort=(50 + i / 200, 8.41 + i / 80))
        self.melde(2, km=1030.0, level=69, ort=ARBEIT, faehrt=False, zuendung="Stop")
        self.stehe()

    @property
    def fahrten(self):
        return self.buch.fahrten(*ALLES, 46)[::-1]

    @property
    def ladungen(self):
        return self.buch.ladungen(*ALLES, E)[::-1]


def minuten(sekunden):
    return round((sekunden - MITTWOCH.timestamp()) / 60)


# --- Fahrten ---------------------------------------------------------------


def test_gemeldete_fahrt_ist_genau():
    a = Auto()
    a.pendle()
    [f] = a.fahrten
    assert (minuten(f["start"]), minuten(f["ende"])) == (10, 50)
    assert (f["km"], f["km_start"], f["km_ende"]) == (30, 1000, 1030)
    assert not f["geschaetzt"] and not f["luecke"] and not f["offen"]
    assert f["kwh"] == 5.1 and f["verbrauch"] == 16.9
    assert len(a.buch.fahrt(f["id"], 46)["strecke"]) == 21


def test_unterwegs_nur_waehrend_der_fahrt():
    a = Auto()
    a.melde()
    assert not a.buch.unterwegs
    a.melde(faehrt=True)
    a.melde(km=1004.0)
    assert a.buch.unterwegs and a.buch.laufende_fahrt(46)["km"] == 4
    a.melde(faehrt=False)
    assert a.buch.unterwegs
    a.stehe()
    assert not a.buch.unterwegs and a.buch.laufende_fahrt(46) is None


def test_kurzer_halt_beendet_die_fahrt_nicht_langer_schon():
    a = Auto()
    a.melde()
    a.melde(km=1005.0, faehrt=True)
    a.melde(km=1006.0, faehrt=False)
    a.melde(5)
    a.melde(2, km=1008.0, faehrt=True)
    a.melde(km=1010.0, faehrt=False)
    a.stehe()
    a.melde(km=1020.0)
    a.stehe()
    assert [f["km"] for f in a.fahrten] == [10, 10]


def test_stau_mit_zuendung_an_bleibt_eine_fahrt():
    a = Auto()
    a.melde()
    a.melde(km=1005.0, faehrt=True, zuendung="Start")
    a.melde(faehrt=False)
    a.stehe(30)
    a.melde(km=1009.0, faehrt=True)
    a.melde(km=1012.0, faehrt=False, zuendung="Stop")
    a.stehe()
    assert [f["km"] for f in a.fahrten] == [12]


def test_erst_am_ziel_gemeldet_wird_der_beginn_geschaetzt():
    """Das Auto meldet sich erst beim Abstellen, mit der Uhrzeit der Ankunft."""
    a = Auto()
    a.stehe(60)
    ankunft = a.jetzt + timedelta(minutes=2)
    a.melde(km=1035.0, km_zeit=ankunft, ort=ARBEIT)
    a.stehe()
    [f] = a.fahrten
    assert f["geschaetzt"] and not f["luecke"]
    assert minuten(f["ende"]) == 62 and minuten(f["start"]) == 27  # 35 km mit 60 km/h


def test_pc_war_aus_kein_kilometer_geht_verloren():
    a = Auto()
    a.pendle()
    a.melde(9 * 60, km=1100.0, level=40, ort=ZUHAUSE)
    a.stehe()
    a.melde(km=1101.0)
    a.stehe()
    erste, luecke, letzte = a.fahrten
    assert luecke["luecke"] and luecke["km"] == 70 and luecke["verbrauch"] is None
    assert erste["km_ende"] == luecke["km_start"] and luecke["km_ende"] == letzte["km_start"]
    assert not letzte["luecke"]


def test_pc_aus_mitten_in_der_fahrt():
    a = Auto()
    a.melde()
    a.melde(km=1010.0, faehrt=True)
    a.melde(120, km=1050.0, faehrt=False)
    a.stehe()
    assert [(f["km"], f["luecke"]) for f in a.fahrten] == [(10, False), (40, True)]


def test_rangieren_und_messfehler_ergeben_keine_fahrt():
    a = Auto()
    a.melde()
    a.melde(faehrt=True)
    a.melde(faehrt=False)
    a.stehe()
    a.melde(km=0.5)
    a.melde(km=None, level=None, breite=None, laenge=None, faehrt=None, zuendung=None)
    a.melde(km=1000.0)
    a.stehe()
    assert a.fahrten == []


def test_alte_meldung_faehrt_beendet_die_fahrt_nach_einer_stunde():
    """Funkloch: Das Auto meldet nichts mehr, der letzte Stand bleibt 'fährt'."""
    a = Auto()
    a.melde()
    a.melde(km=1010.0, faehrt=True)
    a.stehe(30)
    assert a.buch.unterwegs
    a.stehe(40)
    assert not a.buch.unterwegs and minuten(a.fahrten[0]["ende"]) == 10


def test_fahrtenbuch_uebersteht_einen_neustart(tmp_path):
    a = Auto(tmp_path / "f.db")
    a.melde()
    a.melde(km=1010.0, faehrt=True)
    a.buch.schliesse()
    a.buch = Fahrtenbuch(tmp_path / "f.db")
    a.melde(km=1020.0, faehrt=False)
    a.stehe()
    assert [f["km"] for f in a.fahrten] == [20]


# --- Orte und Zweck --------------------------------------------------------


def test_ort_gilt_auch_fuer_fruehere_fahrten_und_ergibt_den_arbeitsweg():
    a = Auto()
    a.pendle()
    assert a.fahrten[0]["von"] is None and a.fahrten[0]["zweck"] is None
    a.buch.benenne_ort("Zuhause", "zuhause", *ZUHAUSE)
    a.buch.benenne_ort("Büro", "arbeit", ARBEIT[0] + .001, ARBEIT[1])  # rund 110 m daneben
    [f] = a.fahrten
    assert (f["von"], f["nach"], f["zweck"], f["zweck_automatisch"]) == ("Zuhause", "Büro", "arbeitsweg", True)
    a.buch.aendere_fahrt(f["id"], a.jetzt, zweck="dienstlich")
    assert a.fahrten[0]["zweck"] == "dienstlich" and not a.fahrten[0]["zweck_automatisch"]


def test_ort_umbenennen_statt_verdoppeln():
    b = Fahrtenbuch()
    b.benenne_ort("Büro", "arbeit", *ARBEIT)
    b.benenne_ort("Firma", "arbeit", ARBEIT[0] + .0005, ARBEIT[1])
    b.benenne_ort("Laden", "sonst", *LADEN)
    assert [o["name"] for o in b.orte()] == ["Firma", "Laden"]
    b.loesche_ort(b.orte()[0]["id"])
    assert [o["name"] for o in b.orte()] == ["Laden"]


def test_abstand():
    assert abstand_m(50, 8, 50.01, 8) == pytest.approx(1112, abs=2)
    assert abstand_m(50, 8, 50, 8.01) == pytest.approx(715, abs=2)


def test_aenderungen_werden_festgehalten():
    a = Auto()
    a.pendle()
    nr = a.fahrten[0]["id"]
    a.buch.aendere_fahrt(nr, a.jetzt, zweck="privat")
    a.buch.aendere_fahrt(nr, a.jetzt, zweck="dienstlich", notiz="Kunde")
    a.buch.aendere_fahrt(nr, a.jetzt, zweck="dienstlich")  # nichts geändert
    protokoll = [(x["feld"], x["alt"], x["neu"]) for x in a.buch.fahrt(nr, 46)["aenderungen"]]
    assert protokoll == [("notiz", "", "Kunde"), ("zweck", "privat", "dienstlich"), ("zweck", None, "privat")]
    with pytest.raises(Unbekannt):
        a.buch.aendere_fahrt(999, a.jetzt, zweck="privat")


def test_fahrten_verbinden():
    a = Auto()
    a.melde()
    for km in (1010.0, 1015.0):
        a.melde(km=km)
        a.stehe(20)
    a.stehe(240)
    a.melde(km=1030.0)
    a.stehe()
    erste, zweite, spaeter = a.fahrten
    assert a.buch.fahrt(zweite["id"], 46)["verbindbar"] and not a.buch.fahrt(spaeter["id"], 46)["verbindbar"]
    for nr in (erste["id"], spaeter["id"], 999):
        with pytest.raises(Unbekannt):
            a.buch.verbinde_mit_voriger(nr, a.jetzt)
    a.buch.verbinde_mit_voriger(zweite["id"], a.jetzt)
    assert [(f["km_start"], f["km_ende"]) for f in a.fahrten] == [(1000, 1015), (1015, 1030)]


# --- Laden -----------------------------------------------------------------


def test_ladevorgang_mit_pause_ist_einer():
    a = Auto()
    a.melde(level=40)
    a.melde(level=40, laden="InProgress", eingesteckt=True, schnellladen=False)
    a.melde(level=42)
    a.melde(laden="Stopped")
    a.stehe(60)
    a.melde(laden="InProgress")
    a.melde(60, level=80)
    a.melde(laden="Stopped")
    a.stehe(60)
    assert a.ladungen[0]["offen"]
    a.melde(laden="Disconnected", eingesteckt=False)
    [l] = a.ladungen
    assert (l["level_start"], l["level_ende"], l["kwh"], l["schnell"], l["offen"]) == (40, 80, 18.4, False, False)
    assert l["kosten"] == pytest.approx(18.4 / .9 * .35, abs=.01) and not l["kosten_eigene"]
    assert minuten(l["ende"]) == 150  # der letzte Stopp, nicht das Abstecken
    a.buch.setze_kosten(l["id"], 12.5)
    assert a.ladungen[0]["kosten"] == 12.5 and a.ladungen[0]["kosten_eigene"]
    a.buch.setze_kosten(l["id"], None)
    assert not a.ladungen[0]["kosten_eigene"]


def test_laden_waehrend_der_pc_aus_war():
    a = Auto()
    a.melde(level=40)
    a.melde(600, level=80)
    [l] = a.ladungen
    assert l["luecke"] and (l["level_start"], l["level_ende"]) == (40, 80)


def test_anstecken_ohne_laden_und_rekuperation_zaehlen_nicht():
    a = Auto()
    a.melde()
    a.melde(laden="InProgress", eingesteckt=True)
    a.melde(laden="Stopped")
    a.melde(laden="Disconnected", eingesteckt=False)
    a.melde(km=1005.0, faehrt=True)
    a.melde(km=1010.0, level=82)
    a.melde(faehrt=False)
    a.stehe()
    assert a.ladungen == [] and a.fahrten[0]["kwh"] is None


# --- Auslesen --------------------------------------------------------------


@pytest.mark.parametrize("daten", [None, [], {}, {"energy": 5}, {"energy": [None]}, {"last_position": []},
                                   {"last_position": {"geometry": {"coordinates": [None, None, None]}}},
                                   {"last_position": {"geometry": {"coordinates": [0, 0]}}},
                                   {"doors_state": {"locked_state": [], "opening": [5]}},
                                   {"timed_odometer": {"mileage": "viel"}}, {"kinetic": {"moving": "ja"}}])
def test_umfeld_vertraegt_alles(daten):
    u = lese_umfeld(daten)
    assert u.km is None and u.breite is None and u.faehrt is None and u.verriegelt is None


def test_umfeld_auslesen():
    u = lese_umfeld(antwort(70) | {
        "timed_odometer": {"mileage": 1234.5, "updated_at": "2026-01-07 09:00:00+00:00"},
        "last_position": {"geometry": {"coordinates": [8.4, 49.9, 90]}, "properties": {"updated_at": None}},
        "environment": {"air": {"temp": -3.5}}, "kinetic": {"moving": False}, "ignition": {"type": "Stop"},
        "doors_state": {"locked_state": ["Locked", "CargoDoorsUnlocked"],
                        "opening": [{"identifier": "Trunk", "state": "Open"}, {"identifier": "Driver", "state": "Closed"}]},
        "preconditionning": {"air_conditioning": {"status": "Failure", "failure_cause": "LowBattery"}}})
    assert (u.km, u.breite, u.laenge, u.temperatur) == (1234.5, 49.9, 8.4, -3.5)
    assert u.verriegelt is False and u.offen == ("Trunk",)
    assert (u.level, u.laden, u.klima, u.klima_grund) == (70, "InProgress", "Failure", "LowBattery")


# --- Zusammenspiel mit dem Ladestopp ---------------------------------------


def test_fehler_im_fahrtenbuch_haelt_den_ladestopp_nicht_auf(monkeypatch):
    f = Fahrt()
    f.naechste = antwort(85)
    s = Steuerung(f, f, Zustand(), KONFIG, lambda z: None, lambda l: None, uhr=lambda: MITTWOCH)
    s.buch.schliesse()
    zeit = [0.0]

    class Ende(BaseException):
        pass

    def hole(rest):
        if f.stopps:
            raise Ende
        zeit[0] += rest

    with pytest.raises(Ende):
        s.laufe(monoton=lambda: zeit[0], hole=hole)
    assert f.stopps == 1 and s.ansicht()["auto"]["standort"] is None


def test_waehrend_der_fahrt_alle_2_minuten():
    f = Fahrt()
    f.naechste = antwort(70, "Disconnected", plugged=False) | {"kinetic": {"moving": True},
                                                               "timed_odometer": {"mileage": 100}}
    s = Steuerung(f, f, Zustand(), KONFIG, lambda z: None, lambda l: None, uhr=lambda: MITTWOCH)
    assert s._abstand() == 300
    s._lies_mit(f.naechste)
    assert s._abstand() == 120


# --- Webserver und Export --------------------------------------------------


def test_csv_fuer_excel():
    a = Auto()
    a.buch.benenne_ort("Zuhause", "zuhause", *ZUHAUSE)
    a.pendle()
    a.buch.aendere_fahrt(a.fahrten[0]["id"], a.jetzt, zweck="dienstlich", notiz='=1+1; "Kunde"')
    kopf, zeile, _ = a.buch.fahrten_csv(*ALLES, 46).decode("utf-8-sig").split("\r\n")
    assert kopf.startswith("Datum;Beginn;") and ";1000;1030;30;Zuhause;50.10000, 8.66000;Dienstlich;" in zeile
    assert "\"'=1+1; \"\"Kunde\"\"\"" in zeile and ";5,06;" not in zeile and ";5,1;" in zeile


def test_monatsgrenzen():
    von, bis = lese_monat("2026-12")
    assert (von.month, von.day, bis.year, bis.month) == (12, 1, 2027, 1)
    assert lese_monat("2026")[1].year == 2027
    for falsch in ("", "2026-13", "26-01", "2026-1", "2026-12-01"):
        with pytest.raises(Ungueltig):
            lese_monat(falsch)


def test_fahrtenbuch_ueber_http(app):  # noqa: F811
    a = Auto()
    a.buch = app.buch
    a.pendle()
    monat = json.loads(app.anfrage("GET", "/api/monat?zeit=2026-01")[1])
    nr = monat["fahrten"][0]["id"]
    assert monat["fahrten"][0]["km"] == 30
    assert app.sende("/api/fahrt", {"id": nr, "zweck": "privat", "notiz": "  Zoo \n Besuch "})[0] == 200
    assert app.sende("/api/ort", {"name": "Zoo", "art": "sonst", "breite": ARBEIT[0], "laenge": ARBEIT[1]})[0] == 200
    f = json.loads(app.anfrage("GET", f"/api/fahrt?id={nr}")[1])
    assert (f["zweck"], f["notiz"], f["nach"]) == ("privat", "Zoo Besuch", "Zoo")
    assert json.loads(app.anfrage("GET", "/api/orte")[1])["orte"][0]["name"] == "Zoo"
    code, inhalt = app.anfrage("GET", "/api/fahrten.csv?zeit=2026")
    assert code == 200 and "Zoo Besuch" in inhalt.decode()
    assert app.anfrage("GET", "/api/ladungen.csv?zeit=2026-01")[0] == 200
    assert app.anfrage("GET", "/api/fahrt?id=999")[0] == 404
    assert app.sende("/api/ladung", {"id": 999, "kosten": 3})[0] == 404


@pytest.mark.parametrize("pfad, daten", [
    ("/api/fahrt", {"id": 1, "zweck": "urlaub"}), ("/api/fahrt", {"zweck": "privat"}), ("/api/fahrt", [1]),
    ("/api/fahrt", {"id": 1, "notiz": "x" * 301}), ("/api/fahrt", {"id": True, "zweck": None}),
    ("/api/ort", {"name": " ", "art": "sonst", "breite": 1, "laenge": 1}),
    ("/api/ort", {"name": "A", "art": "sonst", "breite": 91, "laenge": 1}),
    ("/api/ladung", {"id": 1, "kosten": -1}), ("/api/ladung", {"id": 1, "kosten": "5"}),
])
def test_ungueltige_aenderungen(app, pfad, daten):  # noqa: F811
    assert app.sende(pfad, daten)[0] == 400
    assert app.anfrage("POST", pfad, daten)[0] == 403  # ohne Header der App


def test_fahrtenbuch_nur_im_eigenen_netz(app):  # noqa: F811
    for pfad in ("/api/monat?zeit=2026-01", "/api/fahrten.csv?zeit=2026", "/api/orte"):
        assert app.anfrage("GET", pfad, Host="pc.netz.ts.net")[0] == 403
        assert app.anfrage("GET", pfad)[0] == 200


def test_demo_ergibt_ein_schluessiges_fahrtenbuch():
    buch, km = demo.baue_fahrtenbuch(MITTWOCH, 30)
    fahrten = buch.fahrten(*ALLES, 46)[::-1]
    assert len(fahrten) > 25 and fahrten[-1]["km_ende"] == km
    assert all(a["km_ende"] == b["km_start"] and a["ende"] <= b["start"] for a, b in zip(fahrten, fahrten[1:]))
    auto = demo.DemoAuto(lambda: MITTWOCH, km)
    assert lese_umfeld(auto.status()).km == km
