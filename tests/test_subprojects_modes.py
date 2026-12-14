"""Proyectos dentro de proyectos y modos personalizados (0.1.75)."""
import base64
import json
import sqlite3
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

from app import Handler
from test_project_knowledge import Fixture as KnowledgeFixture
from test_workbench import MemorySocket
from workbench.core import MAX_PROJECT_DEPTH, Store
from workbench.modes import ModeError


def b64(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


class Fixture(KnowledgeFixture):
    """The project tests' store and chat (FakeProvider records every prompt), plus the PC's routes."""
    token = "test-only-token"

    def request(self, method, path, data=None):
        body = b"" if data is None else json.dumps(data).encode()
        headers = {"Host": "127.0.0.1:8765", "Content-Type": "application/json", "Content-Length": str(len(body)), "X-Workbench-Token": self.token}
        raw = f"{method} {path} HTTP/1.0\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
        sock = MemorySocket(raw.encode() + body)
        Handler(sock, ("127.0.0.1", 12345), SimpleNamespace(server_address=("127.0.0.1", 8765)), store=self.store, csrf=self.token, chat=self.chat)
        head, payload = bytes(sock.output).split(b"\r\n\r\n", 1)
        return int(head.split(b" ")[1]), json.loads(payload)

    def setUp(self):
        super().setUp()
        self.master = self.store.create_project("Maestría", "Terminar la maestría con buenas notas.")
        self.stats = self.store.create_project("Estadística", "Aprobar Estadística.", parent_id=self.master)

    def mode(self, name):
        return next(item for item in self.store.modes.list() if item["name"] == name)


class Subprojects(Fixture, unittest.TestCase):
    def project(self, identifier):
        return next(item for item in self.store.projects() if item["id"] == identifier)

    def test_a_project_inside_another_knows_its_place(self):
        self.assertEqual(self.project(self.stats)["parent_id"], self.master)
        self.assertEqual(self.project(self.stats)["path"], "Maestría › Estadística")
        self.assertEqual((self.project(self.master)["depth"], self.project(self.stats)["depth"]), (0, 1))
        self.assertEqual(self.store.project_path(self.stats), "Maestría › Estadística")

    def test_moving_never_makes_a_loop_or_goes_too_deep_and_can_go_back_to_the_top(self):
        topic = self.store.create_project("Regresión", "Entender la regresión.", parent_id=self.stats)
        self.assertEqual(self.project(topic)["path"], "Maestría › Estadística › Regresión")
        self.assertEqual(MAX_PROJECT_DEPTH, 3)
        with self.assertRaisesRegex(ValueError, "Caben 3 niveles"):
            self.store.create_project("Muy abajo", "Uno de más.", parent_id=topic)
        with self.assertRaisesRegex(ValueError, "dentro de sí mismo"):
            self.store.move_project(self.master, topic)
        with self.assertRaisesRegex(ValueError, "dentro de sí mismo"):
            self.store.move_project(self.master, self.master)
        other = self.store.create_project("Inglés", "C1.")
        with self.assertRaisesRegex(ValueError, "Caben 3 niveles"):  # Maestría has 3 levels: it cannot go under another.
            self.store.move_project(self.master, other)
        moved = self.store.move_project(self.stats, None)
        self.assertEqual((moved["parent_id"], moved["path"]), (None, "Estadística"))
        self.assertEqual(self.project(topic)["path"], "Estadística › Regresión")  # Its subprojects went with it.
        self.assertEqual(self.store.move_project(self.stats, other)["path"], "Inglés › Estadística")
        general = next(item["id"] for item in self.store.projects(include_general=True) if item["kind"] == "general")
        for wrong in (lambda: self.store.move_project(general, self.master), lambda: self.store.create_project("X", "Y", parent_id=general),
                      lambda: self.store.create_project("X", "Y", parent_id=999)):
            with self.assertRaises(ValueError):
                wrong()

    def test_a_class_uses_the_masters_instructions_and_files_and_its_own(self):
        self.store.knowledge.save_instructions(self.master, "Citas en APA 7.")
        self.store.knowledge.upload(self.master, "Reglas", "calendario.md", b64("Entregas los viernes."))
        self.store.knowledge.save_instructions(self.stats, "Usa R, no Python.")
        self.store.knowledge.upload(self.stats, "", "temario.md", b64("Tema 3: regresión."))
        result = self.send("¿Qué tengo que entregar?", str(uuid.uuid4()), project=self.stats)
        prompt = self.provider.calls[-1]["prompt"]
        self.assertIn("# Proyecto\nMaestría › Estadística\nDentro de «Maestría»: Terminar la maestría con buenas notas.\nAprobar Estadística.", prompt)
        above, own = prompt.index("# Instrucciones de «Maestría»"), prompt.index("# Instrucciones del proyecto")
        self.assertLess(above, own)
        self.assertIn("Citas en APA 7.", prompt); self.assertIn("Usa R, no Python.", prompt)
        self.assertIn("## «Maestría»/Reglas/calendario.md\nEntregas los viernes.", prompt)
        self.assertIn("## temario.md\nTema 3: regresión.", prompt)
        self.assertEqual(result["knowledge"]["from_above"], ["Maestría"])
        # The master project itself never sees its classes' things.
        self.send("Hola", str(uuid.uuid4()), project=self.master)
        self.assertNotIn("Usa R, no Python.", self.provider.calls[-1]["prompt"])
        state = self.store.knowledge.state(self.stats)
        self.assertEqual(state["inherited"], [{"id": self.master, "name": "Maestría", "instructions": True, "files": 1}])
        self.assertEqual(state["project"]["parent_id"], self.master)

    def test_routes_create_inside_and_move(self):
        code, made = self.request("POST", "/api/projects", {"name": "Finanzas", "goal": "Aprobar Finanzas.", "parent_id": self.master})
        self.assertEqual(code, 200)
        self.assertEqual(self.project(made["id"])["path"], "Maestría › Finanzas")
        code, moved = self.request("POST", "/api/projects/move", {"id": made["id"], "parent_id": None})
        self.assertEqual((code, moved["path"]), (200, "Finanzas"))
        code, error = self.request("POST", "/api/projects/move", {"id": self.master, "parent_id": self.stats})
        self.assertEqual(code, 400); self.assertIn("dentro de sí mismo", error["error"])
        code, state = self.request("GET", "/api/state")
        self.assertEqual({item["name"] for item in state["custom_modes"]}, {"Aprender", "Harto"})
        self.assertEqual(next(item for item in state["projects"] if item["id"] == self.stats)["path"], "Maestría › Estadística")

    def test_an_old_database_gets_the_new_columns_and_the_two_modes_once(self):
        path = Path(self.tmp.name) / "vieja.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY, name TEXT NOT NULL, goal TEXT NOT NULL)")
            db.execute("INSERT INTO projects(name,goal) VALUES('DOBBY','Cerebro')")
        store = Store(path)
        self.assertEqual([item["name"] for item in store.modes.list()], ["Aprender", "Harto"])
        project = store.projects()[0]
        self.assertEqual((project["parent_id"], project["default_mode"], project["start_mode"]), (None, "", ""))
        store.modes.delete(store.modes.list()[0]["id"])
        self.assertEqual([item["name"] for item in Store(path).modes.list()], ["Harto"])  # A deleted mode never comes back.


class CustomModes(Fixture, unittest.TestCase):
    def test_learn_and_fed_up_come_ready_and_can_be_edited(self):
        learn, fed_up = self.mode("Aprender"), self.mode("Harto")
        self.assertEqual((learn["icon"], fed_up["icon"]), ("📚", "😤"))
        self.assertIn("pistas", learn["rules"]); self.assertIn("completa y directa", fed_up["rules"])
        saved = self.store.modes.save("  Aprender   ya ", "Solo pistas. Nunca código completo.", "🧠", learn["id"])
        self.assertEqual((saved["name"], saved["rules"], saved["icon"]), ("Aprender ya", "Solo pistas. Nunca código completo.", "🧠"))
        for name, rules in (("", "x"), ("Algo", "  "), ("Normal", "x"), ("elfo libre", "x"), ("harto", "x"), ("x" * 41, "y"), ("Uno", "y" * 4001)):
            with self.assertRaises(ModeError):
                self.store.modes.save(name, rules)
        with self.assertRaises(ModeError):
            self.store.modes.get(999)

    def test_the_rules_replace_the_usual_way_of_working_and_the_answer_says_which_mode(self):
        learn = self.mode("Aprender")
        chat = str(uuid.uuid4())
        result = self.send("Resuelve la integral de x^2", chat, project=self.stats, custom_mode=learn["id"])
        prompt = self.provider.calls[-1]["prompt"]
        self.assertIn("# Forma de trabajar: modo «Aprender»", prompt)
        self.assertIn("Respétalas por encima de cualquier otra forma de trabajar", prompt)
        self.assertIn(learn["rules"], prompt)
        self.assertNotIn("Responde a la tarea de forma directa y útil", prompt)
        self.assertEqual(result["custom_mode"], {"id": learn["id"], "name": "Aprender", "icon": "📚"})
        # «Ya me harté»: the next message in the same chat changes mode.
        fed_up = self.mode("Harto")
        self.send("Ya dime la respuesta", chat, project=self.stats, custom_mode=fed_up["id"])
        prompt = self.provider.calls[-1]["prompt"]
        current = prompt[prompt.rindex("# Forma de trabajar"):]
        self.assertTrue(current.startswith("# Forma de trabajar: modo «Harto»"))
        self.assertIn("si antes en el chat había otro modo, ya no aplica", current)
        # The chat remembers which mode each answer used (name and icon, never the rules).
        saved = self.chat.history(self.stats, chat)
        answers = [item for item in saved["items"] if item["role"] == "assistant"]
        self.assertEqual([item["custom_mode"]["name"] for item in answers], ["Aprender", "Harto"])
        self.assertNotIn("rules", answers[0]["custom_mode"])
        # Normal stays exactly as before.
        plain = self.send("Hola", str(uuid.uuid4()))
        self.assertIsNone(plain.get("custom_mode"))
        self.assertIn("# Forma de trabajar\n", self.provider.calls[-1]["prompt"])

    def test_a_mode_goes_with_elfo_libre_and_must_exist(self):
        # 0.1.104: «Tu modo» and Normal / free mode are two separate choices: free mode + Harto is a valid message.
        harto = self.mode("Harto")["id"]
        try:
            answer = self.send("Hola", str(uuid.uuid4()), custom_mode=harto, persona="elfo")
        except ValueError as error:
            self.assertNotIn("no va junto", str(error))
        else:
            self.assertEqual(answer.get("custom_mode", {}).get("name"), "Harto")
        with self.assertRaises(ValueError):
            self.send("Hola", str(uuid.uuid4()), custom_mode=999)
        with self.assertRaises(ValueError):
            self.send("Hola", str(uuid.uuid4()), custom_mode="Harto")

    def test_a_project_starts_in_its_mode_and_its_classes_follow_it(self):
        learn, fed_up = self.mode("Aprender"), self.mode("Harto")
        self.store.set_project_mode(self.master, f"mode:{learn['id']}")
        projects = {item["id"]: item for item in self.store.projects()}
        self.assertEqual((projects[self.master]["start_mode"], projects[self.stats]["start_mode"]), (f"mode:{learn['id']}",) * 2)
        self.assertEqual(self.store.set_project_mode(self.stats, f"mode:{fed_up['id']}")["start_mode"], f"mode:{fed_up['id']}")
        self.assertEqual(self.store.set_project_mode(self.stats, "")["start_mode"], f"mode:{learn['id']}")  # Back to the one above.
        for wrong in ("mode:999", "harto", "mode:0", "elfo"):
            with self.assertRaises(ValueError):
                self.store.set_project_mode(self.stats, wrong)
        # Deleting the mode: the projects that started with it start in Normal.
        gone = self.store.modes.delete(learn["id"])
        self.assertEqual(gone["projects"], 1)
        self.assertEqual({item["id"]: item["start_mode"] for item in self.store.projects()}[self.stats], "")

    def test_mode_routes(self):
        code, made = self.request("POST", "/api/modes", {"name": "Examen", "icon": "📝", "rules": "Hazme preguntas tipo examen."})
        self.assertEqual((code, made["name"]), (200, "Examen"))
        code, edited = self.request("POST", "/api/modes", {"id": made["id"], "name": "Examen", "icon": "📝", "rules": "Diez preguntas."})
        self.assertEqual(edited["rules"], "Diez preguntas.")
        self.assertEqual(self.request("POST", "/api/projects/mode", {"id": self.master, "mode": f"mode:{made['id']}"})[1]["start_mode"], f"mode:{made['id']}")
        self.assertEqual(self.request("POST", "/api/modes/delete", {"id": made["id"]})[1], {"id": made["id"], "deleted": True, "projects": 1})
        code, error = self.request("POST", "/api/modes", {"name": "Normal", "rules": "x"})
        self.assertEqual(code, 400); self.assertIn("ya existen", error["error"])



class ModeGroups(Fixture, unittest.TestCase):
    """0.1.82: modes in groups, like Grok: Estudio (Aprender, Harto), and others the owner makes (Fitness/Salud…)."""

    def test_study_comes_with_learn_and_fed_up(self):
        groups = self.store.modes.groups()
        self.assertEqual([(item["name"], item["icon"]) for item in groups], [("Estudio", "📚")])
        self.assertEqual(groups[0]["modes"], [self.mode("Aprender")["id"], self.mode("Harto")["id"]])
        self.assertEqual(self.mode("Harto")["group_id"], groups[0]["id"])

    def test_a_database_of_0_1_81_gets_the_groups_once(self):
        path = Path(self.tmp.name) / "de-0181.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE custom_modes (id INTEGER PRIMARY KEY, name TEXT NOT NULL, icon TEXT NOT NULL DEFAULT '', rules TEXT NOT NULL, "
                       "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
            for name in ("Aprender", "Examen", "Harto"):
                db.execute("INSERT INTO custom_modes(name,icon,rules,created_at,updated_at) VALUES(?,?,?,?,?)", (name, "", "reglas", "x", "x"))
        store = Store(path)
        study = store.modes.groups()
        self.assertEqual((study[0]["name"], study[0]["modes"]), ("Estudio", [1, 3]))  # Examen stays alone.
        store.modes.delete_group(study[0]["id"])
        self.assertEqual(Store(path).modes.groups(), [])  # Opening again does not bring it back.
        self.assertEqual([item["group_id"] for item in Store(path).modes.list()], [None, None, None])

    def test_carlos_makes_a_group_puts_modes_in_it_and_takes_it_away(self):
        fitness = self.store.modes.save_group("  Fitness/Salud ", "💪")
        self.assertEqual((fitness["name"], fitness["icon"], fitness["modes"]), ("Fitness/Salud", "💪", []))
        coach = self.store.modes.save("Entrenador", "Rutinas cortas, con series y descansos.", "🏋️", group_id=fitness["id"])
        self.assertEqual(coach["group_id"], fitness["id"])
        kept = self.store.modes.save("Entrenador", "Rutinas de 30 minutos.", "🏋️", coach["id"])  # Without group_id: stays in its group.
        self.assertEqual(kept["group_id"], fitness["id"])
        self.assertIsNone(self.store.modes.save("Entrenador", "Rutinas.", "🏋️", coach["id"], group_id=None)["group_id"])
        for name in ("", "estudio", "Normal", "x" * 31):
            with self.subTest(name=name), self.assertRaises(ModeError):
                self.store.modes.save_group(name)
        with self.assertRaises(ModeError):
            self.store.modes.save("Otro", "reglas", group_id=999)
        study = self.store.modes.groups()[0]
        self.assertEqual(self.store.modes.delete_group(study["id"]), {"id": study["id"], "deleted": True, "modes": 2})
        self.assertIsNone(self.mode("Aprender")["group_id"])  # The modes stay, without a group.
        with self.assertRaises(ModeError):
            self.store.modes.delete_group(study["id"])

    def test_group_routes_and_the_state(self):
        code, made = self.request("POST", "/api/modes/group", {"name": "Fitness/Salud", "icon": "💪"})
        self.assertEqual((code, made["name"]), (200, "Fitness/Salud"))
        code, mode = self.request("POST", "/api/modes", {"name": "Nutrición", "rules": "Ideas de comidas con proteína.", "group_id": made["id"]})
        self.assertEqual((code, mode["group_id"]), (200, made["id"]))
        code, state = self.request("GET", "/api/state")
        self.assertEqual([item["name"] for item in state["mode_groups"]], ["Estudio", "Fitness/Salud"])
        self.assertEqual(self.request("POST", "/api/modes/group/delete", {"id": made["id"]})[1], {"id": made["id"], "deleted": True, "modes": 1})


if __name__ == "__main__":
    unittest.main()
