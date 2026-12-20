import json
import threading
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from cours_transcribe.config import Settings
from cours_transcribe.http_server import create_server
from cours_transcribe.jobs import JobManager
from cours_transcribe.orca_send import build_command, send_to_orca

EXT = {"Origin": "chrome-extension://abcdef"}


def ok_runner(calls, stdout="envoyé", code=0, stderr=""):
    def run(cmd, capture_output, text, timeout):
        calls.append(cmd)
        return SimpleNamespace(returncode=code, stdout=stdout, stderr=stderr)
    return run


class OrcaUnitTests(unittest.TestCase):
    def test_build_command_local_and_remote(self):
        local = build_command("Bot-Laptop", "s", "b")
        self.assertTrue(local[0].endswith("orca"))
        self.assertEqual(local[1:3], ["orchestration", "send"])
        self.assertNotIn("--on", local)
        self.assertIn("bot:Bot-Laptop", local)
        remote = build_command("Raph", "s", "b")
        self.assertIn("--on", remote)
        self.assertEqual(remote[remote.index("--on") + 1], "Orca-")
        self.assertIn("handoff", remote)

    def test_unknown_recipient_rejected(self):
        res = send_to_orca({"recipient": "Mallory", "url": "x"})
        self.assertFalse(res["ok"])
        self.assertIn("non autorisé", res["detail"])
        with self.assertRaises(ValueError):
            build_command("Mallory", "s", "b")

    def test_success_passes_context_in_body(self):
        calls = []
        res = send_to_orca(
            {"recipient": "Bot-Laptop", "title": "Doc", "url": "https://ex.test/p", "selection": "bonjour"},
            runner=ok_runner(calls),
        )
        self.assertTrue(res["ok"])
        cmd = calls[0]
        subject = cmd[cmd.index("--subject") + 1]
        body = cmd[cmd.index("--body") + 1]
        self.assertEqual(subject, "[Perch] Doc")
        self.assertIn("https://ex.test/p", body)
        self.assertIn("bonjour", body)

    def test_nonzero_exit_reports_stderr(self):
        res = send_to_orca({"recipient": "Raph", "url": "x"},
                           runner=ok_runner([], code=2, stderr="bot indisponible"))
        self.assertFalse(res["ok"])
        self.assertIn("bot indisponible", res["detail"])

    def test_missing_cli_is_graceful(self):
        def boom(*a, **k):
            raise FileNotFoundError()
        res = send_to_orca({"recipient": "Bot-Laptop", "url": "x"}, runner=boom)
        self.assertFalse(res["ok"])
        self.assertIn("introuvable", res["detail"])


class OrcaEndpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"
        self.settings = replace(Settings(), port=0, output_dir=self.out)
        self.jobs = JobManager(None, self.out)
        self.calls = []
        self.server = create_server(self.jobs, self.settings, orca_runner=ok_runner(self.calls, stdout="relayé"))
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, path, data=None, headers=None):
        req = urllib.request.Request(self.base + path, data=data, method="POST", headers=headers or {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_endpoint_sends_and_reports(self):
        body = json.dumps({"recipient": "Bot-Ecole", "title": "T", "url": "https://x", "selection": ""}).encode()
        status, resp = self.call("/orca/send", body, {**EXT, "Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["detail"], "relayé")
        self.assertIn("bot:Bot-Ecole", self.calls[0])

    def test_endpoint_rejects_bad_recipient(self):
        body = json.dumps({"recipient": "Eve", "url": "x"}).encode()
        status, resp = self.call("/orca/send", body, {**EXT, "Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertFalse(resp["ok"])

    def test_endpoint_rejects_bad_json(self):
        status, _ = self.call("/orca/send", b"not json", {**EXT, "Content-Type": "application/json"})
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
