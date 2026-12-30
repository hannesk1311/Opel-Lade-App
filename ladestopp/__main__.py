"""Start mit: python -m ladestopp [--demo | --dry-run [--simulation DATEI]]"""

import argparse
import json
import logging
import sqlite3
import sys
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

from . import demo, netz, webserver
from .einstellungen import (AppEinstellungen, KonfigFehler, lade_app_einstellungen, lade_geheimnisse, lade_konfig,
                            lade_zustand, mit_app_limits, schreibe_json, speichere_zustand)
from .fahrtenbuch import Fahrtenbuch
from .logik import Zustand
from .steuerung import Steuerung, zyklus

LOG = logging.getLogger("ladestopp")
ORDNER = Path(__file__).resolve().parent.parent


class SchwaerzenderFormatter(logging.Formatter):
    """Letztes Netz: entfernt FIN und Topic aus jeder Logzeile, auch aus Tracebacks."""

    def __init__(self, geheimnisse=()):
        super().__init__("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
        self._geheimnisse = [g for g in geheimnisse if g]

    def format(self, record):
        text = super().format(record)
        for geheimnis in self._geheimnisse:
            text = text.replace(geheimnis, "***")
        return text


def richte_log_ein(geheimnisse=()) -> None:
    ausgabe = logging.StreamHandler()
    ausgabe.setFormatter(SchwaerzenderFormatter(geheimnisse))
    logging.basicConfig(level=logging.INFO, handlers=[ausgabe], force=True)
    logging.getLogger("urllib3").setLevel(logging.ERROR)  # dessen Meldungen enthalten URLs


def simuliere(pfad: Path, konfig) -> None:
    """Spielt eine Datei mit simulierten Antworten ohne Wartezeit und ohne Netzwerk ab."""
    try:
        schritte = json.loads(pfad.read_text(encoding="utf-8"))["schritte"]
        schritte = [(datetime.fromisoformat(s["jetzt"]), s) for s in schritte]
        if any(jetzt.tzinfo is None for jetzt, _ in schritte):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise KonfigFehler(f"Simulationsdatei {pfad.name} ist nicht lesbar oder falsch aufgebaut.") from None

    zustand = Zustand()
    for jetzt, schritt in schritte:
        def lies_status(schritt=schritt):
            if "fehler" in schritt:
                raise netz.NetzFehler(schritt["fehler"])
            return schritt.get("antwort")

        LOG.info("--- Simulierte Zeit: %s ---", jetzt.strftime("%d.%m.%Y %H:%M"))
        zustand = zyklus(netz.TrockenAuto(lies_status), netz.TrockenNtfy(), zustand, konfig,
                         jetzt, lambda _: None)


def baue_demo(konfig) -> Steuerung:
    """Erfundenes Auto im Zeitraffer: 5 Sekunden entsprechen 5 Minuten."""
    beginn = datetime.now().astimezone()

    def uhr():
        return beginn + (datetime.now().astimezone() - beginn) * 60

    buch, km = demo.baue_fahrtenbuch(beginn)
    plan = AppEinstellungen(klima_an=True, klima_zeiten=("07:15",) * 5 + (None, None))
    return Steuerung(demo.DemoAuto(uhr, km), netz.TrockenNtfy(), Zustand(), replace(konfig, intervall_s=5),
                     lambda _: None, lambda _: None, uhr, modus="demo", buch=buch, einstellungen=plan)


def main(argumente=None) -> int:
    parser = argparse.ArgumentParser(prog="ladestopp", description=__doc__)
    parser.add_argument("--dry-run", action="store_true",
                        help="nur anzeigen, was passieren würde; sendet keine Befehle und Meldungen")
    parser.add_argument("--simulation", type=Path, metavar="DATEI",
                        help="simulierte Antworten aus DATEI abspielen (nur mit --dry-run)")
    parser.add_argument("--demo", action="store_true",
                        help="App mit einem erfundenen Auto im Zeitraffer ausprobieren")
    args = parser.parse_args(argumente)
    if args.simulation and not args.dry_run:
        parser.error("--simulation geht nur zusammen mit --dry-run")
    if args.demo and args.dry_run:
        parser.error("--demo und --dry-run schließen sich aus")

    richte_log_ein()
    try:
        konfig = lade_konfig(ORDNER / "config.toml")
        if args.simulation:
            simuliere(args.simulation, konfig)
            return 0
        if args.demo:
            steuerung = baue_demo(konfig)
        else:
            fin, topic = lade_geheimnisse(ORDNER / ".env")
            richte_log_ein((fin, topic))
            steuerung = baue_steuerung(konfig, fin, topic, args.dry_run)
    except KonfigFehler as fehler:
        LOG.error("%s", fehler)
        return 2

    try:
        server = webserver.starte(steuerung, konfig.app_port)
    except OSError:
        LOG.error("Port %d ist belegt. Läuft ladestopp schon?", konfig.app_port)
        return 2
    LOG.info("App: http://localhost:%d", konfig.app_port)
    try:
        steuerung.laufe()
    except KeyboardInterrupt:
        LOG.info("Beendet.")
    finally:
        server.shutdown()
        server.server_close()
    return 0


def baue_steuerung(konfig, fin: str, topic: str, dry_run: bool) -> Steuerung:
    konfig = mit_app_limits(konfig, ORDNER / "app-limits.json")
    auto = netz.Auto(konfig.psacc_url, fin)
    if dry_run:
        LOG.info("[DRY-RUN] Es werden weder Befehle noch Meldungen gesendet.")
        return Steuerung(netz.TrockenAuto(auto.status), netz.TrockenNtfy(), Zustand(), konfig,
                         lambda _: None, lambda _: None, modus="dry-run")
    datei = ORDNER / "zustand.json"
    try:
        buch = Fahrtenbuch(ORDNER / "fahrtenbuch.db")
    except sqlite3.Error as fehler:
        raise KonfigFehler(f"fahrtenbuch.db lässt sich nicht öffnen ({type(fehler).__name__}). Benenne die Datei um, "
                           "dann wird eine neue angelegt.") from None
    return Steuerung(auto, netz.Ntfy(konfig.ntfy_server, topic), lade_zustand(datei), konfig,
                     lambda z: speichere_zustand(datei, z),
                     lambda limits: schreibe_json(ORDNER / "app-limits.json", limits), buch=buch,
                     einstellungen=lade_app_einstellungen(ORDNER / "app-einstellungen.json"),
                     speichere_einstellungen=lambda e: schreibe_json(ORDNER / "app-einstellungen.json", asdict(e)))


if __name__ == "__main__":
    sys.exit(main())
