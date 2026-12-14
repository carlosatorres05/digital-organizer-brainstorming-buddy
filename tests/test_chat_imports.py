"""Tus chats de ChatGPT y Claude: exports read locally, searched without AI, reviewed once a month."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from workbench import chat_imports
from workbench.chat import ChatService
from workbench.chat_imports import ChatImportError, ChatImports
from workbench.core import Store
from workbench.dobby_actions import DobbyActions
from workbench.jobs import JobSearch, london
from workbench.memory import MemoryService
from test_chat import FakeProvider

NOW = datetime(2026, 11, 19, 15, tzinfo=timezone.utc)


def stamp(day, hour=10):
    return datetime(2026, 11, day, hour, tzinfo=timezone.utc).timestamp()


def gpt_conversation(identity, title, turns, *, update_day=18, branch=False):
    """A ChatGPT conversation with its node tree; optionally an abandoned edit branch."""
    mapping = {"root": {"id": "root", "message": None, "parent": None, "children": ["sys"]},
               "sys": {"id": "sys", "message": {"author": {"role": "system"}, "content": {"content_type": "text", "parts": ["hidden"]},
                                                 "metadata": {"is_visually_hidden_from_conversation": True}}, "parent": "root", "children": []}}
    parent = "sys"
    for index, (role, text, day) in enumerate(turns):
        node = f"n{index}"
        content = {"content_type": "text", "parts": [text]} if isinstance(text, str) else text
        mapping[node] = {"id": node, "message": {"author": {"role": role}, "content": content, "create_time": stamp(day), "metadata": {}, "recipient": "all"},
                         "parent": parent, "children": []}
        mapping[parent]["children"].append(node)
        parent = node
    if branch:
        mapping["old"] = {"id": "old", "message": {"author": {"role": "user"}, "content": {"content_type": "text", "parts": ["versión abandonada"]},
                                                    "create_time": stamp(1)}, "parent": "sys", "children": []}
        mapping["sys"]["children"].insert(0, "old")
    # A tool call and a reasoning summary are not part of the conversation.
    mapping["tool"] = {"id": "tool", "message": {"author": {"role": "assistant"}, "recipient": "browser", "content": {"content_type": "text", "parts": ["search(...)"]}},
                       "parent": parent, "children": []}
    mapping[parent]["children"].append("tool")
    mapping["thinking"] = {"id": "thinking", "message": {"author": {"role": "assistant"}, "content": {"content_type": "thoughts", "thoughts": []}},
                           "parent": "tool", "children": []}
    mapping["tool"]["children"].append("thinking")
    last = f"n{len(turns) - 1}"
    return {"conversation_id": identity, "title": title, "create_time": stamp(turns[0][2]), "update_time": stamp(update_day),
            "mapping": mapping, "current_node": last}


def claude_conversation(identity, name, turns, updated="2026-11-17T09:00:00Z"):
    return {"uuid": identity, "name": name, "created_at": "2026-11-01T09:00:00Z", "updated_at": updated,
            "chat_messages": [{"uuid": f"{identity}-{index}", "sender": sender, "text": text if index % 2 == 0 else "",
                               "content": [{"type": "text", "text": text}, {"type": "tool_use", "name": "x"}],
                               "created_at": f"2026-11-{day:02d}T09:00:00Z", "attachments": [{"file_name": "plan.pdf"}] if index == 0 else []}
                              for index, (sender, text, day) in enumerate(turns)]}


def write_zip(path, members):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data if isinstance(data, str) else json.dumps(data))
    return path


GAME = gpt_conversation("gpt-1", "Juego de ritmo", [
    ("user", "Decidí que Rhythm Runner tendrá cuatro carriles y un combo que sube la música.", 15),
    ("assistant", "Buena idea. " + "Detalle largo de la IA. " * 40, 15),
    ("user", "Sí, hagamos el combo así. También terminé el certificado Lean Six Sigma Green Belt.", 16)], branch=True)
OLD = gpt_conversation("gpt-2", "Receta de tacos", [("user", "¿Cómo hago tortillas de maíz?", 1), ("assistant", "Con masa y comal.", 1)], update_day=1)
OLD["create_time"] = OLD["update_time"] = datetime(2025, 3, 1, tzinfo=timezone.utc).timestamp()
for node in OLD["mapping"].values():
    if node.get("message") and node["message"].get("create_time"):
        node["message"]["create_time"] = OLD["create_time"]
CLAUDE = claude_conversation("cl-1", "Código de DOBBY", [
    ("human", "Quiero que DOBBY tenga modo claro y que el código sea fácil de leer.", 17),
    ("assistant", "Propongo variables de CSS.", 17)])


class Clock:
    def __init__(self, moment):
        self.moment = moment

    def __call__(self):
        return self.moment


class Reviewer(FakeProvider):
    """A connection that answers the review with the JSON the test gives it."""
    def __init__(self, name, answer):
        super().__init__()
        self.name, self.answer = name, answer
        self.usage = {"inputTokens": 7000, "outputTokens": 300, "totalTokens": 7300}

    def config(self):
        config = super().config()
        return {**config, "provider": self.name, "auth_type": {"ChatGPT": "chatgpt", "Claude": "claude_subscription"}[self.name]}

    def complete(self, prompt, history, model, effort, **kwargs):
        result = super().complete(prompt, history, model, effort)
        return {**result, "answer": self.answer}


class ImportFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        root = Path(self.tmp.name)
        self.store = Store(root / "dobby.sqlite3")
        self.store.seed()
        self.clock = Clock(NOW)
        proposals = {"resumen": "Habló de Rhythm Runner y de su certificado.", "propuestas": [
            {"tipo": "nota_proyecto", "proyecto": "rhythm runner", "titulo": "Cuatro carriles y combo musical",
             "contenido": "Rhythm Runner tendrá cuatro carriles y un combo que sube la música.", "fuente": "ChatGPT · Juego de ritmo · 2026-11-16"},
            {"tipo": "pendiente_linkedin", "titulo": "Certificado Lean Six Sigma Green Belt", "contenido": "{{owner}} terminó el certificado Lean Six Sigma Green Belt en noviembre de 2026."},
            {"tipo": "avance", "titulo": "Rhythm Runner", "contenido": "definido el sistema de combo"},
            {"tipo": "memoria", "titulo": "Prefiere código legible", "contenido": "{{owner}} quiere que el código de DOBBY sea fácil de leer.", "ambito": "proyecto", "categoria": "proyectos"},
            {"tipo": "publicar", "titulo": "x"}]}
        self.claude = Reviewer("Claude", "```json\n" + json.dumps(proposals, ensure_ascii=False) + "\n```")
        self.gpt = Reviewer("ChatGPT", "{}")
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt, "Claude": self.claude})
        self.jobs = JobSearch(self.store, self.chat, root / "empleo", fetch=lambda *args, **kwargs: None, clock=self.clock)
        self.memory = MemoryService(self.store)
        self.actions = DobbyActions(self.store, lambda: self.jobs, lambda: self.memory)
        self.downloads = root / "Descargas"
        self.downloads.mkdir()
        self.imports = ChatImports(self.jobs, lambda: self.actions, london, folder=self.downloads)
        self.jobs.imports = self.imports

    def tearDown(self):
        self.jobs.stop()
        self.tmp.cleanup()

    def exports(self):
        gpt = write_zip(self.downloads / "chatgpt-export.zip", {"personal/conversations/conversations-000.json": [GAME],
                                                               "personal/conversations/conversations-001.json": [OLD], "chat.html": "<html>"})
        claude = write_zip(self.downloads / "data-2026-11-19.zip", {"conversations.json": [CLAUDE], "users.json": [{"uuid": "u"}]})
        return gpt, claude


class ReadTests(ImportFixture):
    def test_chatgpt_follows_the_branch_you_saw_and_skips_hidden_tool_and_thinking_parts(self):
        provider, chats, notes = chat_imports.read_export(self.exports()[0])
        self.assertEqual((provider, notes, [chat["id"] for chat in chats]), ("ChatGPT", [], ["gpt-1", "gpt-2"]))
        game = chats[0]
        self.assertEqual([item["role"] for item in game["messages"]], ["user", "assistant", "user"])
        self.assertNotIn("versión abandonada", json.dumps(game))
        self.assertNotIn("search(", json.dumps(game))
        self.assertEqual(game["messages"][0]["created_at"], "2026-11-15T10:00:00+00:00")
        self.assertEqual((game["title"], game["updated_at"]), ("Juego de ritmo", "2026-11-18T10:00:00+00:00"))

    def test_claude_reads_text_blocks_and_names_attachments(self):
        provider, chats, _ = chat_imports.read_export(self.exports()[1])
        self.assertEqual(provider, "Claude")
        self.assertEqual(chats[0]["messages"][0]["text"], "Quiero que DOBBY tenga modo claro y que el código sea fácil de leer.\n[Adjuntos: plan.pdf]")
        self.assertEqual(chats[0]["messages"][1], {"role": "assistant", "text": "Propongo variables de CSS.", "created_at": "2026-11-17T09:00:00+00:00"})
        # The other variant of Claude's export: «messages» with «role».
        other = chat_imports.claude_chat({"uuid": "x", "name": "", "messages": [{"role": "user", "text": "hola"}]})
        self.assertEqual((other["title"], other["messages"][0]["role"]), ("Sin título", "user"))

    def test_multimodal_parts_and_other_zips(self):
        chat = chat_imports.chatgpt_chat(gpt_conversation("m", "Foto", [("user", {"content_type": "multimodal_text", "parts": [
            {"content_type": "image_asset_pointer", "asset_pointer": "file-1"}, "¿Qué ves?"]}, 3)]))
        self.assertEqual(chat["messages"][0]["text"], "[imagen]\n¿Qué ves?")
        other = write_zip(self.downloads / "fotos.zip", {"a.txt": "hola"})
        self.assertEqual(chat_imports.read_export(other), (None, [], []))


class StoreTests(ImportFixture):
    def test_first_import_is_history_only_its_last_month_waits_for_the_ai(self):
        self.imports.store_chats("ChatGPT", chat_imports.read_export(self.exports()[0])[1])
        with self.store.connection() as db:
            rows = {row["chat_id"]: (row["messages"], row["reviewed"]) for row in db.execute("SELECT * FROM imported_chats")}
        self.assertEqual(rows, {"gpt-1": (3, 0), "gpt-2": (2, 2)})  # 2025 tacos: history; November: for the review.

    def test_a_chat_seen_later_is_history_unless_it_is_newer_than_the_previous_export(self):
        self.exports()
        self.imports.scan()  # Imported on 19 November.
        self.clock.moment = NOW + timedelta(days=37)
        late = [chat_imports.chatgpt_chat(gpt_conversation("gpt-3", "Antiguo que faltaba", [("user", "viejo", 1)])),
                chat_imports.chatgpt_chat(gpt_conversation("gpt-4", "Del 20 de noviembre", [("user", "nuevo", 20)]))]
        self.imports.store_chats("ChatGPT", late)
        self.assertEqual((self.reviewed("gpt-3"), self.reviewed("gpt-4")), ((1, 1), (1, 0)))

    def test_reimport_keeps_what_was_reviewed_and_an_edit_rewinds_to_it(self):
        provider, chats, _ = chat_imports.read_export(self.exports()[0])
        self.assertEqual(self.imports.store_chats(provider, chats), (2, 0))
        with self.store.connection() as db:
            db.execute("UPDATE imported_chats SET reviewed=3 WHERE chat_id='gpt-1'")
        self.assertEqual(self.imports.store_chats(provider, chats), (0, 0))
        grown = json.loads(json.dumps(chats))
        grown[0]["messages"].append({"role": "user", "text": "Nueva idea: modo historia.", "created_at": "2026-11-19T10:00:00+00:00"})
        self.assertEqual(self.imports.store_chats(provider, grown), (0, 1))
        self.assertEqual(self.reviewed("gpt-1"), (4, 3))
        edited = json.loads(json.dumps(grown))
        edited[0]["messages"][1]["text"] = "Respuesta regenerada"
        self.imports.store_chats(provider, edited)
        self.assertEqual(self.reviewed("gpt-1"), (4, 1))

    def reviewed(self, chat_id):
        with self.store.connection() as db:
            row = db.execute("SELECT messages, reviewed FROM imported_chats WHERE chat_id=?", (chat_id,)).fetchone()
        return row["messages"], row["reviewed"]

    def test_scan_imports_recent_exports_once_and_forgets_the_names_of_other_zips(self):
        self.exports()
        write_zip(self.downloads / "vacaciones.zip", {"foto.txt": "x"})
        old = write_zip(self.downloads / "viejo-export.zip", {"conversations.json": [CLAUDE]})
        moment = time.time() - 90 * 86400
        os.utime(old, (moment, moment))
        (self.downloads / "notas.txt").write_text("no es zip", encoding="utf-8")
        results = self.imports.scan()
        self.assertEqual(sorted(((item["provider"], item["status"], item["added"]) for item in results), key=str),
                         [("ChatGPT", "ok", 2), ("Claude", "ok", 1), (None, "not_export", 0)])
        self.assertEqual(self.imports.scan(), [])
        with self.store.connection() as db:
            names = sorted(row["name"] for row in db.execute("SELECT name FROM imported_files"))
        self.assertEqual(names, ["", "chatgpt-export.zip", "data-2026-11-19.zip"])
        state = self.imports.state()
        self.assertEqual((state["counts"], len(state["files"])), ({"ChatGPT": 2, "Claude": 1}, 2))

    def test_a_broken_zip_is_reported_and_settings_need_a_real_folder(self):
        (self.downloads / "roto.zip").write_bytes(b"PK no es zip")
        self.assertEqual(self.imports.scan()[0]["message"], "No es un ZIP válido o aún se estaba descargando.")
        with self.assertRaises(ChatImportError):
            self.imports.save_settings({"folder": str(self.downloads / "no-existe"), "watch": True})
        self.assertFalse(self.imports.save_settings({"folder": str(self.downloads), "watch": False})["watch"])


class SearchTests(ImportFixture):
    def setUp(self):
        super().setUp()
        self.exports()
        self.imports.scan()

    def test_search_ignores_accents_and_ranks_by_your_words(self):
        hits = self.imports.search("codigo DOBBY")["items"]
        self.assertEqual((hits[0]["provider"], hits[0]["title"], hits[0]["matched"], hits[0]["who"]), ("Claude", "Código de DOBBY", 2, "{{owner}}"))
        self.assertIn("modo claro", hits[0]["snippet"])
        self.assertEqual(self.imports.search("tortillas")["items"][0]["title"], "Receta de tacos")
        with self.assertRaises(ChatImportError):
            self.imports.search("  ")

    def test_the_chat_adds_fragments_only_when_you_ask_to_look_in_your_chats(self):
        found = chat_imports.context(self.store, "Busca en mis chats de ChatGPT qué decidí del combo de Rhythm Runner")
        self.assertIn("Juego de ritmo", found["text"])
        self.assertIn("cuatro carriles", found["text"])
        self.assertEqual(found["sources"][0], {"provider": "ChatGPT", "title": "Juego de ritmo", "date": "2026-11-15"})
        self.assertIsNone(chat_imports.context(self.store, "¿Qué decidí del combo de Rhythm Runner?"))  # Does not ask for the chats.
        self.assertIsNone(chat_imports.context(self.store, "Busca en mis chats algo sobre astronautas"))  # Nothing found.
        self.assertLessEqual(len(found["text"]), chat_imports.CONTEXT_LIMIT + 300)

    def test_a_chat_message_carries_the_fragments_and_shows_where_they_came_from(self):
        reply = self.chat.send({"project_id": 1, "conversation_id": str(uuid.uuid4()), "id": str(uuid.uuid4()), "provider": "ChatGPT",
                                "task": "Busca en mis chats de ChatGPT qué decidí del combo de Rhythm Runner."})
        self.assertIn("cuatro carriles", self.gpt.calls[-1]["prompt"])
        self.assertEqual(reply["imported_chats"][0]["title"], "Juego de ritmo")
        history = self.chat.history(1, reply["conversation_id"])["items"]
        self.assertEqual(history[-1]["imported_chats"][0]["provider"], "ChatGPT")

    def test_reading_a_chat(self):
        chat = self.imports.conversation("Claude", "cl-1")
        self.assertEqual((chat["title"], chat["total"], chat["messages"][0]["role"]), ("Código de DOBBY", 2, "user"))
        with self.assertRaises(ChatImportError):
            self.imports.conversation("Gemini", "cl-1")


class MonthlyTests(ImportFixture):
    def setUp(self):
        super().setUp()
        self.exports()
        self.started = []
        self.imports.start_review = lambda trigger="manual", chats=None: self.started.append(trigger)

    def at(self, day, hour=12):
        self.clock.moment = datetime(2026, 11, day, hour, tzinfo=timezone.utc)

    def test_waits_for_the_25th_and_for_both_exports(self):
        self.at(10)
        self.imports.scan()
        self.imports._maybe_review()
        self.assertEqual(self.started, [])  # Before the 25th: no reminder, no review.
        self.assertIsNone(self.imports.reminder())
        self.at(26)
        self.assertEqual([item["name"] for item in self.imports.reminder()["providers"]], ["ChatGPT", "Claude"])
        self.imports._maybe_review()
        self.assertEqual(self.started, [])  # This month's exports have not arrived yet.
        os.remove(self.downloads / "chatgpt-export.zip")
        write_zip(self.downloads / "chatgpt-nuevo.zip", {"conversations.json": [GAME]})
        self.imports.scan()
        self.assertEqual([item["name"] for item in self.imports.reminder()["providers"]], ["Claude"])
        self.imports._maybe_review()
        self.assertEqual(self.started, [])  # Only ChatGPT arrived.
        write_zip(self.downloads / "claude-nuevo.zip", {"conversations.json": [CLAUDE]})
        self.imports.scan()
        self.assertIsNone(self.imports.reminder())
        self.imports._maybe_review()
        self.assertEqual(self.started, ["mensual"])

    def test_the_last_day_at_six_reviews_whatever_arrived_and_never_twice(self):
        self.at(10)
        self.imports.scan()
        self.at(30, 17)
        self.imports._maybe_review()
        self.assertEqual(self.started, [])
        self.at(30, 18)
        self.imports._maybe_review()
        self.assertEqual(self.started, ["mensual"])
        with self.store.connection() as db:
            db.execute("INSERT INTO imported_reviews(id, month, trigger, status, created_at) VALUES('r', '2026-11', 'mensual', 'done', ?)", (self.jobs._now(),))
        self.imports._maybe_review()
        self.assertEqual(self.started, ["mensual"])

    def test_the_reminder_can_be_hidden_for_the_month(self):
        self.at(10)
        self.imports.scan()
        self.at(27)
        self.assertIsNotNone(self.imports.reminder())
        self.imports.hide_reminder()
        self.assertIsNone(self.imports.reminder())
        self.clock.moment = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
        self.assertIsNotNone(self.imports.reminder())


class ReviewTests(ImportFixture):
    def setUp(self):
        super().setUp()
        self.exports()
        self.imports.scan()

    def test_one_query_with_your_new_messages_and_proposals_wait_for_your_click(self):
        result = self.imports.review("manual")
        self.assertEqual(len(self.claude.calls), 1)
        self.assertEqual(self.gpt.calls, [])  # Claude first; ChatGPT only if Claude cannot.
        prompt = self.claude.calls[0]["prompt"]
        self.assertIn("{{owner}}: Decidí que Rhythm Runner tendrá cuatro carriles", prompt)
        self.assertIn("IA (contexto): Buena idea.", prompt)
        self.assertLess(prompt.count("Detalle largo de la IA."), 15)  # The AI's answers go cut short.
        self.assertNotIn("tortillas", prompt)  # 2025 history: searchable, not sent.
        self.assertIn("Rhythm Runner", prompt.split("## Chats")[0])  # The projects, so it names them right.
        review = self.imports.state()["review"]
        self.assertEqual((review["status"], review["provider"], review["chats"]), ("done", "Claude", 2))
        self.assertEqual([item["kind"] for item in review["actions"]], ["nota_proyecto", "pendiente_linkedin", "avance", "memoria"])
        self.assertEqual({item["status"] for item in review["actions"]}, {"proposed"})
        self.assertEqual(review["actions"][0]["source"], "ChatGPT · Juego de ritmo · 2026-11-16")
        self.assertEqual(self.imports.state()["pending"], {"chats": 0, "messages": 0})
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT provider, outcome FROM model_attempts WHERE request_id=?", ("chats-" + result["id"],)).fetchone()[:], ("Claude", "ok"))

    def test_yes_and_undo_use_dobbys_own_functions(self):
        self.imports.review("manual")
        review = self.imports.state()["review"]
        act = lambda identity, choice: self.imports.act({"review_id": review["id"], "action_id": identity, "choice": choice})["review"]["actions"]
        actions = act("1", "do")
        self.assertEqual((actions[0]["status"], actions[0]["project"]), ("done", "Rhythm Runner"))
        with self.store.connection() as db:
            note = db.execute("SELECT n.project_id, c.category FROM notes n JOIN note_context c ON c.note_id=n.id WHERE n.title='Cuatro carriles y combo musical'").fetchone()
        self.assertEqual((note["project_id"], note["category"]), (2, "proyectos"))  # Rhythm Runner's own memory.
        self.assertEqual(act("3", "do")[2]["status"], "done")
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT body FROM job_monthly_notes WHERE month='2026-11'").fetchone()["body"], "- Rhythm Runner: definido el sistema de combo")
        self.assertEqual(act("3", "undo")[2]["status"], "undone")
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT body FROM job_monthly_notes WHERE month='2026-11'").fetchone()["body"], "")
        memory = act("4", "do")[3]
        self.assertEqual(memory["status"], "done")
        with self.store.connection() as db:
            self.assertIsNone(db.execute("SELECT project_id FROM notes WHERE title='Prefiere código legible'").fetchone()["project_id"])  # General: no project named.
        self.assertEqual(act("1", "undo")[0]["status"], "undone")
        with self.store.connection() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM notes WHERE title='Cuatro carriles y combo musical'").fetchone())

    def test_low_quota_and_nothing_new_cost_nothing(self):
        with patch("workbench.quota.minimum_remaining", return_value=5):
            self.imports.review("mensual")
        review = self.imports.state()["review"]
        self.assertEqual(review["status"], "skipped")
        self.assertIn("menos del 10 %", review["message"])
        self.assertEqual((self.claude.calls, self.gpt.calls), ([], []))
        self.assertEqual(self.imports.state()["pending"]["chats"], 2)  # Still waiting.
        self.imports.review("manual")
        self.imports.review("manual")
        self.assertEqual(self.imports.state()["review"]["status"], "no_news")
        self.assertEqual(len(self.claude.calls), 1)

    def test_an_answer_without_the_format_keeps_the_chats_pending(self):
        self.claude.answer = "Lo siento, no puedo."
        self.imports.review("manual")
        review = self.imports.state()["review"]
        self.assertEqual((review["status"], review["actions"]), ("error", []))
        self.assertEqual(self.imports.state()["pending"]["chats"], 2)

    def test_the_packet_has_a_size_limit_and_leaves_the_rest_for_later(self):
        with patch.object(chat_imports, "PACKET_LIMIT", 260):
            text, covered, left = self.imports.packet()
        self.assertLessEqual(len(text), 260)
        self.assertEqual(list(covered.values()), [1])  # The newest chat, only as far as it fit.
        self.assertEqual(left, 2)  # That one, partly read, and the other one wait for the next review.

    def test_chosen_chats_are_read_whole(self):
        self.imports.review("elegidos", [("ChatGPT", "gpt-2")])
        self.assertIn("{{owner}}: ¿Cómo hago tortillas de maíz?", self.claude.calls[0]["prompt"])
        self.assertEqual(self.imports.state()["review"]["trigger"], "elegidos")
        with self.assertRaises(ChatImportError):
            self.imports.start_review("manual", [["Gemini", "x"]])


class HttpTests(ImportFixture):
    """The routes of Chats → ChatGPT y Claude, through the real request handler."""
    def request(self, method, path, data=None):
        from types import SimpleNamespace
        from app import Handler
        from test_workbench import MemorySocket
        body = b"" if data is None else json.dumps(data).encode()
        raw = (f"{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\nContent-Type: application/json\r\n"
               f"X-Workbench-Token: t\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body
        sock = MemorySocket(raw)
        with patch.object(Handler, "imports_service", return_value=self.imports):
            Handler(sock, ("127.0.0.1", 1), SimpleNamespace(server_address=("127.0.0.1", 8765)), store=self.store, csrf="t")
        head, payload = bytes(sock.output).split(b"\r\n\r\n", 1)
        return int(head.split(b" ")[1]), json.loads(payload)

    def test_state_search_read_and_errors(self):
        self.exports()
        self.imports.scan()
        code, state = self.request("GET", "/api/imports")
        self.assertEqual((code, state["counts"]), (200, {"ChatGPT": 2, "Claude": 1}))
        code, found = self.request("GET", "/api/imports/search?q=" + "c%C3%B3digo")
        self.assertEqual((code, found["items"][0]["id"]), (200, "cl-1"))
        code, chat = self.request("GET", "/api/imports/chat?provider=Claude&id=cl-1")
        self.assertEqual((code, chat["total"]), (200, 2))
        code, error = self.request("GET", "/api/imports/chat?provider=Claude&id=nada")
        self.assertEqual((code, error["error"]), (400, "Ese chat no existe."))
        code, error = self.request("POST", "/api/imports/settings", {"folder": "", "watch": True})
        self.assertEqual(code, 400)
        code, hidden = self.request("POST", "/api/imports/reminder", {})
        self.assertEqual(code, 200)


if __name__ == "__main__":
    unittest.main()
