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
from cours_transcribe.orca_send import RecipientStore, build_command, clean_recipient, send_to_orca

EXT = {"Origin": "chrome-extension://abcdef"}
LAPTOP = {"id": "bot-laptop", "label": "Bot-Laptop", "bot": "Bot-Laptop", "env": "", "type": "handoff"}
RAPH = {"id": "raph", "label": "Raph", "bot": "Raph", "env": "Orca-", "type": "question"}


def ok_runner(calls, stdout="envoyé", code=0, stderr=""):
    def run(cmd, capture_output, text, timeout):
        calls.append(cmd)
        return SimpleNamespace(returncode=code, stdout=stdout, stderr=stderr)
    return run


class OrcaUnitTests(unittest.TestCase):
    def test_build_command_local_and_remote(self):
        local = build_command(LAPTOP, "s", "b")
        self.assertTrue(local[0].endswith("orca"))
        self.assertEqual(local[1:3], ["orchestration", "send"])
        self.assertNotIn("--on", local)
        self.assertIn("bot:Bot-Laptop", local)
        self.assertEqual(local[local.index("--type") + 1], "handoff")
        remote = build_command(RAPH, "s", "b")
        self.assertIn("--on", remote)
        self.assertEqual(remote[remote.index("--on") + 1], "Orca-")
        self.assertEqual(remote[remote.index("--type") + 1], "question")

    def test_clean_recipient_rejects_bad_fields(self):
        with self.assertRaises(ValueError):
            clean_recipient({"bot": "bad name; rm -rf", "type": "handoff"})
        with self.assertRaises(ValueError):
            clean_recipient({"bot": "Ok", "env": "evil$(whoami)", "type": "handoff"})
        with self.assertRaises(ValueError):
            clean_recipient({"bot": "Ok", "type": "destroy"})
        clean = clean_recipient({"label": "Mon Bot", "bot": "Work-Bot", "env": "Orca-Taf", "type": "status"})
        self.assertEqual(clean["bot"], "Work-Bot")
        self.assertEqual(clean["type"], "status")
        self.assertTrue(clean["id"])

    def test_success_passes_context_in_body(self):
        calls = []
        res = send_to_orca(
            LAPTOP,
            {"title": "Doc", "url": "https://ex.test/p", "selection": "bonjour"},
            runner=ok_runner(calls),
        )
        self.assertTrue(res["ok"])
        cmd = calls[0]
        self.assertEqual(cmd[cmd.index("--subject") + 1], "[Perch] Doc")
        body = cmd[cmd.index("--body") + 1]
        self.assertIn("https://ex.test/p", body)
        self.assertIn("bonjour", body)

    def test_nonzero_exit_reports_stderr(self):
        res = send_to_orca(RAPH, {"url": "x"}, runner=ok_runner([], code=2, stderr="bot indisponible"))
        self.assertFalse(res["ok"])
        self.assertIn("bot indisponible", res["detail"])

    def test_missing_cli_is_graceful(self):
        def boom(*a, **k):
            raise FileNotFoundError()
        res = send_to_orca(LAPTOP, {"url": "x"}, runner=boom)
        self.assertFalse(res["ok"])
        self.assertIn("introuvable", res["detail"])


class RecipientStoreTests(unittest.TestCase):
    def test_defaults_when_no_file(self):
        store = RecipientStore(None)
        ids = [r["id"] for r in store.list()]
        self.assertIn("bot-laptop", ids)
        self.assertIn("raph", ids)

    def test_replace_persists_and_validates(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "recipients.json"
            store = RecipientStore(path)
            store.replace([{"label": "Orca Taf", "bot": "Work-Bot", "env": "Orca-Work", "type": "handoff"}])
            self.assertTrue(path.is_file())
            # Un nouveau store relit le fichier.
            again = RecipientStore(path)
            items = again.list()
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["bot"], "Work-Bot")
            self.assertEqual(again.get(items[0]["id"])["env"], "Orca-Work")
            with self.assertRaises(ValueError):
                store.replace([{"bot": "bad;name", "type": "handoff"}])


class OrcaEndpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"
        self.recipients_path = Path(self.tmp.name) / "recipients.json"
        self.settings = replace(Settings(), port=0, output_dir=self.out, recipients_path=self.recipients_path)
        self.jobs = JobManager(None, self.out)
        self.calls = []
        self.server = create_server(self.jobs, self.settings, orca_runner=ok_runner(self.calls, stdout="relayé"))
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, path, method="POST", data=None, headers=None):
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_get_recipients_returns_defaults(self):
        status, body = self.call("/orca/recipients", "GET", headers=EXT)
        self.assertEqual(status, 200)
        self.assertIn("bot-laptop", [r["id"] for r in body["recipients"]])

    def test_put_then_send_uses_config(self):
        payload = json.dumps({"recipients": [
            {"label": "Orca Taf", "bot": "Work-Bot", "env": "Orca-Work", "type": "handoff"},
        ]}).encode()
        status, body = self.call("/orca/recipients", "PUT", payload, {**EXT, "Content-Type": "application/json"})
        self.assertEqual(status, 200)
        rid = body["recipients"][0]["id"]
        # Envoi vers le destinataire configuré.
        send = json.dumps({"recipient": rid, "title": "T", "url": "https://x", "selection": ""}).encode()
        status, resp = self.call("/orca/send", "POST", send, {**EXT, "Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertTrue(resp["ok"])
        cmd = self.calls[0]
        self.assertIn("bot:Work-Bot", cmd)
        self.assertEqual(cmd[cmd.index("--on") + 1], "Orca-Work")

    def test_put_rejects_invalid_bot(self):
        payload = json.dumps({"recipients": [{"bot": "bad;rm", "type": "handoff"}]}).encode()
        status, _ = self.call("/orca/recipients", "PUT", payload, {**EXT, "Content-Type": "application/json"})
        self.assertEqual(status, 400)

    def test_send_unknown_recipient_is_graceful(self):
        send = json.dumps({"recipient": "ghost", "url": "x"}).encode()
        status, resp = self.call("/orca/send", "POST", send, {**EXT, "Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertFalse(resp["ok"])
        self.assertIn("inconnu", resp["detail"])


if __name__ == "__main__":
    unittest.main()
