// Service worker : orchestre la capture en direct (onglet -> document offscreen) et le badge REC.
// La session de transcription est créée dès le Start : le popup affiche le texte au fil de l'eau.
const OFFSCREEN_URL = "offscreen.html";
const IDLE = { phase: "idle" };

async function getState() {
  const { state } = await chrome.storage.local.get("state");
  return state ?? IDLE;
}

async function setState(state) {
  await chrome.storage.local.set({ state });
  await chrome.action.setBadgeText({ text: state.phase === "recording" ? "REC" : "" });
  await chrome.action.setBadgeBackgroundColor({ color: "#d93025" });
}

async function ensureOffscreen() {
  if (await chrome.offscreen.hasDocument()) return;
  await chrome.offscreen.createDocument({
    url: OFFSCREEN_URL,
    reasons: ["USER_MEDIA"],
    justification: "Enregistrer l'audio de l'onglet tout en le laissant audible.",
  });
}

async function start({ serverUrl, course, model, prompt }) {
  if ((await getState()).phase === "recording") throw new Error("Enregistrement déjà en cours.");
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab) throw new Error("Aucun onglet actif.");
  const streamId = await chrome.tabCapture.getMediaStreamId({ targetTabId: tab.id });
  await ensureOffscreen();
  const reply = await chrome.runtime.sendMessage({
    target: "offscreen", type: "start", streamId, serverUrl, course, model, prompt,
  });
  if (reply?.error) throw new Error(reply.error);
  await setState({
    phase: "recording", startedAt: Date.now(), serverUrl, course, model, jobId: reply.jobId,
  });
}

async function stop() {
  const state = await getState();
  if (state.phase !== "recording") throw new Error("Aucun enregistrement en cours.");
  await setState({ ...state, phase: "finalizing" });
  const reply = await chrome.runtime.sendMessage({ target: "offscreen", type: "stop" });
  await chrome.offscreen.closeDocument();
  if (reply?.error) {
    await setState({ phase: "error", error: reply.error });
    throw new Error(reply.error);
  }
  await setState({ phase: "transcribing", jobId: state.jobId, serverUrl: state.serverUrl });
}

async function reset() {
  await setState(IDLE);
}

const handlers = { start, stop, reset };

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message.target !== "background") return;
  handlers[message.type](message)
    .then(() => sendResponse({ ok: true }))
    .catch((err) => sendResponse({ error: err.message }));
  return true;
});
