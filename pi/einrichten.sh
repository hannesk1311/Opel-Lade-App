#!/usr/bin/env bash
# Richtet Ladestopp und PSA Car Controller auf einem Raspberry Pi ein (64 Bit, ab Pi 3).
# Darf beliebig oft laufen: Beim ersten Mal installiert es alles, später ist es das Update.
set -euo pipefail

PROJEKT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
PSACC=$HOME/psacc
WERKZEUG=$HOME/.local/share/ladestopp-uv
PSACC_VERSION=3.7.11
PYTHON=3.12  # Für 3.13 gibt es numpy 1.x nicht fertig. Der Pi müsste es selbst übersetzen.

schritt() { printf '\n== %s\n' "$*"; }
ende() { printf '\nAbgebrochen: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -ne 0 ] || ende "Bitte ohne sudo starten, das Passwort wird bei Bedarf abgefragt."
case $(dpkg --print-architecture) in
  arm64 | amd64) ;;
  *) ende "Das ist ein 32-Bit-System. Schreibe die SD-Karte neu mit \"Raspberry Pi OS Lite (64-bit)\"." ;;
esac
[ "$(df --output=avail -m "$HOME" | tail -n 1)" -gt 1500 ] || ende "Auf der SD-Karte sind weniger als 1,5 GB frei."

schritt "Grundpakete"
sudo apt-get update -q
sudo apt-get install -y -q ca-certificates python3-venv

schritt "Python $PYTHON"
[ -x "$WERKZEUG/bin/pip" ] || python3 -m venv "$WERKZEUG"
"$WERKZEUG/bin/pip" install -q --disable-pip-version-check --upgrade uv
uv() { "$WERKZEUG/bin/uv" "$@"; }

umgebung() {  # Legt $1/.venv an oder ersetzt es, wenn es mit einem anderen Python gebaut wurde.
  "$1/.venv/bin/python" -c "import sys; sys.exit('%d.%d' % sys.version_info[:2] != '$PYTHON')" 2> /dev/null \
    || uv venv -q --clear --python "$PYTHON" "$1/.venv"
}

schritt "Ladestopp"
umgebung "$PROJEKT"
uv pip install -q --python "$PROJEKT/.venv/bin/python" -r "$PROJEKT/requirements.txt"

schritt "PSA Car Controller $PSACC_VERSION (dauert einige Minuten)"
mkdir -p "$PSACC"
chmod 700 "$PSACC"
umgebung "$PSACC"
# Große Pakete nur fertig laden. Fehlt eines, ist ein klarer Fehler besser als stundenlanges Übersetzen.
uv pip install --python "$PSACC/.venv/bin/python" --compile-bytecode --only-binary numpy --only-binary pandas \
  --only-binary scipy --only-binary cryptography --only-binary lxml "psa-car-controller==$PSACC_VERSION"
cp "$PROJEKT/psacc/starten.py" "$PSACC/starten.py"

schritt "Autostart"
# Der Pi hat keine Uhr mit Batterie. Ohne time-sync.target liefen Ladezeiten und Fahrtenbuch nach einem
# Stromausfall kurz mit falscher Uhrzeit.
dienst() {  # Name, Beschreibung, Ordner, Befehl, startet nach diesem Dienst
  sudo tee "/etc/systemd/system/$1.service" > /dev/null << ENDE
[Unit]
Description=$2
Wants=network-online.target time-sync.target
After=network-online.target time-sync.target ${5:-}

[Service]
User=$(id -un)
WorkingDirectory=$3
Environment=PYTHONUTF8=1 PYTHONUNBUFFERED=1
ExecStart=$3/.venv/bin/python $4
UMask=0077
Restart=on-failure
RestartSec=60
RestartPreventExitStatus=2

[Install]
WantedBy=multi-user.target
ENDE
}
dienst psacc "PSA Car Controller" "$PSACC" "starten.py --web-conf"
dienst ladestopp "Ladestopp" "$PROJEKT" "-m ladestopp" psacc.service
sudo systemctl daemon-reload
sudo systemctl enable -q systemd-time-wait-sync.service \
  || echo "Hinweis: Die Uhrzeit wird beim Start nicht abgewartet (systemd-timesyncd fehlt)."

fehlt=()
[ -s "$PSACC/config.json" ] && [ -s "$PSACC/otp.bin" ] || fehlt+=("Opel-Anmeldung: config.json und otp.bin in $PSACC")
grep -qE '^[^#]*FIN *= *"?[[:alnum:]]' "$PROJEKT/.env" 2> /dev/null || fehlt+=("FIN und ntfy-Topic: .env in $PROJEKT")
if [ ${#fehlt[@]} -gt 0 ]; then
  schritt "Installiert, aber noch nicht gestartet. Es fehlt:"
  printf -- '- %s\n' "${fehlt[@]}"
  echo "Wie es weitergeht, steht in ANLEITUNG.md. Danach dieses Skript noch einmal starten."
  exit 0
fi

chmod 600 "$PSACC/config.json" "$PSACC/otp.bin" "$PROJEKT/.env"
sudo systemctl enable -q psacc ladestopp
sudo systemctl restart psacc
printf '\nPSA Car Controller startet'
for _ in $(seq 60); do
  if (exec 3<> /dev/tcp/127.0.0.1/5000) 2> /dev/null; then break; fi
  printf '.'
  sleep 3
done
sudo systemctl restart ladestopp
sleep 5
for name in psacc ladestopp; do
  systemctl is-active -q "$name" || ende "$name läuft nicht. Die Meldungen zeigt: journalctl -u $name -n 40"
done
schritt "Fertig. Beide Programme laufen und starten nach einem Stromausfall von selbst."
case $(date +%Z) in UTC | GMT) echo "Achtung, die Zeitzone stimmt nicht: sudo timedatectl set-timezone Europe/Berlin" ;; esac
