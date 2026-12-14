import io
import json
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

from app import Handler
from workbench.core import Store
from workbench.memory import MemoryRequestError, MemoryService, memory_suggestion


class MemoryIntentTests(unittest.TestCase):
    def test_explicit_affirmative_memory_requests_return_reviewable_original_text(self):
        cases = [("Recuerda que prefiero respuestas breves.", "prefiero respuestas breves."),
                 ("Recuerda esto: prefiero Python.", "prefiero Python."),
                 ("Guarda esto en memoria: estudio inteligencia artificial.", "estudio inteligencia artificial."),
                 ("Quiero que recuerdes que vivo en Hull.", "vivo en Hull."),
                 ("Por favor, memoriza que me gusta estudiar con ejemplos.", "me gusta estudiar con ejemplos."),
                 ("No olvides que prefiero español.", "prefiero español."),
                 ("Remember that I prefer concise replies.", "I prefer concise replies."),
                 ('Recuerda esto: "Prefiero español"', '"Prefiero español"')]
        for task, body in cases:
            with self.subTest(task=task):
                result = memory_suggestion(1, task)
                self.assertTrue(result["suggested"])
                self.assertTrue(result["local_only"])
                self.assertEqual(result["source"], "explicit_request")
                self.assertEqual(result["body"], body)
                self.assertTrue(result["title"])

    def test_negations_recall_questions_reminders_quotes_and_code_are_not_memory_requests(self):
        cases = ["No recuerdes que me gusta el café.", "No quiero que guardes esto en memoria: algo.",
                 "Por favor, no guardes esto en memoria.", "No quiero guardar esto en memoria.",
                 "¿Recuerdas que prefiero español?", "Recuerdas mi preferencia?", "Recuérdame mañana llamar a mi madre.",
                 'Traduce "Recuerda que prefiero español".', "«Guarda esto en memoria: algo»", "`recuerda esto`",
                 "```python\nrecuerda = 'algo'\n```", "~~~\nRecuerda esto: algo\n~~~", "> Recuerda que prefiero español.",
                 "recuerda = 1", "Haz una memoria sobre la historia de Hull.", "Escribe un correo breve."]
        for task in cases:
            with self.subTest(task=task):
                result = memory_suggestion(1, task)
                self.assertFalse(result["suggested"])
                self.assertFalse(result["local_only"])
                self.assertEqual(result["body"], "")

    def test_mixed_requests_extract_only_the_memory_part_and_keep_other_work_explicit(self):
        for task, body in (("Recuerda que prefiero Python y dime un ejemplo.", "prefiero Python"),
                           ("Recuerda que vivo en Hull. ¿Qué puedo visitar?", "vivo en Hull"),
                           ("Recuerda que prefiero Python. Como hago un bucle?", "prefiero Python"),
                           ("Explícame una función. Además, recuerda que prefiero español.", "prefiero español."),
                           ("Remember that I prefer short answers and explain this function.", "I prefer short answers")):
            with self.subTest(task=task):
                result = memory_suggestion(1, task)
                self.assertTrue(result["suggested"])
                self.assertFalse(result["local_only"])
                self.assertEqual(result["body"], body)

    def test_bare_remember_does_not_infer_content_or_copy_reference_material(self):
        result = memory_suggestion(1, "Recuerda esto")
        self.assertTrue(result["suggested"])
        self.assertTrue(result["local_only"])
        self.assertEqual(result["body"], "")


class MemoryServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "memory.sqlite3")
        self.store.seed()
        self.memory = MemoryService(self.store)
        self.chat_access = 0

    def tearDown(self):
        self.tmp.cleanup()

    def count_notes(self):
        with self.store.connection() as db:
            return db.execute("SELECT COUNT(*) FROM notes").fetchone()[0]

    def spec(self, **changes):
        data = {"id": str(uuid.uuid4()), "project_id": 1, "scope": "project", "title": "Preferencia de respuestas", "body": "Prefiero respuestas breves."}
        data.update(changes)
        return data

    def request(self, path, data, token=True):
        body = json.dumps(data).encode()
        header = f"POST {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n"
        if token:
            header += "X-Workbench-Token: test-token\r\n"
        class Socket:
            def __init__(self):
                self.output = bytearray()
            def makefile(self, *_):
                return io.BytesIO(header.encode() + b"\r\n" + body)
            def sendall(self, value):
                self.output.extend(value)
        owner = self
        class NoChatAccess:
            def __getattr__(self, name):
                owner.chat_access += 1
                raise AssertionError("Memory must not access chat, quota or provider configuration")
        sock = Socket()
        Handler(sock, ("127.0.0.1", 1234), SimpleNamespace(server_address=("127.0.0.1", 8765)),
                store=self.store, csrf="test-token", chat=NoChatAccess())
        headers, response = bytes(sock.output).split(b"\r\n\r\n", 1)
        return int(headers.split(b" ")[1]), json.loads(response)

    def test_suggestions_do_not_write_notes_or_create_save_ledger_and_ignore_details(self):
        initial = self.count_notes()
        ordinary = self.memory.suggest({"project_id": 1, "task": "Revisa este texto.", "details": "Recuerda que PRIVATE_REFERENCE."})
        self.assertFalse(ordinary["suggested"])
        explicit = self.memory.suggest({"project_id": 1, "task": "Recuerda esto", "details": "PRIVATE_REFERENCE"})
        self.assertEqual(explicit["body"], "")
        self.assertNotIn("PRIVATE_REFERENCE", json.dumps(explicit))
        self.assertEqual(self.count_notes(), initial)
        with self.store.connection() as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='memory_save_requests'").fetchone())

    def test_explicit_project_and_global_save_remain_manual_when_manual_mode_is_chosen(self):
        project = self.memory.save(self.spec())
        self.assertEqual(project["project_id"], 1)
        self.assertTrue(project["approved"])
        self.assertNotIn(project["id"], [note["id"] for note in self.store.notes(2)])
        global_note = self.memory.save(self.spec(scope="global", body="Prefiero estudiar con ejemplos."))
        self.assertIsNone(global_note["project_id"])
        self.assertIn(global_note["id"], [note["id"] for note in self.store.notes(2)])
        packet = self.store.prepare(1, "Explícame una función.", memory_mode="manual")
        self.assertNotIn("Prefiero estudiar con ejemplos.", packet["prompt"])
        self.assertIn("Prefiero estudiar con ejemplos.", self.store.prepare(1, "Explícame una función.", note_ids=[global_note["id"]])["prompt"])

    def test_saved_memory_retries_are_idempotent_across_reopen_and_changed_payload_conflicts(self):
        initial = self.count_notes()
        spec = self.spec()
        first = self.memory.save(spec)
        self.assertEqual(MemoryService(Store(self.store.path)).save(spec), first)
        self.assertEqual(self.count_notes(), initial + 1)
        for change in ({"body": "Otro contenido."}, {"body": spec["body"] + " "}, {"title": "Otro título"}, {"scope": "global"}, {"project_id": 2}):
            with self.subTest(change=change), self.assertRaises(MemoryRequestError) as caught:
                self.memory.save({**spec, **change})
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, "memory_request_conflict")
        self.assertEqual(self.count_notes(), initial + 1)

    def test_concurrent_retries_create_one_note_and_deleting_it_does_not_resurrect_it(self):
        initial = self.count_notes()
        spec = self.spec()
        barrier = threading.Barrier(2)
        results, errors = [], []
        def save():
            try:
                barrier.wait(3)
                results.append(self.memory.save(spec))
            except Exception as error:
                errors.append(error)
        workers = [threading.Thread(target=save) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(5)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.count_notes(), initial + 1)
        self.store.delete_note(results[0]["id"])
        self.assertEqual(self.memory.save(spec), results[0])
        self.assertEqual(self.count_notes(), initial)

    def test_api_memory_flow_works_without_chat_metadata_or_inference_and_requires_csrf(self):
        initial = self.count_notes()
        code, suggested = self.request("/api/memory/suggest", {"project_id": 1, "task": "Recuerda que prefiero Python."})
        self.assertEqual(code, 200)
        self.assertTrue(suggested["local_only"])
        self.assertEqual(self.count_notes(), initial)
        spec = self.spec()
        self.assertEqual(self.request("/api/memory/save", spec, token=False)[0], 403)
        code, saved = self.request("/api/memory/save", spec)
        self.assertEqual(code, 200)
        self.assertTrue(saved["approved"])
        self.assertEqual(self.request("/api/memory/save", spec)[1], saved)
        code, error = self.request("/api/memory/save", {**spec, "body": "Changed"})
        self.assertEqual(code, 409)
        self.assertEqual(error["code"], "memory_request_conflict")
        self.assertEqual(self.chat_access, 0)
        self.assertEqual(self.count_notes(), initial + 1)
        with self.store.connection() as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='chat_requests'").fetchone())

    def test_invalid_save_fields_cannot_create_memory(self):
        initial = self.count_notes()
        for change in ({"id": True}, {"scope": "guess"}, {"project_id": True}, {"title": " "}, {"body": ""}, {"body": "x" * 16001}):
            with self.subTest(change=change), self.assertRaises((MemoryRequestError, ValueError)):
                self.memory.save(self.spec(**change))
        self.assertEqual(self.count_notes(), initial)


if __name__ == "__main__":
    unittest.main()
