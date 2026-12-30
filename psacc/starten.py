"""Startet PSA Car Controller mit drei Korrekturen und einer Ergänzung, ohne das Paket selbst zu ändern (Stand 3.7.11).

1. Der Webserver bedient mehrere Verbindungen gleichzeitig. Sonst blockiert schon ein untätiger
   Browser-Tab alle anderen Abfragen.
2. Nach einem Internetausfall meldet sich die Fernsteuerung mit dem erneuerten Token wieder an.
   Sonst nimmt sie immer das alte, und Befehle kommen bis zum Neustart nicht mehr am Auto an.
3. /charge_hour schickt die Uhrzeit als Zahlen ans Auto, so wie /charge_now, statt als Text.

Ergänzung: POST /ladestopp/<FIN>/<Befehl> für Klima, Licht, Hupe, Verriegeln und Entriegeln. Anders als die
eigenen Adressen von PSA Car Controller
- löscht "klima" nicht die im Auto gespeicherten Klima-Zeiten: Sind sie noch unbekannt, wird erst gefragt,
- funktioniert "hupe" (das Original übergibt den Befehl falsch und bricht ab),
- kommt ein Fehler zurück, wenn der Befehl nicht gesendet wurde,
- können fremde Webseiten im Browser dieses PCs die Befehle nicht auslösen (eigener Header nötig).
"""
from datetime import datetime
from functools import partial

import psa_car_controller.web.app as web_app
from flask import jsonify, request
from psa_car_controller.__main__ import main
from psa_car_controller.common.utils import RateLimitException
from psa_car_controller.psa.RemoteClient import RemoteClient
from psa_car_controller.psa.constants import DEFAULT_PRECONDITIONING_PROGRAM
from psa_car_controller.psacc.application.car_controller import PSACarController

_erneuere = RemoteClient._refresh_remote_token


def erneuere_und_melde_an(self, force=False):
    vorher = self.remote_token_last_update
    erfolg = _erneuere(self, force)
    if erfolg:
        if self.remote_token_last_update != vorher:
            # Sonst erneuert jeder Befehl das Token und verbraucht das Limit (6 in 30 Minuten).
            self.remoteCredentials.last_update = self.remote_token_last_update or datetime.now()
        if self.mqtt_client and self.remoteCredentials.access_token:
            self.mqtt_client.username_pw_set("IMA_OAUTH_ACCESS_TOKEN", self.remoteCredentials.access_token)
    return erfolg


RemoteClient._refresh_remote_token = erneuere_und_melde_an
_aendere_ladezeit = RemoteClient.change_charge_hour
RemoteClient.change_charge_hour = lambda self, vin, hour, minute: _aendere_ladezeit(self, vin, int(hour), int(minute))
web_app.run_simple = partial(web_app.run_simple, threaded=True)

BLINKDAUER_S = 10


def fuehre_aus(client, fin, befehl, daten):
    """Liefert None oder den Grund, warum nichts gesendet wurde."""
    if client.mqtt_client is None or not client.mqtt_client.is_connected():
        return "keine_verbindung"
    if befehl == "klima":
        programme = client.precond_programs.get(fin)
        if programme is None and not daten.get("trotzdem"):
            try:
                client.wakeup(fin)  # Das Auto antwortet mit seinem Zustand, darin stehen die Klima-Zeiten.
            except RateLimitException:
                pass
            return "programme_unbekannt"
        thema, werte = "/ThermalPrecond", {"asap": "activate" if daten.get("an") else "deactivate",
                                           "programs": programme or DEFAULT_PRECONDITIONING_PROGRAM}
    elif befehl == "licht":
        thema, werte = "/Lights", {"action": "activate", "duration": BLINKDAUER_S}
    elif befehl == "hupe":
        thema, werte = "/Horn", {"action": "activate", "nb_horn": 1}
    elif befehl in ("verriegeln", "entriegeln"):
        thema, werte = "/Doors", {"action": "lock" if befehl == "verriegeln" else "unlock"}
    else:
        return "unbekannter_befehl"
    return None if client.publish(client.mqtt_request(fin, werte, thema)) else "nicht_gesendet"


def nimm_befehl_an(fin, befehl):
    if request.headers.get("X-Ladestopp") != "1":
        return jsonify({"fehler": "Nur für Ladestopp."}), 403
    client = getattr(getattr(PSACarController(), "myp", None), "remote_client", None)
    if client is None:
        return jsonify({"fehler": "keine_verbindung"})
    return jsonify({"fehler": fuehre_aus(client, fin, befehl, request.get_json(silent=True) or {})})


_richte_flask_ein = web_app.config_flask


def richte_flask_ein(*args, **kwargs):
    einstellungen = _richte_flask_ein(*args, **kwargs)
    web_app.app.add_url_rule("/ladestopp/<string:fin>/<string:befehl>", view_func=nimm_befehl_an, methods=["POST"])
    return einstellungen


web_app.config_flask = richte_flask_ein

if __name__ == "__main__":
    main()
