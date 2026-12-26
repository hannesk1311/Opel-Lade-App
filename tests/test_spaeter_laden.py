"""Tests zum späteren Laden: warten, damit das Ziel erst kurz vor der Zielzeit erreicht ist."""

from datetime import timedelta

import pytest

from ladestopp import netz
from ladestopp.einstellungen import lade_zustand, speichere_zustand
from ladestopp.logik import Abgelehnt, setze_ziel, stopp_von_hand
from test_ladestopp import FIN, MITTWOCH, Fahrt, Sitzung, antwort, http, netzwerk_gesperrt  # noqa: F401
from ladestopp.logik import lese_status

BIS = MITTWOCH + timedelta(hours=15)
# 50 % fehlen bis 100 %, das Auto meldet 5 Stunden: 6 Minuten je Prozent, bis 90 % also 4 Stunden.
# Mit 10 % und 30 Minuten Reserve: 15:00 - 4:24 - 0:30 = 10:06 Stunden nach Beginn.
START = MITTWOCH + timedelta(hours=10, minutes=6)
REST = "PT5H0M"


def wartendes_auto(ziel=90, bis=BIS):
    f = Fahrt()
    f.zustand, _ = setze_ziel(f.zustand, ziel, bis)
    f.abruf(50, rest=REST)
    assert f.wartezeiten == []  # erst beim zweiten gleichen Abruf
    f.abruf(50, rest=REST)
    f.abruf(50, "Stopped")
    return f


def gib_auftrag(f, ziel, bis=None):
    f.zustand, aktionen = setze_ziel(f.zustand, ziel, bis, f.jetzt, 80)
    for _ in aktionen:
        f.starte()


def test_ganze_nacht():
    f = wartendes_auto()
    assert f.wartezeiten == [START] and f.titel == ["Auto lädt später"]
    while f.jetzt < START + timedelta(minutes=5):
        f.abruf(50, "Stopped")
    f.abruf(51, rest=REST)  # beginnt von selbst
    f.abruf(89, rest=REST)
    assert f.stopps == 0 and f.starts == 0
    f.abruf(90)
    f.abruf(90, "Stopped")
    f.abruf(90, "Stopped")
    assert f.stopps == 1 and f.starts == 0 and len(f.wartezeiten) == 1
    assert f.titel == ["Auto lädt später", "Laden gestoppt"]


def test_ohne_uhrzeit_wird_sofort_geladen():
    f = Fahrt()
    f.zustand, _ = setze_ziel(f.zustand, 90, None)
    for _ in range(4):
        f.abruf(50, rest=REST)
    assert f.wartezeiten == [] and f.starts == 0


def test_knappe_zeit_wird_nicht_verschwendet():
    f = Fahrt()
    f.zustand, _ = setze_ziel(f.zustand, 90, MITTWOCH + timedelta(hours=5))
    for level in (50, 50, 51, 52):
        f.abruf(level, rest=REST)
    assert f.wartezeiten == [] and f.meldungen == []


def test_ohne_restdauer_wird_erst_gemessen():
    f = Fahrt()
    f.zustand, _ = setze_ziel(f.zustand, 90, BIS)
    f.abruf(50)
    f.abruf(50)
    f.abruf(51)
    assert f.wartezeiten == []
    f.abruf(53)  # 3 % in 15 Minuten
    assert f.wartezeiten == [BIS - timedelta(minutes=37 * 5 * 1.1 + 30) - timedelta(seconds=30)]


def test_die_langsamere_schaetzung_zaehlt():
    f = Fahrt()
    f.zustand, _ = setze_ziel(f.zustand, 90, BIS)
    f.abruf(50, rest="PT1H0M")
    f.zustand.bis = None
    for level in (50, 51, 52):
        f.abruf(level, rest="PT1H0M")
    assert f.zustand.minuten_pro_prozent == pytest.approx(7.5)


def test_von_hand_gestartet_waehrend_des_wartens():
    f = wartendes_auto()
    for level in (51, 52, 53):
        f.abruf(level, rest=REST)
    assert len(f.wartezeiten) == 1 and f.zustand.start_um is None
    f.abruf(90)
    assert f.stopps == 1


@pytest.mark.parametrize("ziel", [100, 90, None])
def test_auftrag_ohne_uhrzeit_startet_sofort(ziel):
    f = wartendes_auto()
    gib_auftrag(f, ziel)
    assert f.starts == 1
    f.abruf(50, "Stopped", minuten=1)  # Auto braucht einen Moment
    f.abruf(51, rest=REST)
    f.abruf(52, rest=REST)
    assert f.starts == 1 and len(f.wartezeiten) == 1


def test_vorgabe_loeschen_startet_nicht_ueber_dem_tageslimit():
    f = Fahrt()
    f.zustand, _ = setze_ziel(f.zustand, 95, BIS)
    f.abruf(85, rest="PT2H0M")
    f.abruf(85, rest="PT2H0M")
    f.abruf(85, "Stopped")
    gib_auftrag(f, None)
    assert f.starts == 0


def test_neue_uhrzeit_waehrend_des_wartens_plant_neu():
    f = wartendes_auto()
    gib_auftrag(f, 90, BIS + timedelta(hours=1))
    f.abruf(50, "Stopped")
    assert f.starts == 0 and f.wartezeiten == [START, START + timedelta(hours=1)]
    gib_auftrag(f, 90, f.jetzt + timedelta(hours=2))  # jetzt eilt es
    f.abruf(50, "Stopped")
    assert f.starts == 1


def test_auto_beginnt_nicht_zur_startzeit():
    f = wartendes_auto()
    f.jetzt = START + timedelta(minutes=5)
    f.abruf(50, "Stopped")
    assert f.starts == 0
    for _ in range(6):
        f.abruf(50, "Stopped")
    assert f.starts == 3 and f.titel == ["Auto lädt später", "Laden hat nicht begonnen"]


def test_auto_ignoriert_das_warten():
    f = Fahrt()
    f.zustand, _ = setze_ziel(f.zustand, 90, BIS)
    for _ in range(8):
        f.abruf(50, rest=REST)
    assert f.wartezeiten == [START] * 3 and f.titel == ["Auto lädt schon jetzt"]
    f.abruf(90)
    assert f.stopps == 1


def test_auto_wartet_schon_beim_anstecken():
    f = Fahrt()
    f.zustand, _ = setze_ziel(f.zustand, 90, BIS)
    f.abruf(50, "Stopped")
    f.abruf(50, "Stopped")
    assert f.starts == 1 and f.wartezeiten == []  # lädt kurz, um das Tempo zu messen
    f.abruf(50, rest=REST)
    f.abruf(50, rest=REST)
    f.abruf(50, "Stopped")
    assert f.starts == 1 and f.wartezeiten == [START]


def test_abstecken_vergisst_das_warten():
    f = wartendes_auto()
    f.abruf(50, "Disconnected")
    assert f.zustand.warten == "keine" and f.zustand.start_um is None and f.zustand.bis is None


def test_neustart_des_programms_waehrend_des_wartens(tmp_path):
    f = wartendes_auto()
    speichere_zustand(tmp_path / "z.json", f.zustand)
    geladen = lade_zustand(tmp_path / "z.json")
    assert geladen == f.zustand and geladen.start_um == START


def test_stopp_waehrend_des_wartens_wird_erklaert():
    f = wartendes_auto()
    with pytest.raises(Abgelehnt, match="stecke es bitte ab"):
        stopp_von_hand(f.zustand, f.jetzt)


@pytest.mark.parametrize("wert, minuten", [("PT3H20M", 200), ("PT45M", 45), ("P1DT1H", 1500), ("PT0S", None),
                                           (None, None), ("bald", None), (5, None)])
def test_restdauer(wert, minuten):
    dauer = lese_status(antwort(rest=wert)).restdauer
    assert dauer == (minuten and timedelta(minutes=minuten))


def test_befehle_an_psacc():
    sitzung = Sitzung(http())
    auto = netz.Auto("http://localhost:5000", FIN, sitzung)
    auto.lade_ab(START)
    auto.starte()
    ort = START.astimezone()
    assert [url for _, url, _ in sitzung.aufrufe] == [
        f"http://localhost:5000/charge_hour?vin={FIN}&hour={ort.hour}&minute={ort.minute}",
        f"http://localhost:5000/charge_now/{FIN}/1"]


# --- Das Auto meldet den Ladestand während des Ladens nur nach dem Aufwecken -----------


class SchlafendesAuto(Fahrt):
    """Lädt wirklich weiter, zeigt neue Werte aber erst nach einem Aufwecken."""

    def __init__(self, level, minuten_pro_prozent):
        super().__init__()
        self.beginn, self.start_level, self.tempo = self.jetzt, level, minuten_pro_prozent
        self.gemeldet_um, self.gestoppt_bei = self.jetzt, None

    @property
    def echt(self):
        return self.gestoppt_bei or self.start_level + (self.jetzt - self.beginn) / timedelta(minutes=self.tempo)

    def wecke(self):
        super().wecke()
        self.gemeldet_um, self.bericht = self.jetzt, self.echt

    def stoppe(self):
        super().stoppe()
        self.gestoppt_bei = self.echt
        self.wecke_ohne_zaehlen()

    def wecke_ohne_zaehlen(self):
        self.gemeldet_um, self.bericht = self.jetzt, self.echt

    def fahre(self, stunden):
        self.wecke_ohne_zaehlen()
        while self.jetzt < self.beginn + timedelta(hours=stunden):
            level = int(self.bericht)
            rest = int((100 - level) * self.tempo)
            alter = (self.jetzt - self.gemeldet_um) / timedelta(minutes=1)
            zustand = "Stopped" if self.gestoppt_bei else "InProgress"
            self.abruf(level, zustand, alter=alter, rest=f"PT{rest // 60}H{rest % 60}M")


@pytest.mark.parametrize("tempo", [1.2, 3.5, 6, 20])
@pytest.mark.parametrize("beginn, ziel", [(45, 50), (45, 80), (62, 80), (20, 90), (78, 80)])
def test_limit_wird_trotz_seltener_meldungen_getroffen(tempo, beginn, ziel):
    auto = SchlafendesAuto(beginn, tempo)
    auto.zustand, _ = setze_ziel(auto.zustand, ziel, None)
    dauer = (ziel - beginn) * tempo / 60
    auto.fahre(dauer + 2)
    assert auto.stopps == 1 and auto.titel == ["Laden gestoppt"]
    # Höchstens zwei Abrufe zu spät (10 Minuten) und nie deutlich zu früh.
    assert ziel - 2 <= auto.gestoppt_bei <= ziel + 10 / tempo + 1
    assert auto.wecken <= dauer + 1


def test_bei_100_prozent_wird_auch_nach_schaetzung_nicht_gestoppt():
    auto = SchlafendesAuto(90, 3.5)
    auto.zustand, _ = setze_ziel(auto.zustand, 100, None)
    auto.fahre(0.9)
    assert auto.stopps == 0


def test_restzeit_direkt_nach_dem_start_zaehlt_nicht(tmp_path):
    f = Fahrt()
    f.abruf(52, rest="PT2H55M")
    f.abruf(53, "Stopped")
    tempo = f.zustand.minuten_pro_prozent
    f.abruf(53, rest="PT10H30M", minuten=1)
    f.abruf(53, rest="PT10H30M", alter=1)  # dieselbe Meldung noch einmal
    assert f.zustand.minuten_pro_prozent == tempo
    speichere_zustand(tmp_path / "z.json", f.zustand)
    assert lade_zustand(tmp_path / "z.json").ladebeginn == f.zustand.ladebeginn
    f.jetzt += timedelta(minutes=20)
    f.abruf(60, rest="PT4H")  # frische Meldung, das Tempo hat sich wirklich geändert
    assert f.zustand.minuten_pro_prozent == pytest.approx(6)
