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

> Das Einrichtungsskript ist mit einem nachgestellten Pi 3 getestet, noch nicht auf einem echten Gerät. Wenn etwas
> hakt, melde es gern als Issue.

Nötig sind ein Raspberry Pi 3 oder neuer, das passende Netzteil (beim Pi 3 mit 5 V und 2,5 A), eine SD-Karte ab
16 GB und dein WLAN oder ein Netzwerkkabel. Bildschirm und Tastatur braucht der Pi nicht.

### 1. SD-Karte

Am PC den [Raspberry Pi Imager](https://www.raspberrypi.com/software/) starten:

1. Dein Pi-Modell wählen, dann unter "Raspberry Pi OS (other)" das "Raspberry Pi OS Lite (64-bit)", dann die SD-Karte.
   **Alles auf der Karte wird gelöscht.**
2. In den Einstellungen eintragen: Name `ladestopp`, Zeitzone `Europe/Berlin`, Benutzer `pi` mit eigenem Passwort,
   dein WLAN. Außerdem **SSH einschalten** (mit Passwort).
3. Schreiben, Karte in den Pi stecken, Strom anschließen und etwa 5 Minuten warten.

### 2. Vom PC aus verbinden

```powershell
ssh pi@ladestopp.local
```

Die Frage nach dem "fingerprint" mit `yes` beantworten, dann das Passwort eingeben (es bleibt beim Tippen
unsichtbar). Wird der Name nicht gefunden, nimm statt `ladestopp.local` die IP-Adresse aus der Geräteliste
deines Routers.

### 3. Installieren

In diesem Fenster, also auf dem Pi:

```bash
sudo apt update && sudo apt install -y git && git clone https://github.com/hannesk1311/Opel-Lade-App.git ~/corsa-ladestopp
```
```bash
~/corsa-ladestopp/pi/einrichten.sh
```

Das dauert eine Weile. Am Ende steht dort, dass noch die Opel-Anmeldung und die `.env` fehlen. Je nachdem,
ob Ladestopp bei dir schon auf einem PC lief, geht es mit 4a oder 4b weiter.

### 4a. Vom PC umziehen

PC und Pi dürfen **nie gleichzeitig** laufen: Beide würden das Laden steuern, und die Opel-Anmeldung könnte
ungültig werden. Darum zuerst auf dem PC:

1. Die Fenster von Ladestopp und PSA Car Controller schließen.
2. `Win + R`, `shell:startup` eingeben und dort die beiden Verknüpfungen löschen.
3. In einer **neuen** PowerShell am PC die Dateien kopieren (fehlende werden übersprungen):

```powershell
cd D:\psacc; $dateien = 'config.json','otp.bin','cars.json' | Where-Object { Test-Path $_ }; scp $dateien pi@ladestopp.local:psacc/
```
```powershell
cd D:\corsa-ladestopp; $dateien = '.env','zustand.json','app-limits.json','app-einstellungen.json','fahrtenbuch.db' | Where-Object { Test-Path $_ }; scp $dateien pi@ladestopp.local:corsa-ladestopp/
```

Damit ziehen Anmeldung, Limits, Klima-Zeiten und Fahrtenbuch mit um. Eine neue Anmeldung mit SMS-Code ist nicht
nötig. Weiter mit Schritt 5.

### 4b. Neu anmelden

Auf dem Pi einmalig den Browser für die Anmeldung installieren, dann `exit` eingeben:

```bash
~/psacc/.venv/bin/python -m playwright install --with-deps --only-shell chromium
```

Am PC neu verbinden, damit du die Anmeldeseite des Pi im Browser deines PCs öffnen kannst:

```powershell
ssh -L 5000:localhost:5000 pi@ladestopp.local
```
```bash
cd ~/psacc && .venv/bin/python starten.py --web-conf
```

Am PC `http://localhost:5000/config_login` öffnen, Land `DE`, dann wie in der
[Anleitung von PSA Car Controller](https://github.com/flobz/psa_car_controller/blob/master/docs/Install.md).
Scheitert die Anmeldung, nicht mehrfach wiederholen, sondern "Go to login" nehmen. Danach mit `Strg+C`
beenden. Jetzt die eigenen Daten eintragen:

```bash
cd ~/corsa-ladestopp && cp .env.example .env && python3 -c "import secrets; print(secrets.token_hex(16))"
```

Die ausgegebene Zeichenfolge ist dein ntfy-Topic. Trage es zusammen mit der FIN ein
(`nano .env`, speichern mit `Strg+O`, beenden mit `Strg+X`) und abonniere dasselbe Topic in der
ntfy-App.

### 5. Starten

Auf dem Pi das Skript noch einmal ausführen. Es startet beide Programme, auch künftig nach jedem Stromausfall:

```bash
~/corsa-ladestopp/pi/einrichten.sh
```

Prüfen, ob der Ladestand ankommt (beenden mit `Strg+C`):

```bash
journalctl -u ladestopp -n 30 -f
```

### 6. Von unterwegs erreichen

```bash
curl -fsSL https://tailscale.com/install.sh | sh
```
```bash
sudo tailscale up
```
```bash
sudo tailscale serve --bg 8765
```

Den angezeigten Links folgen und mit demselben Konto anmelden wie auf dem Handy. `sudo tailscale serve status`
zeigt die Adresse für die App (endet auf `.ts.net`).

**Wichtig:** Tailscale meldet Geräte nach 180 Tagen ab. Öffne darum die
[Geräteliste](https://login.tailscale.com/admin/machines), klicke beim Pi auf die drei Punkte und wähle
"Disable key expiry".

### 7. Handy

- **App noch nicht installiert:** weiter mit [Schritt 5 im README](README.md#5-android-app-und-widget-ab-android-10).
- **Umzug vom PC:** App öffnen. Sie findet den PC nicht mehr und fragt nach der Adresse. Dort die neue eintragen. Das
  Widget nimmt sie von selbst.

### Später

Update auf die neueste Version:

```bash
cd ~/corsa-ladestopp && git pull && pi/einrichten.sh
```

SD-Karten gehen irgendwann kaputt. Kopiere das Fahrtenbuch deshalb ab und zu auf den PC:

```powershell
scp pi@ladestopp.local:corsa-ladestopp/fahrtenbuch.db $HOME\fahrtenbuch-sicherung.db
```

Vor dem Ausstecken den Pi mit `sudo poweroff` herunterfahren.

## Sicherheit

- Port 5000 **niemals** im Router freigeben. Darüber lässt sich dein Auto fernsteuern, ohne Passwort.
- `tailscale funnel` nicht verwenden, das macht die Seite öffentlich.
- `.env`, `config.json` und `otp.bin` niemals weitergeben oder in Fehlermeldungen kopieren.

## Wenn etwas nicht geht

Öffne ein [Issue](https://github.com/hannesk1311/Opel-Lade-App/issues) mit Automodell, Baujahr und der
Fehlermeldung. **Vorher FIN, Topic und Adressen aus dem Text löschen.**
