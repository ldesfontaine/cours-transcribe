import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path

from cours_transcribe.config import Settings
from cours_transcribe.http_server import create_server
from cours_transcribe.outputs import InvalidFilename, list_outputs, resolve_output
from cours_transcribe.viewer import render_page

EXT = {"Origin": "chrome-extension://abcdef"}
SAMPLE = '---\ndate: 2026-01-02\ntitre: <b>x</b>\n---\n\n# Réunion — 2026-01-02\n\n**[00:00:00]** Bonjour `a<b>` tout\n\n- un\n- deux\n\n```\n<script>alert(1)</script>\n```\n'


class SettingsTests(unittest.TestCase):
    def test_defaults_are_generic_and_backward_compatible(self):
        s = Settings.from_env({})
        self.assertEqual(s.initial_prompt, "")
        self.assertEqual(s.output_dir, Path.home() / "cours-transcripts")

    def test_env_overrides(self):
        s = Settings.from_env({"WHISPER_INITIAL_PROMPT": "Vocab", "COURS_OUTPUT_DIR": "/tmp/x"})
        self.assertEqual((s.initial_prompt, s.output_dir), ("Vocab", Path("/tmp/x")))


class OutputsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"
        self.out.mkdir()
        (Path(self.tmp.name) / "secret.md").write_text("secret")
        old, new = self.out / "a.md", self.out / "b.md"
        old.write_text("# Ancien\n")
        new.write_text(SAMPLE)
        os.utime(old, (1000, 1000))
        (self.out / "ignore.txt").write_text("x")
        self.server = create_server(None, replace(Settings(), port=0, output_dir=self.out))
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def get(self, path, headers=None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read().decode(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(), e.headers

    def test_list_sorted_newest_first(self):
        status, body, headers = self.get("/outputs", EXT)
        items = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual([i["filename"] for i in items], ["b.md", "a.md"])
        self.assertEqual(items[0]["title"], "Réunion — 2026-01-02")
        self.assertEqual(items[0]["view_url"], f"{self.base}/outputs/b.md/view")
        self.assertEqual(items[0]["path"], str(self.out / "b.md"))
        self.assertEqual(items[1]["title"], "Ancien")
        self.assertEqual(set(items[0]), {"filename", "title", "modified_at", "size_bytes", "path", "view_url"})
        self.assertEqual(headers["Access-Control-Allow-Origin"], EXT["Origin"])

    def test_raw_markdown(self):
        status, body, headers = self.get("/outputs/b.md")
        self.assertEqual(status, 200)
        self.assertEqual(body, SAMPLE)
        self.assertEqual(headers["Content-Type"], "text/markdown; charset=utf-8")

    def test_view_is_dark_html_with_buttons_and_csp(self):
        status, body, headers = self.get("/outputs/b.md/view")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertIn("#18131f", body)
        self.assertIn("Copier le Markdown", body)
        self.assertIn("Copier le chemin", body)
        self.assertIn("<time>00:00:00</time>", body)
        self.assertIn("<li>un</li>", body)
        self.assertIn("script-src 'nonce-", headers["Content-Security-Policy"])

    def test_view_escapes_html(self):
        _, body, _ = self.get("/outputs/b.md/view")
        self.assertNotIn("<b>x</b>", body)
        self.assertNotIn("<script>alert(1)</script>", body)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", body)
        self.assertIn("<code>a&lt;b&gt;</code>", body)

    def test_path_traversal_rejected(self):
        for path in ("/outputs/..%2Fsecret.md", "/outputs/../secret.md", "/outputs/%2e%2e%2fsecret.md",
                     "/outputs/..%2Fsecret.md/view", "/outputs/.hidden.md", "/outputs/a.txt",
                     "/outputs/%2Fetc%2Fpasswd", "/outputs/nope.md"):
            status, body, _ = self.get(path)
            self.assertEqual(status, 404, path)
            self.assertNotIn("secret", body)

    def test_symlink_escape_rejected(self):
        (self.out / "link.md").symlink_to(Path(self.tmp.name) / "secret.md")
        self.assertEqual(self.get("/outputs/link.md")[0], 404)
        self.assertNotIn("link.md", self.get("/outputs")[1])

    def test_foreign_origin_and_host_rejected(self):
        self.assertEqual(self.get("/outputs", {"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.get("/outputs/b.md", {"Host": "evil.example"})[0], 403)

    def delete(self, path, headers=None):
        req = urllib.request.Request(self.base + path, method="DELETE", headers=headers or {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_delete_ok_then_404(self):
        self.assertEqual(self.delete("/outputs/a.md", EXT), (200, {"deleted": "a.md"}))
        self.assertFalse((self.out / "a.md").exists())
        self.assertEqual(self.delete("/outputs/a.md", EXT)[0], 404)
        self.assertNotIn("a.md", self.get("/outputs")[1])

    def test_delete_rejects_traversal_and_bad_names(self):
        for path in ("/outputs/..%2Fsecret.md", "/outputs/../secret.md", "/outputs/a.txt",
                     "/outputs/.hidden.md", "/outputs/b.md/view", "/outputs"):
            self.assertEqual(self.delete(path, EXT)[0], 404, path)
        self.assertTrue((Path(self.tmp.name) / "secret.md").exists())
        self.assertTrue((self.out / "b.md").exists())

    def test_delete_rejects_symlink(self):
        target = Path(self.tmp.name) / "secret.md"
        (self.out / "link.md").symlink_to(target)
        (self.out / "inner.md").symlink_to(self.out / "b.md")
        self.assertEqual(self.delete("/outputs/link.md", EXT)[0], 404)
        self.assertEqual(self.delete("/outputs/inner.md", EXT)[0], 404)
        self.assertTrue(target.exists() and (self.out / "b.md").exists())

    def test_delete_rejects_foreign_origin_and_host(self):
        self.assertEqual(self.delete("/outputs/a.md", {"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.delete("/outputs/a.md", {"Host": "evil.example"})[0], 403)
        self.assertTrue((self.out / "a.md").exists())

    def test_preflight_allows_delete_for_extension_only(self):
        req = urllib.request.Request(self.base + "/outputs/a.md", method="OPTIONS", headers=EXT)
        with urllib.request.urlopen(req) as r:
            self.assertEqual(r.status, 204)
            self.assertIn("DELETE", r.headers["Access-Control-Allow-Methods"])
        bad = urllib.request.Request(self.base + "/outputs/a.md", method="OPTIONS", headers={"Origin": "https://evil.example"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad)
        self.assertEqual(ctx.exception.code, 403)

    def test_empty_or_missing_dir(self):
        self.assertEqual(list_outputs(self.out / "absent", ""), [])


class ValidationTests(unittest.TestCase):
    def test_resolve_rejects_bad_names(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("", "..", "../x.md", "a/b.md", "a\\b.md", ".x.md", "x.md\0", "x.txt", "a..b.md"):
                with self.assertRaises(InvalidFilename):
                    resolve_output(Path(d), name)

    def test_render_page_escapes_metadata_and_attributes(self):
        page, _ = render_page("---\nk: \"><img src=x onerror=1>\n---\n# T\n", filename="f.md",
                              path='/x/"><svg onload=1>', raw_url="/outputs/f.md")
        self.assertNotIn("<img", page)
        self.assertNotIn("<svg", page)


if __name__ == "__main__":
    unittest.main()
