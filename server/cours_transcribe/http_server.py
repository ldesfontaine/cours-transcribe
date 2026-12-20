"""API HTTP locale (stdlib) : /health, /transcribe, /jobs/{id}."""
import json
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from .config import MODEL_LABEL
from .engine import vulkan_built
from .orca_send import RecipientStore, send_to_orca
from .outputs import InvalidFilename, list_outputs, resolve_output
from .posture import fetch_posture
from .secrets_scan import fetch_and_scan, scan_sources
from .viewer import render_page

EXTENSION_ORIGIN_PREFIX = "chrome-extension://"
CHUNK = 1024 * 1024
MAX_JSON_BYTES = 64 * 1024        # corps JSON courts (Send to Orca, config destinataires)
MAX_SCAN_BYTES = 12 * 1024 * 1024  # corps du scan DOM vivant (HTML rendu, plus volumineux)


def make_handler(jobs, settings, streams=None, engine=None, orca_runner=None, recipient_store=None):
    recipients = recipient_store or RecipientStore(getattr(settings, "recipients_path", None))

    class Handler(BaseHTTPRequestHandler):
        server_version = "cours-transcribe"

        def log_message(self, fmt, *args):
            pass

        # -- helpers --------------------------------------------------
        def _origin_allowed(self) -> bool:
            origin = self.headers.get("Origin")
            return origin is None or origin.startswith(EXTENSION_ORIGIN_PREFIX)

        def _host_allowed(self) -> bool:
            # Anti DNS-rebinding : seul l'accès par l'adresse locale est servi.
            port = self.server.server_address[1]
            return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _send(self, status, body: bytes, content_type: str, extra_headers=()):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            for name, value in extra_headers:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            origin = self.headers.get("Origin")
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status, payload):
            body = json.dumps(payload, ensure_ascii=False).encode()
            self._send(status, body, "application/json; charset=utf-8")

        def _guard(self) -> bool:
            if not self._host_allowed():
                self._send_json(403, {"error": "hôte non autorisé"})
                return False
            if self._origin_allowed():
                return True
            self._send_json(403, {"error": "origine non autorisée"})
            return False

        def _base_url(self) -> str:
            return f"http://127.0.0.1:{self.server.server_address[1]}"

        def _serve_output(self, rest: str):
            name, _, action = unquote(rest).partition("/")
            try:
                path = resolve_output(settings.output_dir, name)
            except InvalidFilename:
                return self._send_json(404, {"error": "fichier introuvable"})
            markdown = path.read_text(encoding="utf-8", errors="replace")
            if action == "":
                return self._send(200, markdown.encode(), "text/markdown; charset=utf-8")
            if action != "view":
                return self._send_json(404, {"error": "route inconnue"})
            page, nonce = render_page(
                markdown, filename=name, path=str(path),
                raw_url=f"/outputs/{quote(name)}",
            )
            csp = (f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
                   "connect-src 'self'; base-uri 'none'; form-action 'none'")
            self._send(200, page.encode(), "text/html; charset=utf-8",
                       [("Content-Security-Policy", csp), ("Cache-Control", "no-store")])

        # -- verbs ----------------------------------------------------
        def do_OPTIONS(self):
            if not self._guard():
                return
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin", ""))
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            if not self._guard():
                return
            path = urlparse(self.path).path
            if path == "/health":
                return self._send_json(200, {
                    "status": "ok",
                    "model": MODEL_LABEL,
                    "streaming": streams is not None,
                    "whisper_cpp_model": settings.whisper_cpp_model,
                    "vulkan_built": vulkan_built(),
                    # device réel une fois le modèle chargé (null tant qu'inactif) :
                    "gpu_device": getattr(engine, "gpu_device", None),
                })
            if path == "/outputs":
                return self._send_json(200, list_outputs(settings.output_dir, self._base_url()))
            if path.startswith("/outputs/"):
                return self._serve_output(path[len("/outputs/"):])
            if path == "/inspect":
                return self._inspect(parse_qs(urlparse(self.path).query))
            if path == "/inspect/secrets":
                return self._inspect_secrets(parse_qs(urlparse(self.path).query))
            if path == "/orca/recipients":
                return self._send_json(200, {"recipients": recipients.list()})
            if path.startswith("/jobs/"):
                job_id = path[len("/jobs/"):]
                job = jobs.get(job_id) or (streams.get(job_id) if streams else None)
                if job is None:
                    return self._send_json(404, {"error": "job inconnu"})
                return self._send_json(200, job.to_dict())
            self._send_json(404, {"error": "route inconnue"})

        def do_DELETE(self):
            if not self._guard():
                return
            path = urlparse(self.path).path
            if not path.startswith("/outputs/"):
                return self._send_json(404, {"error": "route inconnue"})
            name = unquote(path[len("/outputs/"):])
            try:
                resolve_output(settings.output_dir, name).unlink()
            except (InvalidFilename, FileNotFoundError):
                return self._send_json(404, {"error": "fichier introuvable"})
            self._send_json(200, {"deleted": name})

        def do_POST(self):
            if not self._guard():
                return
            url = urlparse(self.path)
            query = parse_qs(url.query)
            if url.path == "/transcribe":
                return self._transcribe(query)
            if url.path == "/stream/start":
                return self._stream_start(query)
            if url.path == "/stream/chunk":
                return self._stream_chunk(query)
            if url.path == "/stream/stop":
                return self._stream_stop(query)
            if url.path == "/orca/send":
                return self._orca_send()
            if url.path == "/inspect/secrets/scan":
                return self._inspect_secrets_scan()
            self._send_json(404, {"error": "route inconnue"})

        def do_PUT(self):
            if not self._guard():
                return
            if urlparse(self.path).path == "/orca/recipients":
                return self._put_recipients()
            self._send_json(404, {"error": "route inconnue"})

        # -- Inspect (posture sécurité + scan de secrets, read-only) --
        def _inspect(self, query):
            target = query.get("url", [""])[0]
            if not target:
                return self._send_json(400, {"error": "paramètre url requis"})
            self._send_json(200, fetch_posture(target))

        def _inspect_secrets(self, query):
            target = query.get("url", [""])[0]
            if not target:
                return self._send_json(400, {"error": "paramètre url requis"})
            self._send_json(200, fetch_and_scan(target))

        def _inspect_secrets_scan(self):
            # Scan de sources déjà collectées (DOM vivant lu par l'extension) : corps plus large.
            payload = self._read_json(MAX_SCAN_BYTES)
            if payload is None:
                return
            sources = payload.get("sources") if isinstance(payload, dict) else None
            if not isinstance(sources, list):
                return self._send_json(400, {"error": "champ sources (liste) attendu"})
            self._send_json(200, scan_sources(sources))

        # -- Send to Orca + config des destinataires ------------------
        def _read_json(self, max_bytes=MAX_JSON_BYTES):
            """Corps JSON borné, ou None (réponse d'erreur déjà envoyée)."""
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._send_json(411, {"error": "Content-Length requis"})
                return None
            if length <= 0 or length > max_bytes:
                self._send_json(400, {"error": "corps JSON invalide"})
                return None
            try:
                return json.loads(self._read_body(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._send_json(400, {"error": "JSON invalide"})
                return None

        def _orca_send(self):
            payload = self._read_json()
            if payload is None:
                return
            if not isinstance(payload, dict):
                return self._send_json(400, {"error": "objet JSON attendu"})
            recipient = recipients.get(str(payload.get("recipient") or ""))
            if recipient is None:
                return self._send_json(200, {"ok": False, "detail": "destinataire inconnu (config désynchronisée ?)"})
            result = (send_to_orca(recipient, payload, runner=orca_runner)
                      if orca_runner else send_to_orca(recipient, payload))
            self._send_json(200, result)

        def _put_recipients(self):
            payload = self._read_json()
            if payload is None:
                return
            items = payload.get("recipients") if isinstance(payload, dict) else None
            if not isinstance(items, list):
                return self._send_json(400, {"error": "champ recipients (liste) attendu"})
            try:
                cleaned = recipients.replace(items)
            except ValueError as exc:
                return self._send_json(400, {"error": str(exc)})
            self._send_json(200, {"recipients": cleaned})

        def _read_length(self):
            """Longueur du corps validée, ou None (la réponse d'erreur est déjà envoyée)."""
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._send_json(411, {"error": "Content-Length requis"})
                return None
            if length <= 0:
                self._send_json(400, {"error": "audio vide"})
                return None
            if length > settings.max_upload_bytes:
                self._send_json(413, {"error": "audio trop volumineux"})
                return None
            return length

        def _transcribe(self, query):
            course = query.get("course", [""])[0]
            prompt = query.get("prompt", [settings.initial_prompt])[0]
            length = self._read_length()
            if length is None:
                return
            audio_path = self._save_body(length)
            job = jobs.submit(audio_path, course, prompt)
            self._send_json(202, {"job_id": job.id})

        # -- streaming (transcription en direct) ----------------------
        def _stream_start(self, query):
            if streams is None:
                return self._send_json(404, {"error": "streaming indisponible"})
            course = query.get("course", [""])[0]
            prompt = query.get("prompt", [settings.initial_prompt])[0]
            session = streams.start(course, prompt)
            self._send_json(202, {"job_id": session.id})

        def _stream_chunk(self, query):
            if streams is None:
                return self._send_json(404, {"error": "streaming indisponible"})
            session_id = query.get("job", [""])[0]
            length = self._read_length()
            if length is None:
                return
            data = self._read_body(length)
            if not streams.feed(session_id, data):
                return self._send_json(404, {"error": "session inconnue"})
            self._send_json(200, {"ok": True})

        def _stream_stop(self, query):
            if streams is None:
                return self._send_json(404, {"error": "streaming indisponible"})
            session_id = query.get("job", [""])[0]
            if not streams.stop(session_id):
                return self._send_json(404, {"error": "session inconnue"})
            self._send_json(200, {"job_id": session_id})

        def _read_body(self, length: int) -> bytes:
            parts, remaining = [], length
            while remaining:
                chunk = self.rfile.read(min(CHUNK, remaining))
                if not chunk:
                    break
                parts.append(chunk)
                remaining -= len(chunk)
            return b"".join(parts)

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


def create_server(jobs, settings, streams=None, engine=None, orca_runner=None,
                  recipient_store=None) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(
        (settings.host, settings.port),
        make_handler(jobs, settings, streams, engine, orca_runner, recipient_store),
    )
