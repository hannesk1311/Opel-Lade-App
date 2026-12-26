"""Tests zu App, Zielzeit und Aufträgen. Der Webserver läuft dabei nur auf 127.0.0.1."""

import http.client
import json
import threading
import time
from datetime import datetime, timedelta

import pytest

from ladestopp import netz, steuerung, webserver
from ladestopp.einstellungen import lade_zustand, mit_app_limits, schreibe_json, speichere_zustand
from ladestopp.logik import Abgelehnt, Wecken, Zustand, frage_ab, setze_ziel, stopp_von_hand
from ladestopp.steuerung import Auftrag, Steuerung, naechster_zeitpunkt
from test_ladestopp import (FIN, FREITAG, KONFIG, MITTWOCH, TOPIC, Fahrt, Sitzung, antwort, http as antwort_http,
                            netzwerk_gesperrt)  # noqa: F401  (Fixture gilt damit auch hier)


def auftrag(f, neu_und_aktionen):
    """Führt einen App-Auftrag auf der simulierten Fahrt aus."""
    f.zustand, aktionen = neu_und_aktionen
    for _ in aktionen:
        f.stoppe()


# --- Jetzt stoppen ---------------------------------------------------------


@pytest.mark.parametrize("start, level", [(FREITAG, 90), (MITTWOCH, 60)])
def test_handstopp_unabhaengig_vom_limit(start, level):
    f = Fahrt(start=start)
    f.abruf(level)
    auftrag(f, stopp_von_hand(f.zustand, f.jetzt))
    assert f.stopps == 1
    f.jetzt += timedelta(minutes=5)
    f.abruf(level)
    f.abruf(level)
    f.abruf(level)
    f.abruf(level)
    assert f.stopps == 3 and f.titel == ["Ladestopp fehlgeschlagen"]


def test_abruf_kurz_nach_handstopp_zaehlt_nicht_als_fehlschlag():
    f = Fahrt()
    f.abruf(60)
    auftrag(f, stopp_von_hand(f.zustand, f.jetzt))
    f.jetzt += timedelta(seconds=10)
    f.abruf(60)
    assert f.stopps == 1
    f.abruf(60, "Stopped")
    assert f.titel == ["Laden gestoppt"]


def test_handstopp_nach_bestaetigtem_stopp_und_eigenem_neustart():
    f = Fahrt()
    f.abruf(80)
    f.abruf(80, "Stopped")
    f.abruf(82)
    auftrag(f, stopp_von_hand(f.zustand, f.jetzt))
    f.jetzt += timedelta(minutes=5)
    f.abruf(82, "Stopped")
    f.abruf(83)
    assert f.stopps == 2 and f.titel == ["Laden gestoppt"] * 2


def test_handstopp_wird_abgelehnt():
    f = Fahrt()
    f.abruf(60, "Disconnected")
    with pytest.raises(Abgelehnt, match="nicht angesteckt"):
        stopp_von_hand(f.zustand, f.jetzt)
    f.abruf(60)
    auftrag(f, stopp_von_hand(f.zustand, f.jetzt))
    with pytest.raises(Abgelehnt, match="schon gesendet"):
        stopp_von_hand(f.zustand, f.jetzt)


# --- Ziel und Zielzeit -----------------------------------------------------


def test_heute_voll_laden_gilt_nur_fuer_einen_ladevorgang():
    f = Fahrt()
    f.abruf(50, "Disconnected")
    f.zustand, _ = setze_ziel(f.zustand, 100, None)
    f.abruf(50, "Disconnected")  # vor dem Anstecken gesetzt: bleibt erhalten
    f.abruf(85)
    f.abruf(99)
    assert f.stopps == 0 and f.zustand.ziel == 100
    f.abruf(99, "Disconnected")
    assert f.zustand.ziel is None
    f.abruf(85)
    assert f.stopps == 1


def test_ziel_90_stoppt_bei_90():
    f = Fahrt()
    f.zustand, _ = setze_ziel(f.zustand, 90, None)
    f.abruf(89)
    assert f.stopps == 0
    f.abruf(90)
    assert f.stopps == 1


def test_neues_ziel_greift_nach_bestaetigtem_stopp_wieder():
    f = Fahrt()
    f.abruf(80)
    f.abruf(80, "Stopped")
    f.zustand, _ = setze_ziel(f.zustand, 90, None)
    f.abruf(85)
    assert f.stopps == 1
    f.abruf(90)
    f.abruf(90, "Stopped")
    assert f.stopps == 2 and f.titel == ["Laden gestoppt"] * 2


def test_hoeheres_ziel_waehrend_ein_stopp_geprueft_wird():
    f = Fahrt()
    f.abruf(80)
    f.zustand, _ = setze_ziel(f.zustand, 100, None)
    f.abruf(81)  # Der Stopp hat nicht gewirkt und ist jetzt auch nicht mehr gewollt.
    assert f.stopps == 1 and f.zustand.versuche == 0
    auftrag(f, stopp_von_hand(f.zustand, f.jetzt))
    assert f.stopps == 2


def test_warnung_wenn_die_zielzeit_nicht_reicht_nur_einmal():
    f = Fahrt()
    f.zustand, _ = setze_ziel(f.zustand, 90, MITTWOCH + timedelta(hours=1))
    for level in (50, 51, 52, 53, 54):  # 12 % pro Stunde, bis 90 % also über 3 Stunden
        f.abruf(level)
    assert f.titel == ["Zielzeit wird nicht erreicht"]
    assert "90 % bis 11:00" in f.meldungen[0][1] and "fertig um 13:" in f.meldungen[0][1]


def test_keine_warnung_wenn_die_zeit_reicht():
    f = Fahrt()
    f.zustand, _ = setze_ziel(f.zustand, 60, MITTWOCH + timedelta(minutes=75))
    for level in range(50, 60):
        f.abruf(level)
    assert f.meldungen == []


def test_warnung_wenn_zur_zielzeit_nicht_geladen_wurde():
    f = Fahrt()
    f.zustand, _ = setze_ziel(f.zustand, 90, MITTWOCH + timedelta(minutes=7))
    for _ in range(4):
        f.abruf(50, "Stopped")
    assert f.titel == ["Zielzeit wird nicht erreicht"]


def test_uhrzeit_heute_oder_morgen():
    jetzt = datetime(2026, 1, 7, 14, 0).astimezone()
    assert naechster_zeitpunkt(15, 30, jetzt) == datetime(2026, 1, 7, 15, 30).astimezone()
    assert naechster_zeitpunkt(6, 0, jetzt) == datetime(2026, 1, 8, 6, 0).astimezone()


# --- Jetzt abfragen --------------------------------------------------------


def test_jetzt_abfragen_hoechstens_alle_5_minuten():
    z, aktionen = frage_ab(Zustand(), MITTWOCH)
    assert aktionen == [Wecken()]
    with pytest.raises(Abgelehnt, match="in 2 Min"):
        frage_ab(z, MITTWOCH + timedelta(minutes=3, seconds=30))
    assert frage_ab(z, MITTWOCH + timedelta(minutes=5))[1] == [Wecken()]


@pytest.mark.parametrize("wecken_fehler", [False, True])
def test_jetzt_abfragen_ueber_http(app, monkeypatch, wecken_fehler):
    monkeypatch.setattr(steuerung, "ANTWORTZEIT_S", 0.3)
    app.fahrt.wecken_fehler = wecken_fehler
    app.anfrage("GET", "/api/status")
    antwort_ = json.loads(app.sende("/api/abfrage")[1])
    assert antwort_["status"]["abfrage_laeuft"] and bool(antwort_["fehler"]) == wecken_fehler
    assert app.fahrt.wecken == 1 and app.fahrt.abrufe == 1
    time.sleep(0.8)
    assert app.fahrt.abrufe == 2 and not app.ansicht()["abfrage_laeuft"]
    assert "Gerade erst" in json.loads(app.sende("/api/abfrage")[1])["fehler"]
    time.sleep(0.4)
    assert app.fahrt.wecken == 1 and app.fahrt.abrufe == 2


# --- Kontrolle kurz nach einem Befehl --------------------------------------


def abrufzeiten(f, antworten, auftraege=()):
    """Lässt die Schleife mit einer Kunstuhr laufen. Liefert die Sekunden, zu denen abgerufen wurde."""
    zeit, zeiten = [0.0], []
    antworten, auftraege = iter(antworten), dict(auftraege)

    def status():
        zeiten.append(zeit[0])
        try:
            return next(antworten)
        except StopIteration:
            raise Ende from None

    f.status = status
    s = Steuerung(f, f, Zustand(), KONFIG, lambda z: None, lambda l: None,
                  uhr=lambda: MITTWOCH + timedelta(seconds=zeit[0]))

    def hole(rest):
        for wann in sorted(auftraege):
            if zeit[0] <= wann <= zeit[0] + rest:
                zeit[0] = wann
                return auftraege.pop(wann)
        zeit[0] += rest

    with pytest.raises(Ende):
        s.laufe(monoton=lambda: zeit[0], hole=hole)
    return zeiten


def test_stopp_wird_nach_45_sekunden_geprueft():
    f = Fahrt()
    assert abrufzeiten(f, [antwort(80), antwort(80, "Stopped"), antwort(80, "Stopped")]) == [0, 45, 345, 645]
    assert f.stopps == 1 and f.titel == ["Laden gestoppt"]


def test_handstopp_wird_nach_45_sekunden_geprueft():
    f = Fahrt()
    zeiten = abrufzeiten(f, [antwort(60), antwort(60, "Stopped")], {100: Auftrag("stopp")})
    assert zeiten == [0, 145, 445] and f.titel == ["Laden gestoppt"]


def test_ohne_befehl_bleibt_es_bei_5_minuten():
    assert abrufzeiten(Fahrt(), [antwort(60)] * 3) == [0, 300, 600, 900]


def test_wirkungsloser_stopp_bleibt_bei_drei_versuchen():
    f = Fahrt()
    abrufzeiten(f, [antwort(80, stand=MITTWOCH + timedelta(hours=1))] * 12)
    assert f.stopps == 3 and f.titel == ["Ladestopp fehlgeschlagen"]


# --- Speichern -------------------------------------------------------------


def test_ziel_und_verlauf_ueberstehen_einen_neustart(tmp_path):
    f = Fahrt()
    f.zustand, _ = setze_ziel(f.zustand, 85, MITTWOCH + timedelta(hours=5))
    f.abruf(85)
    f.abruf(85, "Stopped")
    speichere_zustand(tmp_path / "z.json", f.zustand)
    assert lade_zustand(tmp_path / "z.json") == f.zustand
    assert f.zustand.verlauf[0]["titel"] == "Laden gestoppt"


def test_app_limits_gehen_vor(tmp_path):
    datei = tmp_path / "app-limits.json"
    assert mit_app_limits(KONFIG, datei) == KONFIG
    schreibe_json(datei, [70] * 7)
    assert mit_app_limits(KONFIG, datei).limits == (70,) * 7
    datei.write_text("[1, 2]", encoding="utf-8")
    assert mit_app_limits(KONFIG, datei) == KONFIG


def test_nicht_zugestellte_meldung_steht_einmal_im_verlauf():
    f = Fahrt()
    f.abruf(80)
    f.ntfy_fehler = True
    f.abruf(80, "Stopped")
    f.abruf(80, "Stopped")
    assert [e["gesendet"] for e in f.zustand.verlauf] == [False]
    f.ntfy_fehler = False
    f.abruf(80, "Stopped")
    assert [e["gesendet"] for e in f.zustand.verlauf] == [True]


# --- Webserver -------------------------------------------------------------


class Ende(BaseException):
    pass


@pytest.fixture
def app():
    """Echter Webserver auf einem freien Port mit simuliertem Auto."""
    f = Fahrt()
    f.naechste = antwort(70, stand=MITTWOCH)
    f.gespeicherte_limits, f.abrufe = [], 0
    status = f.status

    def gezaehlt():
        f.abrufe += 1
        return status()

    f.status = gezaehlt
    s = Steuerung(f, f, Zustand(), KONFIG, lambda z: None, f.gespeicherte_limits.append,
                   uhr=lambda: MITTWOCH.astimezone())
    s.fahrt = f
    server = webserver.starte(s, 0)
    ende = threading.Event()

    def hole(rest):
        if ende.is_set():
            raise Ende
        return s._hole_auftrag(0.02)

    def lauf():
        try:
            s.laufe(hole=hole)
        except Ende:
            pass

    faden = threading.Thread(target=lauf)
    faden.start()

    def anfrage(methode, pfad, daten=None, **kopf):
        v = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        kopf = {k.replace("_", "-"): w for k, w in kopf.items()}
        v.request(methode, pfad, None if daten is None else json.dumps(daten), kopf)
        r = v.getresponse()
        inhalt = r.read()
        v.close()
        return r.status, inhalt

    s.anfrage = anfrage
    s.sende = lambda pfad, daten=None: anfrage("POST", pfad, daten or {}, X_Ladestopp="1")
    yield s
    ende.set()
    faden.join(5)
    server.shutdown()
    server.server_close()


def test_app_loest_keine_zusaetzlichen_abrufe_aus(app):
    for _ in range(20):
        assert app.anfrage("GET", "/api/status")[0] == 200
    app.sende("/api/ziel", {"ziel": 90})
    app.sende("/api/stopp")
    assert app.fahrt.abrufe == 1


def test_auftraege_ueber_http(app):
    app.anfrage("GET", "/api/status")
    code, inhalt = app.sende("/api/ziel", {"ziel": 90, "bis": "15:30"})
    status = json.loads(inhalt)["status"]
    assert code == 200 and status["ziel"] == 90 and status["limit"] == 90 and "15:30" in status["bis"]
    status = json.loads(app.sende("/api/ziel", {"ziel": None})[1])["status"]
    assert status["ziel"] is None and status["limit"] == 80
    app.sende("/api/limits", {"limits": [60] * 7})
    assert app.fahrt.gespeicherte_limits == [[60] * 7]
    antwort_ = json.loads(app.sende("/api/stopp")[1])
    assert antwort_["fehler"] is None and antwort_["status"]["stopp_wird_geprueft"]
    assert app.fahrt.stopps == 1


def test_fehler_beim_handstopp_kommt_in_der_app_an(app):
    app.fahrt.stopp_fehler = True
    assert "noch einmal versucht" in json.loads(app.sende("/api/stopp")[1])["fehler"]


@pytest.mark.parametrize("pfad, daten", [
    ("/api/ziel", {"ziel": 101}), ("/api/ziel", {"ziel": "80"}), ("/api/ziel", {"ziel": 80, "bis": "25:00"}),
    ("/api/ziel", {"ziel": 80, "bis": 5}), ("/api/limits", {"limits": [80]}), ("/api/limits", {}), ("/api/limits", [1]),
])
def test_ungueltige_auftraege(app, pfad, daten):
    assert app.anfrage("POST", pfad, daten, X_Ladestopp="1")[0] == 400


def test_fremde_zugriffe_werden_abgewiesen(app):
    assert app.anfrage("POST", "/api/stopp", {})[0] == 403  # ohne Header der App
    assert app.anfrage("GET", "/api/status", Host="boese.example")[0] == 403
    assert app.anfrage("GET", "/api/status", Host="pc.netz.ts.net")[0] == 403  # z. B. Funnel
    assert app.anfrage("GET", "/api/status", X_Forwarded_For="1.2.3.4")[0] == 403
    assert app.anfrage("GET", "/api/status", Host="pc.netz.ts.net", Tailscale_User_Login="ich")[0] == 200
    assert app.anfrage("GET", "/../config.toml")[0] == 404
    assert app.fahrt.stopps == 0


def test_app_dateien_werden_ausgeliefert(app):
    for pfad in webserver.DATEIEN:
        code, inhalt = app.anfrage("GET", pfad)
        assert code == 200 and inhalt


def test_antworten_ohne_fin_und_topic():
    auto = netz.Auto("http://localhost:5000", FIN, Sitzung(antwort_http(500, FIN)))
    s = Steuerung(auto, netz.Ntfy("https://ntfy.sh", TOPIC, Sitzung(antwort_http(500))), Zustand(), KONFIG,
                  lambda z: None, lambda l: None, uhr=lambda: MITTWOCH)
    s.bearbeite(Auftrag("stopp"))
    ruhe = iter([0, 0, 300, 300, 600, 600, 900])

    def hole(rest):
        raise Ende

    with pytest.raises((Ende, StopIteration)):
        s.laufe(monoton=lambda: next(ruhe), hole=hole)
    text = json.dumps(s.ansicht())
    assert "HTTP 500" in text and FIN not in text and TOPIC not in text


def test_zweite_instanz_bekommt_den_port_nicht(app):
    server = webserver.starte(app, 0)
    try:
        with pytest.raises(OSError):
            webserver.starte(app, server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
