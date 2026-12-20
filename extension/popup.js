const $ = (id) => document.getElementById(id);
const POLL_MS = 1500;
const ACTIVE_PHASES = ["recording", "finalizing", "transcribing"];
let pollTimer = null;
let clockTimer = null;
let markdown = "";

const serverUrl = () => `http://127.0.0.1:${$("port").value}`;

async function api(path, opts) {
  const response = await fetch(serverUrl() + path, opts);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

function send(type, extra = {}) {
  return chrome.runtime.sendMessage({ target: "background", type, ...extra }).then((reply) => {
    if (reply?.error) throw new Error(reply.error);
  });
}

async function run(action) {
  try {
    await action();
  } catch (err) {
    setStatus(`Erreur : ${err.message}`);
  }
}

// ======================================================================
//  Navigation entre modules + vues détail (retour)
// ======================================================================
const MODULES = ["transcribe", "inspect", "toolbox", "orca"];
const onEnter = {}; // module -> callback au premier affichage

function show(view) {
  for (const section of document.querySelectorAll(".view")) {
    section.hidden = section.dataset.view !== view;
  }
  const isModule = MODULES.includes(view);
  for (const tab of document.querySelectorAll(".tab")) {
    tab.setAttribute("aria-selected", String(isModule && tab.dataset.nav === view));
  }
  document.body.dataset.view = view;
  onEnter[view]?.();
}

for (const tab of document.querySelectorAll(".tab")) {
  tab.onclick = () => show(tab.dataset.nav);
}
for (const back of document.querySelectorAll(".back")) {
  back.onclick = () => show(back.dataset.back);
}
$("open-settings").onclick = () => show("settings");
$("open-outputs").onclick = () => show("outputs");

// ======================================================================
//  Thème clair / sombre / système
// ======================================================================
function applyTheme(theme) {
  const root = document.documentElement;
  if (theme === "system") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", theme);
  for (const seg of $("theme-pick").children) {
    seg.setAttribute("aria-selected", String(seg.dataset.theme === theme));
  }
}
for (const seg of $("theme-pick").children) {
  seg.onclick = () => {
    applyTheme(seg.dataset.theme);
    chrome.storage.local.set({ theme: seg.dataset.theme });
  };
}

// ======================================================================
//  Santé du serveur local
// ======================================================================
function setStatus(text) { $("status").textContent = text; }

async function checkHealth() {
  const dot = $("health");
  try {
    await api("/health");
    dot.className = "dot ok";
    dot.title = "Serveur local : OK";
  } catch {
    dot.className = "dot ko";
    dot.title = "Serveur local injoignable";
  }
}

// ======================================================================
//  Module Transcribe (transcription live — inchangé fonctionnellement)
// ======================================================================
function formatClock(ms) {
  const s = Math.floor(ms / 1000);
  return [s / 3600, (s % 3600) / 60, s % 60].map((n) => String(Math.floor(n)).padStart(2, "0")).join(":");
}

function runClock(startedAt) {
  clearInterval(clockTimer);
  const tick = () => ($("timer").textContent = formatClock(Date.now() - startedAt));
  tick();
  clockTimer = setInterval(tick, 1000);
}

async function pollJob(jobId) {
  clearTimeout(pollTimer);
  try {
    const job = await api(`/jobs/${jobId}`);
    if (typeof job.transcript === "string" && job.transcript) {
      $("live").hidden = false;
      $("transcript").textContent = job.transcript;
      $("transcript").scrollTop = $("transcript").scrollHeight;
    }
    if (job.status === "done") {
      markdown = job.markdown;
      $("path").textContent = job.md_path;
      $("result").hidden = false;
      setStatus("Transcription terminée.");
      return send("reset");
    }
    if (job.status === "error") {
      await send("reset");
      return setStatus(`Erreur : ${job.error}`);
    }
  } catch (err) {
    setStatus(`Serveur injoignable (${err.message}), nouvel essai…`);
  }
  pollTimer = setTimeout(() => pollJob(jobId), POLL_MS);
}

function render(state) {
  const active = ACTIVE_PHASES.includes(state.phase);
  const recording = state.phase === "recording";
  $("start").hidden = active;
  $("stop").hidden = !recording;
  $("timer").hidden = !recording;
  $("hero").classList.toggle("active", active);
  $("course").disabled = active;
  if (recording) {
    runClock(state.startedAt);
    setStatus("Enregistrement de l'onglet actif… (transcription en direct)");
  } else {
    clearInterval(clockTimer);
  }
  if (state.phase === "finalizing") setStatus("Finalisation de la transcription…");
  if (state.phase === "error") setStatus(`Erreur : ${state.error}`);
  if (active && state.jobId) {
    $("port").value = new URL(state.serverUrl).port;
    pollJob(state.jobId);
  }
}

$("start").onclick = () =>
  run(async () => {
    $("result").hidden = true;
    $("live").hidden = true;
    $("transcript").textContent = "";
    await chrome.storage.local.set({ settings: { course: $("course").value, port: $("port").value } });
    await send("start", { serverUrl: serverUrl(), course: $("course").value.trim() });
  });

$("stop").onclick = () => run(() => send("stop"));

$("copy").onclick = () =>
  run(async () => {
    await navigator.clipboard.writeText(markdown);
    setStatus("Markdown copié.");
  });

// ======================================================================
//  Outputs (détail de Transcribe)
// ======================================================================
function formatDate(iso) {
  return new Date(iso).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
}

async function copyText(text, label) {
  await navigator.clipboard.writeText(text);
  $("outputs-status").textContent = `${label} copié.`;
}

function outputRow(item) {
  const li = document.createElement("li");
  const add = (cls, text) => {
    const div = document.createElement("div");
    div.className = cls;
    div.textContent = text;
    li.append(div);
  };
  add("o-title", item.title);
  add("o-meta", `${formatDate(item.modified_at)} · ${Math.ceil(item.size_bytes / 1024)} Ko`);
  add("o-path", item.path);
  const actions = document.createElement("div");
  actions.className = "o-actions";
  const button = (text, onClick) => {
    const b = document.createElement("button");
    b.textContent = text;
    b.onclick = () => run(onClick);
    actions.append(b);
  };
  button("Open", () => chrome.tabs.create({ url: `${serverUrl()}/outputs/${encodeURIComponent(item.filename)}/view` }));
  button("Copier le chemin", () => copyText(item.path, "Chemin"));
  button("Copier le Markdown", async () => {
    const response = await fetch(`${serverUrl()}/outputs/${encodeURIComponent(item.filename)}`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    await copyText(await response.text(), "Markdown");
  });
  li.append(actions, deleteControls(item, li));
  return li;
}

function deleteControls(item, li) {
  const box = document.createElement("div");
  box.className = "o-delete";
  const make = (text, className, onClick) => {
    const b = document.createElement("button");
    b.textContent = text;
    b.className = className;
    b.onclick = () => run(onClick);
    return b;
  };
  const showIdle = () => box.replaceChildren(make("Supprimer", "quiet", async () => showConfirm()));
  const showConfirm = () =>
    box.replaceChildren(
      make("Confirmer ?", "danger", async () => {
        const response = await fetch(`${serverUrl()}/outputs/${encodeURIComponent(item.filename)}`, { method: "DELETE" });
        if (!response.ok && response.status !== 404) throw new Error(`HTTP ${response.status}`);
        li.remove();
        $("outputs-status").textContent = $("outputs-list").children.length ? "Transcription supprimée." : "Aucune transcription.";
      }),
      make("Annuler", "quiet", async () => showIdle()),
    );
  showIdle();
  return box;
}

onEnter.outputs = async function loadOutputs() {
  $("outputs-status").textContent = "";
  $("outputs-list").replaceChildren();
  try {
    const items = await api("/outputs");
    $("outputs-status").textContent = items.length ? "" : "Aucune transcription.";
    $("outputs-list").append(...items.map(outputRow));
  } catch (err) {
    $("outputs-status").textContent = `Serveur injoignable (${err.message}).`;
  }
};

// ======================================================================
//  Module Inspect (read-only : posture sécurité de l'onglet actif)
// ======================================================================
const SEC_HEADERS = [
  ["content-security-policy", "Content-Security-Policy"],
  ["strict-transport-security", "HSTS (Strict-Transport-Security)"],
  ["x-frame-options", "X-Frame-Options"],
  ["x-content-type-options", "X-Content-Type-Options"],
  ["referrer-policy", "Referrer-Policy"],
  ["permissions-policy", "Permissions-Policy"],
];

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab;
}

function chkRow(name, state, value) {
  const li = document.createElement("li");
  const dot = document.createElement("span");
  dot.className = `chk-dot ${state}`;
  const label = document.createElement("span");
  label.className = "chk-name";
  label.textContent = name;
  const val = document.createElement("span");
  val.className = "chk-val";
  val.textContent = value ?? "";
  li.append(dot, label, val);
  return li;
}

$("inspect-run").onclick = () => run(runInspect);
onEnter.inspect = () => { if (!$("inspect-results").dataset.loaded) $("inspect-url").textContent = "Appuyez sur Analyser."; };

async function runInspect() {
  const tab = await activeTab();
  $("inspect-status").textContent = "";
  if (!tab?.url || !/^https?:\/\//.test(tab.url)) {
    $("inspect-status").textContent = "Onglet non analysable (page interne du navigateur).";
    return;
  }
  const url = new URL(tab.url);
  $("inspect-url").textContent = url.host;
  $("inspect-status").textContent = "Analyse en cours…";

  // En-têtes + transport : récupérés via le serveur local (fetch best-effort côté serveur,
  // pas de CORS/host-permission dans l'extension). Cookies : via chrome.cookies (activeTab).
  let report;
  try {
    report = await api(`/inspect?url=${encodeURIComponent(tab.url)}`);
  } catch (err) {
    $("inspect-status").textContent = `Serveur injoignable (${err.message}).`;
    return;
  }

  // Transport
  const transport = $("inspect-transport");
  transport.replaceChildren();
  const isHttps = url.protocol === "https:";
  transport.append(chkRow("HTTPS", isHttps ? "pass" : "fail", url.protocol.replace(":", "")));
  if (isHttps) {
    const mixed = report.mixed_content || [];
    transport.append(chkRow("Contenu mixte", mixed.length ? "fail" : "pass",
      mixed.length ? `${mixed.length} ressource(s) http://` : "aucun détecté"));
  }
  if (report.error) {
    $("inspect-status").textContent = `En-têtes indisponibles : ${report.error}`;
  }

  // En-têtes de sécurité
  const headers = report.headers || {};
  const list = $("inspect-headers");
  list.replaceChildren();
  let present = 0;
  for (const [key, label] of SEC_HEADERS) {
    const value = headers[key];
    const ok = value !== undefined && value !== null && value !== "";
    if (ok) present++;
    list.append(chkRow(label, ok ? "pass" : "fail", ok ? String(value) : "absent"));
  }
  $("inspect-score").textContent = `${present}/${SEC_HEADERS.length}`;

  // Cookies (chrome.cookies sur l'onglet actif — HttpOnly inclus, contrairement à document.cookie)
  const cookieList = $("inspect-cookies");
  cookieList.replaceChildren();
  let cookies = [];
  try {
    cookies = await chrome.cookies.getAll({ url: tab.url });
  } catch {
    cookieList.append(chkRow("Cookies", "info", "lecture refusée"));
  }
  $("cookie-count").textContent = cookies.length ? `(${cookies.length})` : "(0)";
  for (const c of cookies.slice(0, 40)) {
    const li = document.createElement("li");
    const name = document.createElement("div");
    name.className = "cookie-name";
    name.textContent = c.name;
    const flags = document.createElement("div");
    flags.className = "cookie-flags";
    const flag = (txt, on) => {
      const s = document.createElement("span");
      s.className = `flag ${on ? "on" : "off"}`;
      s.textContent = txt;
      flags.append(s);
    };
    flag("Secure", c.secure);
    flag("HttpOnly", c.httpOnly);
    const ss = c.sameSite && c.sameSite !== "unspecified";
    const sv = document.createElement("span");
    sv.className = `flag ${ss ? "on" : "off"}`;
    sv.textContent = `SameSite=${ss ? c.sameSite : "none"}`;
    flags.append(sv);
    li.append(name, flags);
    cookieList.append(li);
  }
  if (!cookies.length) cookieList.append(chkRow("Aucun cookie", "info", ""));

  $("inspect-results").hidden = false;
  $("inspect-results").dataset.loaded = "1";
  if (!report.error) $("inspect-status").textContent = "";

  loadServerSecrets(tab.url); // scan de secrets côté serveur (HTML + scripts liés)
}

// -- Scan de secrets ---------------------------------------------------
const SEV_LABEL = { high: "Critique", medium: "Moyen", low: "Faible" };

function renderSecrets(result, label) {
  const list = $("secrets-list");
  list.replaceChildren();
  const findings = result.findings || [];
  $("secrets-count").textContent = `(${findings.length})`;
  $("secrets-card").classList.toggle("has-secrets", findings.length > 0);
  if (!findings.length) {
    list.append(chkRow(label ? `${label} : aucun secret évident` : "Aucun secret évident", "pass", ""));
    return;
  }
  for (const f of findings.slice(0, 80)) {
    const li = document.createElement("li");
    li.className = "secret-item";
    const top = document.createElement("div");
    top.className = "secret-top";
    const sev = document.createElement("span");
    sev.className = `sev ${f.severity}`;
    sev.textContent = SEV_LABEL[f.severity] || f.severity;
    const type = document.createElement("span");
    type.className = "secret-type";
    type.textContent = f.type;
    top.append(sev, type);
    const val = document.createElement("div");
    val.className = "secret-val";
    val.textContent = f.masked; // valeur masquée (préfixe + longueur), jamais le secret entier
    const src = document.createElement("div");
    src.className = "secret-src";
    src.textContent = `${f.source} · ligne ${f.line}`;
    li.append(top, val, src);
    list.append(li);
  }
  if (result.truncated) list.append(chkRow("Liste tronquée (trop de résultats)", "info", ""));
}

async function loadServerSecrets(url) {
  $("secrets-status").textContent = "Scan du source (serveur)…";
  try {
    const result = await api(`/inspect/secrets?url=${encodeURIComponent(url)}`);
    renderSecrets(result);
    $("secrets-status").textContent = result.error
      ? `Scan partiel : ${result.error}`
      : `${result.sources_scanned} source(s) scannée(s).`;
  } catch (err) {
    $("secrets-status").textContent = `Serveur injoignable (${err.message}).`;
  }
}

$("secrets-live").onclick = () =>
  run(async () => {
    const tab = await activeTab();
    if (!tab?.id || !/^https?:\/\//.test(tab.url || "")) {
      $("secrets-status").textContent = "Onglet non analysable (page interne).";
      return;
    }
    $("secrets-status").textContent = "Lecture du DOM vivant…";
    let sources;
    try {
      // Lecture seule, sur clic utilisateur (activeTab + scripting) : capte les secrets injectés
      // à l'exécution, invisibles dans le HTML brut. Ne modifie jamais la page.
      const [res] = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: () => [{ label: "DOM vivant (rendu)", text: document.documentElement.outerHTML.slice(0, 4000000) }],
      });
      sources = res?.result || [];
    } catch (e) {
      $("secrets-status").textContent = `Lecture refusée : ${e.message}`;
      return;
    }
    try {
      const result = await api("/inspect/secrets/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sources }),
      });
      renderSecrets(result, "DOM vivant");
      $("secrets-status").textContent = `DOM vivant scanné (${result.count} secret(s)).`;
    } catch (err) {
      $("secrets-status").textContent = `Serveur injoignable (${err.message}).`;
    }
  });

// ======================================================================
//  Module Toolbox (100% local, hors-ligne) — registre extensible
// ======================================================================
const te = new TextEncoder();
const tdc = new TextDecoder();
const b64 = {
  encode: (t) => btoa(String.fromCharCode(...te.encode(t))),
  decode: (t) => tdc.decode(Uint8Array.from(atob(t.trim()), (c) => c.charCodeAt(0))),
};
const b64url = (t) => {
  let s = t.replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4) s += "=";
  return tdc.decode(Uint8Array.from(atob(s), (c) => c.charCodeAt(0)));
};
async function shaHex(algo, t) {
  const buf = await crypto.subtle.digest(algo, te.encode(t));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
function decodeJwt(t) {
  const parts = t.trim().split(".");
  if (parts.length < 2) throw new Error("JWT invalide (attendu header.payload.signature)");
  const pretty = (seg) => JSON.stringify(JSON.parse(b64url(seg)), null, 2);
  return `// header\n${pretty(parts[0])}\n\n// payload\n${pretty(parts[1])}\n\n// signature (non vérifiée)\n${parts[2] ?? ""}`;
}
function decodeEntities(t) {
  // Décodage d'entités HTML sans parsing de balises : le contenu d'un <textarea> est du texte brut.
  const el = document.createElement("textarea");
  el.innerHTML = t;
  return el.value;
}
function timestampTool(t, mode) {
  const s = t.trim();
  if (mode === "to-date") {
    if (!/^-?\d+$/.test(s)) throw new Error("epoch numérique attendu (s ou ms)");
    const n = Number(s) * (s.replace("-", "").length <= 11 ? 1000 : 1);
    return `${new Date(n).toISOString()}  ·  ${new Date(n).toLocaleString("fr-FR")}`;
  }
  const ms = Date.parse(s);
  if (Number.isNaN(ms)) throw new Error("date invalide (essayez ISO 8601)");
  return `${Math.floor(ms / 1000)} (s)  ·  ${ms} (ms)`;
}

// Ajouter un outil = ajouter une entrée ici. { id, label, input?, noInput?, modes?, run, runLabel? }
const TOOLS = [
  { id: "base64", label: "Base64", input: "Texte / Base64",
    modes: [["encode", "Encoder"], ["decode", "Décoder"]],
    run: (t, m) => (m === "encode" ? b64.encode(t) : b64.decode(t)) },
  { id: "url", label: "URL", input: "Texte / URL",
    modes: [["encode", "Encoder"], ["decode", "Décoder"]],
    run: (t, m) => (m === "encode" ? encodeURIComponent(t) : decodeURIComponent(t)) },
  { id: "jwt", label: "JWT", input: "Jeton JWT", runLabel: "Décoder", run: (t) => decodeJwt(t) },
  { id: "hash", label: "Hash", input: "Texte à hacher", runLabel: "Calculer",
    modes: [["SHA-256", "SHA-256"], ["SHA-1", "SHA-1"]], run: (t, m) => shaHex(m, t) },
  { id: "uuid", label: "UUID", noInput: true, runLabel: "Générer un UUID", run: () => crypto.randomUUID() },
  { id: "timestamp", label: "Timestamp", input: "Epoch (s/ms) ou date ISO", runLabel: "Convertir",
    modes: [["to-date", "→ Date"], ["to-epoch", "→ Epoch"]], run: timestampTool },
  { id: "json", label: "JSON", input: "JSON", runLabel: "Formater",
    modes: [["pretty", "Indenter"], ["min", "Minifier"]],
    run: (t, m) => { const o = JSON.parse(t); return m === "pretty" ? JSON.stringify(o, null, 2) : JSON.stringify(o); } },
  { id: "unescape", label: "Décoder HTML/URL", input: "Texte encodé (HTML/URL)", runLabel: "Décoder",
    run: (t) => { let s = t; try { s = decodeURIComponent(s); } catch { /* laisse tel quel */ } return decodeEntities(s); } },
];

let toolId = "base64";
let mode = "encode";
const toolDef = () => TOOLS.find((t) => t.id === toolId);
const runLabel = () => {
  const def = toolDef();
  return def.runLabel || (mode === "encode" ? "Encoder" : mode === "decode" ? "Décoder" : "Exécuter");
};

function buildToolbox() {
  $("tool-pick").replaceChildren(...TOOLS.map((t) => {
    const b = document.createElement("button");
    b.className = "seg"; b.dataset.tool = t.id; b.textContent = t.label;
    b.onclick = () => { toolId = t.id; mode = t.modes?.[0]?.[0] || ""; refreshToolUI(); };
    return b;
  }));
  refreshToolUI();
}

function refreshToolUI() {
  const def = toolDef();
  for (const seg of $("tool-pick").children) seg.setAttribute("aria-selected", String(seg.dataset.tool === toolId));
  const dir = $("tool-dir");
  if (def.modes) {
    dir.hidden = false;
    dir.replaceChildren(...def.modes.map(([id, label]) => {
      const b = document.createElement("button");
      b.className = "seg"; b.dataset.dir = id; b.textContent = label;
      b.setAttribute("aria-selected", String(id === mode));
      b.onclick = () => {
        mode = id;
        for (const s of dir.children) s.setAttribute("aria-selected", String(s.dataset.dir === mode));
        $("tool-run").textContent = runLabel();
      };
      return b;
    }));
  } else {
    dir.hidden = true;
    dir.replaceChildren();
  }
  $("tool-input-wrap").hidden = !!def.noInput;
  $("tool-input-label").textContent = def.input || "Entrée";
  $("tool-run").textContent = runLabel();
  $("tool-status").textContent = "";
}

const toolRun = (fn) => fn().catch((e) => ($("tool-status").textContent = `Erreur : ${e.message}`));
$("tool-run").onclick = () =>
  toolRun(async () => {
    const out = await toolDef().run($("tool-input").value, mode);
    $("tool-output").value = out == null ? "" : String(out);
    $("tool-status").textContent = "OK.";
  });
$("tool-copy").onclick = () =>
  toolRun(async () => {
    await navigator.clipboard.writeText($("tool-output").value);
    $("tool-status").textContent = "Sortie copiée.";
  });

// ======================================================================
//  Module Send to Orca
// ======================================================================
async function getSelection(tabId) {
  // Lecture seule, déclenchée par l'utilisateur (activeTab) : renvoie la sélection, ne modifie rien.
  try {
    const [res] = await chrome.scripting.executeScript({
      target: { tabId },
      func: () => String(window.getSelection?.() || ""),
    });
    return (res?.result || "").trim();
  } catch {
    return "";
  }
}

let orcaCtx = { title: "", url: "", selection: "" };

// Destinataires configurables : chrome.storage (source de l'UI) + serveur (liste blanche d'envoi).
const DEFAULT_RECIPIENTS = [
  { id: "bot-laptop", label: "Bot-Laptop", bot: "Bot-Laptop", env: "", type: "handoff" },
  { id: "bot-ecole", label: "Bot-Ecole", bot: "Bot-Ecole", env: "Orca-", type: "handoff" },
  { id: "raph", label: "Raph", bot: "Raph", env: "Orca-", type: "handoff" },
];

async function loadRecipients() {
  const { orcaRecipients } = await chrome.storage.local.get("orcaRecipients");
  return Array.isArray(orcaRecipients) && orcaRecipients.length
    ? orcaRecipients.map((r) => ({ ...r }))
    : DEFAULT_RECIPIENTS.map((r) => ({ ...r }));
}

async function saveRecipients(list) {
  await chrome.storage.local.set({ orcaRecipients: list });
  // Sync vers le serveur : c'est SA liste blanche (validée) qui sera utilisée à l'envoi.
  const res = await api("/orca/recipients", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ recipients: list }),
  });
  const saved = res.recipients || list;
  await chrome.storage.local.set({ orcaRecipients: saved });
  return saved;
}

function sendToRecipient(r, btn) {
  run(async () => {
    $("orca-status").textContent = `Envoi à ${r.label}…`;
    btn.classList.add("sending");
    try {
      const res = await api("/orca/send", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ recipient: r.id, ...orcaCtx }),
      });
      $("orca-status").textContent = res.ok ? `Envoyé à ${r.label}.` : `Échec : ${res.detail || "inconnu"}`;
    } catch (err) {
      $("orca-status").textContent = `Échec : ${err.message}`;
    } finally {
      btn.classList.remove("sending");
    }
  });
}

async function renderRecipients() {
  const list = await loadRecipients();
  const box = $("orca-recipients");
  box.replaceChildren();
  if (!list.length) {
    const p = document.createElement("p");
    p.className = "hint";
    p.textContent = "Aucun destinataire. Ajoutes-en via « Gérer les destinataires ».";
    box.append(p);
    return;
  }
  for (const r of list) {
    const b = document.createElement("button");
    b.className = "btn recipient";
    b.textContent = r.env ? `${r.label} · ${r.env}` : r.label;
    b.onclick = () => sendToRecipient(r, b);
    box.append(b);
  }
}

onEnter.orca = () =>
  run(async () => {
    const tab = await activeTab();
    orcaCtx = { title: tab?.title || "", url: tab?.url || "", selection: "" };
    if (tab?.id && /^https?:\/\//.test(tab.url || "")) orcaCtx.selection = await getSelection(tab.id);
    $("orca-title").textContent = orcaCtx.title || "—";
    $("orca-url").textContent = orcaCtx.url || "—";
    $("orca-sel").hidden = !orcaCtx.selection;
    $("orca-sel").textContent = orcaCtx.selection ? `« ${orcaCtx.selection.slice(0, 400)} »` : "";
    await renderRecipients();
  });

$("orca-manage").onclick = () => show("orca-recipients");
$("open-orca-recipients").onclick = () => show("orca-recipients");

// -- Éditeur de destinataires (détail) --------------------------------
const RECIP_TYPES = [["handoff", "Handoff"], ["question", "Question"], ["status", "Status"]];
let editorRows = [];

function renderEditor() {
  const box = $("recip-editor");
  box.replaceChildren();
  editorRows.forEach((r, i) => {
    const card = document.createElement("div");
    card.className = "card recip-card";
    const field = (label, key, ph) => {
      const l = document.createElement("label");
      l.className = "field";
      l.textContent = label;
      const inp = document.createElement("input");
      inp.value = r[key] || "";
      inp.placeholder = ph || "";
      inp.oninput = () => { r[key] = inp.value; };
      l.append(inp);
      return l;
    };
    card.append(
      field("Label affiché", "label", "Bot-Laptop"),
      field("Bot (nom Orca)", "bot", "Bot-Laptop"),
      field("Serveur / env (optionnel, → --on)", "env", "Orca-Taf"),
    );
    const tl = document.createElement("label");
    tl.className = "field";
    tl.textContent = "Type";
    const sel = document.createElement("select");
    for (const [v, lab] of RECIP_TYPES) {
      const o = document.createElement("option");
      o.value = v; o.textContent = lab;
      if (v === (r.type || "handoff")) o.selected = true;
      sel.append(o);
    }
    sel.onchange = () => { r.type = sel.value; };
    tl.append(sel);
    card.append(tl);
    const del = document.createElement("button");
    del.className = "btn danger";
    del.textContent = "Supprimer";
    del.onclick = () => { editorRows.splice(i, 1); renderEditor(); };
    card.append(del);
    box.append(card);
  });
}

onEnter["orca-recipients"] = async () => {
  editorRows = await loadRecipients();
  renderEditor();
  $("recip-status").textContent = "";
};

$("recip-add").onclick = () => {
  editorRows.push({ label: "", bot: "", env: "", type: "handoff" });
  renderEditor();
};

$("recip-save").onclick = async () => {
  const clean = editorRows
    .filter((r) => (r.bot || "").trim())
    .map((r) => ({ label: (r.label || r.bot).trim(), bot: r.bot.trim(), env: (r.env || "").trim(), type: r.type || "handoff" }));
  $("recip-status").textContent = "Enregistrement…";
  try {
    const saved = await saveRecipients(clean);
    editorRows = saved.map((r) => ({ ...r }));
    renderEditor();
    await renderRecipients();
    $("recip-status").textContent = `Enregistré (${saved.length} destinataire(s)).`;
  } catch (err) {
    await chrome.storage.local.set({ orcaRecipients: clean }); // au moins en local
    await renderRecipients();
    $("recip-status").textContent = `Enregistré en local ; serveur : ${err.message}`;
  }
};

// ======================================================================
//  Init
// ======================================================================
chrome.storage.onChanged.addListener((changes) => changes.state && render(changes.state.newValue ?? { phase: "idle" }));

(async function init() {
  const { settings, state, theme } = await chrome.storage.local.get(["settings", "state", "theme"]);
  applyTheme(theme || "system");
  if (settings) {
    $("course").value = settings.course ?? "";
    $("port").value = settings.port ?? 8765;
  }
  buildToolbox();
  render(state ?? { phase: "idle" });
  checkHealth();
  // Sync best-effort de la liste blanche des destinataires vers le serveur (ignore si injoignable).
  loadRecipients().then((l) => saveRecipients(l)).catch(() => {});
  $("port").onchange = () => {
    chrome.storage.local.set({ settings: { course: $("course").value, port: $("port").value } });
    checkHealth();
  };
})();
