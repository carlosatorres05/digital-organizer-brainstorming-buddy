"""Cambiar un borrador a mano o con un comentario a la IA, y deshacer (0.1.76)."""
import json
import unittest

import test_jobs
from test_jobs import Writer
from workbench import draft_edits
from workbench.chat import ChatError
from workbench.draft_edits import DraftEditError


class Rewriter(Writer):
    """Answers with a fixed new text (or a long one)."""

    def __init__(self, name, answer):
        super().__init__(name)
        self.answer = answer

    def complete(self, prompt, history, model="Automático", effort="Automático", **extra):
        self.prompts.append(prompt)
        if isinstance(self.answer, Exception):
            raise self.answer
        return {"answer": self.answer, "usage": {"totalTokens": 40}, "model": self.name.lower() + "-model", "effort": "medium"}


class Fixture(test_jobs.JobTests):
    def setUp(self):
        super().setUp()
        self.chat.providers["Gemini"] = Writer("Gemini")
        self.draft = self.jobs.draft("linkedin_post", project_id="plc")
        self.id = self.draft["id"]

    def content(self):
        return next(item for item in self.jobs.state()["drafts"] if item["id"] == self.id)["content"]

    def shown(self):
        return next(item for item in self.jobs.state()["drafts"] if item["id"] == self.id)


# The inherited Empleo tests already run in test_jobs.py.
for _name in [name for name in dir(test_jobs.JobTests) if name.startswith("test_")]:
    setattr(Fixture, _name, None)


class ByHand(Fixture, unittest.TestCase):
    def test_writing_in_the_box_saves_and_can_be_undone(self):
        result = self.jobs.edits.save(self.id, "  Mi certificación Green Belt.\r\n\r\nGracias a mi equipo.  ")
        self.assertEqual((result["changed"], result["content"]), (True, "Mi certificación Green Belt.\n\nGracias a mi equipo."))
        self.assertEqual(self.content(), "Mi certificación Green Belt.\n\nGracias a mi equipo.")
        self.assertEqual(self.shown()["last_change"]["change"], "manual")
        self.assertFalse(self.jobs.edits.save(self.id, "Mi certificación Green Belt.\n\nGracias a mi equipo.")["changed"])
        undone = self.jobs.edits.undo(self.id)
        self.assertEqual(undone["content"], "Draft by Gemini")
        self.assertIsNone(undone["last_change"])
        with self.assertRaisesRegex(DraftEditError, "No hay un cambio"):
            self.jobs.edits.undo(self.id)

    def test_limits_and_states_that_cannot_be_changed(self):
        with self.assertRaisesRegex(DraftEditError, "no puede quedar vacío"):
            self.jobs.edits.save(self.id, "   ")
        with self.assertRaisesRegex(DraftEditError, "3.001 caracteres y el máximo es 3.000 \\(el límite de LinkedIn\\)"):
            self.jobs.edits.save(self.id, "x" * 3001)
        self.jobs.edits.save(self.id, "x" * 3000)
        with self.store.connection() as db:
            db.execute("UPDATE job_drafts SET publish_state='scheduled' WHERE id=?", (self.id,))
        with self.assertRaisesRegex(DraftEditError, "Cancela la programación"):
            self.jobs.edits.save(self.id, "Otro")
        with self.store.connection() as db:
            db.execute("UPDATE job_drafts SET publish_state=NULL, published_at='2026-11-09T10:00:00Z' WHERE id=?", (self.id,))
        with self.assertRaisesRegex(DraftEditError, "ya se publicó"):
            self.jobs.edits.save(self.id, "Otro")
        with self.assertRaisesRegex(DraftEditError, "No encontré"):
            self.jobs.edits.save("no-existe", "Otro")

    def test_only_the_last_versions_are_kept(self):
        for number in range(draft_edits.KEEP + 5):
            self.jobs.edits.save(self.id, f"Versión {number}")
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM job_draft_versions WHERE draft_id=?", (self.id,)).fetchone()[0], draft_edits.KEEP)


class WithAI(Fixture, unittest.TestCase):
    def test_a_comment_rewrites_the_post_with_only_real_facts_and_can_be_undone(self):
        gemini = Rewriter("Gemini", "```\nMy Green Belt, shorter.\n```")
        self.chat.providers["Gemini"] = gemini
        result = self.jobs.edits.ask(self.id, "Hazlo más corto y quita la parte en inglés", "Mi texto editado a mano.")
        prompt = gemini.prompts[-1]
        self.assertIn("His request (his own words):\nHazlo más corto y quita la parte en inglés", prompt)
        self.assertIn("Current text:\nMi texto editado a mano.", prompt)  # The unsaved edit went first.
        self.assertIn("never invent achievements", prompt)
        self.assertIn("evidence_policy", prompt)
        self.assertNotIn("+44 PRIVADO", prompt)
        self.assertEqual((result["changed"], result["content"], result["provider"]), (True, "My Green Belt, shorter.", "Gemini"))
        change = self.shown()["last_change"]
        self.assertEqual((change["change"], change["provider"], change["instruction"]), ("ia", "Gemini", "Hazlo más corto y quita la parte en inglés"))
        self.assertEqual(change["before"], "Mi texto editado a mano.")  # 0.1.78: to mark what changed.
        # Undo goes back to the hand edit, then to the first draft.
        self.assertEqual(self.jobs.edits.undo(self.id)["content"], "Mi texto editado a mano.")
        self.assertEqual(self.jobs.edits.undo(self.id)["content"], "Draft by Gemini")

    def test_when_gemini_fails_the_next_one_writes_and_too_long_or_nobody_changes_nothing(self):
        self.chat.providers["Gemini"] = Rewriter("Gemini", ChatError("Llegaste al límite de Gemini.", 429))
        self.chat.providers["ChatGPT"] = Rewriter("ChatGPT", "Versión de ChatGPT.")
        self.assertEqual(self.jobs.edits.ask(self.id, "Más formal")["provider"], "ChatGPT")
        self.chat.providers["ChatGPT"] = Rewriter("ChatGPT", "y" * 3001)
        with self.assertRaisesRegex(DraftEditError, "ChatGPT devolvió un texto de 3.001 caracteres"):
            self.jobs.edits.ask(self.id, "Más largo")
        self.assertEqual(self.content(), "Versión de ChatGPT.")
        self.chat.providers["ChatGPT"] = Rewriter("ChatGPT", ChatError("Sin conexión.", 503))
        with self.assertRaisesRegex(DraftEditError, "Ninguna IA pudo hacer el cambio; el borrador sigue igual"):
            self.jobs.edits.ask(self.id, "Otra cosa")
        for wrong in ("", "   ", "x" * 1501, None):
            with self.assertRaises(DraftEditError):
                self.jobs.edits.ask(self.id, wrong)

    def test_a_change_made_while_the_ai_writes_is_never_overwritten(self):
        jobs = self.jobs

        class Sneaky(Rewriter):
            def complete(self, prompt, history, model="Automático", effort="Automático", **extra):
                jobs.edits.save(self_id, "Lo cambié mientras tanto.")
                return super().complete(prompt, history, model, effort, **extra)

        self_id = self.id
        self.chat.providers["Gemini"] = Sneaky("Gemini", "Versión IA")
        with self.assertRaisesRegex(DraftEditError, "cambió mientras la IA escribía"):
            self.jobs.edits.ask(self.id, "Hazlo mejor")
        self.assertEqual(self.content(), "Lo cambié mientras tanto.")


class ReadsTheMaterial(Fixture, unittest.TestCase):
    def test_the_change_reads_the_presentation_and_says_what_it_could_not_read(self):
        import base64, io
        from PIL import Image
        upload = lambda name, data: self.jobs.materials.upload({"draft_id": self.id, "name": name, "data_base64": base64.b64encode(data).decode()})
        upload("Presentacion Green Belt.txt", "Temas: DMAIC, SIPOC, diagrama de Pareto y gráficos de control.".encode())
        buffer = io.BytesIO(); Image.new("RGB", (120, 90), "white").save(buffer, "PNG")
        upload("foto-del-tablero.png", buffer.getvalue())
        shown = self.shown()["material_items"]
        self.assertEqual([(item["name"], item["has_text"]) for item in shown], [("Presentacion Green Belt.txt", True), ("foto-del-tablero.png", False)])
        gemini = Rewriter("Gemini", "Aprendí DMAIC, SIPOC, Pareto y gráficos de control.")
        self.chat.providers["Gemini"] = gemini
        result = self.jobs.edits.ask(self.id, "Busca los temas que aprendí en la presentación y menciónalos")
        prompt = gemini.prompts[-1]
        self.assertIn("Support material (bounded excerpts, his own files):", prompt)
        self.assertIn("Temas: DMAIC, SIPOC, diagrama de Pareto", prompt)
        self.assertIn("look for it there", prompt)
        self.assertEqual(result["material_read"], ["Presentacion Green Belt.txt"])
        self.assertEqual(result["material_unreadable"], ["foto-del-tablero.png"])
        # Removed material is no longer read.
        self.jobs.materials.remove({"draft_id": self.id, "material_id": shown[0]["id"]})
        self.jobs.edits.ask(self.id, "Más corto")
        self.assertNotIn("DMAIC, SIPOC, diagrama", gemini.prompts[-1])
        self.assertNotIn("Support material (bounded", gemini.prompts[-1])

    def test_the_material_is_cut_to_the_same_budget_as_the_review(self):
        from workbench.post_materials import MAX_REVIEW_TEXT
        import base64
        self.jobs.materials.upload({"draft_id": self.id, "name": "Larga.txt", "data_base64": base64.b64encode(b"x" * (MAX_REVIEW_TEXT + 500)).decode()})
        with self.store.connection() as db:
            sources, empty = self.jobs.materials.texts(db, self.id)
        self.assertEqual(sum(len(section["text"]) for section in sources[0]["sections"]), MAX_REVIEW_TEXT)
        self.assertTrue(sources[0]["truncated"]); self.assertEqual(empty, [])


class RedoWithEverything(Fixture, unittest.TestCase):
    def test_a_new_post_with_all_the_material_and_what_the_image_review_saw(self):
        import base64, json as _json, uuid as _uuid
        with self.assertRaisesRegex(DraftEditError, "primero añade material con texto"):
            self.jobs.edits.ask(self.id, "", fresh=True)
        self.jobs.materials.upload({"draft_id": self.id, "name": "Proyecto_GB.txt", "data_base64": base64.b64encode("ANOVA, capacidad del proceso y plan de control.".encode()).decode()})
        material = self.shown()["material_items"][0]["id"]
        review = {"provider": "ChatGPT", "model": "x", "summary": "Proyecto de reducción de tiempos con DMAIC.", "post": "x", "questions": [],
                  "findings": [{"source": material, "page": 2, "detail": "El gráfico de control muestra el proceso estable."}],
                  "images": [{"id": "i", "reason": "Diagrama SIPOC del proceso."}], "selected_image_ids": []}
        with self.store.connection() as db:
            db.execute("INSERT INTO job_post_material_reviews(id,draft_id,fingerprint,revision,status,result,created_at) VALUES(?,?,?,?,?,?,?)",
                       (str(_uuid.uuid4()), self.id, "f", "r", "done", _json.dumps(review), self.jobs._now()))
        gemini = Rewriter("Gemini", "Post nuevo con todo.")
        self.chat.providers["Gemini"] = gemini
        result = self.jobs.edits.ask(self.id, None, fresh=True)
        prompt = gemini.prompts[-1]
        self.assertIn("Write a NEW version", prompt)
        self.assertIn("ANOVA, capacidad del proceso", prompt)
        self.assertIn("Review notes (what an AI found in his material, including its images):", prompt)
        self.assertIn("Diagrama SIPOC del proceso.", prompt); self.assertIn('"source": "Proyecto_GB.txt"', prompt)
        self.assertNotIn("His extra wishes", prompt)
        self.assertEqual((result["content"], result["fresh"], result["review_used"]), ("Post nuevo con todo.", True, True))
        self.assertEqual(self.shown()["last_change"]["instruction"], "Rehacer con todo el material")
        # With his words as extra wishes; and an ordinary change also gets the review notes now.
        gemini.answer = "Post nuevo, corto."
        self.jobs.edits.ask(self.id, "Que sea corto", fresh=True)
        self.assertIn("His extra wishes (his own words):\nQue sea corto", gemini.prompts[-1])
        self.assertEqual(self.shown()["last_change"]["instruction"], "Rehacer con todo el material: Que sea corto")
        gemini.answer = "Post con SIPOC."
        self.jobs.edits.ask(self.id, "Menciona el SIPOC")
        self.assertIn("Review notes", gemini.prompts[-1]); self.assertIn("Rewrite this", gemini.prompts[-1])
        with self.assertRaises(DraftEditError):
            self.jobs.edits.ask(self.id, "x", fresh="sí")


class Published(Fixture, unittest.TestCase):
    def test_published_posts_do_not_use_up_the_recent_drafts(self):
        # 0.1.79: «Publicados» has its own list; old published posts still come even with many newer drafts.
        with self.store.connection() as db:
            db.execute("UPDATE job_drafts SET published_at='2026-10-01T10:00:00+00:00', created_at='2026-09-01T10:00:00+00:00' WHERE id=?", (self.id,))
            for number in range(45):
                db.execute("INSERT INTO job_drafts(id,kind,title,content,provider,created_at) VALUES(?,?,?,?,?,?)",
                           (f"n{number}", "linkedin_post", f"Nuevo {number}", "Texto", "Gemini", f"2026-12-01T10:{number:02d}:00+00:00"))
        drafts = self.jobs.state()["drafts"]
        self.assertEqual(len([item for item in drafts if not item["published_at"]]), 40)
        self.assertEqual([item["id"] for item in drafts if item["published_at"]], [self.id])
        with self.assertRaisesRegex(DraftEditError, "ya se publicó"):
            self.jobs.edits.save(self.id, "Otro")


class Routes(Fixture, unittest.TestCase):
    def test_routes(self):
        from app import Handler
        from types import SimpleNamespace
        from test_workbench import MemorySocket

        def request(path, data):
            body = json.dumps(data).encode()
            headers = {"Host": "127.0.0.1:8765", "Content-Type": "application/json", "Content-Length": str(len(body)), "X-Workbench-Token": "t"}
            raw = f"POST {path} HTTP/1.0\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
            sock = MemorySocket(raw.encode() + body)
            Handler(sock, ("127.0.0.1", 12345), SimpleNamespace(server_address=("127.0.0.1", 8765), workbench_jobs=self.jobs), store=self.store, csrf="t", chat=self.chat)
            head, payload = bytes(sock.output).split(b"\r\n\r\n", 1)
            return int(head.split(b" ")[1]), json.loads(payload)

        self.chat.providers["Gemini"] = Rewriter("Gemini", "Versión corta.")
        code, saved = request("/api/jobs/draft/text", {"id": self.id, "text": "A mano."})
        self.assertEqual((code, saved["content"]), (200, "A mano."))
        code, asked = request("/api/jobs/draft/ask", {"id": self.id, "instruction": "Más corto", "text": "A mano."})
        self.assertEqual((code, asked["content"]), (200, "Versión corta."))
        code, undone = request("/api/jobs/draft/undo", {"id": self.id})
        self.assertEqual((code, undone["content"]), (200, "A mano."))
        code, error = request("/api/jobs/draft/text", {"id": self.id, "text": ""})
        self.assertEqual(code, 400); self.assertIn("vacío", error["error"])


if __name__ == "__main__":
    unittest.main()
