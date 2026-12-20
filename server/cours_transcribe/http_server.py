"""API HTTP locale (stdlib) : /health, /transcribe, /jobs/{id}."""
import json
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .config import AVAILABLE_MODELS, DEFAULT_MODEL

EXTENSION_ORIGIN_PREFIX = "chrome-extension://"
CHUNK = 1024 * 1024


def make_handler(jobs, settings):
    class Handler(BaseHTTPRequestHandler):
        server_version = "cours-transcribe"

        def log_message(self, fmt, *args):
            pass

        # -- helpers --------------------------------------------------
        def _origin_allowed(self) -> bool:
            origin = self.headers.get("Origin")
            return origin is None or origin.startswith(EXTENSION_ORIGIN_PREFIX)

        def _send_json(self, status, payload):
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            origin = self.headers.get("Origin")
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.end_headers()
            self.wfile.write(body)

        def _guard(self) -> bool:
            if self._origin_allowed():
                return True
            self._send_json(403, {"error": "origine non autorisée"})
            return False

        # -- verbs ----------------------------------------------------
        def do_OPTIONS(self):
            if not self._origin_allowed():
                return self._send_json(403, {"error": "origine non autorisée"})
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            if not self._guard():
                return
            path = urlparse(self.path).path
            if path == "/health":
                return self._send_json(
                    200, {"status": "ok", "models": list(AVAILABLE_MODELS), "default_model": DEFAULT_MODEL}
                )
            if path.startswith("/jobs/"):
                job = jobs.get(path[len("/jobs/"):])
                if job is None:
                    return self._send_json(404, {"error": "job inconnu"})
                return self._send_json(200, job.to_dict())
            self._send_json(404, {"error": "route inconnue"})

        def do_POST(self):
            if not self._guard():
                return
            url = urlparse(self.path)
            if url.path != "/transcribe":
                return self._send_json(404, {"error": "route inconnue"})
            query = parse_qs(url.query)
            model = query.get("model", [DEFAULT_MODEL])[0]
            course = query.get("course", [""])[0]
            prompt = query.get("prompt", [settings.initial_prompt])[0]
            if model not in AVAILABLE_MODELS:
                return self._send_json(400, {"error": f"modèle invalide : {model}"})
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self._send_json(411, {"error": "Content-Length requis"})
            if length <= 0:
                return self._send_json(400, {"error": "audio vide"})
            if length > settings.max_upload_bytes:
                return self._send_json(413, {"error": "audio trop volumineux"})
            audio_path = self._save_body(length)
            job = jobs.submit(audio_path, course, model, prompt)
            self._send_json(202, {"job_id": job.id})

        def _save_body(self, length: int) -> Path:
            with tempfile.NamedTemporaryFile(prefix="cours-", suffix=".webm", delete=False) as tmp:
                remaining = length
                while remaining:
                    chunk = self.rfile.read(min(CHUNK, remaining))
                    if not chunk:
                        break
                    tmp.write(chunk)
                    remaining -= len(chunk)
            return Path(tmp.name)

    return Handler


def create_server(jobs, settings) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((settings.host, settings.port), make_handler(jobs, settings))
