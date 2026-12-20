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
from cours_transcribe.secrets_scan import fetch_and_scan, mask, scan_sources

EXT = {"Origin": "chrome-extension://abcdef"}

# Jetons de test assemblés à partir de fragments : aucun jeton complet n'apparaît en clair dans
# le source, ce qui évite les faux positifs de la détection de secrets de GitHub (push protection),
# tout en exerçant bien les regexes du scanner sur la valeur reconstituée.
def tok(*parts):
    return "".join(parts)

AWS = tok("AKIA", "IOSFODNN7", "EXAMPLE")
GOOGLE = tok("AIza", "SyA1234567890abcdefghij", "klmnopqrstuv")
GH = tok("ghp_", "0123456789abcdefghij", "klmnopqrstuvwxyz")
SLACK = tok("xoxb-", "123456789012-", "abcdefghijklmno")
STRIPE = tok("sk", "_live_", "0123456789abcdefghijklmno")


class MaskTests(unittest.TestCase):
    def test_never_reveals_full_secret(self):
        masked = mask(AWS)
        self.assertNotIn(AWS, masked)
        self.assertIn("car.", masked)
        self.assertTrue(masked.startswith("AKIA"))


class ScanSourcesTests(unittest.TestCase):
    def types(self, findings):
        return {f["type"] for f in findings}

    def test_detects_common_secret_shapes(self):
        text = "\n".join([
            f"const aws = '{AWS}';",
            f"googleKey = '{GOOGLE}';",
            f"gh = '{GH}';",
            f"slack = '{SLACK}';",
            f"stripe = '{STRIPE}';",
        ])
        out = scan_sources([{"label": "app.js", "text": text}])
        t = self.types(out["findings"])
        self.assertIn("Clé d'accès AWS (AKIA)", t)
        self.assertIn("Clé API Google (AIza)", t)
        self.assertIn("Token GitHub", t)
        self.assertIn("Token Slack", t)
        self.assertIn("Clé Stripe live", t)
        for f in out["findings"]:
            self.assertNotIn(AWS, f["masked"])
            self.assertIn("line", f)
            self.assertIn(f["severity"], ("high", "medium", "low"))

    def test_private_key_block(self):
        text = tok("-----BEGIN ", "RSA ", "PRIVATE KEY", "-----") + "\nMIIEp...\n-----END-----"
        out = scan_sources([{"label": "key.pem", "text": text}])
        self.assertIn("Clé privée (PEM)", self.types(out["findings"]))

    def test_generic_assignment_entropy_filter(self):
        placeholder = scan_sources([{"label": "a", "text": 'api_key = "your_api_key_here"'}])
        self.assertEqual(placeholder["count"], 0)
        real = scan_sources([{"label": "b", "text": 'api_key = "9f8e7d6c5b4a3210ZXCVbnmQWER"'}])
        self.assertIn("Affectation secrète générique", self.types(real["findings"]))

    def test_ignores_data_uri_noise(self):
        text = 'img.src = "data:image/png;base64,' + tok("eyJ", "hbGciOiJIUzI1Nitttttt.eyJzdWIiddddddd.c2ln") + '";'
        out = scan_sources([{"label": "x", "text": text}])
        self.assertEqual(out["count"], 0)

    def test_dedup_same_secret(self):
        out = scan_sources([{"label": "a", "text": f"{GH}\n{GH}\n{GH}"}])
        self.assertEqual(out["count"], 1)


class FetchAndScanTests(unittest.TestCase):
    def test_bad_scheme(self):
        out = fetch_and_scan("file:///etc/passwd")
        self.assertEqual(out["count"], 0)
        self.assertTrue(out["error"])

    def test_fetches_html_and_linked_scripts(self):
        pages = {
            "https://ex.test/": f'<html><script src="/app.js"></script><script>var t="{GH}";</script></html>',
            "https://ex.test/app.js": f'const k="{AWS}";',
        }

        class FakeResp:
            def __init__(self, body):
                self._b = body.encode()
            def read(self, n=None):
                return self._b if n is None else self._b[:n]
            def geturl(self):
                return ""
            def close(self):
                pass

        def opener(req, timeout):
            return FakeResp(pages[req.full_url])

        out = fetch_and_scan("https://ex.test/", opener=opener)
        types = {f["type"] for f in out["findings"]}
        self.assertIn("Token GitHub", types)
        self.assertIn("Clé d'accès AWS (AKIA)", types)
        self.assertGreaterEqual(out["sources_scanned"], 2)


class SecretsEndpointTests(unittest.TestCase):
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

    def call(self, path, method="GET", data=None, headers=None):
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_scan_endpoint_scans_provided_sources(self):
        body = json.dumps({"sources": [{"label": "DOM", "text": f"token = '{GH}'"}]}).encode()
        status, resp = self.call("/inspect/secrets/scan", "POST", body, {**EXT, "Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertEqual(resp["count"], 1)
        self.assertEqual(resp["findings"][0]["type"], "Token GitHub")

    def test_scan_endpoint_requires_sources(self):
        body = json.dumps({"nope": 1}).encode()
        status, _ = self.call("/inspect/secrets/scan", "POST", body, {**EXT, "Content-Type": "application/json"})
        self.assertEqual(status, 400)

    def test_secrets_get_requires_url(self):
        status, _ = self.call("/inspect/secrets", "GET", headers=EXT)
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
