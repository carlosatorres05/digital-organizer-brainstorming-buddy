import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from workbench import local_model
from workbench.chat import latest_thought, thought_status
from workbench.local_model import MAX_CHARACTERS, LocalClassifier


class FakeOllama(BaseHTTPRequestHandler):
    calls, reply, status, loaded = [], {"category": "programacion", "difficulty": "exigente"}, 200, True

    def log_message(self, *_):
        pass

    def do_GET(self):
        body = json.dumps({"models": [{"name": "modelo:prueba"}] if FakeOllama.loaded else []}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        FakeOllama.calls.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        if self.path == "/api/generate":
            FakeOllama.loaded = True
        reply = FakeOllama.reply if isinstance(FakeOllama.reply, str) else json.dumps(FakeOllama.reply)
        body = json.dumps({"message": {"role": "assistant", "content": reply}}).encode("utf-8")
        self.send_response(FakeOllama.status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class LocalClassifierTests(unittest.TestCase):
    def setUp(self):
        FakeOllama.calls, FakeOllama.reply, FakeOllama.status, FakeOllama.loaded = [], {"category": "programacion", "difficulty": "exigente"}, 200, True
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.reader = LocalClassifier("modelo:prueba", f"http://127.0.0.1:{self.server.server_address[1]}")

    def test_a_clear_answer_becomes_dobbys_own_terms(self):
        self.assertEqual(self.reader.classify("calcula propinas"), {"mode": "Desarrollo", "weight": "heavy", "model": "modelo:prueba"})

    def test_the_same_reading_says_whether_it_needs_the_internet(self):
        FakeOllama.reply = {"category": "general", "difficulty": "ligera", "web": True}
        self.assertEqual(self.reader.classify("ubicas muse?")["web"], True)
        self.assertIn("web", FakeOllama.calls[0][1]["format"]["required"])

    def test_the_request_is_deterministic_and_limited_to_the_allowed_answers(self):
        self.reader.classify("calcula propinas")
        path, body = FakeOllama.calls[0]
        self.assertEqual(path, "/api/chat")
        self.assertEqual((body["stream"], body["think"], body["options"]["temperature"]), (False, False, 0))
        self.assertEqual(body["format"]["properties"]["category"]["enum"], ["programacion", "estudio", "escritura", "general"])
        self.assertIn("calcula propinas", body["messages"][1]["content"])

    def test_the_same_message_is_read_once(self):
        self.reader.classify("calcula propinas")
        self.reader.classify("  calcula propinas  ")
        self.assertEqual(len(FakeOllama.calls), 1)

    def test_a_long_message_is_cut_before_it_is_read(self):
        self.reader.classify("x" * (MAX_CHARACTERS * 3))
        self.assertLess(len(FakeOllama.calls[0][1]["messages"][1]["content"]), MAX_CHARACTERS + 40)

    def test_a_bad_answer_falls_back_to_the_rules_and_does_not_stop_the_next_one(self):
        for reply in ("no es json", {"category": "otra", "difficulty": "normal"}, {"category": "general"}):
            with self.subTest(reply=reply):
                FakeOllama.reply = reply
                self.assertIsNone(self.reader.classify(str(reply)))
        FakeOllama.reply = {"category": "general", "difficulty": "ligera"}
        self.assertEqual(self.reader.classify("hola otra vez")["mode"], "General")

    def test_a_missing_model_waits_before_trying_again(self):
        FakeOllama.status = 404
        self.assertIsNone(self.reader.classify("uno"))
        self.assertIsNone(self.reader.classify("dos"))
        self.assertEqual(len(FakeOllama.calls), 1)
        self.assertFalse(self.reader.warm())

    def test_when_ollama_is_off_messages_do_not_wait_each_time(self):
        reader = LocalClassifier("modelo:prueba", "http://127.0.0.1:9")
        self.assertIsNone(reader.classify("uno"))
        self.assertGreater(reader._retry_at, 0)
        self.assertIsNone(reader.classify("dos"))

    def test_a_closed_ollama_is_started_once_in_the_background(self):
        calls = []
        with patch.object(local_model, "OLLAMA_URL", "http://127.0.0.1:9"):
            reader = LocalClassifier("modelo:prueba", "http://127.0.0.1:9", starter=lambda url: calls.append(url) or False)
        started = time.monotonic()
        self.assertIsNone(reader.classify("uno"))
        self.assertLess(time.monotonic() - started, 1, "The message never waits for Ollama to start")
        for _ in range(100):
            if reader.started is not None and not reader._loading:
                break
            time.sleep(0.02)
        self.assertEqual((calls, reader.started), (["http://127.0.0.1:9"], False))
        reader._retry_at = 0
        self.assertIsNone(reader.classify("dos"))
        time.sleep(0.1)
        self.assertEqual(len(calls), 1, "If it could not start, DOBBY does not keep trying")

    def test_another_address_never_starts_the_installed_ollama(self):
        self.assertIsNone(LocalClassifier("modelo:prueba", "http://127.0.0.1:9").starter)

    def test_an_unloaded_model_never_makes_a_message_wait(self):
        FakeOllama.loaded = False
        started = time.monotonic()
        self.assertIsNone(self.reader.classify("calcula propinas"))
        self.assertLess(time.monotonic() - started, 1)
        for _ in range(50):
            if FakeOllama.loaded and not self.reader._loading:
                break
            time.sleep(0.02)
        self.assertEqual([path for path, _ in FakeOllama.calls], ["/api/generate"])
        # Loaded with the same context size as the readings, so Ollama does not load it a second time (0.1.55).
        self.assertEqual(FakeOllama.calls[0][1], {"model": "modelo:prueba", "keep_alive": "15m", "options": {"num_ctx": 2048}})
        self.assertEqual(self.reader.classify("calcula propinas")["mode"], "Desarrollo")

    def test_loading_and_reading_ask_for_the_same_size_of_model(self):
        self.reader.classify("calcula propinas")
        self.assertEqual(FakeOllama.calls[0][1]["options"]["num_ctx"], local_model.CONTEXT)
        self.assertEqual(FakeOllama.calls[0][1]["keep_alive"], local_model.KEEP_LOADED)

    def test_warming_twice_loads_once(self):
        FakeOllama.loaded = False
        self.reader._loading = True
        self.assertFalse(self.reader.warm())
        self.reader._loading = False
        self.assertTrue(self.reader.warm())

    def test_the_model_can_be_chosen_without_changing_code(self):
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {"DOBBY_LOCAL_MODEL": "otro:modelo"}):
            self.assertEqual(LocalClassifier().model, "otro:modelo")
        self.assertEqual(local_model.DEFAULT_MODEL, LocalClassifier().model if "DOBBY_LOCAL_MODEL" not in os.environ else local_model.DEFAULT_MODEL)


class ThinkingNoteTests(unittest.TestCase):
    def test_a_bold_title_is_the_note(self):
        self.assertEqual(latest_thought("**Revisando el error**\n\nDetalles largos"), "Revisando el error")
        self.assertEqual(latest_thought("**Uno**\n\ntexto\n\n**Dos**"), "Dos")

    def test_otherwise_it_is_the_newest_line(self):
        self.assertEqual(latest_thought("primera\n\nsegunda"), "segunda")

    def test_it_stays_short_and_empty_text_says_nothing(self):
        self.assertLessEqual(len(latest_thought("x" * 500)), 110)
        self.assertEqual(thought_status("Claude", "  "), "Claude está pensando…")


if __name__ == "__main__":
    unittest.main()


class OllamaWithoutTerminalsTests(unittest.TestCase):
    """0.1.55: the terminals the owner saw were Ollama's helpers (llama-server.exe) started by an Ollama with no console."""

    def test_which_terminals_ollama_opened(self):
        self.assertTrue(local_model.opened_by_ollama("(sin título)", "llama-server.exe", ["ollama.exe"]))
        self.assertTrue(local_model.opened_by_ollama("C:\\Users\\ana\\AppData\\Local\\Programs\\Ollama\\ollama.EXE", "WindowsTerminal.exe", ["svchost.exe"]))
        self.assertTrue(local_model.opened_by_ollama("x", "C:/Programs/Ollama/lib/ollama/llama-server.exe", []))
        self.assertFalse(local_model.opened_by_ollama("Windows Terminal", "WindowsTerminal.exe", ["svchost.exe", "services.exe"]))
        self.assertFalse(local_model.opened_by_ollama("C:\\Windows\\System32\\cmd.exe", "cmd.exe", ["explorer.exe"]))

    def test_an_ollama_left_by_an_older_dobby_is_stray_and_its_tray_apps_is_not(self):
        self.assertEqual(local_model.stray_server({10: ("ollama.EXE", 3), 11: ("llama-server.exe", 10)}), 10)
        self.assertIsNone(local_model.stray_server({10: ("ollama.exe", 3), 3: ("ollama app.exe", 1)}))  # Its tray app is alive.
        self.assertIsNone(local_model.stray_server({10: ("ollama.exe", 3), 3: ("WindowsTerminal.exe", 1)}))  # the owner's own terminal.
        self.assertIsNone(local_model.stray_server({10: ("ollama.exe", 3)}, mine=10))  # The one this DOBBY started, hidden.
        self.assertIsNone(local_model.stray_server({}))

    def test_closing_ollama_closes_its_helpers_but_never_its_tray_app(self):
        opened, closed = [], []
        kernel32 = SimpleNamespace(OpenProcess=lambda access, inherit, pid: opened.append(pid) or pid,
                                   TerminateProcess=lambda handle, code: closed.append(handle) or 1, CloseHandle=lambda handle: 1)
        table = {10: ("ollama.exe", 3), 11: ("llama-server.exe", 10), 12: ("ollama.EXE", 10), 3: ("ollama app.exe", 1), 4: ("python.exe", 1)}
        self.assertEqual(local_model.stop_ollama(table, kernel32), 3)
        self.assertEqual(sorted(closed), [10, 11, 12])

    def test_ollama_is_started_again_hidden_once_per_session(self):
        started, stopped = [], []
        with patch.object(local_model, "OLLAMA_URL", "http://127.0.0.1:9"), patch.object(local_model.time, "sleep", lambda seconds: None):
            reader = LocalClassifier("modelo:prueba", "http://127.0.0.1:9", starter=lambda url: started.append(url) or True)
            with self.assertLogs("dobby.terminales", "INFO") as notes:
                self.assertTrue(reader.repair("abría terminales", processes=lambda: {10: ("ollama.exe", 3)}, stop=lambda table: stopped.append(table) or 2))
                for _ in range(100):
                    if not reader._loading:
                        break
                    time.sleep(0.01)
        self.assertEqual((stopped, started, reader.started), ([{10: ("ollama.exe", 3)}], ["http://127.0.0.1:9"], True))
        self.assertIn("cerró 2 procesos suyos y lo abrió otra vez sin ventana.", notes.output[0])
        self.assertFalse(reader.repair("otra vez"))  # Once per session: if it still opens terminals, the log says so.
        self.assertFalse(LocalClassifier("modelo:prueba", "http://127.0.0.1:9").repair("otra"))  # Not the installed Ollama.

    def test_on_opening_dobby_only_a_stray_ollama_is_started_again(self):
        with patch.object(local_model, "OLLAMA_URL", "http://127.0.0.1:9"):
            reader = LocalClassifier("modelo:prueba", "http://127.0.0.1:9", starter=lambda url: True)
        with patch.object(reader, "repair", return_value=True) as repair:
            self.assertFalse(reader.check_stray(processes=lambda: {10: ("ollama.exe", 3), 3: ("ollama app.exe", 1)}, mine=lambda: None))
            self.assertFalse(reader.check_stray(processes=lambda: {10: ("ollama.exe", 3)}, mine=lambda: 10))
            self.assertTrue(reader.check_stray(processes=lambda: {10: ("ollama.exe", 3)}, mine=lambda: None))
        self.assertEqual(repair.call_count, 1)

    def test_the_server_dobby_starts_is_remembered(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            note = Path(folder) / "DOBBY" / "ollama.pid"
            local_model.remember_server(4242, note)
            self.assertEqual(local_model.remembered_server(note), 4242)
            self.assertIsNone(local_model.remembered_server(Path(folder) / "no.pid"))
