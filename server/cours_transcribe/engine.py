"""Moteurs de transcription : Parakeet (onnx-asr) et faster-whisper.

Les imports lourds sont paresseux : les tests n'en ont pas besoin.
"""
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .audio import SAMPLE_RATE, convert_to_wav, iter_windows, wav_duration
from .config import PARAKEET_MODEL
from .markdown import Segment

WINDOW_SECONDS = 20 * 60  # bornes la RAM sur les cours de 1-3 h


@dataclass(frozen=True)
class Transcription:
    segments: list
    duration: float


class WhisperEngine:
    def __init__(self, threads: int):
        self._threads = threads
        self._models = {}

    def transcribe(self, audio_path, model: str, initial_prompt: str, on_progress) -> Transcription:
        from faster_whisper import WhisperModel

        if model not in self._models:
            self._models[model] = WhisperModel(
                model, device="cpu", compute_type="int8", cpu_threads=self._threads
            )
        segments_iter, info = self._models[model].transcribe(
            str(audio_path), language="fr", vad_filter=True,
            initial_prompt=initial_prompt or None,
        )
        segments = []
        for seg in segments_iter:
            segments.append(Segment(seg.start, seg.end, seg.text))
            on_progress(seg.end, info.duration)
        return Transcription(segments, info.duration)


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

    def transcribe(self, audio_path, model: str, initial_prompt: str, on_progress) -> Transcription:
        with tempfile.TemporaryDirectory(prefix="cours-wav-") as tmp:
            wav_path = Path(tmp) / "audio.wav"
            convert_to_wav(Path(audio_path), wav_path)
            duration = wav_duration(wav_path)
            asr = self._load()
            segments = []
            for offset, samples in iter_windows(wav_path, WINDOW_SECONDS):
                for seg in asr.recognize(samples, sample_rate=SAMPLE_RATE):
                    segments.append(Segment(offset + seg.start, offset + seg.end, seg.text))
                    on_progress(offset + seg.end, duration)
        return Transcription(segments, duration)


class RoutingEngine:
    def __init__(self, threads: int):
        self._parakeet = ParakeetEngine()
        self._whisper = WhisperEngine(threads)

    def transcribe(self, audio_path, model: str, initial_prompt: str, on_progress) -> Transcription:
        engine = self._parakeet if model == PARAKEET_MODEL else self._whisper
        return engine.transcribe(audio_path, model, initial_prompt, on_progress)
