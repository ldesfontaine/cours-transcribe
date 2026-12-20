"""Moteur unique : whisper.cpp (GGUF ggml large-v3-turbo-q8_0) via pywhispercpp.

GPU Vulkan si le wheel a été compilé avec `GGML_VULKAN=1` et qu'un device est trouvé,
sinon CPU. Le modèle est chargé paresseusement et déchargé après un délai d'inactivité
pour ne pas occuper la RAM/VRAM pour rien.

Expose :
  - `transcribe(audio_path, initial_prompt, on_progress)` : passe batch sur un fichier WebM.
  - `transcribe_samples(samples, initial_prompt)` : fenêtre PCM float32 16 kHz -> segments
    (temps relatifs à la fenêtre), utilisée par la transcription en direct (streaming).
"""
import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .audio import convert_to_wav, iter_windows, wav_duration
from .markdown import Segment

log = logging.getLogger(__name__)

WINDOW_SECONDS = 20 * 60  # bornes la RAM sur les cours de 1-3 h
# ex. "ggml_vulkan: 0 = AMD Radeon Graphics (RADV GFX1150) (radv) | uma: 1 ..."
# -> le nom peut contenir des parenthèses ; on s'arrête au " (<driver>) |".
_DEVICE_RE = re.compile(r"ggml_vulkan: \d+ = (.+) \([^()]*\) \|")


@dataclass(frozen=True)
class Transcription:
    segments: list
    duration: float


def vulkan_built() -> bool:
    """True si le pywhispercpp installé embarque le backend Vulkan (libggml-vulkan.so)."""
    import glob
    import importlib.util

    spec = importlib.util.find_spec("pywhispercpp")
    if not spec or not spec.submodule_search_locations:
        return False
    root = os.path.dirname(list(spec.submodule_search_locations)[0])
    return bool(glob.glob(os.path.join(root, "libggml-vulkan.so*")))


class WhisperCppEngine:
    def __init__(self, model_ref: str, threads: int, idle_unload_seconds: int = 300):
        self._model_ref = model_ref
        self._threads = threads
        self._idle = idle_unload_seconds
        self._lock = threading.RLock()
        self._model = None
        self._last_used = 0.0
        self.gpu_device = None  # ex. "AMD Radeon Graphics (RADV GFX1150)" ou "CPU" une fois chargé
        if idle_unload_seconds:
            threading.Thread(target=self._watchdog, daemon=True).start()

    # -- cycle de vie du modèle --------------------------------------
    def _load(self):
        if self._model is None:
            from pywhispercpp.model import Model

            logpath = tempfile.NamedTemporaryFile(suffix=".log", delete=False).name
            try:
                self._model = Model(
                    self._model_ref, n_threads=self._threads,
                    print_progress=False, print_realtime=False,
                    redirect_whispercpp_logs_to=logpath,
                )
                text = Path(logpath).read_text(errors="replace")
            finally:
                os.unlink(logpath)
            # rejoue les logs d'init dans le journal et détecte le backend réellement utilisé.
            for line in text.splitlines():
                log.info("whisper.cpp | %s", line)
            self._model.redirect_whispercpp_logs_to = False  # la suite va dans le journal
            self.gpu_device = self._detect_device(text)
            log.info("Modèle chargé (%s) — backend : %s", self._model_ref, self.gpu_device or "inconnu")
        self._last_used = time.monotonic()
        return self._model

    @staticmethod
    def _detect_device(text: str):
        match = _DEVICE_RE.search(text)
        if match:
            return match.group(1)
        if "no GPU found" in text or "using CPU backend" in text:
            return "CPU"
        return None

    def _watchdog(self):
        while True:
            time.sleep(30)
            self._unload_if_idle()

    def _unload_if_idle(self) -> bool:
        with self._lock:
            if self._model is not None and time.monotonic() - self._last_used > self._idle:
                self._model = None  # libéré par le GC (RAM/VRAM rendues)
                log.info("Modèle déchargé après inactivité (%ds).", self._idle)
                return True
        return False

    # -- transcription ----------------------------------------------
    def transcribe_samples(self, samples, initial_prompt: str):
        import numpy as np

        audio = np.asarray(samples, dtype=np.float32)
        kwargs = {"language": "fr"}
        if initial_prompt:
            kwargs["initial_prompt"] = initial_prompt
        with self._lock:
            segments = self._load().transcribe(audio, **kwargs)
            self._last_used = time.monotonic()
        # pywhispercpp donne t0/t1 en centisecondes.
        return [Segment(seg.t0 / 100.0, seg.t1 / 100.0, seg.text) for seg in segments]

    def transcribe(self, audio_path, initial_prompt: str, on_progress) -> Transcription:
        with tempfile.TemporaryDirectory(prefix="cours-wav-") as tmp:
            wav_path = Path(tmp) / "audio.wav"
            convert_to_wav(Path(audio_path), wav_path)
            duration = wav_duration(wav_path)
            segments = []
            for offset, samples in iter_windows(wav_path, WINDOW_SECONDS):
                for seg in self.transcribe_samples(samples, initial_prompt):
                    segments.append(Segment(offset + seg.start, offset + seg.end, seg.text))
                    on_progress(offset + seg.end, duration)
        return Transcription(segments, duration)
