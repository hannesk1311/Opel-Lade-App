# Corsa-e Ladestopp

Stoppt das Laden des Opel Corsa-e bei einem Limit (Standard 80 %, Freitag 100 %) und meldet es aufs
Handy. Dazu klimatisiert es das Auto zur Abfahrt vor, führt ein Fahrtenbuch und wertet Verbrauch und
Stromkosten aus. Das Programm läuft auf dem PC und wird über die Android-App mit Widget bedient. Opel-Login und
Fernbefehle übernimmt [PSA Car Controller](https://github.com/flobz/psa_car_controller).

**Du willst das für dein eigenes Auto nachbauen? Start hier: [ANLEITUNG.md](ANLEITUNG.md)**

Statt des PCs geht auch ein Raspberry Pi, der sparsam durchläuft: [Weg B](ANLEITUNG.md#weg-b-raspberry-pi). "PC" meint im
Folgenden das Gerät, auf dem Ladestopp läuft.

## Vor dem ersten echten Einsatz lesen

- **Das Auto kennt kein "Aus", nur "jetzt laden" und "laden ab".** Ein Stopp stellt es auf "laden ab" zur
  einprogrammierten Uhrzeit. Solange es eingesteckt bleibt, schiebt das Programm diese Zeit eine Stunde
  vorher auf den nächsten Tag weiter und stoppt erneut, falls das Auto trotzdem beginnt. **Die Ladezeit
  im Auto ändert sich dadurch.** Dafür muss der PC laufen.
- **Eigene Ladezeiten bleiben unberührt:** Stellst du nach dem Stopp in der Opel-App oder am Auto selbst
  eine andere Zeit ein, mischt sich das Programm nicht mehr ein.
- **Eine Ladezeit muss im Auto eingestellt sein.** Fehlt sie, scheitert der Stopp-Befehl
  voraussichtlich mit HTTP 500.
- **Nur eine Ladesteuerung.** Starte PSA Car Controller ohne `-c` (`--charge-control`).
- **Der PC muss laufen und wach sein**, solange das Auto lädt, für das Klimatisieren nach Plan und für
  ein genaues Fahrtenbuch.

## Einrichtung auf dem PC

### 1. Herunterladen und ausprobieren ohne Auto

Nötig sind [Python](https://www.python.org/downloads/) 3.11 oder neuer und
[Git](https://git-scm.com/downloads/win). Der Ordner ist frei wählbar, hier `D:\corsa-ladestopp`:

```powershell
git clone https://github.com/hannesk1311/Opel-Lade-App.git D:\corsa-ladestopp
```
```powershell
cd D:\corsa-ladestopp; py -m venv .venv; .venv\Scripts\pip install -r requirements.txt
```
```powershell
D:\corsa-ladestopp\start.cmd --demo
```

Im Browser `http://localhost:8765` öffnen. Das Auto ist erfunden, 5 Sekunden sind 5 Minuten.

### 2. PSA Car Controller

```powershell
py -m venv D:\psacc\.venv
```
```powershell
D:\psacc\.venv\Scripts\pip install psa-car-controller
```
```powershell
Copy-Item D:\corsa-ladestopp\psacc\* D:\psacc\
```
```powershell
$env:PLAYWRIGHT_BROWSERS_PATH='D:\psacc\browser'; D:\psacc\.venv\Scripts\python -m playwright install --only-shell chromium
```
```powershell
D:\psacc\start.cmd
```

Immer über dieses `start.cmd` starten: Direkt gestartet bedient PSA Car Controller nur eine Verbindung
auf einmal, und schon ein offener Browser-Tab blockiert dann die Abfragen von Ladestopp.

Unter `http://localhost:5000/config_login` mit dem Opel-Konto anmelden (Land: `DE`). Nötig sind der SMS-Code und die
vierstellige PIN der Opel-App, siehe
[Anleitung](https://github.com/flobz/psa_car_controller/blob/master/docs/Install.md).

Scheitert die automatische Anmeldung, nicht mehrfach wiederholen, sondern den angebotenen Weg "Go to
login" nehmen. `config.json` und `otp.bin` in `D:\psacc` erlauben die Fernsteuerung des Autos: nie weitergeben.

Port 5000 nie nach außen freigeben: Er hat keinen Zugriffsschutz und kann auch Türen und Hupe bedienen.

### 3. Ladestopp

`.env.example` nach `.env` kopieren, FIN und ntfy-Topic eintragen. Wer das Topic kennt, kann die
Meldungen mitlesen, also ein zufälliges verwenden und in der ntfy-App auf dem Handy abonnieren:

```powershell
py -c "import secrets; print(secrets.token_hex(16))"
```

Erst ohne Befehle und Meldungen testen, dann richtig starten:

```powershell
D:\corsa-ladestopp\start.cmd --dry-run
```
```powershell
D:\corsa-ladestopp\start.cmd
```

Der Dry-Run zeigt über dem Limit nach drei Versuchen "Ladestopp fehlgeschlagen", weil er keinen Stopp
sendet. Nicht mehrmals kurz hintereinander starten, sonst wird öfter als alle 5 Minuten abgefragt.

### 4. Tailscale

[Tailscale](https://tailscale.com/download) auf PC und Handy installieren und mit demselben Konto
anmelden. Dann auf dem PC:

```powershell
& "C:\Program Files\Tailscale\tailscale.exe" serve --bg 8765
```

Beim ersten Mal führt ein Link zum Einschalten von HTTPS. Dabei wird der Name des PCs in einem
öffentlichen Zertifikatsverzeichnis sichtbar. Die Adresse für die App zeigt:

```powershell
& "C:\Program Files\Tailscale\tailscale.exe" serve status
```

Die Freigabe gilt nur für deine eigenen Tailscale-Geräte und übersteht Neustarts. `tailscale funnel`
nicht verwenden, das wäre öffentlich. Ausschalten: `tailscale serve reset`.

### 5. Android-App und Widget (ab Android 10)

1. Auf dem Handy [ladestopp.apk](https://github.com/hannesk1311/Opel-Lade-App/releases/latest/download/ladestopp.apk)
   laden und öffnen. Android fragt, ob die Quelle Apps installieren darf.
2. App öffnen und die Adresse aus Schritt 4 eingeben, zum Beispiel `mein-pc.beispiel.ts.net`.
3. Lange auf den Startbildschirm tippen, "Widgets", "Ladestopp".

Das Widget lädt etwa alle 15 Minuten neu, beim Energiesparen seltener, und sofort über den Pfeil. Die
Uhrzeit darin ist die der Messung im Auto. Tippen öffnet die App.

### 6. Autostart

`Win + R`, `shell:startup` eingeben und dort Verknüpfungen zu
`D:\psacc\start.cmd` und `D:\corsa-ladestopp\start.cmd` ablegen.

### Update von einer älteren Version

Beide Fenster (Ladestopp und PSA Car Controller) schließen, dann:

```powershell
cd D:\corsa-ladestopp; git pull; Copy-Item psacc\starten.py D:\psacc\
```

Danach beide `start.cmd` wieder starten. Ohne die neue `starten.py` gehen Klima, Blinken, Hupen,
Abschließen und Aufschließen nicht. Die Oberfläche in der App ist sofort neu. Karten öffnen und Tabellen speichern kann
die Android-App ab Version 1.3.

## Auto

- **Klimatisieren:** heizt oder kühlt, das Auto entscheidet selbst. Eine Temperatur lässt sich nicht
  einstellen. Ist der Akku zu leer oder eine Tür offen, lehnt das Auto ab, und der Grund steht in der App.
- **Zur Abfahrt klimatisieren:** Abfahrtszeit je Wochentag, Beginn 10 bis 45 Minuten vorher. Klappt es
  nicht, kommt eine Nachricht aufs Handy. Die in der Opel-App oder im Auto eingestellten Klima-Zeiten
  gelten zusätzlich.
- **Diese Klima-Zeiten bleiben erhalten:** Jeder Klimabefehl überschreibt sie im Auto. Darum fragt das
  Programm erst danach und schickt sie unverändert mit. Direkt nach dem Start von PSA Car Controller kann
  das eine Minute dauern.
- **Blinken, Hupen:** zum Wiederfinden auf dem Parkplatz.
- **Abschließen, Aufschließen:** Nach etwa einer Minute steht in der App, ob das Auto zu oder offen ist.
  Aufschließen fragt vorher nach. **Sichere dein Handy mit einer Bildschirmsperre**, denn wer es entsperrt in der
  Hand hat, kann damit auch das Auto öffnen. Dasselbe gilt für jedes Gerät mit deinem Tailscale-Konto und für den PC.
- **Standort:** letzte vom Auto gemeldete Position. Ist im Auto der Privatmodus an, fehlt sie.

## Fahrtenbuch

Jede Fahrt wird von selbst eingetragen: Zeiten, Kilometerstände, Start, Ziel, Strecke, Verbrauch und
Außentemperatur. Du ergänzt nur, ob sie privat, dienstlich oder ein Arbeitsweg war, und eine Notiz.

- **Die Kilometer sind lückenlos**, denn sie kommen vom Kilometerzähler. War der PC aus, steht die Strecke
  als eine Fahrt mit dem Hinweis "PC war aus" im Buch.
- **Zeiten:** Während der Fahrt wird alle 2 Minuten abgefragt. Hat das Auto den Beginn nicht gemeldet, ist er
  geschätzt und mit `~` gekennzeichnet. Eine Fahrt endet, wenn das Auto 10 Minuten steht.
- **Orte** benennst du selbst, der Name gilt im Umkreis von 200 Metern. Es wird keine Adresse im Internet
  gesucht, denn dafür müssten deine Standorte an einen fremden Server. Deshalb ist die Strecke auch nur
  eine Skizze. Erst "In Karten öffnen" übergibt einen Ort an deine Karten-App.
- **Fahrten zwischen Zuhause und Arbeit** zählen automatisch als Arbeitsweg.
- **Verbrauch und Kosten** sind berechnet: aus dem Ladestand (ganze Prozent), der Akkugröße und deinem
  Strompreis. Für einzelne Ladevorgänge, etwa an öffentlichen Säulen, trägst du die echten Kosten ein.
- **Export** als CSV-Datei für Excel, je Monat oder Jahr.
- **Finanzamt:** Kilometerstände, Reisezweck und spätere Änderungen werden festgehalten. Das Programm ist
  aber nicht zertifiziert, und die Datei ließe sich am PC verändern. Ob das Finanzamt es anerkennt, kläre vorher.
- **Alles liegt nur auf dem PC** in `fahrtenbuch.db`. Sichere diese Datei regelmäßig (vorher Ladestopp beenden).

## Laden

- **Limit je Wochentag:** gilt dauerhaft und geht vor `config.toml` (gespeichert in `app-limits.json`).
- **Laden auf:** gilt nur für diesen oder den nächsten Ladevorgang. Ohne Uhrzeit lädt das Auto sofort.
- **Fertig bis:** Stunde und Minute wählen, „–“ heißt ohne Uhrzeit. Das Auto lädt erst später, damit es kurz vor dieser Uhrzeit fertig ist (siehe unten).
  An öffentlichen Säulen die Uhrzeit weglassen, denn durch das Warten kann der Ladevorgang dort enden.
- **Heute voll laden:** dasselbe mit 100 %.
- **Pfeil oben rechts:** weckt das Auto auf und liest nach 40 Sekunden den frischen Wert. Höchstens
  alle 5 Minuten, denn jedes Aufwecken braucht etwas Strom aus der 12-V-Batterie.
- **Laden jetzt stoppen:** sofort und unabhängig vom Limit, höchstens 3 Versuche.
- Nach einem Stopp startest du das Laden selbst neu oder stellst in der App ein höheres Ziel ein,
  dann startet es sofort. Beim
  nächsten Anstecken wartet das Auto noch wegen des letzten Stopps, dann startet das Programm das Laden.

### Späteres Laden

- Nach dem Anstecken lädt das Auto zuerst 5 bis 10 Minuten. Daraus und aus der Restdauer, die das Auto
  meldet, berechnet das Programm die Startzeit: Zielzeit minus Ladedauer minus 10 % und 30 Minuten Reserve.
- Die Startzeit wird im Auto eingestellt. Es beginnt dann auch von selbst, wenn der PC aus ist. **Die im
  Auto programmierte Ladezeit wird dabei überschrieben.** Gestoppt wird am Ziel aber nur, wenn der PC läuft.
- Ist weniger als 30 Minuten Luft oder klappt das Warten nicht, lädt das Auto sofort.
- Hat das Laden 10 Minuten nach der Startzeit nicht begonnen, startet das Programm es selbst, höchstens
  dreimal. Danach kommt die Meldung "Laden hat nicht begonnen".
- "Heute voll laden", "Vorgabe löschen" oder ein Ziel ohne Uhrzeit starten ein wartendes Auto sofort.

## Verhalten im Detail

- Der Status wird alle 5 Minuten abgefragt, während einer Fahrt alle 2 Minuten, egal wie oft App oder Widget geöffnet werden. Eine
  zusätzliche Abfrage gibt es nur 45 Sekunden nach einem Befehl, um seine Wirkung zu prüfen, und über
  den Pfeil oben rechts.
- Während des Ladens meldet das Auto den Ladestand nur nach dem Aufwecken, und geweckt wird höchstens
  einmal pro Stunde. Dazwischen rechnet das Programm aus dem Ladetempo hoch. Es weckt möglichst dann,
  wenn das Limit erreicht sein müsste, und stoppt nach der Schätzung, wenn es nicht wecken darf.
- Ein Ladevorgang endet, wenn das Auto als abgesteckt gemeldet wird. Bis dahin kommt jede Meldung nur
  einmal, und nach einem bestätigten oder dreimal gescheiterten Stopp folgt kein weiterer. Eine neue
  Vorgabe oder "Laden jetzt stoppen" in der App hebt das auf.
- Steckst du das Auto schon über dem Limit an, wird sofort gestoppt.
- Wird das Auto abgesteckt, bevor der Stopp bestätigt ist, entfällt die Meldung "umparken".
- Ist ntfy nicht erreichbar, wird die Meldung beim nächsten Abruf erneut versucht. Die Meldung über
  fehlgeschlagene Abrufe entfällt, wenn der Abruf inzwischen wieder klappt.
- Fehlt ein Pflichtfeld in der Antwort, zählt das als fehlgeschlagener Abruf. Das Log nennt das Feld.
- `zustand.json` merkt sich den Ladevorgang über Neustarts hinweg. FIN und Topic stehen nicht darin.
- Grenze: Startest du das Laden neu, bevor ein Abruf den Stopp bestätigt hat, sieht das wie ein
  gescheiterter Stopp aus, und es wird noch einmal gestoppt. Warte die Meldung "Laden gestoppt" ab.
- Grenze: Wird das Abstecken nie gesehen (kürzer als 5 Minuten oder PC so lange aus), gilt der alte
  Ladevorgang weiter. Dann das Programm beenden, `zustand.json` löschen und neu starten.

## Entwicklung

Auf einem anderen Rechner oder nach einem Umzug des Ordners (Python 3.11 oder neuer) `.venv` neu anlegen:

```powershell
py -m venv .venv
```
```powershell
.venv\Scripts\pip install -r requirements-dev.txt
```

Tests (ohne Auto und Internet) und simulierter Ablauf in Textform:

```powershell
.venv\Scripts\python -m pytest
```
```powershell
.venv\Scripts\python -m ladestopp --dry-run --simulation simulation\ladevorgang.json
```

`start.cmd --demo` zeigt die App mit einem erfundenen Auto und einem gefüllten Fahrtenbuch.

`python android\baue.py` baut die App mit den Werkzeugen in `D:\android-werkzeuge`. Für ein Update
`versionCode` und `versionName` in `AndroidManifest.xml` erhöhen, `android\release.md` anpassen,
committen und einen Tag wie `v1.1` hochladen: GitHub veröffentlicht die App dann als Release. `android\schluessel.p12` und
`schluessel-passwort.txt` sichern und nicht weitergeben: Nur damit nimmt das Handy Updates an.

## Später: Raspberry Pi

Ordner ohne `.venv` nach `/home/pi/corsa-ladestopp` kopieren, dort `python3 -m venv .venv` und
`.venv/bin/pip install -r requirements.txt` ausführen. PSA Car Controller und Tailscale ebenfalls
einrichten, `timedatectl` sollte `Europe/Berlin` zeigen. Autostart per systemd:

```bash
sudo tee /etc/systemd/system/ladestopp.service > /dev/null <<'EOF'
[Unit]
Description=Corsa-e Ladestopp
Wants=network-online.target
After=network-online.target

[Service]
User=pi
WorkingDirectory=/home/pi/corsa-ladestopp
ExecStart=/home/pi/corsa-ladestopp/.venv/bin/python -m ladestopp
Restart=on-failure
RestartSec=300
RestartPreventExitStatus=2

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now ladestopp
```
