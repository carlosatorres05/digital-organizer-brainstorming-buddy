"""Código ejecutado frente a disco e interfaz, con una carpeta de fuentes ficticias."""
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import app
from test_workbench import MemorySocket
from workbench.version import VersionTracker, snapshot


class VersionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "static").mkdir()
        (self.root / "workbench").mkdir()
        self.metadata = {"version": "0.1.0", "releases": [{"version": "0.1.0", "date": "2026-11-08", "title": "Prueba", "changes": ["Un cambio."]}]}
        self.manifest()
        (self.root / "app.py").write_text("# initial server\n", encoding="utf-8")
        (self.root / "workbench" / "core.py").write_text("# initial module\n", encoding="utf-8")
        (self.root / "static" / "index.html").write_text('<meta content="__CSRF__"><b>v__DOBBY_VERSION__</b><meta content="__DOBBY_UI_BUILD__">', encoding="utf-8")
        (self.root / "static" / "app.js").write_text('const release="__DOBBY_VERSION__", build="__DOBBY_UI_BUILD__";', encoding="utf-8")
        (self.root / "static" / "style.css").write_text("body{background:black}", encoding="utf-8")
        (self.root / "static" / "dobby.ico").write_bytes(b"test-icon")
        self.tracker = VersionTracker(self.root)

    def manifest(self):
        (self.root / "VERSION.json").write_text(json.dumps(self.metadata), encoding="utf-8")

    def test_initial_code_matches_and_does_not_expose_paths_or_contents(self):
        result = self.tracker.status()
        self.assertTrue(result["server_current"])
        self.assertEqual(result["running"], result["installed"])
        self.assertEqual(result["scope"], "local")
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertNotIn("initial server", json.dumps(result))

    def test_python_changed_with_same_number_still_requires_restart(self):
        before = dict(self.tracker.running)
        (self.root / "workbench" / "core.py").write_text("# changed module\n", encoding="utf-8")
        result = self.tracker.status()
        self.assertFalse(result["server_current"])
        self.assertEqual(result["running"], before)
        self.assertEqual(result["installed"]["version"], "0.1.0")
        self.assertNotEqual(result["running"]["backend_build"], result["installed"]["backend_build"])

    def test_interface_only_change_needs_no_python_restart(self):
        before = dict(self.tracker.running)
        (self.root / "static" / "style.css").write_text("body{background:#111}", encoding="utf-8")
        result = self.tracker.status()
        self.assertTrue(result["server_current"])
        self.assertEqual(result["running"], before)
        self.assertNotEqual(result["installed"]["ui_build"], before["ui_build"])
        self.assertEqual(self.tracker.page_metadata()["__DOBBY_UI_BUILD__"], result["installed"]["ui_build"])

    def test_served_bytes_cannot_be_stamped_as_a_newer_interface_during_an_edit(self):
        source = self.root / "static" / "index.html"
        original = source.read_bytes()
        source.write_bytes(original + b"<p>New interface</p>")
        served = self.tracker.inject(original.decode(), source=source, source_bytes=original)
        current = self.tracker.status()["installed"]["ui_build"]
        stamped = re.search(r'content="([a-f0-9]{64})"', served).group(1)
        self.assertNotEqual(stamped, current)
        self.assertNotIn("New interface", served)
        self.assertIn(current, self.tracker.inject((self.root / "static" / "app.js").read_text()))

    def test_new_release_does_not_rename_the_running_version(self):
        self.metadata["version"] = "0.1.1"
        self.metadata["releases"].insert(0, {"version": "0.1.1", "title": "Segunda", "changes": ["Mejora."]})
        self.manifest()
        result = self.tracker.status()
        self.assertFalse(result["server_current"])
        self.assertEqual(result["running"]["version"], "0.1.0")
        self.assertEqual(result["installed"]["version"], "0.1.1")
        self.assertEqual(VersionTracker(self.root).status()["running"]["version"], "0.1.1")
        self.assertEqual(len(result["releases"]), 2)

    def test_docs_tests_and_change_log_do_not_affect_runtime(self):
        before = snapshot(self.root)
        for folder in ("docs", "tests"):
            (self.root / folder).mkdir()
            (self.root / folder / "new-note.txt").write_text("review only", encoding="utf-8")
        (self.root / "CAMBIOS.md").write_text("latest record", encoding="utf-8")
        (self.root / "AGENTS.md").write_text("collaboration rules", encoding="utf-8")
        self.assertEqual(snapshot(self.root), before)

    def test_only_runtime_sources_are_read(self):
        allowed = {self.root / "app.py", self.root / "VERSION.json", self.root / "workbench" / "core.py",
                   *(self.root / "static" / name for name in ("index.html", "app.js", "style.css", "dobby.ico"))}
        original = Path.open
        visited = set()
        def restricted(path, *args, **kwargs):
            self.assertIn(path, allowed)
            visited.add(path)
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", restricted):
            self.assertTrue(self.tracker.status()["server_current"])
        self.assertEqual(visited, allowed)

    def test_a_new_python_module_is_detected(self):
        (self.root / "workbench" / "extra.py").write_text("# new module", encoding="utf-8")
        self.assertFalse(self.tracker.status()["server_current"])

    def test_missing_or_invalid_release_cannot_be_reported_as_current(self):
        self.metadata["version"] = "not-a-version"
        self.manifest()
        with self.assertRaises(ValueError):
            self.tracker.status()
        (self.root / "VERSION.json").unlink()
        with self.assertRaises(FileNotFoundError):
            self.tracker.status()

    def test_http_endpoint_and_page_injection_do_not_need_store_or_chat(self):
        def get(path):
            raw = f"GET {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\n\r\n"
            sock = MemorySocket(raw.encode())
            app.Handler(sock, ("127.0.0.1", 1234), SimpleNamespace(server_address=("127.0.0.1", 8765)), store=object(), csrf="fixture-csrf")
            head, body = bytes(sock.output).split(b"\r\n\r\n", 1)
            self.assertIn(b"Cache-Control: no-store", head)
            self.assertIn(b"200 OK", head)
            return body
        with patch.object(app, "ROOT", self.root), patch.object(app, "VERSION_TRACKER", self.tracker), patch.object(app.Handler, "chat_service", side_effect=AssertionError("No AI calls")):
            self.assertEqual(json.loads(get("/api/version"))["running"]["version"], "0.1.0")
            page, script = get("/"), get("/app.js")
        for content in (page, script):
            self.assertIn(b"0.1.0", content)
            self.assertIn(self.tracker.running["ui_build"].encode(), content)
            self.assertNotIn(b"__DOBBY_", content)
        self.assertIn(b"fixture-csrf", page)


    def test_launcher_changes_require_reopening_the_local_program(self):
        (self.root / "abrir-dobby.ps1").write_text("# launcher v1",encoding="utf-8")
        tracker=VersionTracker(self.root)
        (self.root / "abrir-dobby.ps1").write_text("# launcher v2",encoding="utf-8")
        self.assertFalse(tracker.status()["server_current"])


if __name__ == "__main__":
    unittest.main()
