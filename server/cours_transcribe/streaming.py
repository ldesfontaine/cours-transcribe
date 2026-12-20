"""Transcription en direct (streaming).

Le client (extension) envoie l'audio de l'onglet par petits morceaux de PCM 16 kHz mono
(Int16 little-endian) pendant l'enregistrement. Pour chaque session, un thread transcrit
l'audio par fenêtres glissantes au fur et à mesure : les segments stabilisés sont « validés »
(committed) et les derniers restent « provisoires » (pending, réaffinés au tour suivant).
À l'arrêt, un dernier passage valide tout et écrit le `.md` horodaté.

Partage le format de sortie avec le mode batch (`jobs.py`) via `markdown.py`.
"""
import logging
import threading
import uuid
import wave
from datetime import datetime
from pathlib import Path

from .audio import SAMPLE_RATE
from .markdown import Segment, build_filename, render_markdown, unique_path

log = logging.getLogger(__name__)

MIN_NEW_SECONDS = 4.0      # n'appelle le moteur qu'à partir de ce nouvel audio accumulé
TAIL_GUARD_SECONDS = 2.0   # ne valide pas un segment trop près de la fin (risque d'être tronqué)
MAX_WINDOW_SECONDS = 28.0  # borne la fenêtre (whisper gère ~30 s) même sans silence
POLL_SECONDS = 0.3


class StreamSession:
    def __init__(self, session_id, engine, model, course, initial_prompt, output_dir, keep_audio):
        self.id = session_id
        self.course = course
        self.model = model
        self.initial_prompt = initial_prompt
        self.started = datetime.now()
        self.status = "running"
        self.md_path = ""
        self.markdown = ""
        self.error = ""

        self._engine = engine
        self._output_dir = output_dir
        self._keep_audio = keep_audio
        self._lock = threading.Lock()
        self._new_audio = threading.Event()
        self._finished = threading.Event()
        # Buffer actif = seulement la zone non validée (les morceaux validés sont libérés) :
        # la fenêtre re-décodée reste bornée même sur un cours de 3 h.
        self._chunks = []          # list[np.int16] à partir de _base_samples
        self._base_samples = 0     # index absolu du 1er échantillon de _chunks
        self._archive = []         # full PCM, seulement si keep_audio
        self._total_samples = 0
        self._committed_samples = 0
        self._committed = []       # list[Segment] (temps absolus)
        self._pending = []         # list[Segment] (temps absolus, provisoires)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # -- entrée audio ------------------------------------------------
    def feed(self, pcm_bytes: bytes):
        import numpy as np

        samples = np.frombuffer(pcm_bytes, dtype="<i2")
        if not len(samples):
            return
        with self._lock:
            self._chunks.append(samples)
            self._total_samples += len(samples)
            if self._keep_audio:
                self._archive.append(samples)
        self._new_audio.set()

    def finish(self):
        self._finished.set()
        self._new_audio.set()

    # -- état pour GET /jobs/{id} ------------------------------------
    def to_dict(self) -> dict:
        with self._lock:
            duration = self._total_samples / SAMPLE_RATE
            live = self._committed + self._pending
        return {
            "id": self.id,
            "status": self.status,
            "progress": 1.0 if self.status == "done" else 0.0,
            "duration": round(duration, 2),
            "course": self.course,
            "model": self.model,
            "md_path": self.md_path,
            "markdown": self.markdown,
            "transcript": " ".join(s.text.strip() for s in live if s.text.strip()),
            "streaming": True,
            "error": self.error,
        }

    # -- boucle de transcription -------------------------------------
    def _snapshot(self):
        import numpy as np

        with self._lock:
            start = self._committed_samples
            total = self._total_samples
            if total <= start or not self._chunks:
                return start, total, None
            local = start - self._base_samples
            window = np.concatenate(self._chunks)[local:].astype(np.float32) / 32768.0
        return start, total, window

    def _run(self):
        try:
            while True:
                finished = self._finished.is_set()
                start, total, window = self._snapshot()
                new_seconds = (total - start) / SAMPLE_RATE
                if window is None or (not finished and new_seconds < MIN_NEW_SECONDS):
                    if finished:
                        break
                    self._new_audio.wait(POLL_SECONDS)
                    self._new_audio.clear()
                    continue
                self._process(start, window, finished)
                if finished:
                    break
            self._finalize()
        except Exception as exc:  # une session doit toujours se terminer proprement
            log.exception("Échec de la session streaming %s", self.id)
            self.error = str(exc) or exc.__class__.__name__
            self.status = "error"

    def _process(self, start_sample: int, window, finished: bool):
        import numpy as np

        offset = start_sample / SAMPLE_RATE
        window_end = offset + len(window) / SAMPLE_RATE
        raw = self._engine.transcribe_samples(self.model, window, self.initial_prompt)
        segments = [Segment(offset + s.start, offset + s.end, s.text) for s in raw]

        forced = len(window) / SAMPLE_RATE >= MAX_WINDOW_SECONDS
        commit, pending, commit_until = [], [], offset
        for seg in segments:
            stable = finished or forced or seg.end <= window_end - TAIL_GUARD_SECONDS
            if stable and pending == []:
                commit.append(seg)
                commit_until = seg.end
            else:
                pending.append(seg)

        with self._lock:
            self._committed += commit
            self._pending = pending
            if commit:
                self._committed_samples = min(self._total_samples, int(commit_until * SAMPLE_RATE))
                self._drop_committed_chunks()

    def _drop_committed_chunks(self):
        """Libère les morceaux entièrement validés ; _chunks ne garde que la zone utile."""
        while self._chunks and self._base_samples + len(self._chunks[0]) <= self._committed_samples:
            self._base_samples += len(self._chunks.pop(0))

    def _finalize(self):
        with self._lock:
            segments = list(self._committed) + list(self._pending)
            duration = self._total_samples / SAMPLE_RATE
            all_samples = list(self._archive)
        self.markdown = render_markdown(
            segments, started=self.started, course=self.course,
            model=self.model, duration=duration,
        )
        self._output_dir.mkdir(parents=True, exist_ok=True)
        md_path = unique_path(self._output_dir, build_filename(self.started, self.course))
        md_path.write_text(self.markdown, encoding="utf-8")
        if self._keep_audio and all_samples:
            self._write_wav(md_path.with_suffix(".wav"), all_samples)
        self.md_path = str(md_path)
        self.status = "done"

    @staticmethod
    def _write_wav(path: Path, chunks):
        import numpy as np

        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SAMPLE_RATE)
            wav.writeframes(np.concatenate(chunks).tobytes())


class StreamManager:
    def __init__(self, engine, output_dir: Path, keep_audio: bool = False):
        self._engine = engine
        self._output_dir = output_dir
        self._keep_audio = keep_audio
        self._sessions = {}

    def start(self, course: str, model: str, initial_prompt: str) -> StreamSession:
        session = StreamSession(
            uuid.uuid4().hex, self._engine, model, course, initial_prompt,
            self._output_dir, self._keep_audio,
        )
        self._sessions[session.id] = session
        return session

    def feed(self, session_id: str, pcm_bytes: bytes) -> bool:
        session = self._sessions.get(session_id)
        if session is None:
            return False
        session.feed(pcm_bytes)
        return True

    def stop(self, session_id: str) -> bool:
        session = self._sessions.get(session_id)
        if session is None:
            return False
        session.finish()
        return True

    def get(self, session_id: str):
        return self._sessions.get(session_id)
