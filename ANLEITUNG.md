# Ladestopp selbst einrichten – für andere Fahrer

Dein Elektro-Opel soll bei 80 % aufhören zu laden, zur Abfahrt warm sein und ein Fahrtenbuch führen? Damit geht das, auf
deiner eigenen Hardware und mit deinem eigenen Opel-Konto. Niemand sonst bekommt deine Zugangsdaten.

## Zuerst lesen

- **Privates Hobbyprojekt, ohne Gewähr.** Keine Verbindung zu Opel oder Stellantis. Nutzung auf eigene
  Verantwortung.
- **Inoffizielle Schnittstelle.** Der Zugriff aufs Auto läuft über
  [PSA Car Controller](https://github.com/flobz/psa_car_controller). Ändert Stellantis etwas, kann es
  von heute auf morgen nicht mehr gehen.
- **Nur mit einem Opel Corsa-e (Baujahr 2023) ausprobiert.** Bei anderen Modellen kann es klappen, muss aber nicht.
- **Die im Auto eingestellte Ladezeit wird verändert.** So wird gestoppt, siehe [README](README.md).
- **12-V-Batterie:** Jedes Aufwecken des Autos kostet etwas Strom. Das Programm weckt sparsam, ändere
  daran nichts.

## Das brauchst du

- Opel-Konto, in dessen App die Fernfunktionen (Laden starten, Ladezeit) bei deinem Auto **funktionieren**.
  Dazu die vierstellige PIN und das Handy für den SMS-Code
- eine im Auto eingestellte Ladezeit (irgendeine)
- deine FIN (Fahrzeugschein, Feld E)
- ein Gerät, das während des Ladens durchläuft: Windows-PC oder Raspberry Pi
- Android-Handy (ab Android 10) mit den Apps [Tailscale](https://tailscale.com/download) und
  [ntfy](https://ntfy.sh)
- etwa eine Stunde und keine Scheu, Befehle in ein Fenster zu kopieren

## Weg A: Windows-PC

Folge im [README](README.md#einrichtung-auf-dem-pc) den Schritten 1 bis 6. Der Ordner darf auch woanders
liegen als auf `D:`, dann passe die Pfade in den Befehlen an.

## Weg B: Raspberry Pi

> **Noch nicht auf einem echten Pi getestet.** Wenn etwas hakt, melde es gern als Issue.

### 1. SD-Karte

Mit dem [Raspberry Pi Imager](https://www.raspberrypi.com/software/) "Raspberry Pi OS Lite (64-bit)"
schreiben. Dabei einstellen: Name `ladestopp`, Benutzer `pi` mit eigenem Passwort, WLAN, Zeitzone
`Europe/Berlin`, SSH einschalten. Karte einlegen, Strom anstecken, einige Minuten warten.

### 2. Vom PC aus verbinden

Der zweite Teil des Befehls sorgt dafür, dass du die Anmeldeseite später im Browser deines PCs öffnen
kannst:

```powershell
ssh -L 5000:localhost:5000 pi@ladestopp.local
```

Alle folgenden Befehle gibst du in diesem Fenster ein, also auf dem Pi.

### 3. Programme installieren

```bash
sudo apt update && sudo apt install -y git python3-venv
```
```bash
git clone https://github.com/hannesk1311/Opel-Lade-App.git ~/corsa-ladestopp
```
```bash
cd ~/corsa-ladestopp && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```
```bash
mkdir -p ~/psacc && cp ~/corsa-ladestopp/psacc/starten.py ~/psacc/ && cd ~/psacc && python3 -m venv .venv
```
```bash
~/psacc/.venv/bin/pip install psa-car-controller==3.7.11
```
```bash
~/psacc/.venv/bin/python -m playwright install --with-deps --only-shell chromium
```

### 4. Beim Opel-Konto anmelden

```bash
cd ~/psacc && .venv/bin/python starten.py --web-conf
```

Am PC `http://localhost:5000/config_login` öffnen, Land `DE`, dann wie in der
[Anleitung von PSA Car Controller](https://github.com/flobz/psa_car_controller/blob/master/docs/Install.md).
Scheitert die Anmeldung, nicht mehrfach wiederholen, sondern "Go to login" nehmen. Danach mit `Strg+C`
beenden. (Läuft auf dem PC schon ein PSA Car Controller, beende ihn vorher, sonst ist Port 5000 belegt.)

### 5. Ladestopp einstellen

```bash
cd ~/corsa-ladestopp && cp .env.example .env && python3 -c "import secrets; print(secrets.token_hex(16))"
```

Die ausgegebene Zeichenfolge ist dein ntfy-Topic. Trage es zusammen mit der FIN ein
(`nano .env`, speichern mit `Strg+O`, beenden mit `Strg+X`) und abonniere dasselbe Topic in der
ntfy-App.

### 6. Beide Programme automatisch starten

```bash
sudo tee /etc/systemd/system/psacc.service > /dev/null <<'END'
[Unit]
Description=PSA Car Controller
Wants=network-online.target
After=network-online.target

[Service]
User=pi
WorkingDirectory=/home/pi/psacc
ExecStart=/home/pi/psacc/.venv/bin/python starten.py --web-conf
Restart=on-failure
RestartSec=60

[Install]
WantedBy=multi-user.target
END
sudo tee /etc/systemd/system/ladestopp.service > /dev/null <<'END'
[Unit]
Description=Ladestopp
Wants=network-online.target
After=network-online.target psacc.service

[Service]
User=pi
WorkingDirectory=/home/pi/corsa-ladestopp
ExecStart=/home/pi/corsa-ladestopp/.venv/bin/python -m ladestopp
Restart=on-failure
RestartSec=300
RestartPreventExitStatus=2

[Install]
WantedBy=multi-user.target
END
sudo systemctl daemon-reload && sudo systemctl enable --now psacc ladestopp
```

Prüfen, ob es läuft:

```bash
journalctl -u ladestopp -n 30
```

### 7. Von unterwegs erreichen

```bash
curl -fsSL https://tailscale.com/install.sh | sh
```
```bash
sudo tailscale up
```
```bash
sudo tailscale serve --bg 8765
```

Den angezeigten Links folgen. `sudo tailscale serve status` zeigt die Adresse für die App
(endet auf `.ts.net`). Weiter mit [Schritt 5 im README](README.md#5-android-app-und-widget-ab-android-10).

## Sicherheit

- Port 5000 **niemals** im Router freigeben. Darüber lässt sich dein Auto fernsteuern, ohne Passwort.
- `tailscale funnel` nicht verwenden, das macht die Seite öffentlich.
- `.env`, `config.json` und `otp.bin` niemals weitergeben oder in Fehlermeldungen kopieren.

## Wenn etwas nicht geht

Öffne ein [Issue](https://github.com/hannesk1311/Opel-Lade-App/issues) mit Automodell, Baujahr und der
Fehlermeldung. **Vorher FIN, Topic und Adressen aus dem Text löschen.**
