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
}

// ======================================================================
//  Module Toolbox (100% local, hors-ligne)
// ======================================================================
let tool = "base64";
let dir = "encode";

const b64 = {
  encode: (t) => btoa(String.fromCharCode(...new TextEncoder().encode(t))),
  decode: (t) => new TextDecoder().decode(Uint8Array.from(atob(t.trim()), (c) => c.charCodeAt(0))),
};
const b64url = (t) => {
  let s = t.replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4) s += "=";
  return new TextDecoder().decode(Uint8Array.from(atob(s), (c) => c.charCodeAt(0)));
};

async function sha256hex(t) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(t));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function decodeJwt(t) {
  const parts = t.trim().split(".");
  if (parts.length < 2) throw new Error("JWT invalide (attendu header.payload.signature)");
  const pretty = (seg) => JSON.stringify(JSON.parse(b64url(seg)), null, 2);
  return `// header\n${pretty(parts[0])}\n\n// payload\n${pretty(parts[1])}\n\n// signature (non vérifiée)\n${parts[2] ?? ""}`;
}

const NO_DIR = new Set(["jwt", "sha256", "uuid"]);
const NO_INPUT = new Set(["uuid"]);

function refreshToolUI() {
  for (const seg of $("tool-pick").children) seg.setAttribute("aria-selected", String(seg.dataset.tool === tool));
  for (const seg of $("tool-dir").children) seg.setAttribute("aria-selected", String(seg.dataset.dir === dir));
  $("tool-dir").hidden = NO_DIR.has(tool);
  $("tool-input-wrap").hidden = NO_INPUT.has(tool);
  const labels = { base64: "Texte / Base64", url: "Texte / URL", jwt: "Jeton JWT", sha256: "Texte à hacher" };
  $("tool-input-label").textContent = labels[tool] || "Entrée";
  const runLabels = { sha256: "Calculer le hash", jwt: "Décoder", uuid: "Générer un UUID" };
  $("tool-run").textContent = runLabels[tool] || (dir === "encode" ? "Encoder" : "Décoder");
  $("tool-status").textContent = "";
}

for (const seg of $("tool-pick").children) {
  seg.onclick = () => { tool = seg.dataset.tool; refreshToolUI(); };
}
for (const seg of $("tool-dir").children) {
  seg.onclick = () => { dir = seg.dataset.dir; refreshToolUI(); };
}

// Erreurs routées vers la ligne de statut propre à la boîte à outils.
const toolRun = (fn) => fn().catch((e) => ($("tool-status").textContent = `Erreur : ${e.message}`));
$("tool-run").onclick = () =>
  toolRun(async () => {
    const input = $("tool-input").value;
    let out = "";
    if (tool === "uuid") out = crypto.randomUUID();
    else if (tool === "base64") out = dir === "encode" ? b64.encode(input) : b64.decode(input);
    else if (tool === "url") out = dir === "encode" ? encodeURIComponent(input) : decodeURIComponent(input);
    else if (tool === "jwt") out = decodeJwt(input);
    else if (tool === "sha256") out = await sha256hex(input);
    $("tool-output").value = out;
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

onEnter.orca = () =>
  run(async () => {
    const tab = await activeTab();
    orcaCtx = { title: tab?.title || "", url: tab?.url || "", selection: "" };
    if (tab?.id && /^https?:\/\//.test(tab.url || "")) orcaCtx.selection = await getSelection(tab.id);
    $("orca-title").textContent = orcaCtx.title || "—";
    $("orca-url").textContent = orcaCtx.url || "—";
    $("orca-sel").hidden = !orcaCtx.selection;
    $("orca-sel").textContent = orcaCtx.selection ? `« ${orcaCtx.selection.slice(0, 400)} »` : "";
  });

for (const btn of document.querySelectorAll(".recipient")) {
  btn.onclick = () =>
    run(async () => {
      const recipient = btn.dataset.recipient;
      $("orca-status").textContent = `Envoi à ${recipient}…`;
      btn.classList.add("sending");
      try {
        const res = await api("/orca/send", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ recipient, ...orcaCtx }),
        });
        $("orca-status").textContent = res.ok ? `Envoyé à ${recipient}.` : `Échec : ${res.detail || "inconnu"}`;
      } catch (err) {
        $("orca-status").textContent = `Échec : ${err.message}`;
      } finally {
        btn.classList.remove("sending");
      }
    });
}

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
  refreshToolUI();
  render(state ?? { phase: "idle" });
  checkHealth();
  $("port").onchange = () => {
    chrome.storage.local.set({ settings: { course: $("course").value, port: $("port").value } });
    checkHealth();
  };
})();
