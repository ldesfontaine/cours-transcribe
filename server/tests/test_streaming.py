import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from cours_transcribe.config import Settings
from cours_transcribe.http_server import create_server
from cours_transcribe.jobs import JobManager
from cours_transcribe.markdown import Segment
from cours_transcribe.streaming import StreamManager

EXT = {"Origin": "chrome-extension://abcdef"}


class FakeStreamEngine:
    """transcribe_samples renvoie un segment par tranche d'~1 s, texte = nb de tranches."""

    def __init__(self):
        self.calls = []

    def transcribe_samples(self, model, samples, initial_prompt):
        self.calls.append((model, len(samples), initial_prompt))
        seconds = max(1, len(samples) // 16000)
        return [Segment(0.0, float(seconds), f"mot{seconds}")]

    # inutile ici mais présent pour coller à l'interface RoutingEngine
    def transcribe(self, *a):
        raise NotImplementedError


def pcm(seconds, rate=16000):
    return (b"\x01\x00") * (rate * seconds)


class StreamSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"
        self.engine = FakeStreamEngine()

    def tearDown(self):
        self.tmp.cleanup()

    def wait_done(self, session, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if session.status in ("done", "error"):
                return
            time.sleep(0.02)
        self.fail(f"session non terminée (status={session.status})")

    def test_feed_then_stop_writes_markdown_and_transcript(self):
        mgr = StreamManager(self.engine, self.out)
        session = mgr.start("mon-cours", "large-v3-turbo", "vocab")
        mgr.feed(session.id, pcm(2))
        self.assertTrue(mgr.stop(session.id))
        self.wait_done(session)
        d = session.to_dict()
        self.assertEqual(d["status"], "done")
        self.assertTrue(d["streaming"])
        self.assertIn("mot", d["transcript"])
        md = Path(d["md_path"])
        self.assertTrue(md.is_file())
        self.assertTrue(md.name.endswith("_mon-cours.md"))
        self.assertIn("mon-cours", md.read_text(encoding="utf-8"))
        self.assertEqual(self.engine.calls[0][0], "large-v3-turbo")
        self.assertEqual(self.engine.calls[0][2], "vocab")

    def test_unknown_session(self):
        mgr = StreamManager(self.engine, self.out)
        self.assertFalse(mgr.feed("nope", pcm(1)))
        self.assertFalse(mgr.stop("nope"))
        self.assertIsNone(mgr.get("nope"))

    def test_keep_audio_writes_wav(self):
        mgr = StreamManager(self.engine, self.out, keep_audio=True)
        session = mgr.start("c", "large-v3-turbo", "")
        mgr.feed(session.id, pcm(1))
        mgr.stop(session.id)
        self.wait_done(session)
        self.assertTrue(Path(session.md_path).with_suffix(".wav").is_file())


class StreamHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"
        self.settings = replace(Settings(), port=0, output_dir=self.out, max_upload_bytes=10_000_000)
        self.engine = FakeStreamEngine()
        self.jobs = JobManager(self.engine, self.out)
        self.streams = StreamManager(self.engine, self.out)
        self.server = create_server(self.jobs, self.settings, self.streams)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, path, method="GET", data=None, headers=None):
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_health_reports_streaming(self):
        _, body = self.call("/health", headers=EXT)
        self.assertTrue(body["streaming"])
        self.assertIn("whisper_cpp_model", body)

    def test_full_streaming_cycle(self):
        status, body = self.call("/stream/start?course=tp&model=large-v3-turbo", "POST", b"", EXT)
        self.assertEqual(status, 202)
        job_id = body["job_id"]
        _, body = self.call(f"/jobs/{job_id}", headers=EXT)
        self.assertEqual(body["status"], "running")
        status, _ = self.call(f"/stream/chunk?job={job_id}", "POST", (b"\x01\x00") * 32000, EXT)
        self.assertEqual(status, 200)
        status, _ = self.call(f"/stream/stop?job={job_id}", "POST", b"", EXT)
        self.assertEqual(status, 200)
        for _ in range(200):
            _, body = self.call(f"/jobs/{job_id}", headers=EXT)
            if body["status"] == "done":
                break
            time.sleep(0.02)
        self.assertEqual(body["status"], "done")
        self.assertTrue(Path(body["md_path"]).is_file())

    def test_stream_chunk_unknown_session(self):
        status, _ = self.call("/stream/chunk?job=nope", "POST", b"\x00\x00", EXT)
        self.assertEqual(status, 404)

    def test_stream_start_rejects_bad_model(self):
        status, _ = self.call("/stream/start?model=huge", "POST", b"", EXT)
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
