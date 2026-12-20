"""Moteurs de transcription : whisper.cpp (GGUF ggml-org), Parakeet (onnx-asr), faster-whisper.

Chaque moteur expose :
  - `transcribe(audio_path, model, initial_prompt, on_progress)` : passe batch sur un fichier WebM.
  - `transcribe_samples(samples, initial_prompt)` : fenêtre PCM float32 16 kHz -> segments (temps
    relatifs à la fenêtre), utilisée par la transcription en direct (streaming).

Les imports lourds sont paresseux : les tests n'en ont pas besoin.
"""
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .audio import SAMPLE_RATE, convert_to_wav, iter_windows, wav_duration
from .config import FASTER_WHISPER_MODELS, PARAKEET_MODEL, WHISPER_CPP_MODELS
from .markdown import Segment

WINDOW_SECONDS = 20 * 60  # bornes la RAM sur les cours de 1-3 h


@dataclass(frozen=True)
class Transcription:
    segments: list
    duration: float


def _batch_from_samples(engine, audio_path, initial_prompt, on_progress) -> Transcription:
    """Chemin batch commun : WebM -> WAV 16 kHz, lu par fenêtres, segments décalés de l'offset."""
    with tempfile.TemporaryDirectory(prefix="cours-wav-") as tmp:
        wav_path = Path(tmp) / "audio.wav"
        convert_to_wav(Path(audio_path), wav_path)
        duration = wav_duration(wav_path)
        segments = []
        for offset, samples in iter_windows(wav_path, WINDOW_SECONDS):
            for seg in engine.transcribe_samples(samples, initial_prompt):
                segments.append(Segment(offset + seg.start, offset + seg.end, seg.text))
                on_progress(offset + seg.end, duration)
    return Transcription(segments, duration)


class WhisperCppEngine:
    """whisper.cpp via pywhispercpp, lisant un modèle ggml (ex. large-v3-turbo-q8_0 de ggml-org).

    GPU Vulkan si le wheel/binaire a été compilé avec (`GGML_VULKAN=1`), sinon CPU.
    `model_ref` est soit un chemin de fichier `.bin`, soit un nom pywhispercpp (téléchargé au besoin).
    """

    def __init__(self, model_ref: str, threads: int):
        self._model_ref = model_ref
        self._threads = threads
        self._model = None

    def _load(self):
        if self._model is None:
            from pywhispercpp.model import Model

            self._model = Model(
                self._model_ref,
                n_threads=self._threads,
                print_progress=False,
                print_realtime=False,
                redirect_whispercpp_logs_to=False,
            )
        return self._model

    def transcribe_samples(self, samples, initial_prompt: str):
        import numpy as np

        audio = np.asarray(samples, dtype=np.float32)
        kwargs = {"language": "fr"}
        if initial_prompt:
            kwargs["initial_prompt"] = initial_prompt
        segments = self._load().transcribe(audio, **kwargs)
        # pywhispercpp donne t0/t1 en centisecondes.
        return [Segment(seg.t0 / 100.0, seg.t1 / 100.0, seg.text) for seg in segments]

    def transcribe(self, audio_path, model: str, initial_prompt: str, on_progress) -> Transcription:
        return _batch_from_samples(self, audio_path, initial_prompt, on_progress)


class WhisperEngine:
    """faster-whisper (CTranslate2, CPU int8) — fallback léger `small`/`medium`."""

    def __init__(self, threads: int):
        self._threads = threads
        self._models = {}
        self._current = None  # modèle du dernier appel, réutilisé par transcribe_samples

    def _model(self, name: str):
        from faster_whisper import WhisperModel

        if name not in self._models:
            self._models[name] = WhisperModel(
                name, device="cpu", compute_type="int8", cpu_threads=self._threads
            )
        self._current = name
        return self._models[name]

    def transcribe(self, audio_path, model: str, initial_prompt: str, on_progress) -> Transcription:
        segments_iter, info = self._model(model).transcribe(
            str(audio_path), language="fr", vad_filter=True,
            initial_prompt=initial_prompt or None,
        )
        segments = []
        for seg in segments_iter:
            segments.append(Segment(seg.start, seg.end, seg.text))
            on_progress(seg.end, info.duration)
        return Transcription(segments, info.duration)

    def transcribe_samples(self, samples, initial_prompt: str):
        import numpy as np

        name = self._current or FASTER_WHISPER_MODELS[0]
        audio = np.asarray(samples, dtype=np.float32)
        segments_iter, _ = self._model(name).transcribe(
            audio, language="fr", vad_filter=True, initial_prompt=initial_prompt or None,
        )
        return [Segment(seg.start, seg.end, seg.text) for seg in segments_iter]


class ParakeetEngine:
    """NVIDIA Parakeet TDT 0.6b v3 (ONNX int8) via onnx-asr.

    Audio converti en WAV 16 kHz mono, lu par fenêtres de 20 min et découpé par VAD Silero.
    `initial_prompt` n'existe pas pour ce modèle : il est ignoré.
    """

    def __init__(self):
        self._model = None

    def _load(self):
        if self._model is None:
            import onnx_asr

            model = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", quantization="int8")
            self._model = model.with_vad(onnx_asr.load_vad("silero"))
        return self._model

    def transcribe_samples(self, samples, initial_prompt: str):
        import numpy as np

        audio = np.asarray(samples, dtype=np.float32)
        return [Segment(seg.start, seg.end, seg.text)
                for seg in self._load().recognize(audio, sample_rate=SAMPLE_RATE)]

    def transcribe(self, audio_path, model: str, initial_prompt: str, on_progress) -> Transcription:
        return _batch_from_samples(self, audio_path, initial_prompt, on_progress)


class RoutingEngine:
    def __init__(self, threads: int, whisper_cpp_model: str = ""):
        self._parakeet = ParakeetEngine()
        self._whisper = WhisperEngine(threads)
        self._whisper_cpp = WhisperCppEngine(whisper_cpp_model, threads)

    def _engine_for(self, model: str):
        if model == PARAKEET_MODEL:
            return self._parakeet
        if model in WHISPER_CPP_MODELS:
            return self._whisper_cpp
        return self._whisper

    def transcribe(self, audio_path, model: str, initial_prompt: str, on_progress) -> Transcription:
        return self._engine_for(model).transcribe(audio_path, model, initial_prompt, on_progress)

    def transcribe_samples(self, model: str, samples, initial_prompt: str):
        engine = self._engine_for(model)
        if model in FASTER_WHISPER_MODELS:
            engine._model(model)  # fixe le modèle courant pour transcribe_samples
        return engine.transcribe_samples(samples, initial_prompt)
