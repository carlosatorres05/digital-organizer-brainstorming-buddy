"""Modo Autónomo: an AI without tools asks for each step and DOBBY does it under free mode's rules."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from workbench import elf_hands, self_knowledge
from workbench.chat import ChatService
from workbench.core import Store
from test_chat import FakeProvider


def step(tool, **arguments):
    return "```dobby-archivo\n" + json.dumps({"herramienta": tool, "argumentos": arguments}, ensure_ascii=False) + "\n```"


class Scripted(FakeProvider):
    """A connection without tools that answers each round with the next scripted text."""
    def __init__(self, answers):
        super().__init__()
        self.answers = list(answers)
        self.usage = {"inputTokens": 100, "outputTokens": 10, "totalTokens": 110}

    def complete(self, *args, **kwargs):
        result = super().complete(*args, **kwargs)
        text = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return {**result, "answer": text, "thought": f"Pensando ronda {len(self.calls)}."}


class RequestTests(unittest.TestCase):
    def test_steps_aliases_and_a_windows_path_without_touching_the_edit(self):
        text = ('Primero leo.\n' + step("leer", path="C:/dobby/app.py") +
                '\n```dobby-archivo\n{"herramienta": "editar", "argumentos": {"path": "C:\\Users\\ana\\x.py", "old": "a", "new": "b\\nc"}}\n```')
        clean, calls, problems = elf_hands.requests(text)
        self.assertEqual(clean, "Primero leo.")
        self.assertEqual([call["tool"] for call in calls], ["dobby_read_file", "dobby_edit_file"])
        self.assertEqual(calls[1]["arguments"], {"path": "C:/Users/ana/x.py", "old": "a", "new": "b\nc"})
        self.assertEqual(problems, [])

    def test_what_dobby_cannot_read_is_reported_not_run(self):
        _, calls, problems = elf_hands.requests(step("borrar", path="C:/x") + "\n```dobby-archivo\nno es json\n```")
        self.assertEqual(calls, [])
        self.assertEqual(len(problems), 2)


class AutonomousTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.base = Path(self.tmp.name).resolve()
        (self.base / "data").mkdir()
        self.store = Store(self.base / "data" / "manos.sqlite3")
        self.store.seed()
        self.target = self.base / "saludo.py"
        self.target.write_text("print('hola')\n", encoding="utf-8")
        self.conversation = str(uuid.uuid4())

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, answers, accepted=True, task="Cambia el saludo de saludo.py a adiós."):
        self.provider = Scripted(answers)
        self.chat = ChatService(self.store, providers={"ChatGPT": self.provider})
        request = {"project_id": 1, "conversation_id": self.conversation, "id": str(uuid.uuid4()), "task": task,
                   "provider": "Automático", "persona": "elfo"}
        if accepted:
            request["elf_access"] = self.chat.elf_activate({"project_id": 1, "conversation_id": self.conversation, "policy": "local-v1"})["proof"]
        return request, self.chat.send(request)

    def test_dobby_reads_edits_and_reports_back_until_the_ai_answers(self):
        request, result = self.send([
            "Voy a leer el archivo.\n" + step("leer", path=str(self.target)),
            step("editar", path=str(self.target), old="hola", new="adiós"),
            "Listo: cambié el saludo a adiós."])
        self.assertEqual(self.target.read_text(encoding="utf-8"), "print('adiós')\n")
        self.assertEqual(len(self.provider.calls), 3)
        self.assertIn("## Manos de DOBBY (modo Autónomo)", self.provider.calls[0]["prompt"])
        self.assertIn("print('hola')", self.provider.calls[1]["prompt"])  # The file DOBBY read goes back to the AI.
        self.assertIn("Archivo guardado", self.provider.calls[2]["prompt"])
        self.assertEqual(result["answer"], "Listo: cambié el saludo a adiós.")
        self.assertEqual([(item["kind"], item["outcome"], item["ok"]) for item in result["actions"]], [("read", "allowed", True), ("write", "allowed", True)])
        self.assertTrue(result["undo"]["available"])
        self.assertEqual(result["usage"]["totalTokens"], 330)  # Every round is counted.
        self.assertIn("— Ronda 3 —", result["thought"])
        self.chat.elf_undo({"request_id": request["id"]})
        self.assertEqual(self.target.read_text(encoding="utf-8"), "print('hola')\n")

    def test_later_rounds_send_less(self):
        # Two earlier exchanges in this chat, then a job of two rounds.
        provider = Scripted(["Hola.", "Claro.", step("leer", path=str(self.target)), "Listo."])
        chat = ChatService(self.store, providers={"ChatGPT": provider})
        for task in ("hola dobby", "¿qué puedes hacer?", "Lee saludo.py y dime qué imprime."):
            chat.send({"project_id": 1, "conversation_id": self.conversation, "id": str(uuid.uuid4()), "task": task,
                       "provider": "Automático", "persona": "elfo"})
        first, second = provider.calls[2], provider.calls[3]
        self.assertIn("## Dónde está cada cosa", first["prompt"])
        self.assertNotIn("## Dónde está cada cosa", second["prompt"])
        self.assertIn("# Sigues siendo DOBBY en {{free_mode}} (modo Autónomo)", second["prompt"])
        self.assertIn("Lee saludo.py y dime qué imprime.", second["prompt"])  # The task is still there.
        self.assertEqual((len(first["history"]), len(second["history"])), (4, 2))

    def test_protected_places_are_refused_and_the_ai_is_told(self):
        protected = str(self_knowledge.ROOT / "data" / "workbench.sqlite3")
        _, result = self.send([step("leer", path=protected), "No pude leerlo: está protegido."])
        self.assertIn("No se hizo", self.provider.calls[1]["prompt"])
        self.assertIn("DOBBY no permite tocar data/", self.provider.calls[1]["prompt"])
        self.assertEqual(result["answer"], "No pude leerlo: está protegido.")
        self.assertIsNone(result["actions"])  # Refused before anything was opened, as with ChatGPT.

    def test_rounds_are_limited_and_actions_written_on_the_way_are_kept(self):
        action = '```dobby-accion\n{"accion": "pendiente_linkedin", "titulo": "Certificado", "resumen": "{{owner}} obtuvo un certificado Green Belt."}\n```'
        _, result = self.send([step("listar", path=str(self.base)) + "\n" + action, step("listar", path=str(self.base))])
        self.assertEqual(len(self.provider.calls), elf_hands.MAX_ROUNDS)
        self.assertIn(f"al llegar a {elf_hands.MAX_ROUNDS} rondas", result["answer"])
        self.assertNotIn("dobby-archivo", result["answer"])
        self.assertEqual(result["dobby_actions"][0]["title"], "Certificado")
        # Older results are shortened, so each new query does not keep growing without end.
        self.assertLess(len(self.provider.calls[-1]["prompt"]), len(self.provider.calls[0]["prompt"]) + 12000)

    def test_without_the_acceptance_a_change_waits_for_carlos(self):
        import threading
        decided = threading.Event()

        def carlos():
            while not decided.is_set():
                try:
                    pending = list(self.chat._progress)
                except RuntimeError:  # The service changed the list while it was read.
                    continue
                for request_id in pending:
                    view = (self.chat.progress(request_id).get("elf") or {}).get("permission")
                    if view:
                        self.chat.elf_decision({"request_id": request_id, "permission_id": view["id"], "choice": "deny"})
                        decided.set()
                decided.wait(0.01)
        provider = Scripted([step("editar", path=str(self.target), old="hola", new="adiós"), "No me dejaste cambiarlo."])
        self.chat = ChatService(self.store, providers={"ChatGPT": provider})
        self.chat.elf.approvals.seconds = 3
        thread = threading.Thread(target=carlos, daemon=True)
        thread.start()
        result = self.chat.send({"project_id": 1, "conversation_id": self.conversation, "id": str(uuid.uuid4()),
                                 "task": "Cambia el saludo.", "provider": "Automático", "persona": "elfo"})
        decided.set(); thread.join(2)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "print('hola')\n")
        self.assertEqual(result["actions"][0]["outcome"], "declined")


if __name__ == "__main__":
    unittest.main()
