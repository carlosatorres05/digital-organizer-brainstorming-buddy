"""«free mode»: DOBBY is told real facts about itself, and what each turn can and cannot do."""
import json
import tempfile
import unittest
import uuid
from pathlib import Path

import test_chat
from test_chat import FakeProvider
from test_provider_registry import FakeClaude
from workbench import capabilities, self_knowledge
from workbench.chat import ChatService
from workbench.core import Store

ROOT = Path(__file__).resolve().parent.parent


class SelfCardTests(unittest.TestCase):
    def test_the_card_states_the_real_version_an_index_and_limits(self):
        card = self_knowledge.self_card()
        version = json.loads((ROOT / "VERSION.json").read_text(encoding="utf-8-sig"))["version"]
        self.assertIn(f"Versión: {version}.", card)
        self.assertIn(str(ROOT), card)
        # An index of where to read more instead of a list of every file (0.1.34).
        for name in ("app.py", "workbench/", "static/", "AGENTS.md", "docs/manual.md", "CAMBIOS.md"):
            self.assertIn(name, card)
        self.assertNotIn(" KB · ", card)
        self.assertIn("Desarrollo → Claude", card)
        self.assertIn("data/, los respaldos y las carpetas de credenciales están prohibidos siempre", card)
        self.assertIn("Cuando respondes por una conexión sin herramientas: no puedes abrir archivos ni cambiar el código", card)
        self.assertLessEqual(len(card), self_knowledge.MAX_CARD)

    def test_the_short_card_says_who_answers_and_what_this_message_can_and_cannot_do(self):
        can, cannot = capabilities.this_message("ChatGPT", web=True)
        card = self_knowledge.short_card("ChatGPT", "GPT-6.1 Sol", "medium", "Lo eligió Auto.", can=can, cannot=cannot)
        self.assertTrue(card.startswith("# Quién eres\nEres DOBBY"))
        self.assertIn("a través de ChatGPT · GPT-6.1 Sol · esfuerzo medium. Lo eligió Auto.", card)
        self.assertIn("buscar en internet (DOBBY ya lo activó para este mensaje)", card)
        self.assertIn("En este mensaje no puedes: generar imágenes", card)
        self.assertIn("subagentes", card)
        self.assertIn("no lo sabes con seguridad, dilo", card)
        self.assertLessEqual(len(card), self_knowledge.MAX_SHORT)
        for provider in ("Claude", "Gemini"):
            can, cannot = capabilities.this_message(provider)
            self.assertLessEqual(len(self_knowledge.short_card(provider, "Modelo", "high", "Lo eligió {{owner}}.", can=can, cannot=cannot)), self_knowledge.MAX_SHORT)

    def test_private_data_and_file_contents_never_enter_the_card(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
            root = Path(folder)
            (root / "VERSION.json").write_text(json.dumps({"version": "9.9.9", "releases": [{"version": "9.9.9", "date": "2026-01-01", "title": "Prueba", "changes": ["Cambio visible"]}]}), encoding="utf-8")
            (root / "CAMBIOS.md").write_text("# Cambios\n\n## 2026-01-01 10:00 · Prueba\n- Qué cambió: DETALLE-INTERNO\n", encoding="utf-8")
            (root / "app.py").write_text("SECRETO_EN_CODIGO = 1\n", encoding="utf-8")
            for name in ("data", "workbench", "logs"):
                (root / name).mkdir()
            (root / "data" / "workbench.sqlite3").write_text("CHAT-PRIVADO", encoding="utf-8")
            (root / "data" / "notas.md").write_text("MEMORIA-PRIVADA", encoding="utf-8")
            (root / "workbench" / "chat.py").write_text("TOKEN = 'x'\n", encoding="utf-8")
            (root / "workbench" / "clave.env").write_text("CLAVE=1\n", encoding="utf-8")
            card = self_knowledge.self_card(root=root)
        self.assertIn("Versión: 9.9.9.", card)
        self.assertIn("9.9.9 (2026-01-01) · Prueba: Cambio visible", card)
        self.assertIn("- 2026-01-01 10:00 · Prueba", card)
        for hidden in ("SECRETO_EN_CODIGO", "TOKEN", "CHAT-PRIVADO", "MEMORIA-PRIVADA", "DETALLE-INTERNO", "notas.md", "clave.env"):
            self.assertNotIn(hidden, card)

    def test_missing_files_leave_facts_out_instead_of_inventing_them(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
            card = self_knowledge.self_card(root=folder)
        self.assertIn("Versión: no disponible.", card)
        self.assertNotIn("## Tus últimas versiones", card)
        self.assertIn("## Qué puedes hacer", card)

    def test_connections_show_only_what_each_one_reports(self):
        card = self_knowledge.self_card([
            {"provider": "ChatGPT", "available": True, "models": [{"id": "a", "name": "GPT A", "input_modalities": ["text", "image"]}, {"id": "h", "name": "Oculto", "hidden": True}]},
            {"provider": "Claude", "available": True, "models": [{"id": "f", "name": "Fable", "needs_credits": True, "input_modalities": ["text"]}]},
            {"provider": "Gemini", "available": False, "models": [], "message": "correo@privado.test sin sesión"}], projects=["DOBBY", "Rhythm Runner"], notes=3)
        self.assertIn("- ChatGPT: disponible. Modelos: GPT A. Acepta imágenes.", card)
        self.assertIn("- Claude: disponible. Modelos: Fable (requiere créditos). Solo texto.", card)
        self.assertIn("- Gemini: no disponible ahora.", card)
        self.assertIn("Proyectos de {{owner}}: DOBBY, Rhythm Runner.", card)
        self.assertIn("Notas de memoria aprobadas: 3.", card)
        self.assertNotIn("Oculto", card)
        self.assertNotIn("correo@privado.test", card)

    def test_only_the_two_known_modes_are_accepted(self):
        self.assertEqual([self_knowledge.persona(value) for value in (None, "normal", "elfo")], ["normal", "normal", "elfo"])
        for value in ("sauco", "", 1, ["elfo"]):
            with self.assertRaises(ValueError):
                self_knowledge.persona(value)


class ElfInChatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "elf.sqlite3")
        self.store.seed()
        self.gpt, self.claude = FakeProvider(), FakeClaude()
        self.provider = self.gpt
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt, "Claude": self.claude})
        self.conversation = str(uuid.uuid4())

    def tearDown(self):
        self.tmp.cleanup()

    def spec(self, task="¿Qué versión eres y qué puedes hacer?", **changes):
        return {"project_id": 1, "conversation_id": self.conversation, "id": str(uuid.uuid4()), "task": task, "provider": "Automático", **changes}

    def test_the_card_and_the_ai_speaking_go_before_the_task_only_in_elf_mode(self):
        result = self.chat.send(self.spec(persona="elfo"))
        prompt = self.gpt.calls[0]["prompt"]
        self.assertTrue(prompt.startswith("# Quién eres (modo {{free_mode}})"))
        # ChatGPT has no tools in «free mode» yet, and the turn says so.
        self.assertIn("Respondes por ChatGPT, que no tiene herramientas propias; en {{free_mode}} DOBBY es tus manos (modo Autónomo)", prompt)
        self.assertIn("Este turno lo respondes a través de ChatGPT · GPT-6.1 Sol · esfuerzo low. Lo eligió Auto.", prompt)
        self.assertLess(prompt.index("## Quién responde este mensaje"), prompt.index("# Tarea"))
        self.assertIn("- Claude: disponible. Modelos: Claude de prueba.", prompt)
        self.assertEqual(result["persona"], "elfo")
        self.assertEqual(self.chat.history(1, self.conversation)["items"][1]["persona"], "elfo")
        # The next ordinary message carries only the short card, and no copy of any card in the history.
        normal = self.chat.send(self.spec("Dame una idea para el nombre de un proyecto."))
        call = self.gpt.calls[1]
        self.assertNotIn("modo {{free_mode}}", call["prompt"])
        self.assertTrue(call["prompt"].startswith("# Quién eres\nEres DOBBY"))
        self.assertIn("abrir archivos, ver carpetas, ejecutar comandos o cambiar el código (eso es {{free_mode}})", call["prompt"])
        self.assertNotIn("Quién eres", json.dumps(call["history"], ensure_ascii=False))
        self.assertIsNone(normal["persona"])

    def test_a_connection_chosen_by_hand_is_named_as_such(self):
        self.chat.send(self.spec(persona="elfo", provider="Claude"))
        self.assertIn("Este turno lo respondes a través de Claude · Claude de prueba · esfuerzo default. Lo eligió {{owner}}.", self.claude.calls[0]["prompt"])

    def test_normal_mode_keeps_the_identity_of_earlier_requests(self):
        request = self.spec()
        first = self.chat.send(request)
        self.assertEqual(self.chat.send({**request, "persona": "normal"})["answer"], first["answer"])
        self.assertEqual(len(self.gpt.calls), 1)
        with self.assertRaises(ValueError):
            self.chat.send({**request, "persona": "elfo"})  # The same id cannot become another request.
        with self.assertRaises(ValueError):
            self.chat.send(self.spec(persona="otro"))

    def test_the_card_can_be_read_without_sending_anything(self):
        status, body = test_chat.ChatTests.request(self, "GET", "/api/self?project_id=1")
        self.assertEqual(status, 200)
        self.assertEqual((body["name"], body["stage"]), ("{{free_mode}}", 2))
        self.assertTrue(body["card"].startswith("# Quién eres"))
        self.assertIn("Notas de memoria aprobadas: 0.", body["card"])
        self.assertEqual((self.gpt.calls, self.claude.calls), ([], []))


if __name__ == "__main__":
    unittest.main()
