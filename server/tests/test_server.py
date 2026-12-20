import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from cours_transcribe.config import Settings
from cours_transcribe.engine import Transcription
from cours_transcribe.http_server import create_server
from cours_transcribe.jobs import JobManager
from cours_transcribe.markdown import Segment, build_filename, render_markdown, slugify, unique_path

EXT = {"Origin": "chrome-extension://abcdef"}


class FakeEngine:
    def __init__(self, fail=False):
        self.fail = fail
        self.prompts = []

    def transcribe(self, audio_path, model, initial_prompt, on_progress):
        self.prompts.append(initial_prompt)
        if self.fail:
            raise RuntimeError("boom")
        on_progress(5, 10)
        return Transcription([Segment(0, 5, " Bonjour "), Segment(70, 75, "Suite du cours")], 75.0)


class MarkdownTests(unittest.TestCase):
    def test_filename_and_slug(self):
        self.assertEqual(build_filename(datetime(2026, 1, 2, 9, 5), "Réunion S4 / Été"), "2026-01-02_09h05_reunion-s4-ete.md")
        self.assertEqual(slugify(""), "session")

    def test_unique_path(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.md").write_text("x")
            self.assertEqual(unique_path(Path(d), "a.md").name, "a-2.md")

    def test_render(self):
        md = render_markdown(
            [Segment(0, 5, " Bonjour "), Segment(10, 12, "tout"), Segment(70, 75, "Suite")],
            started=datetime(2026, 1, 2, 9, 5), course="reunion-equipe", model="small", duration=3725,
        )
        self.assertIn('duree: "01:02:05"', md)
        self.assertIn("titre: reunion-equipe", md)
        self.assertIn("**[00:00:00]** Bonjour tout", md)
        self.assertIn("**[00:01:10]** Suite", md)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"
        self.settings = replace(Settings(), port=0, output_dir=self.out, max_upload_bytes=1000)
        self.start()

    def start(self, engine=None, keep_audio=False):
        self.jobs = JobManager(engine or FakeEngine(), self.out, keep_audio)
        self.server = create_server(self.jobs, self.settings)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def tearDown(self):
        self.stop()
        self.tmp.cleanup()

    def call(self, path, method="GET", data=None, headers=None):
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read() or b"{}"), r.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read()), e.headers

    def wait_job(self, job_id):
        for _ in range(100):
            _, body, _ = self.call(f"/jobs/{job_id}")
            if body["status"] in ("done", "error"):
                return body
            time.sleep(0.02)
        self.fail("job non terminé")

    def test_health_with_cors(self):
        status, body, headers = self.call("/health", headers=EXT)
        self.assertEqual(status, 200)
        self.assertEqual(body["models"], ["parakeet-tdt-0.6b-v3", "small", "medium", "large-v3-turbo"])
        self.assertEqual(body["default_model"], "parakeet-tdt-0.6b-v3")
        self.assertEqual(headers["Access-Control-Allow-Origin"], EXT["Origin"])

    def test_foreign_origin_rejected(self):
        status, _, _ = self.call("/health", headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        status, _, _ = self.call("/transcribe", "POST", b"x", {"Origin": "https://evil.example"})
        self.assertEqual(status, 403)

    def test_preflight(self):
        status, _, headers = self.call("/transcribe", "OPTIONS", headers=EXT)
        self.assertEqual(status, 204)
        self.assertIn("POST", headers["Access-Control-Allow-Methods"])

    def test_transcribe_end_to_end_and_cleanup(self):
        status, body, _ = self.call("/transcribe?course=reunion-equipe&model=small", "POST", b"audio", EXT)
        self.assertEqual(status, 202)
        job = self.wait_job(body["job_id"])
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["duration"], 75.0)
        md = Path(job["md_path"])
        self.assertTrue(md.name.endswith("_reunion-equipe.md"))
        self.assertEqual(md.read_text(encoding="utf-8"), job["markdown"])
        self.assertIn("Bonjour", job["markdown"])
        self.assertFalse(any(p.suffix == ".webm" for p in self.out.iterdir()))
        self.assertFalse(self.jobs.get(body["job_id"]).audio_path.exists())

    def test_initial_prompt_empty_by_default_and_overridable(self):
        engine = FakeEngine()
        self.stop()
        self.start(engine=engine)
        for query in ("", "?prompt=Mon+vocab"):
            _, body, _ = self.call("/transcribe" + query, "POST", b"a")
            self.wait_job(body["job_id"])
        self.assertEqual(engine.prompts[0], "")
        self.assertEqual(engine.prompts[1], "Mon vocab")

    def test_large_model_accepted(self):
        status, body, _ = self.call("/transcribe?model=large-v3-turbo", "POST", b"a")
        self.assertEqual(status, 202)
        self.wait_job(body["job_id"])

    def test_keep_audio(self):
        self.stop()
        self.start(keep_audio=True)
        _, body, _ = self.call("/transcribe", "POST", b"audio")
        job = self.wait_job(body["job_id"])
        self.assertEqual(Path(job["md_path"]).with_suffix(".webm").read_bytes(), b"audio")

    def test_engine_error_reported_and_audio_removed(self):
        self.stop()
        self.start(engine=FakeEngine(fail=True))
        _, body, _ = self.call("/transcribe", "POST", b"audio")
        job = self.wait_job(body["job_id"])
        self.assertEqual((job["status"], job["error"]), ("error", "boom"))
        self.assertFalse(self.jobs.get(body["job_id"]).audio_path.exists())

    def test_validation_errors(self):
        self.assertEqual(self.call("/transcribe?model=huge", "POST", b"x")[0], 400)
        self.assertEqual(self.call("/transcribe", "POST", b"")[0], 400)
        self.assertEqual(self.call("/transcribe", "POST", b"x" * 1001)[0], 413)
        self.assertEqual(self.call("/jobs/nope")[0], 404)
        self.assertEqual(self.call("/nope")[0], 404)


if __name__ == "__main__":
    unittest.main()
