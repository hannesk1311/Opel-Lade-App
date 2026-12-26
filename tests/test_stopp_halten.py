"""Das Auto kennt nur "jetzt laden" und "laden ab". Nach einem Stopp darf es nicht von selbst weiterladen."""

from datetime import timedelta

import pytest

from ladestopp import steuerung
from ladestopp.einstellungen import lade_zustand, speichere_zustand
from ladestopp.logik import lese_status, setze_ziel, stopp_von_hand
from test_ladestopp import MITTWOCH, Fahrt, antwort, netzwerk_gesperrt  # noqa: F401


def gestoppt(ladezeit="PT19H"):
    """Mittwoch 10:00 bei 80 % gestoppt, danach eingesteckt geblieben."""
    f = Fahrt()
    f.abruf(80, ladezeit=ladezeit)
    f.abruf(80, "Stopped", ladezeit=ladezeit)
    assert f.stopps == 1 and f.titel == ["Laden gestoppt"]
    return f


def ziel(f, prozent):
    """Wie "Übernehmen" in der App, samt der Befehle ans Auto."""
    f.zustand, aktionen = setze_ziel(f.zustand, prozent, None, f.jetzt, 80)
    steuerung.fuehre_aus(f, f, f.zustand, aktionen, f.jetzt, lambda z: None)


def uhr(f, stunde, minute=0, tage=0):
    f.jetzt = MITTWOCH.replace(hour=stunde, minute=minute) + timedelta(days=tage)


def test_ladezeit_wird_rechtzeitig_weggeschoben():
    f = gestoppt()
    uhr(f, 17, 55)
    f.abruf(80, "Stopped", ladezeit="PT19H")
    assert f.wartezeiten == []
    f.abruf(80, "Stopped", ladezeit="PT19H")  # 18:00
    assert [z.strftime("%H:%M") for z in f.wartezeiten] == ["16:00"]
    for _ in range(30):
        f.abruf(80, "Stopped", ladezeit="PT16H")
    uhr(f, 15, 0, tage=1)
    f.abruf(80, "Stopped", ladezeit="PT16H")
    assert [z.strftime("%H:%M") for z in f.wartezeiten] == ["16:00", "13:00"]
    assert f.stopps == 1 and f.starts == 0 and f.titel == ["Laden gestoppt"]


def test_verschieben_hoechstens_dreimal():
    f = gestoppt()
    uhr(f, 18, 0)
    for _ in range(8):
        f.abruf(80, "Stopped", ladezeit="PT19H")
    assert len(f.wartezeiten) == 3


@pytest.mark.parametrize("level", [80, 60])
def test_selbststart_zur_ladezeit_wird_wieder_gestoppt(level):
    f = gestoppt()
    f.zustand.ladezeit_versuche = 3  # Verschieben hat nicht geklappt
    uhr(f, 19, 4)
    f.abruf(level, ladezeit="PT19H")
    f.abruf(level, "Stopped", ladezeit="PT19H")
    assert f.stopps == 2 and f.titel == ["Laden gestoppt"]


def test_neustart_von_hand_bleibt():
    f = gestoppt()
    uhr(f, 14)
    for level in (81, 85, 95):
        f.abruf(level, ladezeit="PT19H")
    assert f.stopps == 1


def test_eigene_ladezeit_aus_der_opel_app_bleibt():
    f = gestoppt()
    uhr(f, 21, 30)
    for _ in range(3):
        f.abruf(80, "Stopped", ladezeit="PT22H")
    uhr(f, 22, 3)
    f.abruf(81, ladezeit="PT22H")
    f.abruf(82, ladezeit="PT22H")
    assert f.wartezeiten == [] and f.stopps == 1


def test_naechstes_anstecken_startet_das_wartende_auto():
    f = gestoppt()
    f.abruf(80, "Disconnected", plugged=False, ladezeit="PT19H")
    f.abruf(50, "Stopped", ladezeit="PT19H")
    assert f.starts == 0
    f.abruf(50, "Stopped", ladezeit="PT19H")
    assert f.starts == 1
    f.abruf(51, ladezeit="PT19H")
    assert f.starts == 1 and f.zustand.ladezeit is None


def test_eigenes_laden_ab_wird_beim_anstecken_respektiert():
    f = gestoppt()
    f.abruf(80, "Disconnected", plugged=False, ladezeit="PT19H")
    for _ in range(4):
        f.abruf(50, "Stopped", ladezeit="PT22H")
    f2 = Fahrt()  # ganz ohne vorherigen Stopp durch das Programm
    for _ in range(4):
        f2.abruf(50, "Stopped", ladezeit="PT19H")
    assert f.starts == 0 and f2.starts == 0


def test_hoeheres_ziel_nach_dem_stopp_laedt_weiter():
    f = gestoppt()
    ziel(f, 90)
    f.abruf(80, "Stopped", ladezeit="PT19H")
    assert f.starts == 1
    f.abruf(85, ladezeit="PT19H")
    f.abruf(90, ladezeit="PT19H")
    assert f.stopps == 2


def test_hoeheres_ziel_bevor_die_ladezeit_bekannt_ist():
    f = gestoppt()
    f.zustand.ladezeit = None  # Stopp stammt aus der vorigen Fassung
    ziel(f, 90)
    f.abruf(80, "Stopped", ladezeit="PT19H")
    assert f.starts == 1
    f.abruf(85, ladezeit="PT19H")
    assert not f.zustand.weiterladen
    f.abruf(90, ladezeit="PT19H")
    f.abruf(90, "Stopped", ladezeit="PT19H")
    f.abruf(90, "Stopped", ladezeit="PT19H")
    assert f.stopps == 2 and f.starts == 1


@pytest.mark.parametrize("noch_alt", [False, True])
def test_hoeheres_ziel_waehrend_der_stopp_geprueft_wird(noch_alt):
    f = Fahrt()
    f.abruf(80, ladezeit="PT19H")
    assert f.stopps == 1
    ziel(f, 90)
    if noch_alt:
        f.jetzt = f.zustand.letzter_stopp + timedelta(seconds=45)
        f.abruf(80, ladezeit="PT19H")
    for _ in range(2):
        f.abruf(80, "Stopped", ladezeit="PT19H")
    assert f.starts == 1 and f.stopps == 1 and f.titel == []


def test_hoeheres_ziel_startet_sofort_und_nur_einmal():
    f = gestoppt()
    ziel(f, 90)
    assert f.starts == 1  # ohne auf den nächsten Abruf zu warten
    f.jetzt += timedelta(seconds=20)
    ziel(f, 95)
    assert f.starts == 1


def test_ziel_unter_dem_ladestand_startet_nicht():
    f = gestoppt()
    ziel(f, 70)
    f.abruf(80, "Stopped", ladezeit="PT19H")
    assert f.starts == 0


def test_eigene_ladezeit_schlaegt_das_neue_ziel():
    f = gestoppt()
    f.abruf(80, "Stopped", ladezeit="PT22H")
    ziel(f, 90)
    for _ in range(3):
        f.abruf(80, "Stopped", ladezeit="PT22H")
    assert f.starts == 0


def test_schlafendes_auto_bekommt_den_start_beim_naechsten_abruf_noch_einmal():
    f = gestoppt()
    f.zustand.minuten_pro_prozent = 3.6
    f.zustand, aktionen = setze_ziel(f.zustand, 85, f.jetzt + timedelta(minutes=40), f.jetzt, 80)
    assert aktionen == []
    f.abruf(80, "Stopped", ladezeit="PT19H", minuten=1)
    assert f.starts == 1
    f.abruf(80, "Stopped", ladezeit="PT19H")  # Kontrolle kurz danach: noch nichts nachlegen
    assert f.starts == 1
    f.abruf(80, "Stopped", ladezeit="PT19H")
    assert f.starts == 2
    f.abruf(81, ladezeit="PT19H")
    f.abruf(82, ladezeit="PT19H")
    assert f.starts == 2 and f.stopps == 1


def test_geschaetzter_stopp_startet_nicht_von_selbst_neu():
    f = Fahrt()
    f.abruf(80, ladezeit="PT19H")
    for _ in range(4):
        f.abruf(78, "Stopped", ladezeit="PT19H")
    assert f.starts == 0


def test_handstopp_nach_neuem_ziel_bleibt_stehen():
    f = gestoppt()
    ziel(f, 90)
    f.abruf(80, "Stopped", ladezeit="PT19H")
    f.abruf(82, ladezeit="PT19H")
    f.zustand, _ = stopp_von_hand(f.zustand, f.jetzt)
    for _ in range(4):
        f.abruf(82, "Stopped", ladezeit="PT19H")
    assert f.starts == 1


def test_uebernimmt_einen_stopp_der_vorigen_fassung(tmp_path):
    f = gestoppt()
    f.zustand.ladezeit = None
    speichere_zustand(tmp_path / "z.json", f.zustand)
    f.zustand = lade_zustand(tmp_path / "z.json")
    uhr(f, 18, 30)
    f.abruf(80, "Stopped", ladezeit="PT19H")
    assert len(f.wartezeiten) == 1


@pytest.mark.parametrize("wert, minuten", [("PT19H", 1140), ("PT2H40M", 160), ("PT0S", 0), (None, None), ("x", None)])
def test_ladezeit_lesen(wert, minuten):
    assert lese_status(antwort(ladezeit=wert)).ladezeit == minuten
