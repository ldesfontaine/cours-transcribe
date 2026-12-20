"""File de jobs : un seul worker, la transcription tourne en tâche de fond."""
import logging
import queue
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .config import MODEL_LABEL
from .markdown import build_filename, render_markdown, unique_path

log = logging.getLogger(__name__)


@dataclass
class Job:
    id: str
    course: str
    initial_prompt: str
    audio_path: Path
    started: datetime
    model: str = MODEL_LABEL
    status: str = "queued"
    progress: float = 0.0
    duration: float = 0.0
    md_path: str = ""
    markdown: str = ""
    error: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "status": self.status,
            "progress": round(self.progress, 3),
            "duration": self.duration,
            "course": self.course,
            "model": self.model,
            "md_path": self.md_path,
            "markdown": self.markdown,
            "error": self.error,
        }


class JobManager:
    def __init__(self, engine, output_dir: Path, keep_audio: bool = False):
        self._engine = engine
        self._output_dir = output_dir
        self._keep_audio = keep_audio
        self._jobs = {}
        self._queue = queue.Queue()
        threading.Thread(target=self._worker, daemon=True).start()

    def submit(self, audio_path: Path, course: str, initial_prompt: str) -> Job:
        job = Job(uuid.uuid4().hex, course, initial_prompt, audio_path, datetime.now())
        self._jobs[job.id] = job
        self._queue.put(job)
        return job

    def get(self, job_id: str):
        return self._jobs.get(job_id)

    def _worker(self):
        while True:
            self._run(self._queue.get())

    def _run(self, job: Job):
        job.status = "running"
        try:
            def on_progress(done, total):
                job.progress = min(done / total, 1.0) if total else 0.0

            result = self._engine.transcribe(job.audio_path, job.initial_prompt, on_progress)
            job.duration = result.duration
            job.markdown = render_markdown(
                result.segments,
                started=job.started,
                course=job.course,
                model=job.model,
                duration=result.duration,
            )
            self._output_dir.mkdir(parents=True, exist_ok=True)
            md_path = unique_path(self._output_dir, build_filename(job.started, job.course))
            md_path.write_text(job.markdown, encoding="utf-8")
            if self._keep_audio:
                job.audio_path.replace(md_path.with_suffix(".webm"))
            job.md_path = str(md_path)
            job.progress = 1.0
            job.status = "done"
        except Exception as exc:  # le job doit toujours se terminer proprement
            log.exception("Échec du job %s", job.id)
            job.error = str(exc) or exc.__class__.__name__
            job.status = "error"
        finally:
            job.audio_path.unlink(missing_ok=True)
