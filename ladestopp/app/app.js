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
const ZAHL = [0, 1, 2].map(n => new Intl.NumberFormat("de-DE", { minimumFractionDigits: n, maximumFractionDigits: n }));
const zahl = (wert, stellen = 0) => ZAHL[stellen].format(wert);
let status = null;
let auftragLaeuft = false;

/** Baut ein Element. Texte werden nie als HTML gelesen. */
function baue(name, klasse = "", ...inhalt) {
  const e = document.createElement(name);
  if (klasse) e.className = klasse;
  e.append(...inhalt.filter(i => i !== null));
  return e;
}

/** Fragt nach und liefert true oder false. */
function frage(text, ja, nein = "Abbrechen") {
  $("frage-text").textContent = text;
  $("frage-ja").textContent = ja;
  $("frage-nein").textContent = nein;
  return zeigeDialog($("frage"));
}

/** Öffnet einen Dialog und wartet. true: mit einem Knopf value="ja" geschlossen. */
function zeigeDialog(dialog) {
  dialog.returnValue = "";
  dialog.showModal();
  dialog.scrollTop = 0;
  return new Promise(fertig => dialog.addEventListener("close", () => fertig(dialog.returnValue === "ja"), { once: true }));
}

function oeffneKarte([breite, laenge]) {
  location.href = /Android/.test(navigator.userAgent)
    ? `geo:${breite},${laenge}?q=${breite},${laenge}`
    : `https://www.openstreetmap.org/?mlat=${breite}&mlon=${laenge}#map=17/${breite}/${laenge}`;
}
// Ältere Versionen der Android-App können weder Karten noch Dateien öffnen.
const ALTE_APP = /; wv\)/.test(navigator.userAgent) && !/Ladestopp\//.test(navigator.userAgent);

function fuelleProzente(select, wert) {
  const werte = new Set([50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100, wert]);
  select.replaceChildren(...[...werte].sort((a, b) => a - b).map(w =>
    new Option(select.id ? `${w} %` : w, w, false, w === wert)));
}

const zweistellig = n => String(n).padStart(2, "0");

// Zwei Listen statt <input type="time">: Dessen Uhr-Auswahl geht nicht auf jedem Handy auf.
function fuelleUhrzeit(bis, name = "ziel") {
  const [stunde, minute] = bis ? bis.slice(-5).split(":") : ["", "00"];
  const minuten = new Set([...Array(12).keys()].map(i => zweistellig(i * 5)).concat(minute));
  $(`${name}-stunde`).replaceChildren(new Option("–", ""),
    ...[...Array(24).keys()].map(i => new Option(zweistellig(i))));
  $(`${name}-minute`).replaceChildren(...[...minuten].sort().map(m => new Option(m)));
  $(`${name}-stunde`).value = stunde;
  $(`${name}-minute`).value = minute;
  pruefeStunde(name);
}

function pruefeStunde(name) {
  const ohne = !$(`${name}-stunde`).value;
  $(`${name}-minute`).disabled = ohne;
  if (name === "ziel") {
    $("ziel-klima").disabled = ohne;
    if (ohne) $("ziel-klima").checked = false;
  }
}

function leseUhrzeit(name) {
  const stunde = $(`${name}-stunde`).value;
  return stunde ? `${stunde}:${$(`${name}-minute`).value}` : null;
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
  const zustand = s.auto.faehrt && !laedt ? "Unterwegs"
    : laedt && s.stopp_wird_geprueft ? "Wird gestoppt"
    : s.laedt_ab ? `Lädt ab ${s.laedt_ab} Uhr`
    : ZUSTAENDE[s.ladezustand] || "Noch kein Status";

  $("level").replaceChildren(bekannt ? String(Math.round(s.ladestand)) : "–", bekannt ? baue("small", "", "%") : "");
  $("fuellung").style.transform = `scaleY(${(s.ladestand ?? 0) / 100})`;
  $("wagen").classList.toggle("laedt", laedt);
  $("zustand").textContent = zustand;
  $("alter").textContent = s.abfrage_laeuft ? "Auto wird gefragt, etwa 40 Sekunden"
    : s.alter_min !== null ? `Stand ${vorMinuten(s.alter_min)}` : "Noch kein Status";

  // Unter 65 % würde die Beschriftung in den großen Ladestand laufen, dann steht sie oben.
  const tief = s.limit < 65;
  $("marke").style.top = `calc(${100 - s.limit}% - 2px)`;
  $("marke").classList.toggle("tief", tief);
  $("marke-text").style.top = tief ? "0" : `${100 - s.limit}%`;
  const limitText = !laedt ? `Limit ${s.limit} %` : s.limit === 100 ? "Lädt bis 100 %" : `Stoppt bei ${s.limit} %`;
  const zeitText = s.fertig ? `etwa ${s.fertig} Uhr` : (laedt && s.ladestand < s.limit ? "Zeit wird noch berechnet" : "");
  $("marke-limit").textContent = limitText;
  $("marke-zeit").textContent = zeitText;

  $("riegel-fuellung").style.width = `${s.ladestand ?? 0}%`;
  $("riegel-marke").style.left = `calc(${s.limit}% - ${s.limit / 100 * 4}px)`;
  $("riegel-stand").textContent = bekannt ? `${Math.round(s.ladestand)} %, ${zustand[0].toLowerCase()}${zustand.slice(1)}` : zustand;
  $("riegel-limit").textContent = [limitText, zeitText].filter(Boolean).join(", ");
  zeigeAuto(s);

  const wartet = s.stopp_wird_geprueft;
  $("stoppen").disabled = !laedt || wartet || auftragLaeuft;
  $("stoppen").textContent = wartet ? "Stopp gesendet, wird gleich geprüft" : "Laden jetzt stoppen";

  $("abfragen").disabled = s.abfrage_laeuft || auftragLaeuft;

  $("ziel-titel").textContent = s.eingesteckt ? "Dieser Ladevorgang" : "Nächster Ladevorgang";
  $("ziel-text").hidden = $("ziel-loeschen").hidden = s.ziel === null;
  $("ziel-text").textContent = `Lädt auf ${s.ziel} %` + (s.bis ? `, fertig bis ${s.bis} Uhr` : "")
    + (s.klima_zum_ziel ? ", dann klimatisiert" : "");
  $("voll").hidden = s.ziel === 100;
  if (!$("ziel-prozent").options.length) {
    fuelleProzente($("ziel-prozent"), s.ziel ?? s.limit);
    fuelleUhrzeit(s.bis);
    $("ziel-klima").checked = s.klima_zum_ziel;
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

function zeigeAuto(s) {
  const { auto, klima } = s;
  $("reichweite").textContent = auto.reichweite !== null ? `Etwa ${zahl(auto.reichweite)} km Reichweite` : "";
  const offen = auto.offen || [];
  document.querySelectorAll("[data-tuer]").forEach(p =>
    p.classList.toggle("auf", offen.some(o => o.teil === p.dataset.tuer)));
  $("schloss").textContent = offen.length ? `${offen.map(o => o.name).join(", ")} offen`
    : { true: "Abgeschlossen", false: "Nicht abgeschlossen" }[auto.verriegelt] || "";

  const an = klima.zustand === "an", wartet = ["startet", "stoppt"].includes(klima.zustand);
  $("wagen").classList.toggle("klima", an);
  $("klima").classList.toggle("an", an);
  $("klima").disabled = wartet || auftragLaeuft || auto.faehrt;
  $("klima").textContent = klima.zustand === "startet" ? "Klima wird eingeschaltet" : klima.zustand === "stoppt"
    ? "Klima wird ausgeschaltet" : an ? "Klima ausschalten" : "Klimatisieren";
  $("klima-text").textContent = [
    klima.grund ? `Zuletzt nicht möglich: ${klima.grund}` : an ? "Das Auto wird gerade klimatisiert." : null,
    auto.temperatur !== null ? `Draußen ${zahl(auto.temperatur)} °C.` : null,
  ].filter(Boolean).join(" ");
  document.querySelectorAll("[data-befehl]").forEach(b => { b.disabled = auftragLaeuft || auto.faehrt; });

  const ort = auto.standort;
  $("standort").hidden = !ort && !auto.fahrt;
  $("standort-titel").textContent = auto.fahrt ? "Unterwegs" : ort?.ort || "Standort";
  $("standort-text").textContent = auto.fahrt
    ? `Seit ${uhr(auto.fahrt.start)} Uhr, bisher ${zahl(auto.fahrt.km, 1)} km` + (auto.fahrt.von ? ` ab ${auto.fahrt.von}` : "")
    : [ort?.seit ? `Steht hier seit ${tagUndUhr(ort.seit)} Uhr.` : null, auto.km !== null ? `Kilometerstand ${zahl(auto.km)}.` : null]
      .filter(Boolean).join(" ");
  $("standort-karte").hidden = $("standort-name").hidden = !ort;
  $("standort-name").textContent = ort?.ort ? "Ort umbenennen" : "Ort benennen";

  const plan = s.einstellungen;
  $("plan-an").setAttribute("aria-checked", plan.klima_an);
  $("plan").classList.toggle("aus", !plan.klima_an);
  $("plan").replaceChildren(...plan.klima_zeiten.map((zeit, i) => {
    const knopf = baue("button", "", zeit ? zeit.replace(/^0/, "") : "–");
    knopf.type = "button";
    knopf.setAttribute("aria-label", `Abfahrt am ${TAGE_LANG[i]}: ${zeit || "keine"}`);
    knopf.addEventListener("click", () => waehleAbfahrt(i));
    return baue("div", i === s.wochentag ? "heute" : "", TAGE[i], knopf);
  }));
  $("plan-text").textContent = klima.start ? `Nächstes Mal ${klima.start} Uhr, Abfahrt ${klima.abfahrt} Uhr. Dafür muss der PC laufen.`
    : plan.klima_an ? "Tippe auf einen Tag und stelle die Abfahrt ein." : "Ausgeschaltet.";
  if (document.activeElement !== $("vorlauf")) $("vorlauf").value = plan.klima_vorlauf;
}

async function waehleAbfahrt(i) {
  $("abfahrt-titel").textContent = `Abfahrt am ${TAGE_LANG[i]}`;
  fuelleUhrzeit(status.einstellungen.klima_zeiten[i], "abfahrt");
  $("abfahrt-alle").checked = false;
  $("abfahrt-alle-feld").hidden = i > 4;
  if (!await zeigeDialog($("abfahrt"))) return;
  const zeit = leseUhrzeit("abfahrt");
  aendereEinstellungen({
    klima_an: status.einstellungen.klima_an || zeit !== null,
    klima_zeiten: status.einstellungen.klima_zeiten.map((alt, tag) =>
      tag === i || ($("abfahrt-alle").checked && tag < 5) ? zeit : alt),
  });
}

const aendereEinstellungen = neu => sende("einstellungen", { ...status.einstellungen, ...neu });

async function schalteKlima(trotzdem = false) {
  const an = status.klima.zustand !== "an";
  const antwort = await sende("klima", { an, trotzdem });
  if (antwort?.code === "trotzdem" && await frage("Das Auto hat nicht gemeldet, welche Klima-Zeiten in ihm gespeichert sind. "
    + "Wenn du trotzdem klimatisierst, werden Zeiten gelöscht, die du am Auto oder in der Opel-App eingestellt hast.", "Trotzdem")) {
    schalteKlima(true);
  }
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
  $("stoppen").disabled = $("klima").disabled = true;
  let fehler = null, a = null;
  try {
    a = await hole(`/api/${was}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Ladestopp": "1" },
      body: JSON.stringify(daten),
    });
    auftragLaeuft = false;
    if (a.status) zeige(a.status); else if (status) zeige(status);
    fehler = a.fehler || (a.fertig === false ? "Der PC ist beschäftigt und führt das gleich aus." : null);
  } catch {
    fehler = "PC nicht erreichbar. Es ist unklar, ob der Auftrag angekommen ist.";
  }
  auftragLaeuft = false;
  if (fehler) {
    zeigeHinweis(fehler);
    window.scrollTo({ top: 0 });
  }
  return a;
}

$("stoppen").addEventListener("click", async () => {
  if (await frage("Laden jetzt stoppen? Neu starten kannst du es danach nur selbst am Auto, in der Opel-App oder hier "
    + "mit einem höheren Ziel.", "Stoppen", "Weiterladen")) sende("stopp");
});
// Kein Absende-Knopf: Sonst würde die Enter-Taste abbrechen statt speichern.
document.querySelectorAll("[data-zu]").forEach(b => b.addEventListener("click", () => b.closest("dialog").close()));
$("klima").addEventListener("click", () => schalteKlima());
document.querySelectorAll("[data-befehl]").forEach(b => b.addEventListener("click", async () => {
  const was = b.dataset.befehl;
  if (was === "hupe" && !await frage("Das Auto hupt einmal laut.", "Hupen")) return;
  if (was === "entriegeln" && !await frage("Auto aufschließen? Danach kann jeder einsteigen, bis es wieder abgeschlossen ist.",
    "Aufschließen")) return;
  const a = await sende(was);
  if (a?.fertig && !a.fehler) zeigeHinweis({ licht: "Das Auto blinkt gleich 10 Sekunden lang.", hupe: "Das Auto hupt gleich.",
    verriegeln: "Das Auto wird abgeschlossen. Ob es geklappt hat, steht hier in etwa einer Minute.",
    entriegeln: "Das Auto wird aufgeschlossen. Ob es geklappt hat, steht hier in etwa einer Minute." }[was], true);
}));
$("plan-an").addEventListener("click", () => aendereEinstellungen({ klima_an: !status.einstellungen.klima_an }));
$("vorlauf").addEventListener("change", () => {
  $("vorlauf").blur();
  aendereEinstellungen({ klima_vorlauf: Number($("vorlauf").value) });
});
$("abfragen").addEventListener("click", () => {
  $("abfragen").disabled = true;
  sende("abfrage");
});
["ziel", "abfahrt"].forEach(name => $(`${name}-stunde`).addEventListener("change", () => pruefeStunde(name)));
$("voll").addEventListener("click", () => { fuelleUhrzeit(null); sende("ziel", { ziel: 100 }); });
$("ziel-loeschen").addEventListener("click", () => { fuelleUhrzeit(null); sende("ziel", { ziel: null }); });
$("ziel-form").addEventListener("submit", e => {
  e.preventDefault();
  sende("ziel", { ziel: Number($("ziel-prozent").value), bis: leseUhrzeit("ziel"), klima: $("ziel-klima").checked });
});

function waehleSeite() {
  const name = ["auto", "laden", "fahrten", "auswertung"].find(n => `#${n}` === location.hash) || "auto";
  document.querySelectorAll(".seite").forEach(s => { s.hidden = s.id !== `seite-${name}`; });
  document.querySelectorAll(".leiste a").forEach(a =>
    a.hash === `#${name}` ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  window.scrollTo(0, 0);
  if (name === "fahrten" || name === "auswertung") ladeMonat();
}
// Ohne Eintrag im Verlauf: Die Zurück-Taste soll nicht durch alle Bereiche blättern.
document.querySelectorAll(".leiste a").forEach(a => a.addEventListener("click", e => {
  e.preventDefault();
  history.replaceState(null, "", a.hash);
  waehleSeite();
}));

/** Zurück-Taste der Android-App. false: Hier gibt es nichts mehr zu schließen, die App darf beenden. */
function zurueck() {
  const dialoge = document.querySelectorAll("dialog[open]");
  if (dialoge.length) { dialoge[dialoge.length - 1].close(); return true; }
  if (!location.hash || location.hash === "#auto") return false;
  history.replaceState(null, "", "#auto");
  waehleSeite();
  return true;
}

window.addEventListener("DOMContentLoaded", () => { waehleSeite(); aktualisiere(); });
setInterval(() => { if (!document.hidden) aktualisiere(); }, 5000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) aktualisiere(); });
