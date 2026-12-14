"""Instrucciones y archivos de cada proyecto, otro chat como referencia y mover chats entre proyectos (0.1.68)."""
import base64
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

from app import Handler
from test_chat import FakeProvider
from test_workbench import MemorySocket
from workbench import chat_references, project_knowledge
from workbench.chat import ChatError, ChatService
from workbench.core import Store
from workbench.project_knowledge import KnowledgeError


def b64(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


class Fixture:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "proyecto.sqlite3")
        self.store.seed()
        self.knowledge = self.store.knowledge
        self.provider = FakeProvider()
        self.chat = ChatService(self.store, self.provider)
        self.general = next(p["id"] for p in self.store.projects(include_general=True) if p["kind"] == "general")

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, task, conversation, project=1, **extra):
        return self.chat.send({"id": str(uuid.uuid4()), "conversation_id": conversation, "project_id": project, "task": task,
                               "mode": "General", "provider": "ChatGPT", **extra})


class KnowledgeTests(Fixture, unittest.TestCase):
    def test_instructions_and_small_files_go_whole_in_every_message_but_not_in_the_replayed_history(self):
        self.knowledge.save_instructions(1, "  Responde siempre con ejemplos de DOBBY.  ")
        self.knowledge.upload(1, "Diseño", "pantallas.md", b64("La mesa tiene una barra a la izquierda."))
        self.knowledge.save_note(1, None, "", "Ideas", "Quiero un modo oscuro.")
        chat = str(uuid.uuid4())
        result = self.send("¿Qué sabes del proyecto?", chat)
        prompt = self.provider.calls[-1]["prompt"]
        self.assertIn("# Instrucciones del proyecto", prompt)
        self.assertIn("Responde siempre con ejemplos de DOBBY.", prompt)
        self.assertIn("## Diseño/pantallas.md\nLa mesa tiene una barra a la izquierda.", prompt)
        self.assertIn("## Ideas\nQuiero un modo oscuro.", prompt)
        self.assertIn("Van completos.", prompt)
        self.assertEqual(result["knowledge"]["mode"], "completo")
        self.assertEqual([item["path"] for item in result["knowledge"]["files"]], ["Ideas", "Diseño/pantallas.md"])
        self.send("Sigue", chat)
        replay = json.dumps(self.provider.calls[-1]["history"], ensure_ascii=False)
        self.assertNotIn("La mesa tiene una barra", replay)  # The history never carries the files again.
        self.assertIn("La mesa tiene una barra", self.provider.calls[-1]["prompt"])  # This message does, once.
        saved = self.chat.history(1, chat)["items"][1]
        self.assertTrue(saved["knowledge"]["instructions"])

    def test_a_file_turned_off_or_a_project_without_knowledge_adds_nothing(self):
        item = self.knowledge.upload(1, "", "viejo.txt", b64("Texto que ya no vale."))["item"]
        self.knowledge.update(1, item["id"], enabled=False)
        self.send("Hola", str(uuid.uuid4()))
        self.assertNotIn("Texto que ya no vale", self.provider.calls[-1]["prompt"])
        self.assertNotIn("Archivos del proyecto", self.provider.calls[-1]["prompt"])
        self.assertIsNone(self.store.prepare(2, "Hola, ¿qué tal?")["knowledge"])

    def test_too_much_text_sends_the_parts_closest_to_the_message_and_an_index(self):
        filler = "\n\n".join(f"Párrafo de relleno número {n} sobre temas generales del juego." for n in range(800))
        self.knowledge.upload(1, "Juego", "historia.md", b64(filler))
        self.knowledge.upload(1, "Juego", "combate.md", b64("El combo se reinicia al fallar una nota.\n\n" + filler))
        packet = self.store.prepare(1, "¿Cómo funciona el combo cuando fallas una nota?")
        prompt = packet["prompt"]
        self.assertEqual(packet["knowledge"]["mode"], "partes")
        self.assertIn("Índice de todos los archivos en uso:", prompt)
        self.assertIn("- Juego/combate.md (", prompt)
        self.assertIn("El combo se reinicia al fallar una nota.", prompt)
        files_text = prompt.split("# Archivos del proyecto", 1)[1]
        self.assertLess(len(files_text), project_knowledge.BUDGET + 3000)

    def test_uploading_the_same_name_again_replaces_it_and_folders_are_cleaned(self):
        first = self.knowledge.upload(1, " src \\ juego / ", "main.py", b64("print('uno')"))
        self.assertEqual((first["status"], first["item"]["folder"]), ("added", "src/juego"))
        self.assertEqual(self.knowledge.upload(1, "src/juego", "main.py", b64("print('uno')"))["status"], "unchanged")
        again = self.knowledge.upload(1, "src/juego", "MAIN.py", b64("print('dos')"))
        self.assertEqual((again["status"], again["item"]["id"]), ("replaced", first["item"]["id"]))
        self.assertEqual(self.knowledge.read(1, first["item"]["id"])["text"], "print('dos')")
        for folder in ("a/../b", "a/b/c/d/e", "x" * 61):
            with self.subTest(folder=folder), self.assertRaises(KnowledgeError):
                self.knowledge.upload(1, folder, "n.txt", b64("hola"))

    def test_images_and_sin_proyecto_are_refused_with_a_clear_reason(self):
        with self.assertRaisesRegex(KnowledgeError, "Adjunta la imagen en el mensaje"):
            self.knowledge.upload(1, "", "foto.png", base64.b64encode(PNG).decode())
        with self.assertRaisesRegex(KnowledgeError, "Sin proyecto"):
            self.knowledge.save_instructions(self.general, "Algo")
        self.assertTrue(self.knowledge.state(self.general)["general"])

    def test_folders_can_be_renamed_turned_off_and_deleted_with_what_is_inside(self):
        self.knowledge.upload(1, "Docs", "a.md", b64("A"))
        self.knowledge.upload(1, "Docs/viejos", "b.md", b64("B"))
        self.knowledge.upload(1, "Otros", "c.md", b64("C"))
        self.assertEqual(self.knowledge.rename_folder(1, "Docs", "Guías")["moved"], 2)
        self.assertEqual(self.knowledge.state(1)["folders"], ["Guías", "Guías/viejos", "Otros"])
        with self.assertRaises(KnowledgeError):
            self.knowledge.rename_folder(1, "Guías", "Guías/dentro")
        self.knowledge.set_folder_enabled(1, "Guías", False)
        state = self.knowledge.state(1)
        self.assertEqual(state["totals"]["enabled"], 1)
        self.assertEqual(self.knowledge.delete_folder(1, "Guías")["deleted"], 2)
        self.assertEqual([f["name"] for f in self.knowledge.state(1)["files"]], ["c.md"])

    def test_notes_can_be_edited_and_names_do_not_repeat_in_a_folder(self):
        note = self.knowledge.save_note(1, None, "Notas", "Plan", "Primera versión")["item"]
        self.knowledge.save_note(1, note["id"], "Notas", "Plan", "Segunda versión")
        self.assertEqual(self.knowledge.read(1, note["id"])["text"], "Segunda versión")
        with self.assertRaisesRegex(KnowledgeError, "Ya hay un archivo"):
            self.knowledge.save_note(1, None, "Notas", "plan", "Otra")
        self.knowledge.update(1, note["id"], folder="", name="Plan general")
        self.assertEqual(self.knowledge.state(1)["files"][0]["folder"], "")

    def test_project_name_and_goal_can_change_but_not_sin_proyecto(self):
        self.store.update_project(2, "Rhythm Runner 2", "Un juego de ritmo con jefes.")
        self.assertEqual(self.store.project(2)["name"], "Rhythm Runner 2")
        with self.assertRaises(ValueError):
            self.store.update_project(self.general, "Otro", "Otro")


class ReferenceTests(Fixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.provider_answers = ["Primer párrafo de la respuesta.\n\nSegundo párrafo con el dato clave.\n\n```python\nx = 1\n\ny = 2\n```"]
        original = self.provider.complete

        def complete(*args, **kwargs):
            result = original(*args, **kwargs)
            return {**result, "answer": self.provider_answers.pop(0) if self.provider_answers else result["answer"]}
        self.provider.complete = complete
        self.source = str(uuid.uuid4())
        self.send("¿Cómo guardo la configuración?", self.source, project=2)

    def test_paragraphs_split_on_blank_lines_but_keep_code_blocks_whole(self):
        self.assertEqual(chat_references.paragraphs("Uno\nsigue\n\n\nDos\n\n```\na\n\nb\n```\n\nTres"),
                         ["Uno\nsigue", "Dos", "```\na\n\nb\n```", "Tres"])
        self.assertEqual(chat_references.paragraphs("  \n\n"), [])

    def test_the_picker_shows_each_message_in_paragraphs_from_any_project(self):
        outline = self.chat.reference_outline(self.source)
        self.assertEqual(outline["conversation"]["project_name"], "Rhythm Runner")
        user, answer = outline["messages"]
        self.assertEqual((user["who"], answer["who"]), ("{{owner}}", "ChatGPT"))
        self.assertEqual(len(answer["paragraphs"]), 3)
        self.assertTrue(answer["paragraphs"][2].startswith("```python"))

    def test_chosen_paragraphs_of_another_chat_go_with_the_message_and_show_on_it(self):
        answer = self.chat.reference_outline(self.source)["messages"][1]
        target = str(uuid.uuid4())
        result = self.send("Usa esto para el README", target, project=1,
                           references=[{"conversation_id": self.source, "messages": [{"id": answer["id"], "paragraphs": [1]}]}])
        prompt = self.provider.calls[-1]["prompt"]
        self.assertIn("# Referencias de otros chats de DOBBY", prompt)
        self.assertIn("proyecto «Rhythm Runner»", prompt)
        self.assertIn("Segundo párrafo con el dato clave.", prompt)
        self.assertNotIn("Primer párrafo de la respuesta.", prompt)
        self.assertEqual(result["references"][0]["paragraphs"], 1)
        user = self.chat.history(1, target)["items"][0]
        self.assertEqual(user["references"][0]["title"], "¿Cómo guardo la configuración?")
        # Like an attachment, the reference stays in this chat's continuity for the next question.
        self.send("¿Y en una línea?", target, project=1)
        self.assertIn("Segundo párrafo con el dato clave.", json.dumps(self.provider.calls[-1]["history"], ensure_ascii=False))

    def test_a_whole_chat_can_be_the_reference_and_a_message_can_be_only_a_reference(self):
        result = self.send("", str(uuid.uuid4()), project=1, references=[{"conversation_id": self.source}])
        prompt = self.provider.calls[-1]["prompt"]
        self.assertIn("— todo el chat", prompt)
        self.assertIn("{{owner}}: ¿Cómo guardo la configuración?", prompt)
        self.assertIn("Revisa la referencia de otro chat.", prompt)
        self.assertTrue(result["references"][0]["whole"])

    def test_bad_references_are_refused_before_any_ai_is_asked(self):
        missing = str(uuid.uuid4())
        cases = ([{"conversation_id": "x"}], [{"conversation_id": self.source}] * 6, [{"conversation_id": self.source, "messages": []}],
                 [{"conversation_id": self.source, "messages": [{"id": "nope"}]}], [{"conversation_id": missing}],
                 [{"conversation_id": self.source, "messages": [{"id": str(uuid.uuid4()) + ":user"}]}],
                 [{"conversation_id": self.source, "messages": [{"id": self.chat.reference_outline(self.source)["messages"][0]["id"], "paragraphs": [9]}]}])
        calls = len(self.provider.calls)
        for references in cases:
            with self.subTest(references=references), self.assertRaises(ValueError):
                self.send("Mira esto", str(uuid.uuid4()), references=references)
        self.assertEqual(len(self.provider.calls), calls)

    def test_references_are_recorded_only_when_there_are_some(self):
        self.assertIsNone(chat_references.parse(None))
        self.assertIsNone(chat_references.parse([]))
        parsed = chat_references.parse([{"conversation_id": self.source.upper().lower(),
                                         "messages": [{"id": self.source + ":user", "paragraphs": [2, 0]}, {"id": self.source + ":user"}]}])
        self.assertEqual(parsed, [{"conversation_id": self.source, "messages": [{"id": self.source + ":user"}]}])

    def test_a_long_whole_chat_keeps_its_start_and_its_end(self):
        text, cut = chat_references._fit(["primero " * 20] + [f"mensaje {n} " * 50 for n in range(100)], 3000)
        self.assertTrue(cut)
        self.assertIn("primero", text)
        self.assertIn("mensaje 99", text)
        self.assertIn("mensajes de en medio no caben", text)
        self.assertLessEqual(len(text), 3100)


class MoveTests(Fixture, unittest.TestCase):
    def test_a_chat_moves_with_messages_ratings_and_files_and_keeps_working_there(self):
        chat = str(uuid.uuid4())
        upload = self.chat.attachments.upload({"project_id": self.general, "name": "foto.png", "data_base64": base64.b64encode(PNG).decode()})
        sent = self.send("Mira la foto", chat, project=self.general, attachment_ids=[upload["id"]])
        answer = self.chat.history(self.general, chat)["items"][1]
        self.chat.rate({"project_id": self.general, "message_id": answer["id"], "rating": "up"})
        draft = self.chat.attachments.upload({"project_id": self.general, "name": "nota.txt", "data_base64": b64("borrador")})
        moved = self.chat.move_conversation(chat, 2, [draft["id"]])
        self.assertTrue(moved["moved"])
        self.assertEqual((moved["attachments"], moved["project_name"]), (2, "Rhythm Runner"))
        self.assertEqual(self.chat.conversations(2)[0]["id"], chat)
        self.assertEqual(self.chat.conversations(self.general), [])
        with self.assertRaises(ValueError):
            self.chat.history(self.general, chat)
        user, assistant = self.chat.history(2, chat)["items"]
        self.assertEqual(assistant["rating"]["value"], "up")
        self.assertIn("project_id=2", user["attachments"][0]["content_url"])
        self.assertEqual(self.chat.attachments.image_content(2, upload["id"])[1], "image/png")
        self.assertEqual(self.chat.attachments.selected(2, [draft["id"]])[0]["name"], "nota.txt")
        self.send("¿Y ahora?", chat, project=2)
        self.assertIn("Mira la foto", json.dumps(self.provider.calls[-1]["history"], ensure_ascii=False))
        with self.assertRaises(ValueError):
            self.send("Otro", chat, project=self.general)
        self.assertEqual(sent["conversation_id"], chat)

    def test_moving_to_the_same_project_does_nothing_and_unknown_or_busy_chats_are_refused(self):
        chat = str(uuid.uuid4())
        self.send("Hola", chat)
        self.assertFalse(self.chat.move_conversation(chat, 1)["moved"])
        with self.assertRaises(ChatError):
            self.chat.move_conversation(str(uuid.uuid4()), 2)
        with self.assertRaises(ValueError):
            self.chat.move_conversation(chat, 999)
        with self.store.connection() as db:
            db.execute("UPDATE chat_requests SET status='pending' WHERE conversation_id=?", (chat,))
        with self.assertRaises(ChatError) as caught:
            self.chat.move_conversation(chat, 2)
        self.assertEqual(caught.exception.status, 409)

    def test_a_file_also_used_by_another_chat_stays_where_it_is(self):
        upload = self.chat.attachments.upload({"project_id": 1, "name": "nota.txt", "data_base64": b64("compartida")})
        first, second = str(uuid.uuid4()), str(uuid.uuid4())
        self.send("Lee esto", first, attachment_ids=[upload["id"]])
        self.send("Y esto", second, attachment_ids=[upload["id"]])
        self.assertEqual(self.chat.move_conversation(first, 2)["attachments"], 0)
        self.assertEqual(self.chat.attachments.selected(1, [upload["id"]])[0]["name"], "nota.txt")


class RouteTests(Fixture, unittest.TestCase):
    token = "test-only-token"

    def request(self, method, path, data=None):
        body = b"" if data is None else json.dumps(data).encode()
        headers = {"Host": "127.0.0.1:8765", "Content-Type": "application/json", "Content-Length": str(len(body)), "X-Workbench-Token": self.token}
        raw = f"{method} {path} HTTP/1.0\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
        sock = MemorySocket(raw.encode() + body)
        Handler(sock, ("127.0.0.1", 12345), SimpleNamespace(server_address=("127.0.0.1", 8765)), store=self.store, csrf=self.token, chat=self.chat)
        head, payload = bytes(sock.output).split(b"\r\n\r\n", 1)
        return int(head.split(b" ")[1]), json.loads(payload)

    def test_the_project_page_routes_work_end_to_end(self):
        code, added = self.request("POST", "/api/project/files", {"project_id": 1, "folder": "Docs", "name": "a.md", "data_base64": b64("Hola")})
        self.assertEqual((code, added["status"]), (200, "added"))
        self.assertEqual(self.request("POST", "/api/project/instructions", {"project_id": 1, "text": "Sé breve."})[0], 200)
        code, state = self.request("GET", "/api/project/knowledge?project_id=1")
        self.assertEqual((code, state["instructions"], state["totals"]["files"]), (200, "Sé breve.", 1))
        code, read = self.request("GET", f"/api/project/file?project_id=1&id={added['item']['id']}")
        self.assertEqual(read["text"], "Hola")
        self.assertEqual(self.request("POST", "/api/project/folder", {"project_id": 1, "action": "rename", "folder": "Docs", "new_folder": "Guías"})[1]["moved"], 1)
        code, error = self.request("POST", "/api/project/files", {"project_id": self.general, "name": "a.md", "data_base64": b64("Hola")})
        self.assertEqual((code, error["code"]), (400, "project_knowledge"))
        self.assertEqual(self.request("POST", "/api/projects/update", {"id": 3, "name": "History City", "goal": "Aprender historia jugando."})[0], 200)

    def test_move_and_reference_routes(self):
        chat = str(uuid.uuid4())
        self.send("Hola desde aquí", chat, project=self.general)
        code, outline = self.request("GET", f"/api/chat/reference?conversation_id={chat}")
        self.assertEqual((code, outline["messages"][0]["paragraphs"]), (200, ["Hola desde aquí"]))
        code, moved = self.request("POST", "/api/chat/move", {"conversation_id": chat, "project_id": 3})
        self.assertEqual((code, moved["project_id"], moved["moved"]), (200, 3, True))


if __name__ == "__main__":
    unittest.main()
