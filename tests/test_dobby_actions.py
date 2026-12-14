"""Acciones de DOBBY: the AI asks, DOBBY checks it locally and does it with the owner's say-so."""
from datetime import datetime, timezone
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from workbench import dobby_actions
from workbench.chat import ChatService
from workbench.core import Store
from workbench.dobby_actions import ActionError, DobbyActions
from workbench.editorial import Editorial
from workbench.memory import MemoryService
from workbench.topic_materials import TopicMaterials
from test_chat import FakeProvider
from test_provider_registry import AutoFixture

def png():
    from PIL import Image
    import io
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(buffer, "PNG")
    return buffer.getvalue()


BLOCK = '```dobby-accion\n{"accion": "pendiente_linkedin", "titulo": "Certificado Green Belt", "resumen": "{{owner}} obtuvo el certificado Lean Six Sigma Green Belt."}\n```'


class Talker(FakeProvider):
    """A connection without tools that answers with whatever text the test gives it."""
    def __init__(self, answer):
        super().__init__()
        self.answer = answer

    def complete(self, *args, **kwargs):
        result = super().complete(*args, **kwargs)
        return {**result, "answer": self.answer}


class ToolTalker(Talker):
    elf_tools = True  # Has tools in free mode, like ChatGPT since 0.1.15.

    def complete(self, *args, tools=None, **kwargs):
        return super().complete(*args, **kwargs)


class FakeMaterials:
    """Records what would go into a draft's material."""
    def __init__(self):
        self.uploads = []

    def upload(self, payload):
        self.uploads.append((payload["draft_id"], payload["name"]))
        return {"ok": True}


class FakeJobs:
    """Only what the editorial part of Empleo needs: the store, a profile, the clock and the materials."""
    def __init__(self, store):
        self.store = store
        self.clock = lambda: datetime(2026, 11, 19, 10, tzinfo=timezone.utc)
        with store.connection() as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS job_drafts (id TEXT PRIMARY KEY, project_id TEXT, deleted_at TEXT, published_at TEXT);
                                CREATE TABLE IF NOT EXISTS job_posted_projects (project_id TEXT PRIMARY KEY, posted_at TEXT);""")
        self.editorial = Editorial(self, lambda moment: moment)
        self.topic_materials, self.materials = TopicMaterials(store), FakeMaterials()
        self.has_profile = True

    def profile(self):
        # Like the real one: the profile's projects plus the topics added from DOBBY.
        if not self.has_profile:
            return None
        with self.store.connection() as db:
            return {"projects": [{"id": row["id"], "title": row["title"]} for row in db.execute("SELECT id,title FROM job_portfolio_projects")]}

    def _now(self):
        return "2026-11-19T10:00:00+00:00"


class ExtractTests(unittest.TestCase):
    def test_a_block_becomes_an_action_and_leaves_the_text(self):
        text, actions = dobby_actions.extract("Listo, se lo pedí a DOBBY.\n\n" + BLOCK)
        self.assertEqual(text, "Listo, se lo pedí a DOBBY.")
        self.assertEqual([(item["kind"], item["title"], item["status"], item["auto"]) for item in actions],
                         [("pendiente_linkedin", "Certificado Green Belt", "proposed", False)])
        # Only the pending topic is done on its own, and only with free mode's acceptance.
        self.assertTrue(dobby_actions.extract(BLOCK, automatic=True)[1][0]["auto"])

    def test_spanish_accents_memory_fields_and_limits(self):
        block = '```dobby-acción\n{"Acción": "memoria", "Título": "Green Belt", "Contenido": "Tengo el certificado Green Belt.", "Ámbito": "general", "Categoría": "vida personal"}\n```'
        _, actions = dobby_actions.extract(block, automatic=True)
        self.assertEqual({key: actions[0][key] for key in ("kind", "scope", "category", "auto")},
                         {"kind": "memoria", "scope": "global", "category": "vida_personal", "auto": False})
        _, many = dobby_actions.extract("\n".join([BLOCK] * 5))
        self.assertEqual(len(many), dobby_actions.MAX_ACTIONS)

    def test_what_dobby_cannot_do_is_shown_not_dropped(self):
        text, actions = dobby_actions.extract('Hecho.\n```dobby-accion\n{"accion": "publicar_linkedin"}\n```\n```dobby-accion\nno es json\n```')
        self.assertEqual(text, "Hecho.")
        self.assertEqual([(item["status"], item["message"]) for item in actions],
                         [("invalid", "DOBBY no tiene esa acción."), ("invalid", "El bloque no es JSON válido.")])
        self.assertEqual(dobby_actions.extract("Sin bloques ```py\nx=1\n```"), ("Sin bloques ```py\nx=1\n```", []))

    def test_the_guide_goes_only_where_it_is_worth_its_tokens(self):
        self.assertTrue(dobby_actions.wants_guide("hola", "elfo"))
        for task in ("agrega esto a mis pendientes", "súbelo a linkedln", "guárdalo en memoria", "un post sobre esto"):
            self.assertTrue(dobby_actions.wants_guide(task, "normal"), task)
        self.assertFalse(dobby_actions.wants_guide("Explícame la fotosíntesis.", "normal"))


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "acciones.sqlite3")
        self.store.seed()
        self.conversation = str(uuid.uuid4())

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, provider, task="Agrega mi certificado a mis pendientes de LinkedIn.", **changes):
        chat = ChatService(self.store, providers={"ChatGPT": provider})
        request = {"project_id": 1, "conversation_id": self.conversation, "id": str(uuid.uuid4()), "task": task, "provider": "Automático", **changes}
        return chat, request, chat.send(request)

    def test_the_answer_is_cleaned_and_the_action_is_kept_with_the_message(self):
        provider = Talker("Se lo pedí a DOBBY.\n" + BLOCK)
        chat, request, result = self.send(provider)
        self.assertIn("## Acciones de DOBBY", provider.calls[0]["prompt"])
        self.assertEqual(result["answer"], "Se lo pedí a DOBBY.")
        self.assertEqual(result["dobby_actions"][0]["status"], "proposed")
        self.assertFalse(result["dobby_actions"][0]["auto"])  # Normal mode: waits for a click.
        history = chat.history(1, self.conversation)["items"]
        self.assertEqual(history[-1]["dobby_actions"][0]["title"], "Certificado Green Belt")
        with self.store.connection() as db:
            context = db.execute("SELECT context FROM chat_messages WHERE id=?", (request["id"] + ":assistant",)).fetchone()["context"]
        self.assertIn("no las repitas", context)

    def test_an_ordinary_message_carries_no_guide(self):
        provider = Talker("La fotosíntesis convierte luz en energía.")
        _, _, result = self.send(provider, "Explícame la fotosíntesis.")
        self.assertNotIn("Acciones de DOBBY", provider.calls[0]["prompt"])
        self.assertIsNone(result["dobby_actions"])

    def test_in_elf_mode_with_the_acceptance_the_topic_is_marked_to_be_done(self):
        provider = ToolTalker("Le pedí a DOBBY que lo añada.\n" + BLOCK)
        chat = ChatService(self.store, providers={"ChatGPT": provider})
        proof = chat.elf_activate({"project_id": 1, "conversation_id": self.conversation, "policy": "local-v1"})["proof"]
        request = {"project_id": 1, "conversation_id": self.conversation, "id": str(uuid.uuid4()), "task": "hola dobby",
                   "provider": "Automático", "persona": "elfo", "elf_access": proof}
        result = chat.send(request)
        prompt = provider.calls[0]["prompt"]
        self.assertLess(prompt.index("## Qué puedes hacer en este turno"), prompt.index("## Acciones de DOBBY"))
        self.assertTrue(result["dobby_actions"][0]["auto"])


class ActTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "acciones.sqlite3")
        self.store.seed()
        self.jobs = FakeJobs(self.store)
        self.actions = DobbyActions(self.store, lambda: self.jobs, lambda: MemoryService(self.store))

    def tearDown(self):
        self.tmp.cleanup()

    def answer(self, text, automatic=False, files=()):
        provider = Talker(text)
        chat = ChatService(self.store, providers={"ChatGPT": provider})
        ids = [chat.attachments.upload({"project_id": 1, "name": name, "data_base64": base64.b64encode(data).decode()})["id"] for name, data in files]
        result = chat.send({"project_id": 1, "conversation_id": str(uuid.uuid4()), "id": str(uuid.uuid4()), "attachment_ids": ids,
                            "task": "Agrega esto a pendientes y a memoria.", "provider": "Automático"})
        if automatic:
            with self.store.connection() as db:
                row = json.loads(db.execute("SELECT result FROM chat_requests WHERE id=?", (result["id"],)).fetchone()["result"])
                for item in row["dobby_actions"]:
                    item["auto"] = item["kind"] == "pendiente_linkedin"
                db.execute("UPDATE chat_requests SET result=? WHERE id=?", (json.dumps(row), result["id"]))
            result["dobby_actions"] = row["dobby_actions"]
        return result

    def topics(self):
        with self.store.connection() as db:
            return [tuple(row) for row in db.execute("SELECT title,summary FROM job_portfolio_projects")]

    def act(self, result, choice, action="1"):
        return self.actions.act({"request_id": result["id"], "action_id": action, "choice": choice})["actions"]

    def test_a_pending_topic_is_added_once_undone_and_added_again(self):
        result = self.answer(BLOCK)
        self.assertEqual(self.act(result, "do")[0]["status"], "done")
        self.act(result, "do")  # A second press changes nothing.
        self.assertEqual(self.topics(), [("Certificado Green Belt", "{{owner}} obtuvo el certificado Lean Six Sigma Green Belt.")])
        self.assertEqual(self.act(result, "undo")[0]["status"], "undone")
        self.assertEqual(self.topics(), [])
        self.act(result, "do")
        self.assertEqual(len(self.topics()), 1)

    def files(self):
        with self.store.connection() as db:
            return [(row["project_id"], row["name"]) for row in db.execute("SELECT project_id,name FROM job_topic_materials ORDER BY rowid")]

    def test_the_files_of_the_message_go_with_the_topic(self):
        result = self.answer(BLOCK, files=[("certificado.txt", b"Lean Six Sigma Green Belt, septiembre de 2026."), ("foto.png", png()),
                                           ("codigo.py", b"print('no es material de un post')")])
        done = self.act(result, "do")[0]
        self.assertEqual(done["files"], ["certificado.txt", "foto.png"])
        self.assertEqual(done["notes"], ["codigo.py: los posts solo usan PDF, JPG, PNG, DOCX, TXT o Markdown."])
        topic = self.files()[0][0]
        self.assertEqual(self.files(), [(topic, "certificado.txt"), (topic, "foto.png")])
        self.assertEqual(self.jobs.topic_materials.names(), {topic: ["certificado.txt", "foto.png"]})
        self.act(result, "do")  # Pressing again adds nothing twice.
        self.assertEqual(len(self.files()), 2)
        self.act(result, "undo")
        self.assertEqual((self.topics(), self.files()), ([], []))

    def test_the_same_title_adds_to_the_topic_and_its_open_draft_instead_of_repeating_it(self):
        self.act(self.answer(BLOCK), "do")
        with self.store.connection() as db:
            topic = db.execute("SELECT id FROM job_portfolio_projects").fetchone()["id"]
            db.execute("INSERT INTO job_drafts VALUES('borrador',?,NULL,NULL)", (topic,))
        again = ('```dobby-accion\n{"accion": "pendiente_linkedin", "titulo": "«certificado green belt»", '
                 '"resumen": "El proceso incluyó 50 horas de curso y un proyecto final."}\n```')
        second = self.answer(again, files=[("constancia.txt", b"Constancia de la formacion teorica, mayo de 2026.")])
        done = self.act(second, "do")[0]
        self.assertEqual((done["status"], done["existing"], done["files"]), ("done", True, ["constancia.txt"]))
        self.assertEqual(len(self.topics()), 1)
        self.assertIn("Información extra: El proceso incluyó 50 horas", self.topics()[0][1])
        self.assertEqual(self.jobs.materials.uploads, [("borrador", "constancia.txt")])
        # Undo removes only what this second request added; the topic and its draft stay.
        self.act(second, "undo")
        self.assertEqual(self.topics(), [("Certificado Green Belt", "{{owner}} obtuvo el certificado Lean Six Sigma Green Belt.")])
        self.assertEqual(self.files(), [])

    def test_undo_keeps_a_topic_that_already_has_a_draft(self):
        result = self.answer(BLOCK)
        self.act(result, "do")
        with self.store.connection() as db:
            target = db.execute("SELECT id FROM job_portfolio_projects").fetchone()["id"]
            db.execute("INSERT INTO job_drafts VALUES('d1',?,NULL,NULL)", (target,))
        with self.assertRaises(ActionError):
            self.act(result, "undo")
        self.assertEqual(len(self.topics()), 1)

    def test_no_declines_and_a_failure_says_why(self):
        result = self.answer(BLOCK)
        self.assertEqual(self.act(result, "no")[0]["status"], "declined")
        self.assertEqual(self.topics(), [])
        self.jobs.has_profile = False
        failed = self.act(result, "do")[0]
        self.assertEqual((failed["status"], failed["message"]), ("failed", "Configura tu perfil antes de añadir proyectos."))
        with self.assertRaises(ActionError):
            self.act(result, "undo")

    def test_a_memory_waits_for_carlos_and_can_be_removed(self):
        block = '```dobby-accion\n{"accion": "memoria", "titulo": "Green Belt", "contenido": "{{owner}} tiene el certificado Green Belt.", "categoria": "trabajo"}\n```'
        result = self.actions.automatic(self.answer(block, automatic=True))
        self.assertEqual(result["dobby_actions"][0]["status"], "proposed")
        self.assertFalse(any(note["title"] == "Green Belt" for note in self.store.notes(1)))
        self.assertEqual(self.act(result, "do")[0]["status"], "done")
        note = next(note for note in self.store.notes(1) if note["title"] == "Green Belt")
        self.assertTrue(note["approved"])
        self.act(result, "undo")
        self.assertFalse(any(item["title"] == "Green Belt" for item in self.store.notes(1)))

    def test_automatic_does_only_the_allowed_kind(self):
        result = self.actions.automatic(self.answer(BLOCK, automatic=True))
        self.assertEqual(result["dobby_actions"][0]["status"], "done")
        self.assertEqual(len(self.topics()), 1)

    def test_bad_requests_are_refused(self):
        result = self.answer(BLOCK)
        for data in ({"request_id": "x", "action_id": "1", "choice": "do"}, {"request_id": result["id"], "action_id": "9", "choice": "do"},
                     {"request_id": result["id"], "action_id": "1", "choice": "borrar"}):
            with self.assertRaises(ActionError):
                self.actions.act(data)


HANDOFF = ('Esto lo ve mejor Gemini.\n```dobby-accion\n{"acción": "pasar_a", "ia": "gemini", "por_qué": "Gemini ve mejor las fotos.", '
           '"mensaje": "Describe qué ejercicios salen en las fotos y corrige mi postura."}\n```')


class Named(Talker):
    """A Talker that says it is Claude or Gemini, with that connection's kind of sign-in."""
    def __init__(self, answer, name):
        super().__init__(answer)
        self.name = name

    def config(self):
        return {**super().config(), "provider": self.name, "auth_type": {"ChatGPT": "chatgpt", "Claude": "claude_subscription", "Gemini": "google_ai_subscription"}[self.name]}


class HandoffTests(unittest.TestCase):
    """0.1.82: an answer hands the job to another AI of DOBBY; the owner says yes and it goes in the same chat."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "pases.sqlite3")
        self.store.seed()
        self.conversation = str(uuid.uuid4())

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_block_is_checked_and_shown_with_who_and_why(self):
        text, actions = dobby_actions.extract(HANDOFF + "\n" + HANDOFF.split("\n", 1)[1])
        self.assertEqual(text, "Esto lo ve mejor Gemini.")
        first = actions[0]
        self.assertEqual({key: first[key] for key in ("kind", "to", "why", "where", "status", "auto")},
                         {"kind": "pasar_a", "to": "Gemini", "why": "Gemini ve mejor las fotos.", "where": "dobby", "status": "proposed", "auto": False})
        self.assertEqual((actions[1]["status"], actions[1]["message"]), ("invalid", "Solo se puede pasar a otra IA una vez por respuesta."))
        for block, words in (('{"accion": "pasar_a", "ia": "Grok", "mensaje": "Hazlo tú, por favor."}', "hace falta «ia»"),
                             ('{"accion": "pasar_a", "ia": "Claude", "mensaje": "corto"}', "de 10 a 6000")):
            with self.subTest(block=block):
                self.assertIn(words, dobby_actions.extract("```dobby-accion\n" + block + "\n```")[1][0]["message"])
        _, outside = dobby_actions.extract('```dobby-accion\n{"accion": "pasar_a", "ia": "Chat GPT", "donde": "app", "mensaje": "Configura GitHub Pages en mi navegador."}\n```')
        row = dobby_actions.public(outside)[0]
        self.assertEqual((row["to"], row["where"], row["app"], row["label"]), ("ChatGPT", "app", "https://chatgpt.com/", "Pasar a otra IA"))

    def test_the_guide_names_the_others_only_when_there_are_others(self):
        guide = dobby_actions.team_guide("ChatGPT", ["ChatGPT", "Gemini"], "Revisa estas fotos de mi rutina")
        self.assertIn("## Las otras IA de {{owner}} en DOBBY", guide)
        self.assertIn("- Gemini: ver y describir fotos", guide)
        self.assertNotIn("- Claude:", guide)  # Not connected: not offered.
        self.assertIn('"accion": "pasar_a"', guide)
        self.assertIsNone(dobby_actions.team_guide("ChatGPT", ["ChatGPT"], "Revisa estas fotos"))
        self.assertIsNone(dobby_actions.team_guide("ChatGPT", ["ChatGPT", "Gemini"], "hola"))

    def test_never_to_itself_never_back_and_outside_when_not_connected(self):
        def one(target):
            return dobby_actions.extract('```dobby-accion\n{"accion": "pasar_a", "ia": "' + target + '", "mensaje": "Hazlo con las fotos de arriba."}\n```')[1]
        mine = dobby_actions.check_handoffs(one("ChatGPT"), "ChatGPT", ["ChatGPT", "Gemini"])
        self.assertEqual((mine[0]["status"], mine[0]["message"]), ("invalid", "Ya está contestando ChatGPT: no se pasa a sí misma."))
        back = dobby_actions.check_handoffs(one("ChatGPT"), "Gemini", ["ChatGPT", "Gemini"], came_from="ChatGPT")
        self.assertIn("te lo acaba de pasar", back[0]["message"])
        away = dobby_actions.check_handoffs(one("Claude"), "ChatGPT", ["ChatGPT", "Gemini"])
        self.assertEqual((away[0]["status"], away[0]["where"]), ("proposed", "app"))
        self.assertIn("no está conectada en DOBBY", away[0]["note"])

    def test_carlos_says_yes_and_gemini_answers_in_the_same_chat_with_the_photos(self):
        chatgpt, gemini = Talker(HANDOFF), Named("Veo tres ejercicios; en el segundo baja más la cadera.\n" + HANDOFF.replace('"gemini"', '"ChatGPT"').split("\n", 1)[1], "Gemini")
        chat = ChatService(self.store, providers={"ChatGPT": chatgpt, "Gemini": gemini})
        photo = chat.attachments.upload({"project_id": 1, "name": "rutina.png", "data_base64": base64.b64encode(png()).decode()})["id"]
        first = chat.send({"project_id": 1, "conversation_id": self.conversation, "id": str(uuid.uuid4()), "task": "Mira mis fotos del gym.",
                           "provider": "ChatGPT", "attachment_ids": [photo]})
        self.assertIn("## Las otras IA de {{owner}} en DOBBY", chatgpt.calls[0]["prompt"])
        card = first["dobby_actions"][0]
        self.assertEqual((first["answer"], card["kind"], card["status"], card["to"]), ("Esto lo ve mejor Gemini.", "pasar_a", "proposed", "Gemini"))
        # Clicking «Mandar» directly is refused: the card sends a new chat message instead.
        with self.assertRaisesRegex(ActionError, "botón de la tarjeta"):
            DobbyActions(self.store, None, None).act({"request_id": first["id"], "action_id": "1", "choice": "do"})
        handoff = {"request_id": first["id"], "action_id": "1"}
        base = {"project_id": 1, "conversation_id": self.conversation, "task": card["body"], "attachment_ids": [photo], "handoff": handoff}
        with self.assertRaisesRegex(ValueError, "Este mensaje es para Gemini."):
            chat.send({**base, "id": str(uuid.uuid4()), "provider": "ChatGPT"})
        sent_id = str(uuid.uuid4())
        second = chat.send({**base, "id": sent_id, "provider": "Gemini"})
        prompt = gemini.calls[0]["prompt"]
        self.assertLess(prompt.index("[DOBBY: este mensaje te lo pasa ChatGPT con permiso de {{owner}}"), prompt.index(card["body"]))
        self.assertIn("«Gemini ve mejor las fotos.»", prompt)
        self.assertTrue(gemini.calls[0]["image_inputs"])  # The photos of the owner's message went with it.
        self.assertEqual([item["role"] for item in gemini.calls[0]["history"]][-2:], ["user", "assistant"])  # It sees the chat.
        self.assertEqual(second["provider"], "Gemini")
        self.assertEqual((second["dobby_actions"][0]["status"], second["dobby_actions"][0]["message"][:7]), ("invalid", "ChatGPT"))  # Not back.
        history = chat.history(1, self.conversation)["items"]
        self.assertEqual(history[2]["handoff"], {"from": "ChatGPT", "to": "Gemini", "why": "Gemini ve mejor las fotos."})
        self.assertEqual((history[1]["dobby_actions"][0]["status"], history[1]["dobby_actions"][0]["sent"]), ("done", sent_id))
        with self.store.connection() as db:
            context = db.execute("SELECT context FROM chat_messages WHERE id=?", (sent_id + ":user",)).fetchone()["context"]
        self.assertTrue(context.startswith("[ChatGPT le pasó este mensaje a Gemini con permiso de {{owner}}]"))
        self.assertEqual(chat.send({**base, "id": sent_id, "provider": "Gemini"})["answer"], second["answer"])  # The same request: its saved answer.
        with self.assertRaisesRegex(ValueError, "ya se le mandó a Gemini"):
            chat.send({**base, "id": str(uuid.uuid4()), "provider": "Gemini"})
        with self.assertRaisesRegex(ValueError, "no está en este chat"):
            chat.send({**base, "id": str(uuid.uuid4()), "provider": "Gemini", "conversation_id": str(uuid.uuid4())})

    def test_outside_dobby_it_is_copied_and_cannot_be_undone(self):
        provider = Named('Esto lo hace mejor el agente de ChatGPT en tu navegador.\n```dobby-accion\n{"accion": "pasar_a", "ia": "ChatGPT", "donde": "app", '
                          '"mensaje": "Entra a github.com y activa GitHub Pages en el repositorio dobby-celular."}\n```', "Claude")
        chat = ChatService(self.store, providers={"Claude": provider, "Gemini": Named("no", "Gemini")})
        result = chat.send({"project_id": 1, "conversation_id": self.conversation, "id": str(uuid.uuid4()), "task": "Ayúdame con GitHub Pages.", "provider": "Claude"})
        actions = DobbyActions(self.store, None, None)
        done = actions.act({"request_id": result["id"], "action_id": "1", "choice": "do"})["actions"][0]
        self.assertEqual((done["status"], done["where"], done["app"]), ("done", "app", "https://chatgpt.com/"))
        with self.assertRaisesRegex(ActionError, "no se puede deshacer"):
            actions.act({"request_id": result["id"], "action_id": "1", "choice": "undo"})


class ElfRoutingTests(AutoFixture, unittest.TestCase):
    """free mode prefers a connection with tools, even with little quota, over one without."""
    def setUp(self):
        super().setUp()
        from workbench.gemini_client import AcpProcess, GeminiClient
        agent = str(Path(__file__).resolve().parent / "fake_acp_agent.py")
        environment = patch.dict(os.environ, {"FAKE_ACP_MODE": "normal"})
        environment.start()
        self.addCleanup(environment.stop)
        runtime = Path(self.tmp.name) / "gemini-runtime"
        self.gemini = GeminiClient(runtime, transport_factory=lambda: AcpProcess(runtime, command=[sys.executable, agent]))
        self.gpt = ToolTalker("Respuesta con herramientas.")
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt, "Gemini": self.gemini})

    def test_changing_dobby_goes_to_a_tool_connection_even_with_little_quota_and_asks(self):
        self.low_gpt()
        task = "Cambia el texto del botón Enviar en static/index.html."
        plan = self.chat.plan(self.spec(task, persona="elfo"))
        self.assertEqual((plan["provider"], plan["decision"]), ("ChatGPT", "confirmation_required"))
        self.assertIn("Gemini", [item["provider"] for item in plan["alternatives"]])

    def test_a_task_that_changes_no_files_keeps_the_usual_auto(self):
        # Writing goes to Gemini as always: one query, and the Acciones de DOBBY work with any connection.
        plan = self.chat.plan(self.spec("Redacta un post para LinkedIn sobre mi certificado.", persona="elfo"))
        self.assertEqual(plan["provider"], "Gemini")

    def test_gemini_chosen_by_hand_is_respected_for_changes(self):
        result = self.chat.send(self.spec("Cambia el texto del botón Enviar en static/index.html.", persona="elfo", provider="Gemini"))
        self.assertEqual(result["provider"], "Gemini")
        self.assertIn("elegido por ti", result["reason"])

    def test_without_any_tool_connection_gemini_answers_and_is_told_why(self):
        self.gpt.config = lambda: {"available": False, "provider": "ChatGPT", "auth_type": "chatgpt", "message": "Sin sesión", "models": []}
        result = self.chat.send(self.spec("Agrega mi certificado a pendientes de LinkedIn.", persona="elfo"))
        self.assertEqual(result["provider"], "Gemini")
        self.assertIn("ChatGPT no está disponible", result["reason"])


class ElfChoiceTests(AutoFixture, unittest.TestCase):
    """Which tool connection Auto picks to change DOBBY: capability first, but only with room to spare."""
    def left(self, claude, gpt):
        from test_provider_registry import claude_limits
        self.claude.usage_limits = lambda: claude_limits(claude, claude)
        window = self.gpt.quota_info["limits"]["buckets"][0]["primary"]
        window["used_percent"], window["remaining_percent"] = 100 - gpt, gpt
        name, _, reason = self.chat._elf_destination(["ChatGPT", "Claude"])
        return name, reason

    def test_claude_first_when_it_has_room(self):
        name, reason = self.left(60, 80)
        self.assertEqual(name, "Claude")
        self.assertIn("puede además correr comandos y pruebas y le queda 60 %", reason)

    def test_the_other_when_the_most_capable_is_short(self):
        self.assertEqual(self.left(15, 70)[0], "ChatGPT")

    def test_the_most_room_when_both_are_short(self):
        name, reason = self.left(15, 12)
        self.assertEqual(name, "Claude")
        self.assertIn("más margen", reason)

    def test_a_follow_up_stays_with_the_connection_already_working(self):
        from test_provider_registry import claude_limits
        self.claude.usage_limits = lambda: claude_limits(60, 60)
        self.assertEqual(self.chat._elf_destination(["Claude", "ChatGPT"], previous="ChatGPT")[0], "ChatGPT")


if __name__ == "__main__":
    unittest.main()
