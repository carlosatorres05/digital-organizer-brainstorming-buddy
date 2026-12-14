"""Tareas que fallan (0.1.52): qué falló, qué causa técnica queda en logs/tareas.log y con qué identificador."""
import io
import json
import logging
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import Handler

from test_chat import FakeProvider
from test_provider_registry import AutoFixture
from test_web_need import SearchingGPT, WebClassifier
from workbench import chat as chat_module
from workbench.chat import ChatError, ChatService, failure_kind, start_task_log, technical_cause
from workbench.core import Store


class Captured(logging.Handler):
    """Reads what the task log would write, without a file."""
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def raised(error, cause=None):
    """An error with its real traceback (and the one behind it), as the connections raise them."""
    try:
        try:
            if cause is not None:
                raise cause
            raise error
        except Exception as inner:
            if inner is error:
                raise
            raise error from None
    except Exception as outer:
        return outer


class KindTests(unittest.TestCase):
    def test_each_failure_gets_one_of_the_kinds_the_interface_knows(self):
        cases = [
            (ChatError("Codex no respondió a tiempo. Revisa la conexión y los límites de tu cuenta.", 504), "timeout"),
            (raised(ChatError("Codex terminó sin respuesta."), subprocess.TimeoutExpired(["codex"], 30)), "timeout"),
            (ChatError("Se cerró la conexión con Claude Code. No se ha repetido la consulta."), "connection"),
            (ChatError("No se pudo iniciar el programa oficial de Claude Code.", 503), "connection"),
            (raised(ChatError("Codex falló."), BrokenPipeError(32, "Broken pipe")), "connection"),
            (ChatError("Claude intentó usar una herramienta distinta de la búsqueda web. La conexión se ha cerrado."), "tool"),
            (ChatError("{{owner}} detuvo esta respuesta de {{free_mode}}."), "cancelled"),
            (ChatError("Llegaste al límite de Gemini en tu plan. No se ha repetido la consulta.", 429), "provider"),
            (ChatError("No hay una conexión autenticada de Claude disponible. Actualiza la conexión antes de enviar.", 503), "provider"),
            (KeyError("model"), "provider"),
        ]
        for error, kind in cases:
            with self.subTest(error=str(error)):
                self.assertEqual(failure_kind(error), kind)
        self.assertEqual(failure_kind(ChatError("Codex no completó la respuesta."), stopped=True), "cancelled")

    def test_the_technical_cause_names_the_hidden_error_and_where_it_was_raised_but_not_a_command_line(self):
        error = raised(ChatError("Codex no respondió a tiempo.", 504), subprocess.TimeoutExpired(["codex", "--prompt", "texto privado"], 45))
        cause = technical_cause(error)
        self.assertIn("ChatError [504]: Codex no respondió a tiempo.", cause)
        self.assertIn("← TimeoutExpired: tras 45 s", cause)
        self.assertIn("test_task_failures.py:", cause)
        self.assertNotIn("texto privado", cause)


class LoggedFailureTests(unittest.TestCase):
    """The fixtures of test_chat.py; every test reads the task log through a handler."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "chat.sqlite3")
        self.store.seed()
        self.provider = FakeProvider()
        self.chat = ChatService(self.store, self.provider)
        self.log = Captured()
        chat_module.TASK_LOG.addHandler(self.log)
        chat_module.TASK_LOG.setLevel(logging.INFO)
        self.addCleanup(chat_module.TASK_LOG.removeHandler, self.log)

    def spec(self, **overrides):
        return {"id": str(uuid.uuid4()), "conversation_id": str(uuid.uuid4()), "project_id": 1,
                "task": "Escribe una función en Python para sumar valores.", "mode": "Automático", "provider": "Automático", **overrides}

    def test_a_failed_provider_returns_its_kind_and_task_id_and_logs_the_technical_cause(self):
        self.provider.failure = raised(ChatError("Codex no respondió a tiempo. Revisa la conexión y los límites de tu cuenta.", 504),
                                       subprocess.TimeoutExpired(["codex"], 120))
        spec = self.spec(task="Un texto que no debe aparecer en el registro")
        with self.assertRaises(ChatError) as caught:
            self.chat.send(spec)
        self.assertEqual(caught.exception.status, 504)
        self.assertEqual(caught.exception.payload, {"kind": "timeout", "provider": "ChatGPT", "task_id": spec["id"]})
        [line] = self.log.lines
        self.assertTrue(line.startswith(f"tarea={spec['id']} proveedor=ChatGPT tipo=timeout causa=ChatError [504]"), line)
        self.assertIn("TimeoutExpired: tras 120 s", line)
        self.assertNotIn("no debe aparecer", line)

    def test_an_unexpected_error_keeps_a_general_public_message_but_its_real_cause_is_logged(self):
        self.provider.failure = KeyError("model")
        spec = self.spec()
        with self.assertRaises(ChatError) as caught:
            self.chat.send(spec)
        self.assertEqual(str(caught.exception), "No se pudo completar el mensaje. No se ha repetido automáticamente.")
        self.assertEqual(caught.exception.payload["kind"], "provider")
        self.assertIn("KeyError: 'model'", self.log.lines[0])
        # The same id again returns the saved failure with its kind, and is not logged twice.
        with self.assertRaises(ChatError) as again:
            self.chat.send(spec)
        self.assertEqual((again.exception.payload["kind"], again.exception.payload["task_id"]), ("provider", spec["id"]))
        self.assertEqual(len(self.log.lines), 1)

    def test_a_stopped_task_is_cancelled_whatever_error_the_provider_gives(self):
        spec = self.spec()
        def stopped(*args, **kwargs):
            self.chat.elf.approvals.stop(spec["id"])
            raise ChatError("Codex no completó la respuesta. Revisa la conexión y los límites de tu cuenta.")
        self.provider.complete = stopped
        with self.assertRaises(ChatError) as caught:
            self.chat.send(spec)
        self.assertEqual(caught.exception.payload["kind"], "cancelled")
        self.assertIn("tipo=cancelled", self.log.lines[0])

    def test_a_failure_before_asking_the_ai_is_also_tagged_and_logged(self):
        self.provider.config = lambda: {"available": False, "provider": "ChatGPT", "auth_type": "chatgpt", "message": "Sin sesión", "models": []}
        spec = self.spec(provider="ChatGPT")
        with self.assertRaises(ChatError) as caught:
            self.chat.send(spec)
        self.assertEqual(caught.exception.payload["code"], "chat_unavailable")
        self.assertEqual((caught.exception.payload["kind"], caught.exception.payload["provider"]), ("provider", "ChatGPT"))
        self.assertIn("antes de enviar a la IA", self.log.lines[0])
        # The same in the check before sending (plan), which the page calls first.
        with self.assertRaises(ChatError) as planned:
            self.chat.plan(self.spec(provider="ChatGPT"))
        self.assertEqual(planned.exception.payload["kind"], "provider")
        self.assertEqual(len(self.log.lines), 2)

    def test_the_quota_question_is_not_a_failure(self):
        self.provider.quota_info["limits"]["buckets"][0]["primary"].update(used_percent=95, remaining_percent=5)
        with self.assertRaises(ChatError) as caught:
            self.chat.send(self.spec())
        self.assertEqual(caught.exception.payload["code"], "quota_confirmation_required")
        self.assertNotIn("kind", caught.exception.payload)
        self.assertEqual(self.log.lines, [])

    def test_the_log_file_is_written_once_in_its_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            before = list(chat_module.TASK_LOG.handlers)
            try:
                start_task_log(Path(folder) / "logs")
                start_task_log(Path(folder) / "logs")
                added = [item for item in chat_module.TASK_LOG.handlers if item not in before]
                self.assertEqual(len(added), 1)
                self.provider.failure = ChatError("Se perdió la conexión con el proceso local de Codex.")
                spec = self.spec()
                with self.assertRaises(ChatError):
                    self.chat.send(spec)
                added[0].flush()
                text = (Path(folder) / "logs" / "tareas.log").read_text(encoding="utf-8")
                self.assertIn(f"tarea={spec['id']} proveedor=ChatGPT tipo=connection", text)
            finally:
                for item in [item for item in chat_module.TASK_LOG.handlers if item not in before]:
                    chat_module.TASK_LOG.removeHandler(item)
                    item.close()


class PageTests(unittest.TestCase):
    """The page loads the mascot before app.js, and app.py serves its files and the failure kinds."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "page.sqlite3")
        self.store.seed()
        self.provider = FakeProvider()
        self.chat = ChatService(self.store, self.provider)

    def request(self, method, path, data=None):
        body = json.dumps(data).encode() if data is not None else b""
        raw = (f"{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\nContent-Type: application/json\r\n"
               f"Content-Length: {len(body)}\r\nX-Workbench-Token: test-token\r\n\r\n").encode() + body
        output = bytearray()
        sock = SimpleNamespace(makefile=lambda *_: io.BytesIO(raw), sendall=output.extend)
        Handler(sock, ("127.0.0.1", 1234), SimpleNamespace(server_address=("127.0.0.1", 8765)), store=self.store, csrf="test-token", chat=self.chat)
        head, response = bytes(output).split(b"\r\n\r\n", 1)
        return int(head.split(b" ")[1]), head, response

    @unittest.skip("La versión pública no trae la mascota.")
    def test_the_logo_and_the_mascot_are_served_and_load_before_app_js(self):
        code, head, script = self.request("GET", "/dobby-mascota.js")
        self.assertEqual(code, 200)
        self.assertIn(b"Content-Type: text/javascript", head)
        self.assertIn(b"customElements.define('dobby-mascota'", script)
        for name in ("/dobby-sprites.png", "/dobby-espera.png", "/dobby-logo.png"):
            code, _, image = self.request("GET", name)
            self.assertEqual((code, image[:4]), (200, b"\x89PNG"), name)
        _, _, page = self.request("GET", "/")
        self.assertLess(page.index(b'src="/dobby-mascota.js"'), page.index(b'src="/app.js"'))
        self.assertIn(b'<dobby-mascota id="mascot" state="appearing">', page)
        self.assertIn(b'class="brand-logo" src="/dobby-logo.png"', page)

    @unittest.skip("La versión pública no trae la mascota.")
    def test_a_new_mascot_component_asks_to_reload_the_page(self):
        from app import ROOT
        from workbench.version import snapshot
        component = ROOT / "static" / "dobby-mascota.js"
        changed = snapshot(ROOT, {component: component.read_bytes() + b"\n// otro"})
        self.assertNotEqual(changed["ui_build"], snapshot(ROOT)["ui_build"])
        self.assertEqual(changed["backend_build"], snapshot(ROOT)["backend_build"])

    def test_without_the_mascot_files_the_answer_is_404_not_an_error(self):
        with tempfile.TemporaryDirectory() as empty, patch("app.ROOT", Path(empty)):
            for name in ("/dobby-mascota.js", "/dobby-sprites.png", "/dobby-espera.png", "/dobby-logo.png"):
                self.assertEqual(self.request("GET", name)[0], 404, name)

    def test_a_failed_chat_tells_the_page_its_kind_connection_and_task(self):
        self.provider.failure = ChatError("Se perdió la conexión con el proceso local de Codex.")
        spec = {"id": str(uuid.uuid4()), "conversation_id": str(uuid.uuid4()), "project_id": 1, "task": "Hola", "provider": "ChatGPT"}
        code, _, body = self.request("POST", "/api/chat", spec)
        result = json.loads(body)
        self.assertEqual(code, 503)
        self.assertEqual((result["kind"], result["provider"], result["task_id"]), ("connection", "ChatGPT", spec["id"]))


class TwoAIsTests(AutoFixture, unittest.TestCase):
    """A divided message: ChatGPT searches and Claude programs. The search failing leaves Claude working."""

    def setUp(self):
        super().setUp()
        self.gpt = SearchingGPT()
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt, "Claude": self.claude}, classifier=WebClassifier(True))
        self.log = Captured()
        chat_module.TASK_LOG.addHandler(self.log)
        chat_module.TASK_LOG.setLevel(logging.INFO)
        self.addCleanup(chat_module.TASK_LOG.removeHandler, self.log)

    def test_the_search_fails_the_other_ai_continues_and_the_failure_is_logged_with_the_task(self):
        self.chat.classifier.mode = "Desarrollo"
        def broken(*args, **kwargs):
            raise ChatError("Codex no respondió a tiempo. Revisa la conexión y los límites de tu cuenta.", 504)
        self.gpt.complete = broken
        spec = self.spec("haz un script que publique en Instagram con su API actual")
        result = self.chat.send(spec)
        self.assertEqual(result["provider"], "Claude")
        self.assertTrue(result["answer"])
        self.assertIn("falló", result["web"]["missing"])
        [line] = self.log.lines
        self.assertTrue(line.startswith(f"tarea={spec['id']} proveedor=ChatGPT tipo=timeout"), line)
        self.assertIn("la tarea sigue con Claude", line)


if __name__ == "__main__":
    unittest.main()
