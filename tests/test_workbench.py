import json
import re
import tempfile
import io
import unittest
import uuid
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app import Handler
from types import SimpleNamespace
from workbench.core import Store, task_weight, infer_mode


class BrainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.path = Path(self.tmp.name) / "brain.sqlite3"
        self.store = Store(self.path)
        self.store.seed()

    def tearDown(self):
        self.tmp.cleanup()

    def packet(self, **overrides):
        args = dict(project_id=1, task="Explica cómo guardar una preferencia.", mode="Desarrollo",
                    provider="Claude", note_ids=[], details="")
        args.update(overrides)
        return self.store.prepare(**args)

    def test_drafts_require_approval(self):
        note = self.store.notes(1)[0]
        with self.assertRaises(ValueError):
            self.packet(note_ids=[note["id"]])
        self.store.save_note(note["project_id"], note["title"], note["body"], True, note["id"])
        self.assertIn(note["body"], self.packet(note_ids=[note["id"]])["prompt"])

    def test_project_memory_cannot_cross_boundaries(self):
        secret = self.store.save_note(2, "Secret rhythm detail", "NOT_FOR_OTHER_PROJECTS", True)
        with self.assertRaises(ValueError):
            self.packet(note_ids=[secret])
        self.assertNotIn("NOT_FOR_OTHER_PROJECTS", self.packet()["prompt"])

    def test_global_note_is_not_automatically_included(self):
        note = self.store.save_note(None, "Preference", "HINTS_ONLY_123", True)
        self.assertNotIn("HINTS_ONLY_123", self.packet()["prompt"])
        self.assertIn("HINTS_ONLY_123", self.packet(note_ids=[note])["prompt"])

    def test_missing_debug_details_are_flagged(self):
        self.assertTrue(self.packet(task="Ayúdame con este error en Python")["missing"])
        self.assertFalse(self.packet(task="Ayúdame con este error en Python",
                                     details="print(x) -> NameError. Esperaba imprimir un valor.")["missing"])

    def test_preparation_rejects_empty_task(self):
        with self.assertRaises(ValueError):
            self.packet(task=" ")

    def test_retry_is_idempotent_and_changed_retry_is_rejected(self):
        packet_id = str(uuid.uuid4())
        self.store.save_packet(packet_id, self.packet())
        self.store.save_packet(packet_id, self.packet())
        self.assertEqual(len(self.store.history(1)), 1)
        with self.assertRaises(ValueError):
            self.store.save_packet(packet_id, self.packet(task="Una tarea diferente."))

    def test_response_persists_and_usage_stays_unknown(self):
        packet_id = str(uuid.uuid4())
        self.store.save_packet(packet_id, self.packet())
        self.store.record_response(packet_id, "Respuesta manual", 4)
        record = Store(self.path).history(1)[0]
        self.assertEqual(record["rating"], 4)
        self.assertEqual(record["response"], "Respuesta manual")
        self.assertIsNone(record["input_tokens"])
        self.assertIsNone(record["cost_usd"])
        self.assertEqual(record["usage_source"], "unknown")

    def test_old_prompt_survives_note_edit_and_deletion(self):
        note = self.store.save_note(1, "Context", "ORIGINAL_DETAIL_123", True)
        packet_id = str(uuid.uuid4())
        self.store.save_packet(packet_id, self.packet(note_ids=[note]))
        self.store.save_note(1, "Context", "EDITED", False, note)
        self.store.delete_note(note)
        self.assertIn("ORIGINAL_DETAIL_123", self.store.history(1)[0]["prompt"])

    def test_suggestions_only_use_approved_visible_notes(self):
        included = self.store.save_note(1, "Token budget", "Tokens y contexto", True)
        self.store.save_note(2, "Token budget", "Tokens y contexto", True)
        self.store.save_note(1, "Token budget", "Tokens y contexto", False)
        self.assertEqual([m["id"] for m in self.store.suggest_notes(1, "token budget")], [included])

    def test_study_instructions_and_unknown_provider_validation(self):
        self.assertIn("pista", self.packet(mode="Estudio")["prompt"])
        with self.assertRaises(ValueError):
            self.packet(provider="FakeProvider")

    def test_automatic_routing_uses_the_task_intent(self):
        cases = [
            ("Ayúdame a estudiar regresión lineal.", "Estudio", "Gemini"),
            ("Explícame cómo funciona este código Python.", "Estudio", "Gemini"),
            ("Redacta un correo sobre un error de Python.", "Escritura", "Gemini"),
            ("Escribe un README para esta función en Python.", "Escritura", "Gemini"),
            ("Corrige el texto de la documentación de código.", "Escritura", "Gemini"),
            ("Escribe una función en Python para sumar valores.", "Desarrollo", "Claude"),
            ("Quiero que hagas una interfaz.", "Desarrollo", "Claude"),
            ("Quiero que escribas un correo para mi profesor.", "Escritura", "Gemini"),
            ("Puedes ayudarme a corregir este código Python.", "Desarrollo", "Claude"),
            ("Necesito implementar un selector de modo.", "Desarrollo", "Claude"),
            ("Build a user interface.", "Desarrollo", "Claude"),
            ("I want you to make an interface.", "Desarrollo", "Claude"),
            ("Depura este código y explica cómo probarlo.", "Desarrollo", "Claude"),
            ("Ayúdame con este error en Python.", "Desarrollo", "Claude"),
            ("Organiza las actividades de mi semana.", "General", "ChatGPT"),
        ]
        for task, mode, provider in cases:
            with self.subTest(task=task):
                packet = self.packet(task=task, mode="Automático", provider="Automático")
                self.assertEqual((packet["mode"], packet["provider"]), (mode, provider))
                self.assertEqual((packet["requested_mode"], packet["requested_provider"]), ("Automático", "Automático"))
                self.assertTrue(packet["auto_mode"])
                self.assertTrue(packet["auto_provider"])
                self.assertIn(mode, packet["reason"])
                self.assertIn(provider, packet["reason"])
                self.assertIn("regla local provisional", packet["reason"])
                if mode != "Desarrollo":
                    self.assertFalse(packet["missing"])

    def test_automatic_routing_recognizes_narrative_writing(self):
        for task in ("Escribirme una historia corta sobre pinocho en ingles", "Escríbeme un cuento sobre Python.", "Escribir un relato sobre una ciudad."):
            with self.subTest(task=task):
                packet = self.packet(task=task, mode="Automático", provider="Automático")
                self.assertEqual((packet["mode"], packet["provider"]), ("Escritura", "Gemini"))

    def test_narrative_verbs_keep_code_requests_in_development(self):
        for task in ("Escríbeme una función en Python.", "Escribirme una función en Python."):
            with self.subTest(task=task):
                packet = self.packet(task=task, mode="Automático", provider="Automático")
                self.assertEqual((packet["mode"], packet["provider"]), ("Desarrollo", "Claude"))

    def test_automatic_routing_skips_explicitly_negated_clauses(self):
        cases = [
            ("No quiero estudiar, implementa una función en Python.", "Desarrollo"),
            ("No quiero programar, redacta un correo para mi profesor.", "Escritura"),
            ("No quiero arreglar un bug; escribe un correo para mi profesor.", "Escritura"),
            ("Do not explain the code; fix this function.", "Desarrollo"),
            ("Don't explain the code, write an email.", "Escritura"),
            ("No quiero estudiar pero quiero que hagas una interfaz.", "Desarrollo"),
            ("No quiero que hagas una interfaz.", "General"),
            ("No necesito estudiar Python.", "General"),
        ]
        for task, mode in cases:
            with self.subTest(task=task):
                packet = self.packet(task=task, mode="Automático", provider="Automático")
                self.assertEqual(packet["mode"], mode)
                self.assertEqual(packet["provider"], {"Desarrollo": "Claude", "Escritura": "Gemini"}.get(mode, "ChatGPT"))

    def test_automatic_routing_keeps_ambiguous_programming_words_neutral(self):
        for task in ("Quiero programar una cita con mi profesor.", "Haz una prueba de esfuerzo.", "Build a team for tomorrow.", "Hola"):
            with self.subTest(task=task):
                packet = self.packet(task=task, mode="Automático", provider="Automático")
                self.assertEqual((packet["mode"], packet["provider"]), ("General", "ChatGPT"))

    def test_automatic_routing_ignores_reference_material_and_memory(self):
        note = self.store.save_note(1, "Referencia", "Aprender a redactar correos y depurar código Python.", True)
        packet = self.packet(task="Organiza las actividades de mi semana.", mode="", provider="",
                             note_ids=[note], details="Redacta un correo. Depura este código. Explícame Python.")
        self.assertEqual((packet["mode"], packet["provider"]), ("General", "ChatGPT"))
        self.assertIn("Responde a la tarea de forma directa", packet["prompt"])
        self.assertNotIn("Guíame con una pista", packet["prompt"])
        self.assertNotIn("Propón un cambio pequeño", packet["prompt"])
        self.assertIn("no encontré una intención explícita", packet["reason"])

    def test_mode_override_and_automatic_provider_are_independent(self):
        packet = self.packet(task="Redacta un correo para mi profesor.", mode="Desarrollo", provider="Automático")
        self.assertEqual((packet["mode"], packet["provider"]), ("Desarrollo", "Claude"))
        self.assertFalse(packet["auto_mode"])
        self.assertTrue(packet["auto_provider"])
        self.assertEqual(packet["requested_mode"], "Desarrollo")
        self.assertIn("elegida por ti", packet["reason"])

    def test_provider_override_and_automatic_mode_are_independent(self):
        packet = self.packet(task="Depura este código Python.", mode="Automático", provider="Grok")
        self.assertEqual((packet["mode"], packet["provider"]), ("Desarrollo", "Grok"))
        self.assertTrue(packet["auto_mode"])
        self.assertFalse(packet["auto_provider"])
        self.assertEqual(packet["requested_provider"], "Grok")
        self.assertIn("elegido por ti", packet["reason"])

    def test_invalid_automatic_selectors_are_rejected(self):
        for overrides in ({"mode": "Inventado"}, {"provider": "Inventado"}, {"mode": None}, {"provider": []}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.packet(**overrides)

    def test_automatic_packet_saves_resolved_snapshot_and_retries_once(self):
        spec = dict(project_id=1, task="Escribe una función en Python para sumar valores.")
        packet = self.store.prepare(**spec)
        packet_id = str(uuid.uuid4())
        self.store.save_packet(packet_id, packet)
        self.store.save_packet(packet_id, self.store.prepare(**spec))
        records = Store(self.path).history(1)
        self.assertEqual(len(records), 1)
        self.assertEqual((records[0]["mode"], records[0]["provider"]), ("Desarrollo", "Claude"))
        self.assertEqual(records[0]["prompt"], packet["prompt"])
        with self.assertRaises(ValueError):
            self.store.save_packet(packet_id, self.store.prepare(**spec, mode="Estudio"))

    def test_history_stays_in_project(self):
        self.store.save_packet(str(uuid.uuid4()), self.packet())
        self.assertEqual(self.store.history(2), [])

    def test_seed_is_idempotent_and_does_not_restore_deleted_notes(self):
        note = self.store.notes(1)[0]
        self.store.delete_note(note["id"])
        self.store.seed()
        self.assertNotIn(note["id"], [n["id"] for n in self.store.notes(1)])
        self.assertEqual(len(self.store.projects()), 3)


class MemorySocket:
    """Feed real HTTP bytes through the handler without opening network sockets."""
    def __init__(self, request):
        self.request = request
        self.output = bytearray()

    def makefile(self, mode, buffering=-1):
        return io.BytesIO(self.request)

    def sendall(self, data):
        self.output.extend(data)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "http.sqlite3")
        self.store.seed()
        self.token = "test-only-token"

    def tearDown(self):
        self.tmp.cleanup()

    def request(self, method, path, data=None, token=True, extra=None):
        body = b"" if data is None else json.dumps(data).encode()
        headers = {"Host":"127.0.0.1:8765", "Content-Type":"application/json",
                   "Content-Length":str(len(body))}
        if token:
            headers["X-Workbench-Token"] = self.token
        headers.update(extra or {})
        raw = f"{method} {path} HTTP/1.0\r\n" + "".join(f"{k}: {v}\r\n" for k,v in headers.items()) + "\r\n"
        sock = MemorySocket(raw.encode() + body)
        Handler(sock, ("127.0.0.1", 12345), SimpleNamespace(server_address=("127.0.0.1",8765)),
                store=self.store, csrf=self.token)
        head, payload = bytes(sock.output).split(b"\r\n\r\n", 1)
        return int(head.split(b" ")[1]), payload

    def post(self, path, data):
        code, payload = self.request("POST", path, data)
        self.assertEqual(code, 200, payload)
        return json.loads(payload)

    def test_api_end_to_end_with_retry(self):
        spec = {"project_id":1, "task":"Explain a local memory function.", "details":"",
                "provider":"ChatGPT", "mode":"Estudio", "note_ids":[]}
        packet = self.post("/api/prepare", spec)
        self.assertIn("pista", packet["prompt"])
        request = {**spec, "id":str(uuid.uuid4())}
        self.post("/api/save", request)
        self.post("/api/save", request)
        self.post("/api/response", {"id":request["id"], "response":"Una pista", "rating":5})
        code, body = self.request("GET", "/api/history?project_id=1")
        self.assertEqual(code, 200)
        history = json.loads(body)["items"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["rating"], 5)

    def test_post_requires_local_token_origin_and_host(self):
        cases = [(False, {}), (True, {"Origin":"https://example.com"}), (True, {"Host":"evil.example"})]
        for token, extra in cases:
            code, _ = self.request("POST", "/api/projects", {"name":"No", "goal":"No"}, token, extra)
            self.assertEqual(code, 403)

    def test_invalid_field_types_are_rejected(self):
        code, _ = self.request("POST", "/api/prepare", {"project_id":True, "task":"anything"})
        self.assertEqual(code, 400)

    def test_omitted_or_empty_selectors_prepare_and_save_automatically(self):
        spec = {"project_id": 1, "task": "Ayúdame a estudiar regresión lineal."}
        for selectors in ({}, {"mode": "", "provider": ""}, {"mode": "Automático", "provider": "Automático"}):
            with self.subTest(selectors=selectors):
                packet = self.post("/api/prepare", {**spec, **selectors})
                self.assertEqual((packet["mode"], packet["provider"]), ("Estudio", "Gemini"))
                self.assertTrue(packet["auto_mode"])
                self.assertTrue(packet["auto_provider"])
        request = {**spec, "id": str(uuid.uuid4())}
        self.post("/api/save", request)
        self.post("/api/save", request)
        record = self.store.history(1)
        self.assertEqual(len(record), 1)
        self.assertEqual((record[0]["mode"], record[0]["provider"]), ("Estudio", "Gemini"))

    def test_api_rejects_invalid_selector_values_and_types(self):
        spec = {"project_id": 1, "task": "Organiza las actividades de mi semana."}
        for selectors in ({"mode": "Inventado"}, {"provider": "Inventado"}, {"mode": None}, {"provider": True}):
            with self.subTest(selectors=selectors):
                code, _ = self.request("POST", "/api/prepare", {**spec, **selectors})
                self.assertEqual(code, 400)

    def test_state_offers_automatic_first_and_neutral_manual_mode(self):
        code, body = self.request("GET", "/api/state")
        self.assertEqual(code, 200)
        state = json.loads(body)
        self.assertEqual(state["modes"][0], "Automático")
        self.assertEqual(state["providers"][0], "Automático")
        self.assertIn("General", state["modes"])

    def test_assets_and_no_private_file_serving(self):
        for path in ["/", "/app.js", "/style.css", "/racha.css", "/api/state"]:
            code, body = self.request("GET", path)
            self.assertEqual(code, 200)
            if path == "/":
                self.assertIn(self.token.encode(), body)
        code, _ = self.request("GET", "/data/workbench.sqlite3")
        self.assertEqual(code, 404)
        code, icon = self.request("GET", "/favicon.ico")
        self.assertEqual((code, icon[:4]), (200, b"\x00\x00\x01\x00"))  # The desktop shortcut's icon.

    def test_dobby_can_be_installed_as_an_app_without_title_bar(self):
        code, body = self.request("GET", "/manifest.webmanifest")
        manifest = json.loads(body)
        self.assertEqual(code, 200)
        self.assertEqual(manifest["display_override"], ["window-controls-overlay"])
        self.assertEqual((manifest["start_url"], manifest["theme_color"]), ("/", "#141516"))
        for icon in manifest["icons"]:
            code, image = self.request("GET", icon["src"])
            self.assertEqual((code, image[:4]), (200, b"\x89PNG"))
        code, worker = self.request("GET", "/sw.js")
        self.assertEqual(code, 200)
        self.assertNotIn(b"caches.", worker)  # Nothing is kept: every page still comes from DOBBY.
        code, page = self.request("GET", "/")
        self.assertIn(b'rel="manifest"', page)
        with patch("app.webbrowser.open", return_value=True) as opened:
            self.assertEqual(self.post("/api/desktop/open-in-browser", {"install": True}), {"opened": True})
            self.post("/api/desktop/open-in-browser", {})
        self.assertEqual([call.args[0] for call in opened.call_args_list], ["http://127.0.0.1:8765/?instalar=1", "http://127.0.0.1:8765/"])

    def test_linkedin_return_page_always_shows_a_message(self):
        # On 8 Nov 2026 this page ended in ERR_EMPTY_RESPONSE: a variable called "html" hid the html module.
        class Working:
            def linkedin_callback(self, *args):
                return {"connected": True}
        with patch.object(Handler, "jobs_service", return_value=Working()):
            code, page = self.request("GET", "/api/linkedin/callback?code=c&state=s")
            self.assertEqual(code, 200)
            self.assertIn("LinkedIn quedó conectado", page.decode("utf-8"))
            code, page = self.request("GET", "/api/linkedin/callback?error=user_cancelled_authorize&error_description=Cancelado%20%3Cb%3E")
            self.assertEqual(code, 200)
            self.assertIn("LinkedIn no dio el permiso: Cancelado &lt;b&gt;", page.decode("utf-8"))

    def test_a_failure_never_leaves_the_browser_with_an_empty_page(self):
        class Broken:
            def linkedin_callback(self, *args):
                raise OSError("sin red")

            def state(self, *args):
                raise OSError("sin red")
        with patch.object(Handler, "jobs_service", return_value=Broken()), redirect_stderr(io.StringIO()) as console:
            code, page = self.request("GET", "/api/linkedin/callback?code=c&state=s")
            self.assertEqual(code, 200)
            self.assertIn("DOBBY falló al terminar la conexión con LinkedIn", page.decode("utf-8"))
            code, body = self.request("GET", "/api/jobs/state")
            self.assertEqual(code, 500)
            self.assertIn("ventana negra", json.loads(body)["error"])
        self.assertIn("OSError: sin red", console.getvalue())  # The detail stays in DOBBY's console window.



class TaskWeightTests(unittest.TestCase):
    def test_asking_for_a_program_in_everyday_words_is_development(self):
        for task in ("super quiero que me hagas un programa sencillo de como  multiplicar por 4", "haz un programa de multiplicacion", "hazme un script",
                     "creame una calculadora", "necesito una app para mis gastos", "dame un programa que ordene una lista", "un algoritmo para ordenar números", "haz un juego de ritmo"):
            with self.subTest(task=task):
                self.assertEqual(infer_mode(task)[0], "Desarrollo")

    def test_everyday_uses_of_those_words_stay_neutral(self):
        for task in ("hola", "programar una cita", "vi un programa de televisión", "no quiero un programa", "¿qué onda?"):
            with self.subTest(task=task):
                self.assertEqual(infer_mode(task)[0], "General")

    def test_explaining_a_program_is_still_study(self):
        self.assertEqual(infer_mode("Explícame cómo funciona un programa")[0], "Estudio")

    def test_a_simple_program_does_not_need_the_strongest_model(self):
        self.assertEqual(task_weight("hazme un programa sencillo", "Desarrollo"), "normal")
        self.assertEqual(task_weight("haz un programa de multiplicacion", "Desarrollo"), "heavy")
        self.assertEqual(task_weight("diseña la arquitectura de un programa sencillo", "Desarrollo"), "heavy")

    def test_a_short_general_question_is_light_and_never_needs_a_model_call(self):
        self.assertEqual(task_weight("Dame una idea", "General"), "light")

    def test_a_writing_or_study_task_is_normal(self):
        self.assertEqual(task_weight("Redacta un correo", "Escritura"), "normal")
        self.assertEqual(task_weight("Explícame esto", "Estudio"), "normal")

    def test_size_attachments_development_and_clear_signals_make_it_heavy(self):
        self.assertEqual(task_weight("Arregla esto", "Desarrollo"), "heavy")
        self.assertEqual(task_weight("x" * 1500, "General"), "heavy")
        self.assertEqual(task_weight("Revisa", "General", attachments=3), "heavy")
        self.assertEqual(task_weight("Analízalo a fondo", "General"), "heavy")

    def test_one_attachment_is_not_light(self):
        self.assertEqual(task_weight("Revisa", "General", attachments=1), "normal")


if __name__ == "__main__":
    unittest.main()

class ProjectChoiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent); self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "p.sqlite3"); self.store.seed()

    def test_without_project_exists_once_and_starred_projects_are_remembered(self):
        everything = self.store.projects(include_general=True)
        self.assertEqual(everything[0]["kind"], "general"); self.assertEqual(everything[0]["name"], "Sin proyecto")
        self.assertEqual(len(self.store.projects(include_general=True)), len(everything))  # Not created twice.
        self.assertNotIn("general", [item["kind"] for item in self.store.projects()])  # Other features see only real projects.
        self.store.set_pinned(2, True)
        self.assertEqual({item["id"]: item["pinned"] for item in self.store.projects()}[2], 1)
        with self.assertRaises(ValueError):
            self.store.set_pinned(everything[0]["id"], True)
