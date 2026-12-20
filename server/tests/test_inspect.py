import json
import threading
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from cours_transcribe.config import Settings
from cours_transcribe.http_server import create_server
from cours_transcribe.jobs import JobManager
from cours_transcribe.posture import fetch_posture

EXT = {"Origin": "chrome-extension://abcdef"}


class FakeHeaders(dict):
    """En-têtes insensibles à la casse comme http.client.HTTPMessage."""
    def get(self, name, default=None):
        for k, v in self.items():
            if k.lower() == name.lower():
                return v
        return default


class FakeResponse:
    def __init__(self, headers, body=b"", status=200, url="https://ex.test/"):
        self.status = status
        self.headers = FakeHeaders(headers)
        self._body = body
        self._url = url

    def geturl(self):
        return self._url

    def getcode(self):
        return self.status

    def read(self, n=None):
        return self._body if n is None else self._body[:n]

    def close(self):
        pass


class PostureUnitTests(unittest.TestCase):
    def test_collects_security_headers_and_mixed_content(self):
        resp = FakeResponse(
            {"Content-Security-Policy": "default-src 'self'",
             "Strict-Transport-Security": "max-age=63072000",
             "X-Content-Type-Options": "nosniff"},
            body=b'<img src="http://cdn.example/a.png"><script src="https://ok/b.js">',
            url="https://ex.test/page",
        )
        out = fetch_posture("https://ex.test/page", opener=lambda req, timeout: resp)
        self.assertEqual(out["scheme"], "https")
        self.assertIn("content-security-policy", out["headers"])
        self.assertIn("strict-transport-security", out["headers"])
        self.assertNotIn("x-frame-options", out["headers"])
        self.assertEqual(out["mixed_content"], ["http://cdn.example/a.png"])
        self.assertEqual(out["error"], "")

    def test_unsupported_scheme(self):
        out = fetch_posture("file:///etc/passwd")
        self.assertEqual(out["headers"], {})
        self.assertTrue(out["error"])

    def test_network_error_is_captured(self):
        def boom(req, timeout):
            raise urllib.error.URLError("nope")
        out = fetch_posture("https://down.test/", opener=boom)
        self.assertEqual(out["headers"], {})
        self.assertIn("nope", out["error"])

    def test_http_page_skips_mixed_content_scan(self):
        resp = FakeResponse({"X-Frame-Options": "DENY"}, body=b'<img src="http://x/a">',
                            url="http://ex.test/")
        out = fetch_posture("http://ex.test/", opener=lambda req, timeout: resp)
        self.assertEqual(out["mixed_content"], [])
        self.assertIn("x-frame-options", out["headers"])


class InspectEndpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"
        self.settings = replace(Settings(), port=0, output_dir=self.out)
        self.jobs = JobManager(None, self.out)
        self.server = create_server(self.jobs, self.settings)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, path):
        req = urllib.request.Request(self.base + path, headers=EXT)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_requires_url(self):
        status, body = self.call("/inspect")
        self.assertEqual(status, 400)
        self.assertIn("url", body["error"])

    def test_inspects_own_health_endpoint(self):
        # On pointe l'inspecteur sur le /health du serveur lui-même : chemin complet exercé.
        from urllib.parse import quote
        status, body = self.call(f"/inspect?url={quote(self.base + '/health')}")
        self.assertEqual(status, 200)
        self.assertEqual(body["scheme"], "http")
        self.assertEqual(body["status"], 200)
        self.assertIn("x-content-type-options", body["headers"])  # posé par le serveur


if __name__ == "__main__":
    unittest.main()
