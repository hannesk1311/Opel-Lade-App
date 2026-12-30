"use strict";
// Fahrtenbuch, Auswertung, Orte und Einstellungen. Nutzt die Helfer aus app.js.

const ZWECKE = { privat: "Privat", arbeitsweg: "Arbeitsweg", dienstlich: "Dienstlich", offen: "Ohne Zuordnung" };
const AENDERUNG = { zweck: "Art", notiz: "Notiz", verbunden: "Verbunden" };
const datum = (sekunden, form) => new Intl.DateTimeFormat("de-DE", form).format(sekunden * 1000);
const uhr = s => datum(s, { hour: "2-digit", minute: "2-digit" });
const tagName = s => datum(s, { weekday: "long", day: "numeric", month: "long" });
const summe = (liste, wert) => liste.reduce((bisher, e) => bisher + (wert(e) || 0), 0);
const zweckVon = f => f.zweck || "offen";

let monat = [new Date().getFullYear(), new Date().getMonth()];
let monatsdaten = null;
let nurOffene = false;

function gleicherTag(a, b) {
  return new Date(a * 1000).toDateString() === new Date(b * 1000).toDateString();
}

function tagUndUhr(s) {
  const jetzt = Date.now() / 1000;
  const tag = gleicherTag(s, jetzt) ? "heute" : gleicherTag(s, jetzt - 86400) ? "gestern"
    : datum(s, { weekday: "short", day: "numeric", month: "numeric" });
  return `${tag} ${uhr(s)}`;
}

function dauer(sekunden) {
  const minuten = Math.round(sekunden / 60);
  return minuten < 60 ? `${minuten} Min.` : `${Math.floor(minuten / 60)} Std. ${minuten % 60} Min.`;
}

function monatText([jahr, m]) {
  return `${jahr}-${zweistellig(m + 1)}`;
}

// --- Laden und Blättern ---

async function ladeMonat() {
  const gewuenscht = monatText(monat);
  document.querySelectorAll(".monat-name").forEach(e => {
    e.textContent = datum(new Date(...monat, 1) / 1000, { month: "long", year: "numeric" });
  });
  const jetzt = new Date();
  document.querySelectorAll('[data-monat="1"]').forEach(b => {
    b.disabled = monat[0] * 12 + monat[1] >= jetzt.getFullYear() * 12 + jetzt.getMonth();
  });
  document.querySelectorAll("[data-export]").forEach(a => {
    a.href = `/api/${a.dataset.export}.csv?zeit=${"jahr" in a.dataset ? monat[0] : gewuenscht}`;
  });
  try {
    const [daten, jahr] = await Promise.all([hole(`/api/monat?zeit=${gewuenscht}`), hole(`/api/monat?zeit=${monat[0]}`)]);
    if (gewuenscht !== monatText(monat)) return; // inzwischen weitergeblättert
    if (daten.fehler || jahr.fehler) throw new Error(daten.fehler || jahr.fehler);
    monatsdaten = daten;
    zeigeFahrten(daten);
    zeigeAuswertung(daten, jahr);
  } catch (e) {
    zeigeHinweis(e.name === "Error" ? e.message : "PC nicht erreichbar. Das Fahrtenbuch liegt auf dem PC.");
  }
}

document.querySelectorAll("[data-monat]").forEach(b => b.addEventListener("click", () => {
  const neu = new Date(monat[0], monat[1] + Number(b.dataset.monat), 1);
  monat = [neu.getFullYear(), neu.getMonth()];
  nurOffene = false;
  ladeMonat();
}));

// --- Liste der Fahrten ---

function zeigeFahrten({ fahrten, beginn }) {
  const km = summe(fahrten, f => f.km);
  $("fahrten-summe").replaceChildren(baue("strong", "", `${zahl(km)} km`),
    `in ${fahrten.length} ${fahrten.length === 1 ? "Fahrt" : "Fahrten"}, ${dauer(summe(fahrten, f => f.ende - f.start))} am Steuer`);
  $("fahrten-summe").hidden = !fahrten.length;
  const ohne = fahrten.filter(f => !f.zweck && !f.offen).length;
  if (!ohne) nurOffene = false;
  $("nur-offene").hidden = !ohne;
  $("nur-offene").textContent = nurOffene ? "Alle Fahrten zeigen" : `${ohne} ohne Zuordnung`;
  $("nur-offene").setAttribute("aria-pressed", nurOffene);

  const liste = [];
  let gruppe = null, tag = null;
  for (const f of fahrten.filter(f => !nurOffene || (!f.zweck && !f.offen))) {
    if (tag === null || !gleicherTag(tag, f.start)) {
      tag = f.start;
      const heute = fahrten.filter(g => gleicherTag(g.start, tag));
      liste.push(baue("h2", "tag", tagName(tag), baue("span", "", `${zahl(summe(heute, g => g.km), 1)} km`)));
      liste.push(gruppe = baue("div"));
    }
    gruppe.append(baueFahrt(f));
  }
  if (!fahrten.length) {
    liste.push(baue("p", "leer-text", beginn === null
      ? "Noch keine Fahrten. Ab jetzt wird jede Fahrt von selbst eingetragen, solange der PC läuft."
      : new Date(...monat, 28) < beginn * 1000 ? `Die Aufzeichnung hat am ${datum(beginn, { dateStyle: "long" })} begonnen.`
        : "In diesem Monat gibt es keine Fahrten."));
  }
  $("fahrten-liste").replaceChildren(...liste);
}

function baueFahrt(f) {
  const platz = name => baue("span", name ? "platz" : "platz ohne", name || "Ort ohne Namen");
  const knopf = baue("button", `fahrt ${zweckVon(f)}`,
    baue("span", "uhr", (f.geschaetzt ? "~" : "") + uhr(f.start)), baue("span", "weg"), baue("span", "punkte", baue("i"), baue("i")),
    platz(f.von), baue("span", "km", `${zahl(f.km, 1)} km`),
    baue("span", "uhr", f.offen ? "" : uhr(f.ende)), f.offen ? baue("span", "platz", "Unterwegs") : platz(f.nach),
    baue("span", f.zweck || f.offen ? "art" : "art fehlt", f.zweck ? ZWECKE[f.zweck] : f.offen ? "" : "Art fehlt"),
    f.notiz ? baue("span", "notiz", f.notiz) : null);
  knopf.type = "button";
  knopf.addEventListener("click", () => zeigeFahrt(f.id));
  return knopf;
}

$("nur-offene").addEventListener("click", () => { nurOffene = !nurOffene; zeigeFahrten(monatsdaten); });

// --- Eine Fahrt ---

let offeneFahrt = null;

async function zeigeFahrt(id) {
  let f;
  try {
    f = await hole(`/api/fahrt?id=${id}`);
    if (f.fehler) throw new Error(f.fehler);
  } catch (e) {
    zeigeHinweis(e.name === "Error" ? e.message : "PC nicht erreichbar.");
    return;
  }
  offeneFahrt = f;
  $("fahrt-titel").textContent = f.offen ? "Unterwegs" : f.von || f.nach
    ? `${f.von || "Ohne Namen"} bis ${f.nach || "ohne Namen"}` : "Fahrt ohne Ortsnamen";
  $("fahrt-zeit").textContent = `${tagName(f.start)}, ${uhr(f.start)} bis ${uhr(f.ende)} Uhr`;
  zeichneStrecke(f);
  $("fahrt-hinweis").hidden = !f.geschaetzt && !f.luecke;
  $("fahrt-hinweis").textContent = f.luecke
    ? "Der PC war währenddessen aus. Die Kilometer stimmen, die Zeiten sind geschätzt, und es können mehrere Fahrten sein."
    : "Das Auto hat den Beginn nicht genau gemeldet. Die Uhrzeit ist aus der Strecke geschätzt.";
  const zeilen = [
    ["Strecke", `${zahl(f.km, 1)} km`], ["Dauer", dauer(f.ende - f.start)],
    ["Kilometerstand", `${zahl(f.km_start, 1)} bis ${zahl(f.km_ende, 1)}`],
    ["Durchschnitt", f.ende > f.start && !f.geschaetzt ? `${zahl(f.km / (f.ende - f.start) * 3600)} km/h` : null],
    ["Ladestand", f.level_start !== null && f.level_ende !== null ? `${zahl(f.level_start)} % bis ${zahl(f.level_ende)} %` : null],
    ["Verbrauch", f.verbrauch !== null ? `etwa ${zahl(f.verbrauch, 1)} kWh je 100 km` : null],
    ["Außentemperatur", f.temperatur !== null ? `${zahl(f.temperatur)} °C` : null],
  ].filter(([, wert]) => wert);
  $("fahrt-zahlen").replaceChildren(...zeilen.map(([name, wert]) => baue("div", "", baue("dt", "", name), baue("dd", "", wert))));
  zeigeZweck();
  $("fahrt-notiz").value = f.notiz;
  $("fahrt-orte").replaceChildren(...[["von", "Start"], ["nach", "Ziel"]].filter(([n]) => f[`${n}_ort`] && !(f.offen && n === "nach"))
    .map(([n, name]) => {
      const knopf = baue("button", "", f[n] ? `${name} umbenennen` : `${name} benennen`);
      knopf.type = "button";
      knopf.addEventListener("click", async () => {
        if (await benenneOrt(f[`${n}_ort`], f[n])) { $("fahrt").close(); zeigeFahrt(id); }
      });
      return knopf;
    }));
  $("fahrt-verbinden").hidden = !f.verbindbar;
  $("fahrt-aenderungen").replaceChildren(...(f.aenderungen.length ? [baue("h3", "", "Änderungen"),
    baue("ul", "", ...f.aenderungen.map(a => baue("li", "",
      `${tagUndUhr(a.zeit)}: ${AENDERUNG[a.feld] || a.feld} von „${ZWECKE[a.alt] || a.alt || "leer"}“ auf „${ZWECKE[a.neu] || a.neu || "leer"}“`)))] : []));
  $("fahrt").showModal();
  $("fahrt").scrollTop = 0;
}

function zeigeZweck() {
  document.querySelectorAll("[data-zweck]").forEach(b => {
    b.setAttribute("aria-pressed", b.dataset.zweck === offeneFahrt.zweck);
    b.disabled = offeneFahrt.offen;
  });
  $("fahrt-strecke").setAttribute("class", `strecke ${zweckVon(offeneFahrt)}`);
}

/** Nur die Form der Strecke. Eine echte Karte müsste deine Orte an einen fremden Server schicken. */
function zeichneStrecke({ strecke, luecke }) {
  const svg = $("fahrt-strecke"), ns = "http://www.w3.org/2000/svg";
  svg.replaceChildren();
  svg.toggleAttribute("hidden", strecke.length < 2);
  if (strecke.length < 2) return;
  const breite0 = strecke[0][0] * Math.PI / 180;
  const punkte = strecke.map(([b, l]) => [l * Math.cos(breite0), -b]);
  const [xs, ys] = [0, 1].map(i => punkte.map(p => p[i]));
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const mass = Math.min(272 / (x1 - x0 || 1e-9), 102 / (y1 - y0 || 1e-9));
  const orte = punkte.map(([x, y]) => [160 + (x - (x0 + x1) / 2) * mass, 75 + (y - (y0 + y1) / 2) * mass]);
  const linie = document.createElementNS(ns, "polyline");
  linie.setAttribute("points", orte.map(p => p.map(w => w.toFixed(1)).join()).join(" "));
  if (luecke || strecke.length === 2) linie.setAttribute("stroke-dasharray", "1 10");
  svg.append(linie, ...[[orte[0], "start"], [orte.at(-1), ""]].map(([[x, y], klasse]) => {
    const kreis = document.createElementNS(ns, "circle");
    kreis.setAttribute("cx", x);
    kreis.setAttribute("cy", y);
    kreis.setAttribute("r", 8);
    kreis.setAttribute("class", klasse);
    return kreis;
  }));
}

document.querySelectorAll("[data-zweck]").forEach(b => b.addEventListener("click", async () => {
  const a = await sendeAusDialog("fahrt", { id: offeneFahrt.id, zweck: b.dataset.zweck });
  if (a) { offeneFahrt.zweck = b.dataset.zweck; zeigeZweck(); }
}));
$("fahrt-verbinden").addEventListener("click", async () => {
  if (!await frage("Aus dieser und der vorigen Fahrt wird eine. Das lässt sich nicht rückgängig machen.", "Verbinden")) return;
  if (await sendeAusDialog("fahrt-verbinden", { id: offeneFahrt.id })) { offeneFahrt = null; $("fahrt").close(); }
});
$("fahrt").addEventListener("close", async () => {
  const f = offeneFahrt, notiz = $("fahrt-notiz").value.trim().replace(/\s+/g, " ");
  if (f && notiz !== f.notiz) {
    f.notiz = notiz;
    await sendeAusDialog("fahrt", { id: f.id, notiz });
  }
  ladeMonat();
});

/** Wie sende(), liefert aber nur bei Erfolg etwas und schließt bei einem Fehler den Dialog, damit er zu sehen ist. */
async function sendeAusDialog(was, daten) {
  const a = await sende(was, daten);
  if (a && !a.fehler) return a;
  document.querySelectorAll("dialog[open]").forEach(d => d.close());
  return null;
}

// --- Orte ---

function setzeArt(art) {
  document.querySelectorAll("[data-art]").forEach(b => b.setAttribute("aria-pressed", b.dataset.art === art));
}
document.querySelectorAll("[data-art]").forEach(b => b.addEventListener("click", () => {
  setzeArt(b.dataset.art);
  if (b.dataset.art !== "sonst" && !$("ort-name").value) $("ort-name").value = b.textContent;
}));

async function benenneOrt([breite, laenge], name) {
  let art = "sonst";
  if (name) try { art = (await hole("/api/orte")).orte.find(o => o.name === name)?.art || art; } catch { /* bleibt "sonst" */ }
  $("ort-titel").textContent = name ? "Ort umbenennen" : "Ort benennen";
  $("ort-stelle").textContent = `Koordinaten ${zahl2(breite)}, ${zahl2(laenge)}`;
  $("ort-karte").hidden = ALTE_APP;
  $("ort-karte").onclick = () => oeffneKarte([breite, laenge]);
  $("ort-name").value = name || "";
  setzeArt(art);
  if (!await zeigeDialog($("ort"))) return false;
  const neu = $("ort-name").value.trim();
  if (!neu) return false;
  art = document.querySelector('[data-art][aria-pressed="true"]').dataset.art;
  return await sendeAusDialog("ort", { name: neu, art, breite, laenge }) !== null;
}
const zahl2 = wert => wert.toFixed(5);

$("standort-karte").addEventListener("click", () => {
  const o = status.auto.standort;
  if (ALTE_APP) zeigeHinweis(`Karten öffnet die App erst ab Version 1.3. Koordinaten: ${zahl2(o.breite)}, ${zahl2(o.laenge)}`, true);
  else oeffneKarte([o.breite, o.laenge]);
});
$("standort-name").addEventListener("click", () => {
  const o = status.auto.standort;
  benenneOrt([o.breite, o.laenge], o.ort);
});

// --- Auswertung ---

function zeigeAuswertung({ fahrten, ladungen }, jahr) {
  zeichneSaeulen(fahrten);
  const km = summe(fahrten, f => f.km);
  $("aufteilung").replaceChildren(...Object.keys(ZWECKE).map(z => [z, summe(fahrten.filter(f => zweckVon(f) === z), f => f.km)])
    .filter(([, wert]) => wert > 0).map(([z, wert]) => baue("div", z, baue("dt", "", ZWECKE[z]),
      baue("dd", "", `${zahl(wert)} km `, baue("small", "", `${zahl(wert / km * 100)} %`)))));

  const w = werte(fahrten, ladungen);
  $("zahlen").replaceChildren(...[
    ["Verbrauch", w.verbrauch && `${zahl(w.verbrauch, 1)} kWh je 100 km`],
    ["Geladen", `${zahl(w.kwh)} kWh in ${ladungen.length} ${ladungen.length === 1 ? "Ladevorgang" : "Ladevorgängen"}`],
    ["Stromkosten", `${zahl(w.kosten, 2)} €`],
    ["Kosten je 100 km", w.verbrauch && w.kwh ? `${zahl(w.verbrauch * w.kosten / w.kwh, 2)} €` : null],
    ["Längste Fahrt", fahrten.length ? `${zahl(Math.max(...fahrten.map(f => f.km)), 1)} km` : null],
  ].filter(([, wert]) => wert).map(([name, wert]) => baue("div", "", baue("dt", "", name), baue("dd", "", wert))));
  $("zahlen-text").textContent = status
    ? `Gerechnet mit ${zahl(status.einstellungen.strompreis, 1)} Cent je kWh und ${zahl(status.einstellungen.akku_kwh)} kWh Akku. Änderbar in den Einstellungen.` : "";

  const zeigeLadungen = liste => {
    $("ladungen").replaceChildren(...(liste.length ? liste.map(baueLadung)
      : [baue("li", "leise", "In diesem Monat wurde nicht geladen.")]));
    $("ladungen-mehr").hidden = liste.length === ladungen.length;
  };
  zeigeLadungen(ladungen.length > 6 ? ladungen.slice(0, 5) : ladungen);
  $("ladungen-mehr").onclick = () => zeigeLadungen(ladungen);
  $("ladungen-mehr").textContent = `Alle ${ladungen.length} anzeigen`;
  zeigeJahr(jahr);
}

function werte(fahrten, ladungen) {
  const gemessen = fahrten.filter(f => f.kwh !== null);
  const km = summe(gemessen, f => f.km);
  return { verbrauch: km >= 20 ? summe(gemessen, f => f.kwh) / km * 100 : null,
    kwh: summe(ladungen, l => l.kwh), kosten: summe(ladungen, l => l.kosten) };
}

function baueLadung(l) {
  const knopf = baue("button", "",
    baue("strong", "", l.ort || "Ort ohne Namen"), baue("strong", "", `${zahl(l.kosten, 2)} €`),
    baue("span", "", l.offen ? `Seit ${tagUndUhr(l.start)} Uhr` : `${tagUndUhr(l.start)} bis ${uhr(l.ende)}`),
    baue("span", "", `${zahl(l.level_start)} auf ${zahl(l.level_ende)} %, ${zahl(l.kwh, 1)} kWh`));
  knopf.type = "button";
  knopf.addEventListener("click", async () => {
    $("ladung-text").textContent = `${l.ort || "Ort ohne Namen"}, ${tagUndUhr(l.start)}, ${zahl(l.kwh, 1)} kWh im Akku`;
    $("ladung-kosten").value = l.kosten_eigene ? zahl(l.kosten, 2) : "";
    $("ladung-kosten").placeholder = `${zahl(l.kosten, 2)} (berechnet)`;
    if (!await zeigeDialog($("ladung"))) return;
    const kosten = leseZahl("ladung-kosten");
    if (Number.isNaN(kosten)) { zeigeHinweis("Die Kosten müssen eine Zahl sein, zum Beispiel 12,50."); return; }
    await sende("ladung", { id: l.id, kosten });
    ladeMonat();
  });
  return baue("li", "", knopf);
}

function leseZahl(id) {
  const text = $(id).value.trim().replace(/\s|€/g, "");
  return text ? Number(text.includes(",") ? text.replace(/\./g, "").replace(",", ".") : text) : null;
}

function zeichneSaeulen(fahrten) {
  const svg = $("saeulen"), ns = "http://www.w3.org/2000/svg";
  const teil = (name, werte, klasse, text) => {
    const e = document.createElementNS(ns, name);
    for (const [n, w] of Object.entries(werte)) e.setAttribute(n, w);
    if (klasse) e.setAttribute("class", klasse);
    if (text) e.textContent = text;
    return e;
  };
  const tage = new Date(monat[0], monat[1] + 1, 0).getDate();
  const jeTag = Array.from({ length: tage }, () => []);
  fahrten.forEach(f => jeTag[new Date(f.start * 1000).getDate() - 1].push(f));
  const hoechste = Math.max(10, ...jeTag.map(t => summe(t, f => f.km)));
  const schritt = [5, 10, 20, 25, 50, 100, 200, 250, 500, 1000].find(s => hoechste / s <= 3.2) || 1000;
  const oben = Math.ceil(hoechste / schritt) * schritt, unten = 136, hoehe = 124, links = 30;
  const platz = (350 - links) / tage, y = km => unten - km / oben * hoehe;
  const teile = [];
  for (let km = 0; km <= oben; km += schritt) {
    teile.push(teil("line", { x1: links, x2: 350, y1: y(km), y2: y(km) }, "raster"),
      teil("text", { x: links - 6, y: y(km) + 4, "text-anchor": "end" }, "", km ? zahl(km) : "km"));
  }
  jeTag.forEach((liste, i) => {
    const x = links + i * platz;
    let km = 0;
    const saeule = Object.keys(ZWECKE).map(z => [z, summe(liste.filter(f => zweckVon(f) === z), f => f.km)]).filter(([, w]) => w > 0);
    saeule.forEach(([z, wert], n) => {
      const luecke = n ? 2 : 0, h = Math.max(1, wert / oben * hoehe - luecke), b = platz - 2.5, y0 = y(km) - luecke;
      const r = n === saeule.length - 1 ? Math.min(3, h) : 0; // nur das obere Ende ist rund
      teile.push(teil("path", { d: `M${x + 1.25} ${y0}v${r - h}q0 ${-r} ${r} ${-r}h${b - 2 * r}q${r} 0 ${r} ${r}v${h - r}z` }, `saeule ${z}`));
      km += wert;
    });
    if (i === 0 || (i + 1) % 5 === 0 && tage - i > 2 || i === tage - 1) {
      teile.push(teil("text", { x: x + platz / 2, y: 152, "text-anchor": "middle" }, "", String(i + 1)));
    }
    const flaeche = teil("rect", { x, y: 0, width: platz, height: unten }, "flaeche");
    const waehle = () => {
      svg.querySelectorAll(".gewaehlt").forEach(e => e.classList.remove("gewaehlt"));
      flaeche.classList.add("gewaehlt");
      $("saeulen-text").textContent = `${tagName(new Date(monat[0], monat[1], i + 1) / 1000)}: `
        + (liste.length ? `${zahl(km, 1)} km in ${liste.length} ${liste.length === 1 ? "Fahrt" : "Fahrten"}` : "keine Fahrt");
    };
    flaeche.addEventListener("click", waehle);
    flaeche.addEventListener("pointerenter", waehle);
    teile.push(flaeche);
  });
  svg.replaceChildren(...teile);
  svg.setAttribute("aria-label", `Kilometer je Tag, zusammen ${zahl(summe(fahrten, f => f.km))} km. Die Werte stehen auch im Fahrtenbuch.`);
  $("saeulen-text").textContent = fahrten.length ? "Tippe auf einen Tag." : "In diesem Monat gibt es keine Fahrten.";
}

function zeigeJahr({ fahrten, ladungen }) {
  $("jahr-titel").textContent = `Alle Monate ${monat[0]}`;
  const monatVon = e => new Date(e.start * 1000).getMonth();
  const zelle = (name, ...inhalt) => baue(name, "", ...inhalt);
  const zeile = (erste, f, l, klasse) => {
    const w = werte(f, l);
    return baue("tr", klasse, zelle("td", erste), zelle("td", zahl(summe(f, x => x.km))), zelle("td", zahl(w.kwh)),
      zelle("td", w.verbrauch ? zahl(w.verbrauch, 1) : "–"), zelle("td", zahl(w.kosten, 2)));
  };
  const zeilen = [];
  for (let m = 0; m < 12; m++) {
    const f = fahrten.filter(x => monatVon(x) === m), l = ladungen.filter(x => monatVon(x) === m);
    if (!f.length && !l.length) continue;
    const knopf = baue("button", "", datum(new Date(monat[0], m, 1) / 1000, { month: "long" }));
    knopf.type = "button";
    knopf.addEventListener("click", () => { monat = [monat[0], m]; ladeMonat(); window.scrollTo(0, 0); });
    zeilen.push(zeile(knopf, f, l, ""));
  }
  $("jahr").replaceChildren(
    baue("thead", "", baue("tr", "", ...["Monat", "km", "kWh geladen", "kWh je 100 km", "Kosten €"].map(t => zelle("th", t)))),
    baue("tbody", "", ...zeilen, zeile("Zusammen", fahrten, ladungen, "summe-zeile")));
}

document.querySelectorAll("[data-export]").forEach(a => a.addEventListener("click", e => {
  if (!ALTE_APP) return;
  e.preventDefault();
  $("export-text").hidden = false;
  $("export-text").textContent = "Dateien speichert die App erst ab Version 1.3. Am PC geht es sofort: http://localhost:8765 im Browser öffnen.";
}));

// --- Einstellungen ---

async function zeigeOrte() {
  try {
    const { orte } = await hole("/api/orte");
    $("orte").replaceChildren(...(orte.length ? orte.map(o => {
      const knopf = baue("button", "", "Löschen");
      knopf.type = "button";
      knopf.setAttribute("aria-label", `${o.name} löschen`);
      knopf.addEventListener("click", async () => {
        if (await frage(`„${o.name}“ löschen? Die Fahrten bleiben, zeigen dort aber keinen Namen mehr.`, "Löschen")
          && await sendeAusDialog("ort-loeschen", { id: o.id })) zeigeOrte();
      });
      return baue("li", "", o.name, knopf);
    }) : [baue("li", "leise", "Noch keine. Orte benennst du in einer Fahrt oder beim Standort.")]));
  } catch { $("orte").replaceChildren(baue("li", "leise", "PC nicht erreichbar.")); }
}

$("einstellungen-auf").addEventListener("click", async () => {
  if (!status) return;
  const felder = { "e-strompreis": "strompreis", "e-ladeverlust": "ladeverlust", "e-akku": "akku_kwh" };
  for (const [id, name] of Object.entries(felder)) $(id).value = String(status.einstellungen[name]).replace(".", ",");
  zeigeOrte();
  if (await zeigeDialog($("einstellungen"))) {
    await aendereEinstellungen(Object.fromEntries(Object.entries(felder).map(([id, name]) => [name, leseZahl(id)])));
  }
  if (["#fahrten", "#auswertung"].includes(location.hash)) ladeMonat();
});
