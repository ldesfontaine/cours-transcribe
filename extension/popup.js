const $ = (id) => document.getElementById(id);
const POLL_MS = 2000;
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
    if (job.status === "done") {
      markdown = job.markdown;
      $("path").textContent = job.md_path;
      $("progress").hidden = true;
      $("result").hidden = false;
      setStatus("Transcription terminée.");
      return send("reset");
    }
    if (job.status === "error") {
      await send("reset");
      return setStatus(`Erreur : ${job.error}`);
    }
    $("progress").hidden = false;
    $("progress").value = job.progress;
    setStatus(job.status === "queued" ? "En attente…" : `Transcription… ${Math.round(job.progress * 100)} %`);
  } catch (err) {
    setStatus(`Serveur injoignable (${err.message}), nouvel essai…`);
  }
  pollTimer = setTimeout(() => pollJob(jobId), POLL_MS);
}

function render(state) {
  const recording = state.phase === "recording";
  $("start").hidden = recording;
  $("stop").hidden = !recording;
  $("timer").hidden = !recording;
  for (const id of ["course", "model", "port"]) $(id).disabled = recording;
  $("start").disabled = state.phase === "uploading" || state.phase === "transcribing";
  if (recording) {
    runClock(state.startedAt);
    setStatus("Enregistrement de l'onglet actif…");
  } else {
    clearInterval(clockTimer);
  }
  if (state.phase === "uploading") setStatus("Envoi de l'audio au serveur…");
  if (state.phase === "error") setStatus(`Erreur : ${state.error}`);
  if (state.phase === "transcribing") {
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
    await chrome.storage.local.set({ settings: { course: $("course").value, model: $("model").value, port: $("port").value } });
    await send("start", { serverUrl: serverUrl(), course: $("course").value.trim(), model: $("model").value });
  });

$("stop").onclick = () => run(() => send("stop"));

$("copy").onclick = () =>
  run(async () => {
    await navigator.clipboard.writeText(markdown);
    setStatus("Markdown copié.");
  });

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
