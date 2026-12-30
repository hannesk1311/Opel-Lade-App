"""Liest aus der Statusantwort alles, was nicht das Laden steuert: Kilometer, Standort, Türen, Klima.

Jedes Feld darf fehlen. Ein unerwarteter Wert ergibt None und nie einen Fehler, denn davon darf
der Ladestopp nicht abhängen.
"""

from dataclasses import dataclass
from datetime import datetime

from .logik import _lese_zeit

TUEREN = {"Driver": "Fahrertür", "Passenger": "Beifahrertür", "RearLeft": "Tür hinten links",
          "RearRight": "Tür hinten rechts", "Trunk": "Kofferraum", "RearWindow": "Heckscheibe",
          "RoofWindow": "Dachfenster"}
KLIMA_AN = "Enabled"
KLIMA_FEHLER = "Failure"


@dataclass(frozen=True)
class Umfeld:
    km: float | None = None
    km_zeit: datetime | None = None
    breite: float | None = None
    laenge: float | None = None
    ort_zeit: datetime | None = None
    level: float | None = None
    level_zeit: datetime | None = None
    reichweite: float | None = None
    laden: str | None = None
    eingesteckt: bool | None = None
    schnellladen: bool | None = None
    temperatur: float | None = None
    faehrt: bool | None = None
    zuendung: str | None = None
    verriegelt: bool | None = None
    offen: tuple[str, ...] | None = None  # Schlüssel aus TUEREN, None: unbekannt
    klima: str | None = None  # Enabled, Disabled, Finished oder Failure
    klima_grund: str | None = None
    klima_zeit: datetime | None = None


def _teil(daten, *pfad):
    for name in pfad:
        daten = daten.get(name) if isinstance(daten, dict) else None
    return daten


def _zahl(wert, von=float("-inf"), bis=float("inf")) -> float | None:
    if isinstance(wert, bool) or not isinstance(wert, (int, float)) or not von <= wert <= bis:
        return None
    return wert


def _ja_nein(wert) -> bool | None:
    return wert if isinstance(wert, bool) else None


def _text(wert) -> str | None:
    return wert if isinstance(wert, str) else None


def lese_umfeld(daten) -> Umfeld:
    """Einzige Stelle, die den Aufbau dieser Felder von /get_vehicleinfo kennt."""
    energien = _teil(daten, "energy")
    strom = next((e for e in energien if isinstance(e, dict) and e.get("type") == "Electric"), None) \
        if isinstance(energien, list) else None

    ort = _teil(daten, "last_position", "geometry", "coordinates")
    laenge, breite = ort[:2] if isinstance(ort, (list, tuple)) and len(ort) >= 2 else (None, None)
    laenge, breite = _zahl(laenge, -180, 180), _zahl(breite, -90, 90)
    if laenge is None or breite is None or (laenge == 0 and breite == 0):
        laenge = breite = None

    schloss = _teil(daten, "doors_state", "locked_state")
    verriegelt = None
    if isinstance(schloss, list) and schloss:
        verriegelt = any(s in ("Locked", "SuperLocked") for s in schloss) \
            and not any(isinstance(s, str) and s.endswith("Unlocked") for s in schloss)
    oeffnungen = _teil(daten, "doors_state", "opening")
    offen = tuple(o["identifier"] for o in oeffnungen
                  if isinstance(o, dict) and o.get("state") == "Open" and o.get("identifier") in TUEREN) \
        if isinstance(oeffnungen, list) and oeffnungen else None

    modus = _teil(strom, "charging", "charging_mode")
    klima = _teil(daten, "preconditionning", "air_conditioning")
    return Umfeld(
        km=_zahl(_teil(daten, "timed_odometer", "mileage"), 0.1, 2_000_000),
        km_zeit=_lese_zeit(_teil(daten, "timed_odometer", "updated_at")),
        breite=breite, laenge=laenge,
        ort_zeit=_lese_zeit(_teil(daten, "last_position", "properties", "updated_at")),
        level=_zahl(_teil(strom, "level"), 0, 100),
        level_zeit=_lese_zeit(_teil(strom, "updated_at")),
        reichweite=_zahl(_teil(strom, "autonomy"), 0, 2000),
        laden=_text(_teil(strom, "charging", "status")),
        eingesteckt=_ja_nein(_teil(strom, "charging", "plugged")),
        schnellladen={"Quick": True, "Slow": False}.get(modus) if isinstance(modus, str) else None,
        temperatur=_zahl(_teil(daten, "environment", "air", "temp"), -60, 70),
        faehrt=_ja_nein(_teil(daten, "kinetic", "moving")),
        zuendung=_text(_teil(daten, "ignition", "type")),
        verriegelt=verriegelt, offen=offen,
        klima=_text(_teil(klima, "status")),
        klima_grund=_text(_teil(klima, "failure_cause")),
        klima_zeit=_lese_zeit(_teil(klima, "updated_at")) or _lese_zeit(_teil(klima, "created_at")),
    )
