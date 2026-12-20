// Document offscreen : enregistre l'onglet ET le rejoue vers les haut-parleurs.
// Sans le passage par AudioContext.destination, tabCapture couperait le son de l'onglet.
let recorder = null;
let chunks = [];
let audioContext = null;
let stream = null;

async function start(streamId) {
  stream = await navigator.mediaDevices.getUserMedia({
    audio: { mandatory: { chromeMediaSource: "tab", chromeMediaSourceId: streamId } },
  });
  audioContext = new AudioContext();
  audioContext.createMediaStreamSource(stream).connect(audioContext.destination);

  chunks = [];
  recorder = new MediaRecorder(stream, {
    mimeType: "audio/webm;codecs=opus",
    audioBitsPerSecond: 32000,
  });
  recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  recorder.start(1000);
}

function stopRecording() {
  return new Promise((resolve) => {
    recorder.onstop = () => resolve(new Blob(chunks, { type: "audio/webm" }));
    recorder.stop();
    stream.getTracks().forEach((t) => t.stop());
    audioContext.close();
  });
}

async function stop({ serverUrl, course, model }) {
  const blob = await stopRecording();
  chunks = [];
  const query = new URLSearchParams({ course, model });
  const response = await fetch(`${serverUrl}/transcribe?${query}`, {
    method: "POST",
    headers: { "Content-Type": "audio/webm" },
    body: blob,
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body.error ?? `HTTP ${response.status}`);
  return { jobId: body.job_id };
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message.target !== "offscreen") return;
  const action = message.type === "start" ? start(message.streamId) : stop(message);
  action
    .then((result) => sendResponse(result ?? {}))
    .catch((err) => sendResponse({ error: err.message }));
  return true;
});
