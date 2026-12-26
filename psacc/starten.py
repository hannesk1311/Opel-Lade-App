"""Startet PSA Car Controller mit drei Korrekturen, ohne das Paket selbst zu ändern (Stand 3.7.11).

1. Der Webserver bedient mehrere Verbindungen gleichzeitig. Sonst blockiert schon ein untätiger
   Browser-Tab alle anderen Abfragen.
2. Nach einem Internetausfall meldet sich die Fernsteuerung mit dem erneuerten Token wieder an.
   Sonst nimmt sie immer das alte, und Befehle kommen bis zum Neustart nicht mehr am Auto an.
3. /charge_hour schickt die Uhrzeit als Zahlen ans Auto, so wie /charge_now, statt als Text.
"""
from datetime import datetime
from functools import partial

import psa_car_controller.web.app as web_app
from psa_car_controller.__main__ import main
from psa_car_controller.psa.RemoteClient import RemoteClient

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

if __name__ == "__main__":
    main()
