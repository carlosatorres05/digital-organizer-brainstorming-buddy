"""Memoria Auto e importación local: solo fixtures, sin proveedores reales."""
from pathlib import Path
import tempfile
import threading
import unittest
import uuid

from test_chat import FakeProvider
from workbench.chat import ChatService
from workbench.core import Store
from workbench.memory import MemoryService, MemoryRequestError
from workbench.memory_context import MAX_AUTO_CHARACTERS


class AutoMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "test.sqlite3"); self.store.seed()

    def note(self, title, body, project=None, approved=True, base=False):
        return self.store.save_note(project, title, body, approved, always_use=base, source="Fixture revisado")

    def test_basic_identity_is_available_for_a_greeting_and_specific_facts_need_relevance(self):
        basic = self.note("Identidad", "Nombre de prueba; base de referencia Hull, no GPS.", base=True)
        python = self.note("Python y pandas", "Ejercicios académicos de pandas y gráficas.")
        unrelated = self.note("Presupuesto financiero", "PRIVATE_UNRELATED")
        packet = self.store.prepare(1, "Hola, ¿sabes quién soy y dónde estoy?")
        self.assertEqual(packet["note_ids"], [basic])
        self.assertNotIn("PRIVATE_UNRELATED", packet["prompt"])
        packet = self.store.prepare(1, "Qué sabes de mis ejercicios Python?")
        self.assertIn(python, packet["note_ids"])
        self.assertNotIn(unrelated, packet["note_ids"])

    def test_unapproved_and_other_project_notes_never_enter_auto(self):
        self.note("Python", "UNAPPROVED", approved=False, base=True)
        self.note("Python", "OTHER_PROJECT", project=2, base=True)
        good = self.note("Python", "VISIBLE", project=1)
        packet = self.store.prepare(1, "Explica mi trabajo en Python")
        self.assertEqual(packet["note_ids"], [good])
        self.assertNotIn("UNAPPROVED", packet["prompt"])
        self.assertNotIn("OTHER_PROJECT", packet["prompt"])

    def test_manual_and_off_have_explicit_meanings_without_mutating_notes(self):
        basic = self.note("Identidad", "BASE_FACT", base=True)
        chosen = self.note("Dato", "MANUAL_FACT")
        manual = self.store.prepare(1, "Hola persona", note_ids=[chosen], memory_mode="manual")
        self.assertEqual(manual["note_ids"], [chosen])
        self.assertNotIn("BASE_FACT", manual["prompt"])
        off = self.store.prepare(1, "Hola persona", note_ids=[chosen], memory_mode="off")
        self.assertEqual(off["note_ids"], [])
        self.assertNotIn("MANUAL_FACT", off["prompt"])
        self.assertTrue(next(note for note in self.store.notes(1) if note["id"] == basic)["always_use"])
        with self.assertRaises(ValueError):
            self.store.prepare(1, "Hola persona", memory_mode="unknown")

    def test_budget_omits_whole_notes_and_manual_items_do_not_duplicate(self):
        huge_body = "Python " * 1000 + "No afirmar experiencia profesional."
        huge = self.note("Python extenso", huge_body)
        small = self.note("Python breve", "Conocimientos académicos de Python.", base=True)
        packet = self.store.prepare(1, "Python y mi experiencia")
        self.assertNotIn(huge, packet["note_ids"])
        self.assertIn(huge, [note["id"] for note in packet["memory"]["omitted"]])
        self.assertLessEqual(packet["memory"]["automatic_characters"], MAX_AUTO_CHARACTERS)
        manual = self.store.prepare(1, "Python y mi experiencia", note_ids=[small])
        self.assertEqual(manual["prompt"].count("Conocimientos académicos de Python."), 1)
        self.assertEqual(manual["memory"]["items"][0]["selection"], "manual")

    def test_import_is_atomic_idempotent_and_never_overwrites_or_resurrects(self):
        service = MemoryService(self.store)
        item = {"source_key": "fixture:identity", "title": "Identidad", "body": "Dato revisado.", "source": "Fixture", "always_use": True}
        first = service.import_context([item], reviewed=True)
        identifier = first["inserted"][0]
        self.store.save_note(None, "Identidad editada", "Dato corregido.", True, identifier)
        self.assertEqual(service.import_context([item], reviewed=True)["existing"], [identifier])
        self.assertEqual(next(note for note in self.store.notes(1) if note["id"] == identifier)["body"], "Dato corregido.")
        self.store.delete_note(identifier)
        self.assertEqual(service.import_context([item], reviewed=True)["deleted"], [None])
        before = len(self.store.notes(1))
        with self.assertRaises(MemoryRequestError):
            service.import_context([{**item, "source_key": "another"}, {**item, "body": ""}], reviewed=True)
        self.assertEqual(len(self.store.notes(1)), before)
        with self.assertRaises(MemoryRequestError):
            service.import_context([item])

    def test_concurrent_import_deduplicates_and_reopen_preserves_source(self):
        item = {"source_key": "same-key", "title": "Preferencia", "body": "Dato revisado.", "source": "Origen confirmado"}
        results, errors = [], []
        def run():
            try: results.append(MemoryService(self.store).import_context([item], reviewed=True))
            except Exception as error: errors.append(error)
        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(sum(len(result["inserted"]) for result in results), 1)
        reopened = Store(self.store.path)
        self.assertEqual(next(note for note in reopened.notes(1) if note["title"] == "Preferencia")["source"], "Origen confirmado")

    def test_schema_upgrade_preserves_old_notes_and_history(self):
        with self.store.connection() as db:
            db.execute("DROP TABLE memory_imports"); db.execute("DROP TABLE note_context")
        reopened = Store(self.store.path)
        self.assertEqual(len(reopened.notes(1)), len(self.store.notes(1)))
        self.assertTrue(all(note["always_use"] == 0 for note in reopened.notes(1)))

    def test_chat_uses_snapshot_once_updates_next_turn_and_preserves_saved_audit(self):
        note = self.note("Identidad", "FIRST_IDENTITY_FACT", base=True)
        provider = FakeProvider(); chat = ChatService(self.store, provider=provider)
        conversation = str(uuid.uuid4())
        def spec(task):
            return {"id": str(uuid.uuid4()), "project_id": 1, "conversation_id": conversation, "task": task}
        first_spec = spec("Hola persona, quién soy?")
        first = chat.send(first_spec)
        self.assertIn("FIRST_IDENTITY_FACT", provider.calls[0]["prompt"])
        self.assertEqual(first["memory"]["items"][0]["body"], "FIRST_IDENTITY_FACT")
        self.store.save_note(None, "Identidad", "CORRECTED_FACT", True, note)
        second = chat.send(spec("¿y eso?"))
        self.assertIn("CORRECTED_FACT", provider.calls[1]["prompt"])
        self.assertNotIn("FIRST_IDENTITY_FACT", str(provider.calls[1]["history"]))
        saved = chat.history(1, conversation)["items"]
        historical = next(message for message in saved if message["role"] == "assistant")
        self.assertEqual(historical["memory"]["items"][0]["body"], "FIRST_IDENTITY_FACT")
        self.assertEqual(chat.send(first_spec), first)
        self.assertEqual(len(provider.calls), 2)

    def test_personal_location_update_wins_over_an_older_basic_fact(self):
        service = MemoryService(self.store)
        old = service.import_context([{"source_key":"base-location","title":"Ubicación","body":"Referencia Hull; no GPS.","source":"Fixture","always_use":True,"fact_key":"location.reference"}],reviewed=True)["inserted"][0]
        service.save({"id":str(uuid.uuid4()),"project_id":1,"scope":"global","title":"Ubicación actualizada","body":"Ahora vivo en México."})
        packet = self.store.prepare(1,"Hola, ¿dónde estoy?")
        self.assertIn("Ahora vivo en México.",packet["prompt"])
        self.assertNotIn("Referencia Hull",packet["prompt"])
        self.assertIn(old,[item["id"] for item in packet["memory"]["omitted"]])
        self.assertTrue(any(note["id"]==old for note in self.store.notes(1)))
        service.save({"id":str(uuid.uuid4()),"project_id":1,"scope":"global","title":"Corrección","body":"Ya no vivo en México."})
        corrected=self.store.prepare(1,"¿Dónde estoy?")
        self.assertIn("Ya no vivo en México.",corrected["prompt"])
        self.assertNotIn("Ahora vivo en México.",corrected["prompt"])

    def test_later_historical_import_cannot_displace_a_direct_personal_correction(self):
        service=MemoryService(self.store)
        current=service.save({"id":str(uuid.uuid4()),"project_id":1,"scope":"global","title":"Ubicación corregida","body":"Ahora vivo en México."})["id"]
        old=service.import_context([{"source_key":"historical-location","title":"Referencia histórica","body":"Referencia Hull; no GPS.","source":"Fixture histórico","always_use":True,"fact_key":"location.reference"}],reviewed=True)["inserted"][0]
        packet=self.store.prepare(1,"Hola, ¿dónde estoy?")
        self.assertIn(current,packet["note_ids"])
        self.assertNotIn(old,packet["note_ids"])
        self.store.save_note(None,"Referencia corregida","Ahora vivo en Leeds.",True,old,always_use=True)
        packet=self.store.prepare(1,"Hola, ¿dónde estoy?")
        self.assertIn(old,packet["note_ids"])
        self.assertNotIn(current,packet["note_ids"])

    def test_numbered_project_names_and_portfolio_index_are_retrievable(self):
        self.note("Nombre","Persona ficticia",base=True)
        project=self.note("Proyecto Horizon / CityHack2026","Proyecto académico; no afirmar resultados sin evidencia.")
        self.assertIn(project,self.store.prepare(1,"Qué hice en CityHack?")["note_ids"])
        for index in range(8): self.note("Proyecto ejemplo "+str(index),"Un proyecto académico registrado.")
        portfolio=self.note("Índice de proyectos profesionales","Consultar las notas de cada proyecto para fechas y contribuciones.")
        self.assertIn(portfolio,self.store.prepare(1,"Qué sabes de mis proyectos?")["note_ids"])

    def test_budget_measures_the_complete_additional_prompt(self):
        for index in range(12):
            self.note("Python "+str(index),"Python dato. "*60)
        auto=self.store.prepare(1,"Mis proyectos Python")
        manual=self.store.prepare(1,"Mis proyectos Python",memory_mode="manual")
        self.assertEqual(len(auto["prompt"])-len(manual["prompt"]),auto["memory"]["automatic_characters"])
        self.assertLessEqual(auto["memory"]["automatic_characters"],6000)
        self.assertLessEqual(len(auto["memory"]["items"]),6)

    def test_greeting_or_new_short_subject_does_not_inherit_previous_topic(self):
        note=self.note("Titanic","TITANIC_CONTEXT")
        provider=FakeProvider();chat=ChatService(self.store,provider=provider);conversation=str(uuid.uuid4())
        def send(task):
            return chat.send({"id":str(uuid.uuid4()),"project_id":1,"conversation_id":conversation,"task":task})
        send("Hablemos del Titanic")
        for task in ("Hola","Gracias","Python?"):
            result=send(task)
            self.assertNotIn(note,[item["id"] for item in result["memory"]["items"]])

    def test_multiple_followups_keep_seed_and_preview_uses_the_same_selection(self):
        note=self.note("Titanic","TITANIC_CONTEXT")
        provider=FakeProvider();chat=ChatService(self.store,provider=provider);conversation=str(uuid.uuid4())
        def spec(task): return {"id":str(uuid.uuid4()),"project_id":1,"conversation_id":conversation,"task":task}
        chat.send(spec("Hablemos del Titanic"));chat.send(spec("¿y eso?"))
        from workbench.memory_context import conversation_query
        preview=self.store.prepare(1,"¿y después?",memory_query=conversation_query(self.store,1,conversation,"¿y después?"))
        result=chat.send(spec("¿y después?"))
        self.assertEqual(preview["memory"]["items"],result["memory"]["items"])
        self.assertIn(note,[item["id"] for item in result["memory"]["items"]])
        with self.assertRaises(ValueError): conversation_query(self.store,2,conversation,"¿y después?")

    def test_implicit_memory_mode_preserves_legacy_request_fingerprint(self):
        provider=FakeProvider();chat=ChatService(self.store,provider=provider)
        spec={"id":str(uuid.uuid4()),"project_id":1,"conversation_id":str(uuid.uuid4()),"task":"Una tarea normal"}
        normalized=chat._request(spec)
        self.assertNotIn("memory_mode",normalized)
        first=chat.send(spec)
        with self.store.connection() as db:
            import json
            saved=json.loads(db.execute("SELECT result FROM chat_requests WHERE id=?",(spec["id"],)).fetchone()["result"])
            saved.pop("memory",None)
            db.execute("UPDATE chat_requests SET result=? WHERE id=?",(json.dumps(saved),spec["id"]))
        self.assertIsNone(chat.send(spec).get("memory"))
        self.assertEqual(len(provider.calls),1)

    def test_followup_retrieves_by_previous_real_user_task_in_same_chat(self):
        note = self.note("Titanic y pandas", "Revisión del ejercicio Titanic.")
        provider = FakeProvider(); chat = ChatService(self.store, provider=provider)
        conversation = str(uuid.uuid4())
        def spec(task, convo=conversation):
            return {"id": str(uuid.uuid4()), "project_id": 1, "conversation_id": convo, "task": task}
        chat.send(spec("Hablemos del Titanic"))
        result = chat.send(spec("¿y eso?"))
        self.assertIn(note, [item["id"] for item in result["memory"]["items"]])
        result = chat.send(spec("¿y eso?", str(uuid.uuid4())))
        self.assertNotIn(note, [item["id"] for item in result["memory"]["items"]])


if __name__ == "__main__":
    unittest.main()
