"""Lädt config.toml, .env und die Zustandsdatei."""

import json
import logging
import os
import re
import tomllib
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path

from .logik import BESTAETIGT, GESCHEITERT, OFFEN, Zustand

LOG = logging.getLogger(__name__)
WOCHENTAGE = ["montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"]
MIN_INTERVALL_MINUTEN = 5
ZEITFELDER = ("letztes_wecken", "letzter_abruf", "letzter_stopp", "bis", "stand",
              "start_um", "letztes_warten", "letzter_start", "ladebeginn", "letzte_abfrage",
              "klima_befehl", "klima_fuer")


class KonfigFehler(Exception):
    """Fehler in config.toml oder .env, mit verständlichem Text."""


@dataclass(frozen=True)
class Konfig:
    intervall_s: float
    limits: tuple[int, ...]  # Montag bis Sonntag
    psacc_url: str
    ntfy_server: str
    app_port: int = 8765

    def limit(self, jetzt: datetime) -> int:
        return self.limits[jetzt.weekday()]


@dataclass(frozen=True)
class AppEinstellungen:
    """Alles, was sich in der App unter Klima und Einstellungen ändern lässt."""

    klima_an: bool = False  # Klimatisieren nach Wochenplan
    klima_zeiten: tuple[str | None, ...] = (None,) * 7  # Abfahrt je Wochentag, zum Beispiel "07:15"
    klima_vorlauf: int = 20  # Minuten
    strompreis: float = 35.0  # Cent je kWh
    ladeverlust: float = 10.0  # Prozent
    akku_kwh: float = 46.0  # nutzbar beim Corsa-e mit 50 kWh

    @staticmethod
    def lies(daten) -> "AppEinstellungen":
        """ValueError, wenn etwas fehlt oder nicht passt."""
        if not isinstance(daten, dict):
            raise ValueError("JSON-Objekt erwartet.")

        def zahl(name, von, bis, text):
            wert = daten.get(name)
            if isinstance(wert, bool) or not isinstance(wert, (int, float)) or not von <= wert <= bis:
                raise ValueError(f"{text} muss zwischen {von} und {bis} liegen.")
            return wert

        zeiten = daten.get("klima_zeiten")
        if not isinstance(zeiten, (list, tuple)) or len(zeiten) != 7 \
                or not all(z is None or ist_uhrzeit(z) for z in zeiten):
            raise ValueError("Sieben Abfahrtszeiten im Format 07:15 erwartet.")
        if not isinstance(daten.get("klima_an"), bool):
            raise ValueError("klima_an muss true oder false sein.")
        return AppEinstellungen(daten["klima_an"], tuple(zeiten), int(zahl("klima_vorlauf", 5, 60, "Der Vorlauf")),
                                zahl("strompreis", 0, 200, "Der Strompreis"),
                                zahl("ladeverlust", 0, 40, "Der Ladeverlust"),
                                zahl("akku_kwh", 10, 150, "Die Akkugröße"))


def ist_uhrzeit(wert) -> bool:
    return isinstance(wert, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", wert) is not None


def lade_app_einstellungen(pfad: Path) -> AppEinstellungen:
    try:
        return AppEinstellungen.lies(asdict(AppEinstellungen()) | json.loads(pfad.read_text(encoding="utf-8")))
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError):
        LOG.warning("%s ist nicht lesbar, es gelten die Standardwerte.", pfad.name)
    return AppEinstellungen()


def lade_konfig(pfad: Path) -> Konfig:
    try:
        with open(pfad, "rb") as datei:
            daten = tomllib.load(datei)
    except FileNotFoundError:
        raise KonfigFehler(f"{pfad.name} fehlt.") from None
    except tomllib.TOMLDecodeError as fehler:
        raise KonfigFehler(f"{pfad.name} ist kein gültiges TOML: {fehler}") from None

    intervall = _abschnitt(daten, "abfrage").get("intervall_minuten", MIN_INTERVALL_MINUTEN)
    if isinstance(intervall, bool) or not isinstance(intervall, (int, float)) \
            or not MIN_INTERVALL_MINUTEN <= intervall <= 1440:
        raise KonfigFehler(f"intervall_minuten muss zwischen {MIN_INTERVALL_MINUTEN} und 1440 liegen.")

    limits = {"standard": 80, "freitag": 100} | _abschnitt(daten, "limits")
    for name, wert in limits.items():
        if name != "standard" and name not in WOCHENTAGE:
            raise KonfigFehler(f"Unbekannter Wochentag in [limits]: {name}")
        if not ist_limit(wert):
            raise KonfigFehler(f"Limit für '{name}' muss eine ganze Zahl von 1 bis 100 sein.")

    port = _abschnitt(daten, "app").get("port", 8765)
    if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
        raise KonfigFehler("port in [app] muss eine ganze Zahl von 1024 bis 65535 sein.")

    return Konfig(
        intervall_s=intervall * 60,
        limits=tuple(limits.get(tag, limits["standard"]) for tag in WOCHENTAGE),
        psacc_url=_url(daten, "psacc", "basis_url", "http://localhost:5000"),
        ntfy_server=_url(daten, "ntfy", "server", "https://ntfy.sh"),
        app_port=port,
    )


def ist_limit(wert) -> bool:
    return isinstance(wert, int) and not isinstance(wert, bool) and 1 <= wert <= 100


def mit_app_limits(konfig: Konfig, pfad: Path) -> Konfig:
    """In der App geänderte Limits gehen vor config.toml."""
    try:
        limits = json.loads(pfad.read_text(encoding="utf-8"))
        if not isinstance(limits, list) or len(limits) != 7 or not all(map(ist_limit, limits)):
            raise ValueError
    except FileNotFoundError:
        return konfig
    except (OSError, ValueError):
        LOG.warning("%s ist nicht lesbar, es gelten die Limits aus config.toml.", pfad.name)
        return konfig
    return replace(konfig, limits=tuple(limits))


def _abschnitt(daten: dict, name: str) -> dict:
    abschnitt = daten.get(name, {})
    if not isinstance(abschnitt, dict):
        raise KonfigFehler(f"[{name}] muss ein Abschnitt sein.")
    return abschnitt


def _url(daten: dict, abschnitt: str, name: str, standard: str) -> str:
    wert = _abschnitt(daten, abschnitt).get(name, standard)
    if not isinstance(wert, str) or not wert.startswith(("http://", "https://")):
        raise KonfigFehler(f"{name} in [{abschnitt}] muss mit http:// oder https:// beginnen.")
    return wert


def lade_geheimnisse(pfad: Path) -> tuple[str, str]:
    """Liefert (FIN, ntfy-Topic) aus der .env-Datei."""
    try:
        zeilen = pfad.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        raise KonfigFehler(".env fehlt. Bitte .env.example kopieren und ausfüllen.") from None
    werte = {}
    for zeile in zeilen:
        name, trenner, wert = zeile.partition("=")
        if trenner and not name.lstrip().startswith("#"):
            werte[name.strip()] = wert.strip().strip("\"'")

    fin = werte.get("FIN", "").upper()
    topic = werte.get("NTFY_TOPIC", "")
    if len(fin) != 17 or not (fin.isascii() and fin.isalnum()):
        raise KonfigFehler("FIN in .env fehlt oder besteht nicht aus 17 Buchstaben und Ziffern.")
    if not topic:
        raise KonfigFehler("NTFY_TOPIC in .env fehlt.")
    return fin, topic


def lade_zustand(pfad: Path) -> Zustand:
    try:
        daten = json.loads(pfad.read_text(encoding="utf-8"))
        muster = asdict(Zustand())
        daten = {name: wert for name, wert in daten.items() if name in muster}
        for name, wert in daten.items():
            if name in ZEITFELDER:
                daten[name] = datetime.fromisoformat(wert).astimezone() if wert else None
            elif muster[name] is not None and type(wert) is not type(muster[name]):
                raise ValueError
        zustand = Zustand(**daten)
        if zustand.stopp not in (OFFEN, BESTAETIGT, GESCHEITERT) \
                or not (zustand.ziel is None or ist_limit(zustand.ziel)):
            raise ValueError
        return zustand
    except FileNotFoundError:
        return Zustand()
    except (OSError, ValueError, TypeError, AttributeError):
        LOG.warning("%s ist nicht lesbar, beginne mit leerem Zustand.", pfad.name)
        return Zustand()


def speichere_zustand(pfad: Path, zustand: Zustand) -> None:
    daten = asdict(zustand)
    for name in ZEITFELDER:
        if daten[name]:
            daten[name] = daten[name].isoformat()
    schreibe_json(pfad, daten)


def schreibe_json(pfad: Path, daten) -> None:
    neu = pfad.with_name(pfad.name + ".neu")
    try:
        neu.write_text(json.dumps(daten, indent=2), encoding="utf-8")
        os.replace(neu, pfad)
    except OSError as fehler:
        LOG.error("%s konnte nicht gespeichert werden (%s).", pfad.name, type(fehler).__name__)
