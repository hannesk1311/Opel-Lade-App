"""Startet PSA Car Controller so, dass er mehrere Verbindungen gleichzeitig bedient.

Ohne "threaded" blockiert schon ein untätiger Browser-Tab alle anderen Abfragen.
"""
from functools import partial

import psa_car_controller.web.app as web_app
from psa_car_controller.__main__ import main

web_app.run_simple = partial(web_app.run_simple, threaded=True)
main()
