// Document offscreen : capture l'audio de l'onglet, le rejoue vers les haut-parleurs
// (sans ce passage par AudioContext.destination, tabCapture couperait le son de l'onglet),
// et l'envoie en direct au serveur par petits morceaux de PCM 16 kHz mono (Int16).
const TARGET_RATE = 16000;
const FLUSH_MS = 1000;

let stream = null;
let audioContext = null;
let processor = null;
let source = null;
let flushTimer = null;
let pending = []; // Int16Array en attente d'envoi
let session = null; // { serverUrl, jobId }

function downsample(input, inRate) {
  if (inRate === TARGET_RATE) return input;
  const ratio = inRate / TARGET_RATE;
  const out = new Float32Array(Math.floor(input.length / ratio));
  for (let i = 0; i < out.length; i++) {
    const pos = i * ratio;
    const i0 = Math.floor(pos);
    const a = input[i0] ?? 0;
    const b = input[i0 + 1] ?? a;
    out[i] = a + (b - a) * (pos - i0);
  }
  return out;
}

function toInt16(floats) {
  const out = new Int16Array(floats.length);
  for (let i = 0; i < floats.length; i++) {
    const s = Math.max(-1, Math.min(1, floats[i]));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out;
}

function concatInt16(parts) {
  const total = parts.reduce((n, p) => n + p.length, 0);
  const out = new Int16Array(total);
  let offset = 0;
  for (const p of parts) {
    out.set(p, offset);
    offset += p.length;
  }
  return out;
}

async function flush() {
  if (!pending.length || !session) return;
  const batch = concatInt16(pending);
  pending = [];
  try {
    const response = await fetch(`${session.serverUrl}/stream/chunk?job=${session.jobId}`, {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: batch.buffer,
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
  } catch {
    pending.unshift(batch); // on réessaiera au prochain tour plutôt que de perdre l'audio
  }
}

async function start({ streamId, serverUrl, course, model, prompt }) {
  stream = await navigator.mediaDevices.getUserMedia({
    audio: { mandatory: { chromeMediaSource: "tab", chromeMediaSourceId: streamId } },
  });

  const query = new URLSearchParams({ course, model, prompt: prompt ?? "" });
  const response = await fetch(`${serverUrl}/stream/start?${query}`, { method: "POST" });
  const body = await response.json();
  if (!response.ok) throw new Error(body.error ?? `HTTP ${response.status}`);
  session = { serverUrl, jobId: body.job_id };

  audioContext = new AudioContext();
  source = audioContext.createMediaStreamSource(stream);
  source.connect(audioContext.destination); // garde l'onglet audible

  processor = audioContext.createScriptProcessor(4096, 1, 1);
  processor.onaudioprocess = (event) => {
    const input = event.inputBuffer.getChannelData(0);
    pending.push(toInt16(downsample(input, audioContext.sampleRate)));
  };
  source.connect(processor);
  processor.connect(audioContext.destination); // alimente le processor (sortie silencieuse)

  flushTimer = setInterval(flush, FLUSH_MS);
  return { jobId: session.jobId };
}

async function stop() {
  clearInterval(flushTimer);
  if (processor) processor.disconnect();
  if (source) source.disconnect();
  if (stream) stream.getTracks().forEach((t) => t.stop());
  await flush(); // dernier morceau
  if (session) {
    try {
      await fetch(`${session.serverUrl}/stream/stop?job=${session.jobId}`, { method: "POST" });
    } catch {
      // le serveur finalisera de toute façon ; rien à faire côté popup
    }
  }
  if (audioContext) await audioContext.close();
  const jobId = session?.jobId;
  stream = audioContext = processor = source = flushTimer = session = null;
  pending = [];
  return { jobId };
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message.target !== "offscreen") return;
  const action = message.type === "start" ? start(message) : stop(message);
  action
    .then((result) => sendResponse(result ?? {}))
    .catch((err) => sendResponse({ error: err.message }));
  return true;
});
