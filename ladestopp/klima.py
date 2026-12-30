"""Wann das Auto klimatisiert wird und ob es geklappt hat. Kein Netzwerk, keine Uhr."""

from datetime import datetime, timedelta

from .einstellungen import AppEinstellungen
from .logik import Melden, Zustand
from .umfeld import KLIMA_AN, KLIMA_FEHLER, Umfeld

PRUEFZEIT = timedelta(minutes=4)  # so lange nach einem Befehl gilt die Meldung des Autos noch als alt
GRUENDE = {
    "LowBattery": "Der Akku ist zu leer.",
    "DoorOpened": "Eine Tür ist offen.",
    "WindowsRoofOpened": "Ein Fenster oder das Dach ist offen.",
    "TooManyUnusedProg": "Es wurde zu oft klimatisiert, ohne danach zu fahren. Fahre erst wieder ein Stück.",
    "LowFuelLevel": "Der Tank ist zu leer.",
    "Defect": "Das Auto meldet einen Defekt.",
}


def naechste_abfahrten(z: Zustand, e: AppEinstellungen, jetzt: datetime) -> list[datetime]:
    """Kommende Abfahrten, zu denen klimatisiert werden soll, die früheste zuerst."""
    abfahrten = []
    if z.klima_zum_ziel and z.bis is not None and z.bis > jetzt:
        abfahrten.append(z.bis)
    if e.klima_an:
        for tage in range(8):
            tag = (jetzt + timedelta(days=tage)).date()
            if uhrzeit := e.klima_zeiten[tag.weekday()]:
                stunde, minute = map(int, uhrzeit.split(":"))
                abfahrt = datetime(tag.year, tag.month, tag.day, stunde, minute).astimezone()
                if abfahrt > jetzt:
                    abfahrten.append(abfahrt)
    return sorted(abfahrten)


def naechster_start(z: Zustand, e: AppEinstellungen, jetzt: datetime) -> tuple[datetime, datetime] | None:
    """(Beginn des Klimatisierens, Abfahrt) oder None. Der Beginn kann schon vorbei sein."""
    for abfahrt in naechste_abfahrten(z, e, jetzt):
        if z.klima_fuer is None or abfahrt > z.klima_fuer:
            return abfahrt - timedelta(minutes=e.klima_vorlauf), abfahrt
    return None


def laeuft(z: Zustand, u: Umfeld | None, jetzt: datetime) -> str:
    """'an', 'aus', 'startet', 'stoppt', 'fehler' oder 'unbekannt' für die Anzeige."""
    gemeldet = None if u is None or u.klima is None else u.klima == KLIMA_AN
    if z.klima_befehl is not None and z.klima_an is not None and gemeldet != z.klima_an \
            and timedelta(0) <= jetzt - z.klima_befehl < PRUEFZEIT and not _neuer_fehler(z, u):
        return "startet" if z.klima_an else "stoppt"
    if gemeldet is None:
        return "unbekannt"
    return "an" if gemeldet else "fehler" if u.klima == KLIMA_FEHLER else "aus"


def grund(u: Umfeld | None) -> str | None:
    if u is None or u.klima != KLIMA_FEHLER:
        return None
    return GRUENDE.get(u.klima_grund, "Das Auto nennt keinen Grund.")


def _neuer_fehler(z: Zustand, u: Umfeld | None) -> bool:
    return u is not None and u.klima == KLIMA_FEHLER and u.klima_zeit is not None \
        and z.klima_befehl is not None and u.klima_zeit >= z.klima_befehl


def _veraltet(z: Zustand, u: Umfeld) -> bool:
    return u.klima_zeit is not None and u.klima_zeit < z.klima_befehl


def pruefe(z: Zustand, u: Umfeld, jetzt: datetime) -> list:
    """Nach jedem Abruf: Hat der letzte Startbefehl gewirkt? Ändert z und liefert höchstens eine Meldung."""
    if not z.klima_an or z.klima_befehl is None or u.klima is None:
        return []
    if u.klima == KLIMA_AN or (u.klima == "Finished" and not _veraltet(z, u)):
        z.klima_an = None
        return []
    if not _neuer_fehler(z, u) and jetzt - z.klima_befehl < PRUEFZEIT:
        return []
    text = None if _veraltet(z, u) else grund(u)
    z.klima_an = None
    return [melde_fehler(text or "Das Auto hat auf den Befehl nicht reagiert.")]


def melde_fehler(text: str) -> Melden:
    return Melden("klima_fehlgeschlagen", "Klimatisieren hat nicht geklappt", text)
