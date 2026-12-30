"""Tests zu Klima, Wochenplan und den übrigen Befehlen an das Auto."""

import json
from dataclasses import asdict, replace
from datetime import datetime, timedelta

import pytest

from ladestopp import netz
from ladestopp.einstellungen import (AppEinstellungen, lade_app_einstellungen, lade_zustand, schreibe_json,
                                     speichere_zustand)
from ladestopp.klima import laeuft, naechster_start, pruefe
from ladestopp.logik import Zustand, setze_ziel
from ladestopp.steuerung import Auftrag, Steuerung
from ladestopp.umfeld import Umfeld
from test_app import app  # noqa: F401
from test_ladestopp import FIN, KONFIG, Fahrt, Sitzung, antwort, http, netzwerk_gesperrt  # noqa: F401

FRUEH = datetime(2026, 1, 7, 6, 0).astimezone()  # Mittwoch
PLAN = AppEinstellungen(klima_an=True, klima_zeiten=("07:15",) * 5 + (None, None))


def um(stunde, minute=0, tage=0):
    return datetime(2026, 1, 7, stunde, minute).astimezone() + timedelta(days=tage)


class KlimaAuto(Fahrt):
    def __init__(self):
        super().__init__()
        self.naechste = antwort(70, "Disconnected", stand=FRUEH, plugged=False)
        self.gesendet, self.fehler = [], None

    def klima(self, an, trotzdem=False):
        self.gesendet.append((an, trotzdem))
        if self.fehler:
            raise self.fehler

    def hupe(self):
        self.gesendet.append("hupe")

    def sende(self, titel, text):
        self.meldungen.append((titel, text))


class Lauf:
    """Schleife mit Kunstuhr ab 6 Uhr."""

    def __init__(self, einstellungen=PLAN, zustand=None):
        self.auto, self.zeit = KlimaAuto(), 0.0
        self.s = Steuerung(self.auto, self.auto, zustand or Zustand(), KONFIG, lambda z: None, lambda l: None,
                           uhr=lambda: FRUEH + timedelta(seconds=self.zeit), einstellungen=einstellungen)
        self.wann = []
        klima = self.auto.klima
        self.auto.klima = lambda *a: (self.wann.append(self.zeit / 60), klima(*a))

    def bis(self, minuten, aktion=None):
        class Ende(BaseException):
            pass

        def hole(rest):
            if self.zeit >= minuten * 60:
                raise Ende
            self.zeit += rest
            if aktion:
                aktion(self)

        with pytest.raises(Ende):
            self.s.laufe(monoton=lambda: self.zeit, hole=hole)
        return self


# --- Wochenplan ------------------------------------------------------------


def test_naechste_abfahrt():
    assert naechster_start(Zustand(), PLAN, FRUEH) == (um(6, 55), um(7, 15))
    assert naechster_start(Zustand(), PLAN, um(7, 15)) == (um(6, 55, 1), um(7, 15, 1))
    assert naechster_start(Zustand(), PLAN, um(8, 0, 2)) == (um(6, 55, 5), um(7, 15, 5))  # Freitag, dann Montag
    assert naechster_start(Zustand(), replace(PLAN, klima_an=False), FRUEH) is None
    assert naechster_start(Zustand(), replace(PLAN, klima_zeiten=(None,) * 7), FRUEH) is None


def test_ziel_mit_uhrzeit_klimatisiert_auch_ohne_plan():
    z, _ = setze_ziel(Zustand(), 90, um(8), FRUEH, klima=True)
    assert naechster_start(z, AppEinstellungen(), FRUEH) == (um(7, 40), um(8))
    assert naechster_start(z, PLAN, FRUEH)[1] == um(7, 15)
    z, _ = setze_ziel(z, None, None, FRUEH)
    assert not z.klima_zum_ziel and naechster_start(z, AppEinstellungen(), FRUEH) is None


def test_klimatisiert_einmal_puenktlich():
    lauf = Lauf().bis(180)
    assert lauf.wann == [55] and lauf.auto.gesendet == [(True, False)]


def test_nach_neustart_nicht_noch_einmal(tmp_path):
    lauf = Lauf().bis(60)
    speichere_zustand(tmp_path / "z.json", lauf.s.zustand)
    zustand = lade_zustand(tmp_path / "z.json")
    assert zustand == lauf.s.zustand
    zweiter = Lauf(zustand=zustand)
    zweiter.zeit = 60 * 60
    assert zweiter.bis(180).wann == []


def test_pc_wacht_erst_kurz_vor_der_abfahrt_auf():
    lauf = Lauf()
    lauf.zeit = 70 * 60
    assert lauf.bis(120).wann == [70]
    spaet = Lauf()
    spaet.zeit = 76 * 60
    assert spaet.bis(120).wann == []


def test_unterwegs_wird_nicht_klimatisiert():
    lauf = Lauf()
    lauf.auto.naechste |= {"kinetic": {"moving": True}}
    lauf.auto.naechste["energy"][1]["updated_at"] = None
    assert lauf.bis(120).wann == [] and lauf.auto.meldungen == []


def test_plan_versucht_es_fuenfmal_und_meldet_dann():
    lauf = Lauf()
    lauf.auto.fehler = netz.NetzFehler("PSA Car Controller ist nicht erreichbar.")
    lauf.bis(180)
    assert lauf.wann == [55, 56, 57, 58, 59]
    assert lauf.auto.meldungen == [("Klimatisieren hat nicht geklappt", "PSA Car Controller ist nicht erreichbar.")]


def test_plan_klappt_beim_zweiten_versuch():
    lauf = Lauf()
    lauf.auto.fehler = netz.ProgrammeUnbekannt("noch nicht bekannt")

    def aktion(l):
        if l.wann:
            l.auto.fehler = None

    lauf.bis(70, aktion)
    assert lauf.wann == [55, 56]


# --- Hat es gewirkt? -------------------------------------------------------


def test_anzeige_und_pruefung():
    z = Zustand(klima_an=True, klima_befehl=FRUEH)
    aus = Umfeld(klima="Disabled", klima_zeit=FRUEH - timedelta(hours=3))
    an = Umfeld(klima="Enabled", klima_zeit=FRUEH + timedelta(seconds=30))
    gleich, spaeter = FRUEH + timedelta(minutes=1), FRUEH + timedelta(minutes=6)
    assert laeuft(z, aus, gleich) == "startet" and pruefe(z, aus, gleich) == []
    assert laeuft(z, an, gleich) == "an"
    [meldung] = pruefe(replace(z), aus, spaeter)
    assert "nicht reagiert" in meldung.text
    assert pruefe(z, an, gleich) == [] and z.klima_an is None
    assert pruefe(z, aus, spaeter) == []  # später wieder aus ist kein Fehler
    assert laeuft(Zustand(), None, FRUEH) == "unbekannt"


def test_grund_vom_auto_wird_gemeldet():
    z = Zustand(klima_an=True, klima_befehl=FRUEH)
    alt = Umfeld(klima="Failure", klima_grund="DoorOpened", klima_zeit=FRUEH - timedelta(days=1))
    neu = Umfeld(klima="Failure", klima_grund="LowBattery", klima_zeit=FRUEH + timedelta(seconds=20))
    assert pruefe(z, alt, FRUEH + timedelta(minutes=1)) == []
    assert "Akku ist zu leer" in pruefe(z, neu, FRUEH + timedelta(minutes=1))[0].text


# --- Befehle von Hand ------------------------------------------------------


def test_klima_von_hand_fragt_erst_nach_den_klima_zeiten():
    lauf = Lauf(AppEinstellungen())
    lauf.auto.fehler = netz.ProgrammeUnbekannt("noch nicht bekannt")

    def tippe(**daten):
        auftrag = Auftrag("klima", {"an": True, **daten})
        lauf.s.bearbeite(auftrag)
        return auftrag

    assert "in einer Minute" in tippe().fehler
    lauf.zeit = 20
    assert tippe().code is None
    lauf.zeit = 65
    assert tippe().code == "trotzdem"
    lauf.auto.fehler = None
    assert tippe(trotzdem=True).fehler is None and lauf.auto.gesendet[-1] == (True, True)
    assert lauf.s.ansicht()["klima"]["zustand"] == "startet"


def test_keine_befehle_waehrend_der_fahrt_aber_nach_altem_stand():
    lauf = Lauf(AppEinstellungen())
    lauf.s.umfeld = Umfeld(faehrt=True, km_zeit=FRUEH)
    lauf.zeit = 60
    auftrag = Auftrag("hupe")
    lauf.s.bearbeite(auftrag)
    assert "fährt" in auftrag.fehler and lauf.auto.gesendet == []
    lauf.zeit = 3600
    auftrag = Auftrag("hupe")
    lauf.s.bearbeite(auftrag)
    assert auftrag.fehler is None and lauf.auto.gesendet == ["hupe"]


def test_befehle_an_psa_car_controller():
    sitzung = Sitzung(http(text='{"fehler": null}'))
    auto = netz.Auto("http://localhost:5000/", FIN, sitzung)
    auto.klima(True)
    auto.blinke()
    auto.hupe()
    auto.verriegele()
    auto.entriegele()
    assert [(m, u.removeprefix(f"http://localhost:5000/ladestopp/{FIN}/")) for m, u, _ in sitzung.aufrufe] == [
        ("POST", "klima"), ("POST", "licht"), ("POST", "hupe"), ("POST", "verriegeln"),
        ("POST", "entriegeln")]


@pytest.mark.parametrize("antwort_, art, text", [
    (dict(text='{"fehler": "programme_unbekannt"}'), netz.ProgrammeUnbekannt, "Klima-Zeiten"),
    (dict(text='{"fehler": "keine_verbindung"}'), netz.NetzFehler, "keine Verbindung"),
    (dict(text='{"fehler": "nicht_gesendet"}'), netz.NetzFehler, "nicht gesendet"),
    (dict(text='{"fehler": "unbekannter_befehl"}'), netz.NetzFehler, "starten.py neu"),
    (dict(text="<html>"), netz.NetzFehler, "kein gültiges JSON"),
    (dict(text="[]"), netz.NetzFehler, "nicht gesendet"),
])
def test_fehler_von_psa_car_controller(antwort_, art, text):
    with pytest.raises(art, match=text):
        netz.Auto("http://localhost:5000", FIN, Sitzung(http(**antwort_))).klima(True)


@pytest.mark.parametrize("code", [404, 405])
def test_alte_starten_py_wird_erkannt(code):
    with pytest.raises(netz.NetzFehler, match="starten.py neu"):
        netz.Auto("http://localhost:5000", FIN, Sitzung(http(code))).hupe()


# --- Einstellungen ---------------------------------------------------------


def test_einstellungen_speichern_und_pruefen(tmp_path):
    datei = tmp_path / "e.json"
    assert lade_app_einstellungen(datei) == AppEinstellungen()
    schreibe_json(datei, asdict(PLAN))
    assert lade_app_einstellungen(datei) == PLAN
    for kaputt in ("[]", "{", '{"klima_vorlauf": 500}', '{"klima_zeiten": ["7:15"]}'):
        datei.write_text(kaputt, encoding="utf-8")
        assert lade_app_einstellungen(datei) == AppEinstellungen()


def test_einstellungen_ueber_http(app):  # noqa: F811
    neu = asdict(AppEinstellungen(strompreis=29.5, klima_zeiten=("06:30",) + (None,) * 6, klima_an=True))
    status = json.loads(app.sende("/api/einstellungen", neu)[1])["status"]
    assert status["einstellungen"]["strompreis"] == 29.5 and status["klima"]["abfahrt"].endswith("06:30")
    for falsch in ({"strompreis": -1}, {"strompreis": None}, {"klima_zeiten": ["25:00"] * 7}, {"klima_an": 1}):
        assert app.sende("/api/einstellungen", neu | falsch)[0] == 400
    assert app.sende("/api/klima", {"an": "ja"})[0] == 400
    assert app.sende("/api/motor-starten")[0] == 404


@pytest.mark.parametrize("art, methode", [("verriegeln", "verriegele"), ("entriegeln", "entriegele")])
def test_schloss_ueber_http_nur_aus_der_app(app, art, methode):  # noqa: F811
    gesendet = []
    setattr(app.auto, methode, lambda: gesendet.append(art))
    assert app.anfrage("POST", f"/api/{art}", {})[0] == 403  # ohne Header der App
    assert app.anfrage("GET", f"/api/{art}")[0] == 404
    assert app.anfrage("POST", f"/api/{art}", {}, X_Ladestopp="1", Host="pc.netz.ts.net")[0] == 403
    assert gesendet == []
    assert app.sende(f"/api/{art}")[0] == 200 and gesendet == [art]


@pytest.mark.parametrize("fehler, abrufe", [(None, [0, 100, 400]), (netz.NetzFehler("keine Verbindung"), [0, 300, 600])])
def test_nach_dem_schloss_wird_bald_nachgesehen(fehler, abrufe):
    lauf, gesehen = Lauf(AppEinstellungen()), []
    status = lauf.auto.status
    lauf.auto.status = lambda: (gesehen.append(round(lauf.zeit)), status())[1]

    def entriegele():
        if fehler:
            raise fehler

    lauf.auto.entriegele = entriegele

    class Ende(BaseException):
        pass

    def hole(rest):
        if lauf.zeit > 600:
            raise Ende
        if lauf.zeit == 0:
            lauf.zeit = 55
            return Auftrag("entriegeln")
        lauf.zeit += rest

    with pytest.raises(Ende):
        lauf.s.laufe(monoton=lambda: lauf.zeit, hole=hole)
    assert gesehen[:3] == abrufe
