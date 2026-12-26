"use strict";

const $ = id => document.getElementById(id);
const TAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
const TAGE_LANG = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"];
const ZUSTAENDE = {
  InProgress: "Lädt",
  Stopped: "Laden gestoppt",
  Finished: "Laden beendet",
  Failure: "Ladefehler",
  Disconnected: "Nicht angesteckt",
};
let status = null;
let auftragLaeuft = false;

function fuelleProzente(select, wert) {
  const werte = new Set([50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100, wert]);
  select.replaceChildren(...[...werte].sort((a, b) => a - b).map(w =>
    new Option(select.id ? `${w} %` : w, w, false, w === wert)));
}

const zweistellig = n => String(n).padStart(2, "0");

// Zwei Listen statt <input type="time">: Dessen Uhr-Auswahl geht nicht auf jedem Handy auf.
function fuelleUhrzeit(bis) {
  const [stunde, minute] = bis ? bis.slice(-5).split(":") : ["", "00"];
  const minuten = new Set([...Array(12).keys()].map(i => zweistellig(i * 5)).concat(minute));
  $("ziel-stunde").replaceChildren(new Option("–", ""),
    ...[...Array(24).keys()].map(i => new Option(zweistellig(i))));
  $("ziel-minute").replaceChildren(...[...minuten].sort().map(m => new Option(m)));
  $("ziel-stunde").value = stunde;
  $("ziel-minute").value = minute;
  $("ziel-minute").disabled = !stunde;
}

function zeigeHinweis(text, ruhig = false) {
  $("hinweis").hidden = !text;
  $("hinweis").textContent = text || "";
  $("hinweis").classList.toggle("ruhig", ruhig);
}

function vorMinuten(min) {
  if (min < 1) return "gerade eben";
  return min < 120 ? `vor ${min} Min.` : `vor ${Math.floor(min / 60)} Std.`;
}

function zeige(s) {
  status = s;
  const laedt = s.ladezustand === "InProgress";
  const bekannt = s.ladestand !== null;

  $("level").textContent = bekannt ? `${Math.round(s.ladestand)} %` : "–";
  $("fuellung").style.height = `${s.ladestand ?? 0}%`;
  $("zustand").textContent = laedt && s.stopp_wird_geprueft ? "Wird gestoppt"
    : s.laedt_ab ? `Lädt ab ${s.laedt_ab} Uhr`
    : ZUSTAENDE[s.ladezustand] || "Noch kein Status";
  $("alter").textContent = s.alter_min !== null ? `Stand ${vorMinuten(s.alter_min)}` : "";

  // Unter 65 % würde die Beschriftung in den großen Ladestand laufen, dann steht sie oben.
  const tief = s.limit < 65;
  $("marke").style.top = `calc(${100 - s.limit}% - 2px)`;
  $("marke").classList.toggle("tief", tief);
  $("marke-text").style.top = tief ? "0" : `${100 - s.limit}%`;
  $("marke-limit").textContent = !laedt ? `Limit ${s.limit} %`
    : s.limit === 100 ? "Lädt bis 100 %" : `Stoppt bei ${s.limit} %`;
  $("marke-zeit").textContent = s.fertig ? `etwa ${s.fertig} Uhr` : (laedt && s.ladestand < s.limit ? "Zeit wird noch berechnet" : "");

  const wartet = s.stopp_wird_geprueft;
  $("stoppen").disabled = !laedt || wartet || auftragLaeuft;
  $("stoppen").textContent = wartet ? "Stopp gesendet, wird gleich geprüft" : "Laden jetzt stoppen";

  $("abfragen").disabled = s.abfrage_laeuft || auftragLaeuft;
  $("abfragen").textContent = s.abfrage_laeuft ? "Auto wird gefragt, etwa 40 Sekunden" : "Ladestand jetzt abfragen";

  $("ziel-titel").textContent = s.eingesteckt ? "Dieser Ladevorgang" : "Nächster Ladevorgang";
  $("ziel-text").hidden = $("ziel-loeschen").hidden = s.ziel === null;
  $("ziel-text").textContent = `Lädt auf ${s.ziel} %` + (s.bis ? `, fertig bis ${s.bis} Uhr` : "");
  $("voll").hidden = s.ziel === 100;
  if (!$("ziel-prozent").options.length) {
    fuelleProzente($("ziel-prozent"), s.ziel ?? s.limit);
    fuelleUhrzeit(s.bis);
  }

  if (!$("tage").contains(document.activeElement)) zeigeTage(s);

  $("verlauf").replaceChildren(...(s.verlauf.length ? s.verlauf : [null]).map(m => {
    const li = document.createElement("li");
    if (!m) {
      li.className = "leise";
      li.textContent = "Noch keine. Hier erscheint, was auch als Nachricht aufs Handy geht.";
      return li;
    }
    const zeit = Object.assign(document.createElement("time"), { textContent: m.zeit });
    const titel = Object.assign(document.createElement("strong"), { textContent: m.titel });
    const text = Object.assign(document.createElement("span"),
      { textContent: m.text + (m.gesendet ? "" : " (Nachricht aufs Handy noch nicht zugestellt)") });
    li.append(zeit, titel, text);
    return li;
  }));

  if (s.fehler) zeigeHinweis(`Letzter Abruf fehlgeschlagen: ${s.fehler}`);
  else if (s.modus === "demo") zeigeHinweis("Demo mit erfundenem Auto. 5 Sekunden sind hier 5 Minuten.", true);
  else if (s.modus) zeigeHinweis("Dry-Run: Es werden keine Befehle und Nachrichten gesendet.", true);
  else zeigeHinweis("");
}

function zeigeTage(s) {
  $("tage").replaceChildren(...s.limits.map((limit, i) => {
    const label = document.createElement("label");
    label.textContent = TAGE[i];
    if (i === s.wochentag) label.className = "heute";
    const select = document.createElement("select");
    select.setAttribute("aria-label", `Limit am ${TAGE_LANG[i]} in Prozent`);
    fuelleProzente(select, limit);
    select.addEventListener("change", () => {
      const limits = [...status.limits];
      limits[i] = Number(select.value);
      select.blur();
      sende("limits", { limits });
    });
    label.append(select);
    return label;
  }));
}

async function hole(pfad, optionen = {}) {
  const antwort = await fetch(pfad, { signal: AbortSignal.timeout(15000), ...optionen });
  return antwort.json();
}

async function aktualisiere() {
  if (auftragLaeuft) return;
  try {
    const s = await hole("/api/status");
    if (auftragLaeuft) return;
    if (s.limits) zeige(s); else zeigeHinweis(s.fehler);
  } catch {
    zeigeHinweis("PC nicht erreichbar. Prüfe, ob der PC läuft und Tailscale auf dem Handy eingeschaltet ist."
      + (status ? " Die Anzeige ist veraltet." : ""));
    $("stoppen").disabled = true;
  }
}

async function sende(was, daten = {}) {
  auftragLaeuft = true;
  $("stoppen").disabled = true;
  let fehler = null;
  try {
    const a = await hole(`/api/${was}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Ladestopp": "1" },
      body: JSON.stringify(daten),
    });
    auftragLaeuft = false;
    if (a.status) zeige(a.status);
    fehler = a.fehler || (a.fertig === false ? "Der PC ist beschäftigt und führt das gleich aus." : null);
  } catch {
    fehler = "PC nicht erreichbar. Es ist unklar, ob der Auftrag angekommen ist.";
  }
  auftragLaeuft = false;
  if (fehler) {
    zeigeHinweis(fehler);
    window.scrollTo({ top: 0 });
  }
}

$("stoppen").addEventListener("click", () => $("frage").showModal());
$("frage").addEventListener("close", () => {
  if ($("frage").returnValue === "ja") sende("stopp");
  $("frage").returnValue = "";
});
$("abfragen").addEventListener("click", () => {
  $("abfragen").disabled = true;
  sende("abfrage");
});
$("ziel-stunde").addEventListener("change", () => { $("ziel-minute").disabled = !$("ziel-stunde").value; });
$("voll").addEventListener("click", () => { fuelleUhrzeit(null); sende("ziel", { ziel: 100 }); });
$("ziel-loeschen").addEventListener("click", () => { fuelleUhrzeit(null); sende("ziel", { ziel: null }); });
$("ziel-form").addEventListener("submit", e => {
  e.preventDefault();
  const stunde = $("ziel-stunde").value;
  sende("ziel", { ziel: Number($("ziel-prozent").value), bis: stunde ? `${stunde}:${$("ziel-minute").value}` : null });
});

aktualisiere();
setInterval(() => { if (!document.hidden) aktualisiere(); }, 5000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) aktualisiere(); });
