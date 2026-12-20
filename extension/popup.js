const $ = (id) => document.getElementById(id);
const POLL_MS = 1500;
const ACTIVE_PHASES = ["recording", "finalizing", "transcribing"];
let pollTimer = null;
let clockTimer = null;
let markdown = "";

const serverUrl = () => `http://127.0.0.1:${$("port").value}`;

async function api(path) {
  const response = await fetch(serverUrl() + path);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

function send(type, extra = {}) {
  return chrome.runtime.sendMessage({ target: "background", type, ...extra }).then((reply) => {
    if (reply?.error) throw new Error(reply.error);
  });
}

function setStatus(text) {
  $("status").textContent = text;
}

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
  for (const id of ["course", "model", "port"]) $(id).disabled = active;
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

async function run(action) {
  try {
    await action();
  } catch (err) {
    setStatus(`Erreur : ${err.message}`);
  }
}

$("start").onclick = () =>
  run(async () => {
    $("result").hidden = true;
    $("live").hidden = true;
    $("transcript").textContent = "";
    await chrome.storage.local.set({ settings: { course: $("course").value, model: $("model").value, port: $("port").value } });
    await send("start", { serverUrl: serverUrl(), course: $("course").value.trim(), model: $("model").value });
  });

$("stop").onclick = () => run(() => send("stop"));

$("copy").onclick = () =>
  run(async () => {
    await navigator.clipboard.writeText(markdown);
    setStatus("Markdown copié.");
  });

function showTab(name) {
  for (const tab of ["capture", "outputs"]) {
    $(`panel-${tab}`).hidden = tab !== name;
    $(`tab-${tab}`).setAttribute("aria-selected", String(tab === name));
  }
  if (name === "outputs") loadOutputs();
}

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

// Suppression en deux temps : « Supprimer » -> « Confirmer ? » + « Annuler », sans window.confirm.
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

async function loadOutputs() {
  $("outputs-status").textContent = "";
  $("outputs-list").replaceChildren();
  try {
    const items = await api("/outputs");
    $("outputs-status").textContent = items.length ? "" : "Aucune transcription.";
    $("outputs-list").append(...items.map(outputRow));
  } catch (err) {
    $("outputs-status").textContent = `Serveur injoignable (${err.message}).`;
  }
}

$("tab-capture").onclick = () => showTab("capture");
$("tab-outputs").onclick = () => showTab("outputs");

chrome.storage.onChanged.addListener((changes) => changes.state && render(changes.state.newValue ?? { phase: "idle" }));

(async function init() {
  const { settings, state } = await chrome.storage.local.get(["settings", "state"]);
  if (settings) {
    $("course").value = settings.course;
    $("model").value = settings.model;
    $("port").value = settings.port;
  }
  render(state ?? { phase: "idle" });
  checkHealth();
  $("port").onchange = checkHealth;
})();
