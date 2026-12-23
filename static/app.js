"use strict";
const $ = id => document.getElementById(id);
const show = (id, on = true) => $(id).classList.toggle("hidden", !on);
// Meldung in eine Textzeile schreiben; err färbt sie rot (leerer Text blendet sie per CSS aus)
const say = (id, text = "", err = false) => { $(id).textContent = text; $(id).classList.toggle("err", err); };

const POLL_MS = 800;     // Fortschritt abfragen
const LOAD_POLL_MS = 400; // Ladefortschritt abfragen
const RETRY_MS = 2000;   // erneut versuchen, wenn der Server nicht antwortet
const MAX_LOG = 400;     // so viele Log-Zeilen im Browser behalten
const OFFLINE = "Keine Verbindung zum Server … versuche erneut";

let info = null;         // geladene Playlist-/Video-Infos (entries mit on/manual/reason)
let jobId = null;        // laufender Download
let logLines = [], logSeen = 0;  // Log im Browser; Anzahl bereits empfangener Zeilen

// ---------- Hilfsfunktionen ----------
const fmt = s => {
  if (s == null) return "?";
  s = Math.round(s); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(x).padStart(2, "0");
};
const esc = t => String(t).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const reEsc = t => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

async function api(path, body) {
  const r = await fetch(path, body ? {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)} : {});
  let j = {}; try { j = await r.json(); } catch {}
  if (!r.ok) { const err = new Error(j.error || r.statusText); err.status = r.status; throw err; }
  return j;
}

// ---------- Einstellungen merken ----------
const SAVE = ["maxdur", "words", "format", "outdir", "folder", "album", "archive", "cookies"];
async function loadSettings() {
  const s = JSON.parse(localStorage.getItem("ytgui") || "{}");
  for (const k of SAVE) if (k in s) {
    const el = $(k); if (el.type === "checkbox") el.checked = s[k]; else el.value = s[k];
  }
  // Standard-Zielordner kommt vom Backend
  if (!$("outdir").value) {
    try { $("outdir").value = (await api("/api/config")).default_dir; } catch {}
  }
}
function saveSettings() {
  const s = {}; for (const k of SAVE) { const el = $(k); s[k] = el.type === "checkbox" ? el.checked : el.value; }
  localStorage.setItem("ytgui", JSON.stringify(s));
}
SAVE.forEach(k => $(k).addEventListener("change", saveSettings));

// ---------- Liste ----------
// Tabelle wird einmal pro Laden gebaut; danach aktualisiert paint() nur einzelne Zeilen.
function buildTable() {
  const frag = document.createDocumentFragment();
  for (const e of info.entries) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td><input type="checkbox"></td>
      <td class="n">${e.index}</td>
      <td class="th">${e.thumb ? `<img src="${esc(e.thumb)}" loading="lazy" referrerpolicy="no-referrer" alt="">` : `<div class="ph"></div>`}</td>
      <td class="t"><span class="title"></span><span class="tag hidden"></span>
        ${e.channel ? `<div class="ch">${esc(e.channel)}</div>` : ""}</td>
      <td class="d">${fmt(e.duration)}</td>`;
    tr.querySelector(".title").textContent = e.title;
    e.tr = tr; e.box = tr.querySelector("input"); e.tag = tr.querySelector(".tag");
    e.box.onchange = () => { e.manual = e.on = e.box.checked; paint(e); count(); };
    tr.onclick = ev => { if (ev.target !== e.box) e.box.click(); };  // ganze Zeile klickbar
    frag.appendChild(tr);
  }
  $("tbody").replaceChildren(frag);
  sortBy("index", 1);  // neue Liste startet in Playlist-Reihenfolge
}
function paint(e) {
  e.tr.classList.toggle("off", !e.on);
  e.box.checked = e.on;
  e.tag.textContent = e.reason || "";
  e.tag.classList.toggle("hidden", !e.reason);
}
function setAll(on) {
  if (!info) return;
  for (const e of info.entries) { e.manual = e.on = on; paint(e); }
  count();
}
function count() {
  if (!info) { $("go").disabled = true; return; }
  let n = 0, tot = 0;
  for (const e of info.entries) if (e.on) { n++; tot += e.duration || 0; }
  $("count").textContent = `${n} von ${info.entries.length} ausgewählt`;
  $("total").textContent = `${fmt(tot)} gesamt`;
  $("go").disabled = n === 0 || !!jobId;
}
$("all").onclick = () => setAll(true);
$("none").onclick = () => setAll(false);

// ---------- Sortieren ----------
// Ordnet nur die vorhandenen Zeilen um; info.entries behält die Playlist-Reihenfolge.
// Einträge ohne Länge stehen immer am Ende.
const SORTS = {
  index: (a, b) => a.index - b.index,
  title: (a, b) => a.title.localeCompare(b.title, "de", {numeric: true, sensitivity: "base"}),
  duration: (a, b) => a.duration - b.duration,
};
let sortKey = "index", sortDir = 1;  // 1 = aufsteigend, -1 = absteigend
function sortBy(key, dir) {
  sortKey = key; sortDir = dir;
  for (const th of document.querySelectorAll("th.sort")) {
    const on = th.dataset.key === key;
    th.classList.toggle("asc", on && dir === 1);
    th.classList.toggle("desc", on && dir === -1);
    th.setAttribute("aria-sort", on ? (dir === 1 ? "ascending" : "descending") : "none");
  }
  if (!info) return;
  const rows = info.entries.slice().sort((a, b) => {
    if (key === "duration" && (a.duration == null) !== (b.duration == null)) return a.duration == null ? 1 : -1;
    return dir * (SORTS[key](a, b) || 0) || a.index - b.index;
  });
  $("tbody").append(...rows.map(e => e.tr));  // append verschiebt vorhandene Zeilen
}
for (const th of document.querySelectorAll("th.sort")) {
  th.tabIndex = 0;
  th.onclick = () => sortBy(th.dataset.key, th.dataset.key === sortKey ? -sortDir : 1);
  th.onkeydown = ev => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); th.click(); } };
}

// ---------- Filter ----------
// Baut die Prüffunktion einmal pro Filteränderung (nicht pro Eintrag).
// Sie liefert den Grund, warum ein Eintrag rausfällt, oder null.
function makeFilter() {
  const max = parseFloat($("maxdur").value);
  const words = $("words").value.split(",").map(w => w.trim()).filter(Boolean)
    .map(w => [w, new RegExp("(^|[^\\p{L}\\p{N}])" + reEsc(w) + "($|[^\\p{L}\\p{N}])", "iu")]);
  return e => {
    if (max > 0 && e.duration != null && e.duration > max * 60) return "zu lang";
    for (const [w, re] of words) if (re.test(e.title)) return "„" + w + "“";
    return null;
  };
}

// Von Hand gesetzte Häkchen (e.manual) bleiben erhalten; reset=true verwirft sie.
function applyFilter(reset = false) {
  if (!info) return;
  const reason = makeFilter();
  for (const e of info.entries) {
    if (reset) e.manual = null;
    e.reason = reason(e);
    e.on = e.manual ?? !e.reason;
    paint(e);
  }
  count();
}
let filterTimer;
const filterSoon = () => { clearTimeout(filterTimer); filterTimer = setTimeout(applyFilter, 150); };
$("maxdur").addEventListener("input", filterSoon);
$("words").addEventListener("input", filterSoon);
$("refilter").onclick = () => applyFilter(true);

// ---------- Laden ----------
// Laden läuft im Hintergrund (/api/info → Aufgabe); Fortschritt wird abgefragt, bis sie fertig ist.
let loadId = null, loadStart = 0;  // laufende Lade-Aufgabe; Startzeit für die Zeitanzeige
$("load").onclick = async () => {
  const url = $("url").value.trim(); if (!url || loadId) return;
  $("load").disabled = true; say("loadmsg");
  loadStart = Date.now(); showLoad({}); show("loadprog"); $("lcancel").disabled = false;
  let r;
  try { r = await api("/api/info", {url, cookies: $("cookies").value}); }
  catch (err) { return loadEnd(err.message, true); }
  loadId = r.task;
  pollLoad(url, r.task);
};
async function pollLoad(url, id) {
  if (id !== loadId) return;  // abgebrochen
  let t;
  try { t = await api(`/api/info?id=${id}`); } catch (err) {
    if (err.status === 404) return loadEnd(err.message, true);
    $("lstate").textContent = OFFLINE;
    return setTimeout(() => pollLoad(url, id), RETRY_MS);
  }
  if (id !== loadId) return;
  if (t.state === "running") { showLoad(t); return setTimeout(() => pollLoad(url, id), LOAD_POLL_MS); }
  if (t.state === "cancelled") return loadEnd("Laden abgebrochen.");
  if (t.state !== "done") return loadEnd(t.error || "Laden fehlgeschlagen.", true);
  loadEnd();
  info = t.result; info.url = url;
  $("pltitle").textContent = (info.playlist ? "Playlist: " : "Video: ") + info.title;
  show("folderwrap", info.playlist); showAlbum();
  show("listcard"); show("optcard");
  buildTable(); applyFilter();
}
// „Playlist als ein Album“ gibt es nur für Playlists und Audioformate
function showAlbum() {
  show("albumwrap", !!info?.playlist && !$("format").value.startsWith("video_"));
}
$("format").addEventListener("change", showAlbum);
// Zeigt den Stand: erst Seiten der Liste (Gesamtzahl unbekannt → wandernder Balken),
// dann Eintrag x von y (Balken füllt sich).
function showLoad(t) {
  const known = t.total > 0;
  $("lstate").textContent = known ? `Lese Eintrag ${t.item} von ${t.total} …`
    : t.page ? `Lese Liste … Seite ${t.page}` : "Rufe Link ab …";
  $("ltitle").textContent = t.title ? "Playlist: " + t.title : "";
  $("ltime").textContent = fmt((Date.now() - loadStart) / 1000);
  $("lbarbox").classList.toggle("indet", !known);
  $("lbar").style.width = known ? (100 * t.item / t.total) + "%" : "0%";
}
function loadEnd(msg, err = false) {
  loadId = null; show("loadprog", false); $("load").disabled = false;
  say("loadmsg", msg, err);
}
$("lcancel").onclick = async () => {
  if (!loadId) return;
  $("lcancel").disabled = true;
  try { await api("/api/info/cancel", {task: loadId}); } catch (err) { loadEnd(err.message, true); }
};
$("url").addEventListener("keydown", e => { if (e.key === "Enter") $("load").click(); });

// ---------- Download ----------
$("go").onclick = async () => {
  if (!info || jobId) return;
  saveSettings();
  $("go").disabled = true; say("gomsg");
  try {
    const r = await api("/api/download", {
      url: info.url, playlist: info.playlist, indices: info.entries.filter(e => e.on).map(e => e.index),
      format: $("format").value, outdir: $("outdir").value, folder: $("folder").checked,
      album: $("album").checked, archive: $("archive").checked, cookies: $("cookies").value,
    });
    watch(r.job);
  } catch (err) { say("gomsg", err.message, true); count(); }
};
// Abbrechen scheitert nur ohne Server – dann meldet poll() das ohnehin weiter
$("cancel").onclick = async () => {
  if (!jobId) return;
  $("cancel").disabled = true;
  try { await api("/api/cancel", {job: jobId}); } catch (err) { say("pstate", err.message, true); }
  $("cancel").disabled = false;
};

// Fortschritt eines Jobs anzeigen und abfragen, bis er fertig ist
function watch(id) {
  jobId = id; logLines = []; logSeen = 0;
  $("log").textContent = ""; $("pbar").style.width = "0%";
  $("progcard").dataset.state = "running";
  say("pstate", "Starte …");
  show("progcard"); show("cancel"); count();
  poll();
}
async function poll() {
  if (!jobId) return;
  let j;
  try {
    j = await api(`/api/job?id=${jobId}&since=${logSeen}`);
  } catch (err) {
    if (err.status === 404) return finish({state: "error", message: err.message});
    say("pstate", OFFLINE, true);  // Server nicht erreichbar: Hinweis zeigen und weiter versuchen
    return setTimeout(poll, RETRY_MS);
  }
  showStatus(j);
  if (j.state === "running") setTimeout(poll, POLL_MS); else finish(j);
}
function showStatus(j) {
  const pct = j.percent || 0;
  $("progcard").dataset.state = j.state;
  $("pbar").style.width = pct + "%";
  $("pitem").textContent = j.total ? `Video ${j.item} von ${j.total}` : "";
  $("pcur").textContent = j.current || "";
  if (j.state === "running") {
    say("pstate", j.phase === "post" ? "Verarbeite …"
      : j.phase === "convert" ? `Wandle für WhatsApp/Handy um … ${pct.toFixed(0)} %`
      : `Lade herunter … ${pct.toFixed(0)} %`);
  }
  // Server schickt nur neue Log-Zeilen (oder alles, wenn log_full)
  logLines = j.log_full ? j.log : logLines.concat(j.log);
  if (logLines.length > MAX_LOG) logLines = logLines.slice(-MAX_LOG);
  logSeen = j.nlog;
  if (j.log.length || j.log_full) renderLog();
}
function finish(j) {
  jobId = null; show("cancel", false);
  $("progcard").dataset.state = j.state;
  let msg = j.message || "Beendet."; if (j.skipped) msg += ` (${j.skipped} übersprungen, waren schon geladen)`;
  say("pstate", msg, j.state !== "done");
  count();
}
// Log nur zeichnen, wenn er aufgeklappt ist
function renderLog(toBottom = false) {
  if (!$("logbox").open) return;
  const log = $("log"), atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 5;
  log.textContent = logLines.join("\n");
  if (atBottom || toBottom) log.scrollTop = log.scrollHeight;
}
$("logbox").addEventListener("toggle", () => renderLog(true));

// ---------- Ordnerauswahl ----------
// Zeigt die Unterordner (vom Backend) zum Durchklicken; „Diesen Ordner wählen“ übernimmt den Pfad.
let dir = null, dirSeq = 0;  // aktuell gezeigter Ordner; Zähler gegen veraltete Antworten
async function dirGo(path) {
  const seq = ++dirSeq;
  say("dirmsg");
  let r;
  try { r = await api("/api/dirs", {path}); } catch (err) {
    if (seq === dirSeq) say("dirmsg", err.message, true);
    return;
  }
  if (seq !== dirSeq) return;
  dirShow(r);
}
// Zeigt eine Antwort von /api/dirs bzw. /api/mkdir; `mark` = Name eines frisch angelegten Ordners
function dirShow(r, mark) {
  dir = r;
  $("dirpath").value = r.wanted;
  $("dirup").disabled = !r.parent;
  say("dirmsg", r.wanted !== r.path ? "Diesen Ordner gibt es noch nicht – er wird beim Herunterladen angelegt." : "");
  const items = r.dirs.map(name => {
    const li = document.createElement("li"), b = document.createElement("button");
    b.textContent = name;
    if (name === mark) b.classList.add("new");
    b.onclick = () => dirGo(r.path.replace(/\/+$/, "") + "/" + name);
    li.appendChild(b); return li;
  });
  if (!items.length) {
    const li = document.createElement("li"); li.className = "empty"; li.textContent = "Keine Unterordner";
    items.push(li);
  }
  $("dirlist").replaceChildren(...items);
  $("dirlist").scrollTop = 0;
  const added = $("dirlist").querySelector("button.new");
  if (added) {
    added.scrollIntoView({block: "nearest"}); added.focus();
    say("dirmsg", `„${mark}“ angelegt.`);
  }
}
$("browse").onclick = () => {
  $("dirlist").replaceChildren(); showNewDir(false);
  dirGo($("outdir").value); $("dirdlg").showModal();
};
$("dirup").onclick = () => dir?.parent && dirGo(dir.parent);
$("dirhome").onclick = () => dirGo(dir?.home || "~");
$("dirpath").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); dirGo($("dirpath").value); } });
$("dircancel").onclick = () => $("dirdlg").close();

// Neuer Ordner: wird im gerade gezeigten Ordner angelegt; man bleibt dort, der neue wird markiert
function showNewDir(on) {
  show("dirnew", on); show("dirnewbtn", !on);
  if (on) { $("dirname").value = ""; $("dirname").focus(); }
}
$("dirnewbtn").onclick = () => showNewDir(true);
$("dirmake").onclick = async () => {
  if (!dir) return;
  const name = $("dirname").value.trim(); if (!name) return $("dirname").focus();
  $("dirmake").disabled = true;
  try {
    const r = await api("/api/mkdir", {parent: dir.path, name});
    ++dirSeq;  // noch laufendes Laden eines Ordners verwerfen
    showNewDir(false);
    dirShow(r, name);
  } catch (err) { say("dirmsg", err.message, true); }
  $("dirmake").disabled = false;
};
$("dirname").addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); $("dirmake").click(); }
});
// Esc schließt erst das Namensfeld, nicht gleich den ganzen Dialog
$("dirdlg").addEventListener("cancel", e => {
  if (!$("dirnew").classList.contains("hidden")) { e.preventDefault(); showNewDir(false); }
});
$("dirok").onclick = () => {
  const path = $("dirpath").value.trim();
  if (path) { $("outdir").value = path; saveSettings(); }
  $("dirdlg").close();
};

// ---------- Programme (oben rechts): Version, Update, Installieren ----------
// Neueste Versionen holt der Server einmal beim Start; solange er sucht (checking) oder
// gerade installiert/aktualisiert, wird nachgefragt.
const TOOL_NAMES = {ytdlp: "yt-dlp", deno: "deno", ffmpeg: "ffmpeg"};
const TOOL_HINTS = {
  ytdlp: "yt-dlp nicht gefunden – ohne geht nichts.",
  deno: "deno nicht gefunden – YouTube-Downloads scheitern dann oft mit Fehler 403.",
  ffmpeg: "ffmpeg nicht gefunden – Sonos, MP3, Cover und Videos mit Bild und Ton gehen dann nicht.",
};
let toolsTimer, toolsStarted = false;  // toolsStarted: diese Seite hat eine Aufgabe gestartet
let toolsLost = false;                 // Server war zuletzt nicht erreichbar (Hinweis steht da)
async function loadTools(fresh = false) {
  clearTimeout(toolsTimer);
  let t;
  try { t = await api("/api/tools" + (fresh ? "?fresh=1" : "")); } catch {
    toolsLost = true; say("toolmsg", OFFLINE, true);
    toolsTimer = setTimeout(() => loadTools(fresh), RETRY_MS);
    return;
  }
  if (toolsLost) { toolsLost = false; say("toolmsg"); }
  showTools(t);
  const busy = t.task.state === "running";
  if (busy || t.checking) toolsTimer = setTimeout(loadTools, busy ? 500 : 1500);
}
function showTools(t) {
  const task = t.task, busy = task.state === "running";
  $("tools").replaceChildren(...Object.entries(TOOL_NAMES).map(([key, name]) => {
    const x = t[key], line = document.createElement("div"), label = document.createElement("span");
    line.id = "tool-" + key;
    line.className = "tool" + (x.found ? "" : " miss") + (x.update ? " upd" : "");
    label.className = "name";
    label.textContent = x.found ? `${name} ${x.version || "(Version unbekannt)"}` : `${name} fehlt`;
    label.title = x.found ? x.path : TOOL_HINTS[key];
    line.append(label);
    if (busy && task.tool === key) {
      const s = document.createElement("span"); s.className = "busy";
      s.textContent = task.action === "update" ? "aktualisiere …"
        : "installiere …" + (task.percent != null ? ` ${Math.round(task.percent)} %` : "");
      line.append(s);
    } else if (!x.found || x.update) {
      if (x.update) {
        const v = document.createElement("span"); v.className = "new";
        v.textContent = "→ " + x.latest; v.title = "Neue Version verfügbar";
        line.append(v);
      }
      const b = document.createElement("button");
      b.className = "link"; b.id = `tool-${key}-btn`; b.disabled = busy;
      b.textContent = x.found ? "Aktualisieren" : "Installieren";
      b.title = x.found ? `${name} auf ${x.latest} aktualisieren`
        : `${name} von GitHub laden und nach ${t.dir} installieren`;
      b.onclick = () => runTool(key, x.found ? "update" : "install");
      line.append(b);
    }
    return line;
  }));
  if (toolsStarted && !busy) { toolsStarted = false; say("toolmsg", task.message, task.state === "error"); }
}
async function runTool(key, action) {
  say("toolmsg");
  try { await api("/api/tools/run", {tool: key, action}); } catch (err) { return say("toolmsg", err.message, true); }
  toolsStarted = true;
  loadTools();
}

// ---------- Start ----------
(async () => {
  loadTools(true);
  await loadSettings();
  // Läuft noch ein Download (z.B. nach Neuladen der Seite)? Dann weiter anzeigen.
  try { const a = await api("/api/active"); if (a.job) watch(a.job); } catch {}
})();
