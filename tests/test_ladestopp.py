"""Tests zu den Regeln 1 bis 7. Kein Test darf das Netzwerk benutzen."""

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from ladestopp import __main__ as programm
from ladestopp import netz, steuerung
from ladestopp.einstellungen import (Konfig, KonfigFehler, lade_geheimnisse, lade_konfig,
                                     lade_zustand, speichere_zustand)
from ladestopp.logik import FeldFehler, Zustand, lese_status

FIN = "TESTFAHRZEUG12345"
TOPIC = "geheimes-test-topic"
MITTWOCH = datetime(2026, 1, 7, 10, 0, tzinfo=timezone.utc)
FREITAG = MITTWOCH + timedelta(days=2)
KONFIG = Konfig(300, (80, 80, 80, 80, 100, 80, 80), "http://localhost:5000", "https://ntfy.sh")
PROJEKT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def netzwerk_gesperrt(monkeypatch):
    def verboten(*args, **kwargs):
        pytest.fail("Ein Test wollte das echte Netzwerk benutzen.")
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", verboten)


def antwort(level=70, status="InProgress", stand=MITTWOCH, plugged=True, rest=None, ladezeit=None):
    return {"energy": [
        {"type": "Fuel", "level": 0, "charging": None},
        {"type": "Electric", "level": level, "updated_at": str(stand),
         "charging": {"status": status, "plugged": plugged, "remaining_time": rest,
                      "next_delayed_time": ladezeit}},
    ]}


class Fahrt:
    """Führt Zyklen mit simuliertem Auto und simuliertem ntfy aus und merkt sich alles Gesendete."""

    def __init__(self, zustand=None, start=MITTWOCH):
        self.zustand = zustand or Zustand()
        self.jetzt = start
        self.stopps = 0
        self.wecken = self.starts = 0
        self.wartezeiten = []
        self.meldungen = []
        self.stopp_fehler = self.ntfy_fehler = self.wecken_fehler = False

    def status(self):
        if isinstance(self.naechste, Exception):
            raise self.naechste
        return self.naechste

    def stoppe(self):
        self.stopps += 1
        if self.stopp_fehler:
            raise netz.NetzFehler("Zeitüberschreitung")

    def lade_ab(self, zeit):
        self.wartezeiten.append(zeit)

    def starte(self):
        self.starts += 1

    def wecke(self):
        self.wecken += 1
        if self.wecken_fehler:
            raise netz.NetzFehler("Abruflimit")

    def sende(self, titel, text):
        if self.ntfy_fehler:
            raise netz.NetzFehler("ntfy ist nicht erreichbar.")
        self.meldungen.append((titel, text))

    def abruf(self, level=70, status="InProgress", alter=0, minuten=5, plugged=True, fehler=None, rest=None, ladezeit=None):
        stand = self.jetzt - timedelta(minutes=alter)
        self.naechste = fehler or antwort(level, status, stand, plugged, rest, ladezeit)
        self.zustand = steuerung.zyklus(self, self, self.zustand, KONFIG, self.jetzt, lambda z: None)
        self.jetzt += timedelta(minutes=minuten)

    @property
    def titel(self):
        return [t for t, _ in self.meldungen]


# --- Regel 1: Abstand ------------------------------------------------------


def test_intervall_unter_5_minuten_wird_abgelehnt(tmp_path):
    (tmp_path / "config.toml").write_text("[abfrage]\nintervall_minuten = 4", encoding="utf-8")
    with pytest.raises(KonfigFehler, match="intervall_minuten"):
        lade_konfig(tmp_path / "config.toml")


def test_neustart_haelt_den_abstand_ein():
    assert steuerung.wartezeit(None, MITTWOCH, 300) == 0
    assert steuerung.wartezeit(MITTWOCH, MITTWOCH + timedelta(seconds=100), 300) == 200
    assert steuerung.wartezeit(MITTWOCH, MITTWOCH + timedelta(hours=1), 300) == 0
    assert steuerung.wartezeit(MITTWOCH, MITTWOCH - timedelta(days=1), 300) == 300  # Uhr verstellt


# --- Regel 2: Limit je Wochentag -------------------------------------------


def test_mitgelieferte_konfiguration():
    assert lade_konfig(PROJEKT / "config.toml").limits == (80, 80, 80, 80, 100, 80, 80)


def test_eigenes_limit_fuer_einen_wochentag(tmp_path):
    (tmp_path / "config.toml").write_text("[limits]\nstandard = 70\nsonntag = 90", encoding="utf-8")
    assert lade_konfig(tmp_path / "config.toml").limits == (70, 70, 70, 70, 100, 70, 90)


@pytest.mark.parametrize("zeile", ["montag = 0", "montag = 101", 'montag = "80"', "mondtag = 80"])
def test_ungueltige_limits(tmp_path, zeile):
    (tmp_path / "config.toml").write_text(f"[limits]\n{zeile}", encoding="utf-8")
    with pytest.raises(KonfigFehler):
        lade_konfig(tmp_path / "config.toml")


@pytest.mark.parametrize("level, stopps", [(79, 0), (80, 1), (81, 1)])
def test_stopp_erst_ab_80_prozent(level, stopps):
    f = Fahrt()
    f.abruf(level)
    assert f.stopps == stopps


@pytest.mark.parametrize("level", [80, 99, 100])
def test_freitag_100_prozent_sendet_nie_einen_stopp(level):
    f = Fahrt(start=FREITAG)
    f.abruf(level)
    f.abruf(level)
    f.abruf(100, "Finished")
    assert f.stopps == 0 and f.meldungen == []


# --- Regel 3: Stopp, Prüfung, höchstens 3 Versuche -------------------------


@pytest.mark.parametrize("status", ["Stopped", "Finished", "Failure"])
def test_kein_stopp_wenn_das_auto_nicht_laedt(status):
    f = Fahrt()
    f.abruf(90, status)
    assert f.stopps == 0 and f.meldungen == []


def test_stopp_wird_beim_naechsten_abruf_bestaetigt():
    f = Fahrt()
    f.abruf(80)
    assert f.stopps == 1 and f.meldungen == []
    f.abruf(81, "Stopped")
    assert f.stopps == 1
    assert f.titel == ["Laden gestoppt"]
    assert "81 %" in f.meldungen[0][1] and "Auto umparken" in f.meldungen[0][1]


def test_hoechstens_drei_versuche_dann_meldung():
    f = Fahrt()
    for level in (80, 80, 81):
        f.abruf(level)
    assert f.stopps == 3 and f.meldungen == []
    for _ in range(5):
        f.abruf(82)
    assert f.stopps == 3
    assert f.titel == ["Ladestopp fehlgeschlagen"]


def test_fehler_beim_senden_zaehlt_als_versuch():
    f = Fahrt()
    f.stopp_fehler = True
    for _ in range(6):
        f.abruf(85)
    assert f.stopps == 3
    assert f.titel == ["Ladestopp fehlgeschlagen"]


def test_fehlgeschlagener_abruf_bestaetigt_nichts_und_kostet_keinen_versuch():
    f = Fahrt()
    f.abruf(80)
    f.abruf(fehler=netz.NetzFehler("weg"))
    assert f.stopps == 1 and f.zustand.versuche == 1 and f.meldungen == []
    f.abruf(80, "Stopped")
    assert f.titel == ["Laden gestoppt"]


# --- Regel 4: Meldungen nur einmal pro Ladevorgang -------------------------


def test_bestaetigung_nur_einmal():
    f = Fahrt()
    f.abruf(80)
    for _ in range(5):
        f.abruf(80, "Stopped")
    assert f.titel == ["Laden gestoppt"]


def test_abruffehler_meldung_ab_drei_in_folge_und_nur_einmal():
    f = Fahrt()
    fehler = netz.NetzFehler("PSA Car Controller ist nicht erreichbar.")
    f.abruf(fehler=fehler)
    f.abruf(fehler=fehler)
    f.abruf(70)  # unterbricht die Folge
    f.abruf(fehler=fehler)
    f.abruf(fehler=fehler)
    assert f.meldungen == []
    f.abruf(fehler=fehler)
    f.abruf(fehler=fehler)
    f.abruf(70)
    for _ in range(4):
        f.abruf(fehler=fehler)
    assert f.titel == ["Statusabruf fehlgeschlagen"]


def test_meldung_wird_nachgeholt_wenn_ntfy_ausfaellt():
    f = Fahrt()
    f.abruf(80)
    f.ntfy_fehler = True
    f.abruf(80, "Stopped")
    assert f.meldungen == []
    f.ntfy_fehler = False
    f.abruf(80, "Stopped")
    f.abruf(80, "Stopped")
    assert f.titel == ["Laden gestoppt"]


def test_verspaetete_bestaetigung_nach_fehlschlag():
    f = Fahrt()
    for _ in range(4):
        f.abruf(80, alter=30)
    f.abruf(83, "Stopped")
    assert f.titel == ["Ladestopp fehlgeschlagen", "Laden gestoppt"]
    assert "30 Minuten alt" in f.meldungen[0][1]


def test_neuer_ladevorgang_meldet_wieder():
    f = Fahrt()
    for _ in range(2):
        f.abruf(80)
        f.abruf(80, "Stopped")
        f.abruf(80, "Disconnected", plugged=False)
    assert f.stopps == 2
    assert f.titel == ["Laden gestoppt"] * 2


def test_abstecken_nach_stopp_meldet_kein_umparken():
    f = Fahrt()
    f.abruf(80)
    f.abruf(80, "Disconnected", plugged=False)
    assert f.meldungen == []


# --- Regel 5: Selbst neu gestartet -----------------------------------------


def test_nach_eigenem_neustart_kein_stopp_bis_zum_abstecken():
    f = Fahrt()
    f.abruf(80)
    f.abruf(80, "Stopped")
    for level in (81, 85, 90):
        f.abruf(level)
    assert f.stopps == 1
    f.abruf(90, "Disconnected", plugged=False)
    f.abruf(85)
    assert f.stopps == 2


def test_regel_5_uebersteht_einen_programmneustart(tmp_path):
    f = Fahrt()
    f.abruf(80, alter=25)
    f.abruf(80, "Stopped")
    datei = tmp_path / "zustand.json"
    speichere_zustand(datei, f.zustand)
    geladen = lade_zustand(datei)
    assert geladen == f.zustand

    g = Fahrt(geladen, f.jetzt)
    g.abruf(85, alter=25)
    g.abruf(86, "Stopped")
    assert g.stopps == 0 and g.wecken == 0 and g.meldungen == []


@pytest.mark.parametrize("inhalt", ["kaputt", "[]", '{"stopp": "x"}', '{"letzter_abruf": 5}'])
def test_beschaedigte_zustandsdatei(tmp_path, inhalt):
    datei = tmp_path / "zustand.json"
    datei.write_text(inhalt, encoding="utf-8")
    assert lade_zustand(datei) == Zustand()


# --- Regel 6: Aufwecken ----------------------------------------------------


@pytest.mark.parametrize("alter, status, wecken", [
    (20, "InProgress", 0), (21, "InProgress", 1), (300, "Stopped", 0), (300, "Disconnected", 0),
])
def test_aufwecken_nur_bei_altem_stand_waehrend_des_ladens(alter, status, wecken):
    f = Fahrt()
    f.abruf(50, status, alter=alter)
    assert f.wecken == wecken


def test_hoechstens_einmal_pro_stunde_aufwecken_auch_bei_fehler():
    f = Fahrt()
    f.wecken_fehler = True
    for _ in range(12):  # 0 bis 55 Minuten
        f.abruf(50, alter=30)
    assert f.wecken == 1
    f.abruf(50, alter=30)  # 60 Minuten
    assert f.wecken == 2


def test_weckpause_gilt_auch_ueber_das_abstecken_hinweg():
    f = Fahrt()
    f.abruf(50, alter=30)
    f.abruf(50, "Disconnected")
    f.abruf(50, alter=30)
    assert f.wecken == 1


# --- Regel 7: Fehler beenden das Programm nicht ----------------------------


class Ende(BaseException):
    pass


def test_dauerbetrieb_ueberlebt_alle_fehler():
    folge = [netz.NetzFehler("weg"), RuntimeError("unerwartet"), None, "Unsinn", antwort(50)]
    pausen, gelesen = [], []

    class Auto:
        def status(self):
            if not folge:
                raise Ende
            wert = folge.pop(0)
            gelesen.append(wert)
            if isinstance(wert, Exception):
                raise wert
            return wert

    zeit = [0.0]

    def hole(rest):  # kein Auftrag, die Zeit vergeht
        pausen.append(rest)
        zeit[0] += rest

    s = steuerung.Steuerung(Auto(), None, Zustand(), KONFIG, lambda z: None, None, uhr=lambda: MITTWOCH)
    with pytest.raises(Ende):
        s.laufe(monoton=lambda: zeit[0], hole=hole)
    assert len(gelesen) == 5
    assert pausen == [300] * 5


class Sitzung:
    """Ersatz für requests.Session."""

    def __init__(self, ergebnis):
        self.ergebnis = ergebnis
        self.aufrufe = []

    def request(self, methode, url, **kwargs):
        self.aufrufe.append((methode, url, kwargs.get("json")))
        if isinstance(self.ergebnis, Exception):
            raise self.ergebnis
        return self.ergebnis


def http(code=200, text="true"):
    r = requests.Response()
    r.status_code = code
    r._content = text.encode()
    r.url = f"http://localhost:5000/get_vehicleinfo/{FIN}"
    return r


@pytest.mark.parametrize("ergebnis", [
    requests.ConnectionError(f"/get_vehicleinfo/{FIN} {TOPIC}"),
    requests.Timeout(f"/get_vehicleinfo/{FIN} {TOPIC}"),
    requests.exceptions.ChunkedEncodingError(f"{FIN} {TOPIC}"),
    http(500, FIN),
    http(200, "<html>"),
])
def test_netzfehler_ohne_fin_und_topic_in_log_und_meldung(ergebnis, caplog):
    caplog.set_level(logging.DEBUG)
    f = Fahrt()
    auto = netz.Auto("http://localhost:5000", FIN, Sitzung(ergebnis))
    for _ in range(3):
        f.zustand = steuerung.zyklus(auto, f, f.zustand, KONFIG, f.jetzt, lambda z: None)
    assert f.titel == ["Statusabruf fehlgeschlagen"]
    alles = caplog.text + str(f.meldungen)
    assert FIN not in alles and TOPIC not in alles


def test_ntfy_fehler_ohne_topic():
    with pytest.raises(netz.NetzFehler) as fehler:
        netz.Ntfy("https://ntfy.sh", TOPIC, Sitzung(requests.ConnectionError(TOPIC))).sende("a", "b")
    assert TOPIC not in str(fehler.value)


def test_formatter_schwaerzt_auch_tracebacks():
    try:
        raise RuntimeError(f"{FIN} {TOPIC}")
    except RuntimeError:
        import sys
        eintrag = logging.LogRecord("x", logging.ERROR, "", 0, FIN, None, sys.exc_info())
    text = programm.SchwaerzenderFormatter((FIN, TOPIC)).format(eintrag)
    assert "RuntimeError" in text and FIN not in text and TOPIC not in text


# --- Schnittstellen --------------------------------------------------------


def test_nur_die_drei_erlaubten_aufrufe():
    sitzung = Sitzung(http())
    auto = netz.Auto("http://localhost:5000/", FIN, sitzung)
    auto.status()
    auto.stoppe()
    auto.wecke()
    assert [(m, u) for m, u, _ in sitzung.aufrufe] == [
        ("GET", f"http://localhost:5000/get_vehicleinfo/{FIN}"),
        ("GET", f"http://localhost:5000/charge_now/{FIN}/0"),
        ("GET", f"http://localhost:5000/wakeup/{FIN}"),
    ]


def test_abruflimit_beim_aufwecken_wird_erkannt():
    sitzung = Sitzung(http(text='{"error": "Wakeup rate limit exceeded"}'))
    with pytest.raises(netz.NetzFehler, match="Abruflimit"):
        netz.Auto("http://localhost:5000", FIN, sitzung).wecke()


def test_ntfy_topic_steht_nicht_in_der_url():
    sitzung = Sitzung(http())
    netz.Ntfy("https://ntfy.sh", TOPIC, sitzung).sende("Titel", "Text")
    assert sitzung.aufrufe == [
        ("POST", "https://ntfy.sh/", {"topic": TOPIC, "title": "Titel", "message": "Text"})]


def test_status_auslesen():
    s = lese_status(antwort(80, stand="2026-01-07 10:00:00+00:00"))
    assert (s.ladestand, s.ladezustand, s.eingesteckt, s.stand) == (80, "InProgress", True, MITTWOCH)


def test_zeitstempel_ersatzfeld_und_fehlend():
    daten = antwort()
    strom = daten["energy"][1]
    strom["updated_at"] = None
    assert lese_status(daten).stand is None
    strom["created_at"] = "2026-01-07T10:00:00"  # ohne Zeitzone gilt UTC
    assert lese_status(daten).stand == MITTWOCH


@pytest.mark.parametrize("aendern, feld", [
    (lambda d: d.pop("energy"), "energy"),
    (lambda d: d["energy"].pop(1), "Electric"),
    (lambda d: d["energy"][1].pop("level"), "level"),
    (lambda d: d["energy"][1].update(level=None), "level"),
    (lambda d: d["energy"][1].pop("charging"), "charging"),
    (lambda d: d["energy"][1]["charging"].pop("status"), "charging.status"),
    (lambda d: d["energy"][1]["charging"].update(status="Neu"), "unbekannten Wert"),
])
def test_fehlende_felder_werden_benannt(aendern, feld):
    daten = antwort()
    aendern(daten)
    with pytest.raises(FeldFehler, match=feld):
        lese_status(daten)


def test_env_datei(tmp_path):
    env = tmp_path / ".env"
    with pytest.raises(KonfigFehler, match=".env.example"):
        lade_geheimnisse(env)
    env.write_text(f"# Kommentar\nFIN={FIN}\nNTFY_TOPIC='{TOPIC}'\n", encoding="utf-8")
    assert lade_geheimnisse(env) == (FIN, TOPIC)
    env.write_text("FIN=kurz\nNTFY_TOPIC=x", encoding="utf-8")
    with pytest.raises(KonfigFehler) as fehler:
        lade_geheimnisse(env)
    assert "kurz" not in str(fehler.value).lower()


# --- Dry-Run ---------------------------------------------------------------


def test_dry_run_mit_simulation(capsys):
    code = programm.main(["--dry-run", "--simulation", str(PROJEKT / "simulation" / "ladevorgang.json")])
    ausgabe = capsys.readouterr().err
    assert code == 0
    assert ausgabe.count("Würde den Befehl 'Laden stoppen' senden") == 4  # 1 am Mittwoch, 3 am Donnerstag
    assert ausgabe.count("Würde den Befehl 'Auto aufwecken' senden") == 1
    assert ausgabe.count("Würde melden: Laden gestoppt") == 1
    assert ausgabe.count("Würde melden: Ladestopp fehlgeschlagen") == 1
    assert ausgabe.count("Würde melden: Statusabruf fehlgeschlagen") == 1


def test_dry_run_liest_nur_den_status(tmp_path, monkeypatch, capsys):
    """Dry-Run gegen einen (simulierten) Server: nur Status-Abrufe, keine Zustandsdatei."""
    (tmp_path / "config.toml").write_text("", encoding="utf-8")
    (tmp_path / ".env").write_text(f"FIN={FIN}\nNTFY_TOPIC={TOPIC}", encoding="utf-8")
    monkeypatch.setattr(programm, "ORDNER", tmp_path)
    urls = []

    def request(self, methode, url, **kwargs):
        urls.append(url)
        return http(text='{"energy": [{"type": "Electric", "level": 90, '
                         '"updated_at": "2020-01-01 00:00:00+00:00", '
                         '"charging": {"status": "InProgress", "plugged": true}}]}')

    class Server:
        shutdown = server_close = lambda self: None

    echte_schleife = steuerung.Steuerung.laufe

    def laufe(self):
        zeit = [0.0]

        def hole(rest):
            if len(urls) == 5:
                raise KeyboardInterrupt
            zeit[0] += rest

        self.bearbeite(steuerung.Auftrag("stopp"))  # Auch "Jetzt stoppen" darf nichts senden.
        self.bearbeite(steuerung.Auftrag("limits", {"limits": [70] * 7}))
        echte_schleife(self, monoton=lambda: zeit[0], hole=hole)

    monkeypatch.setattr(programm.webserver, "starte", lambda s, port: Server())
    monkeypatch.setattr(steuerung.Steuerung, "laufe", laufe)
    monkeypatch.setattr(requests.Session, "request", request)
    assert programm.main(["--dry-run"]) == 0
    assert len(urls) == 5 and all("/get_vehicleinfo/" in u for u in urls)
    assert sorted(p.name for p in tmp_path.iterdir()) == [".env", "config.toml"]
    ausgabe = capsys.readouterr().err
    assert "Würde den Befehl 'Laden stoppen' senden" in ausgabe
    assert FIN not in ausgabe and TOPIC not in ausgabe


def test_simulation_nur_mit_dry_run():
    with pytest.raises(SystemExit):
        programm.main(["--simulation", "x.json"])
