"""DOBBY en el celular (0.1.63): la cuenta del juego en JavaScript da lo mismo que la de Python, y la
sincronización por la carpeta de Google Drive (workbench/mobile.py), con carpetas temporales y sin internet."""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import uuid

from test_chat import FakeProvider
from test_jobs import PROFILE
from workbench.chat import ChatError, ChatService
from workbench.core import Store
from workbench.job_game import JobGame, compute, monday, present, rules_for, week_of, london_start
from workbench.jobs import JobSearch, london
from workbench import mobile
from workbench.mobile import MobileError, MobileSync, task_id

ROOT = Path(__file__).resolve().parent.parent
MONDAY = datetime(2026, 11, 23, 10, tzinfo=timezone.utc)


def run_js(payload):
    result = subprocess.run(["node", str(ROOT / "tests" / "movil_parity.cjs")], input=json.dumps(payload), capture_output=True,
                            text=True, encoding="utf-8", timeout=60)
    if result.returncode:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


@unittest.skipUnless(shutil.which("node"), "Hace falta Node.js para comparar con la cuenta del celular.")
class SameCountOnThePhone(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="movil-", dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.count = 0

    def game(self, name, moment):
        store = Store(Path(self.tmp.name) / f"{name}.sqlite3"); store.seed()
        clock = {"now": moment}
        game = JobGame(store, lambda: clock["now"])
        game.state()
        return game, clock

    def send(self, game, identifier=None):
        self.count += 1
        identifier = identifier or f"v{self.count}"
        game.on_state({"id": identifier, "title": "Puesto " + identifier, "employer": "Empresa"}, "interesa", "enviada")
        return identifier

    def case(self, game, clock, extra=()):
        copy = game.export()
        events = copy["events"] + list(extra)
        today = london(clock["now"]).date()
        rewards = game.state()["rewards"]
        tasks = [{key: task[key] for key in ("id", "name", "coins", "every", "section", "times", "extra", "days")}
                 for task in copy["tasks"] if not task["deleted_at"]]
        sections = [{key: item[key] for key in ("id", "name", "icon", "position")} for item in copy["sections"] if not item["deleted_at"]]
        parsed = [{**event, "detail": json.loads(event["detail"]) if isinstance(event["detail"], str) else event["detail"]} for event in events]
        expected = present(compute(parsed, copy["rules"], date.fromisoformat(copy["started_week"]), today),
                           rules_for(copy["rules"], monday(today)), rewards, today, tasks=tasks, sections=sections)
        return {"events": events, "versions": copy["rules"], "started": copy["started_week"], "today": today.isoformat(), "rewards": rewards,
                "tasks": tasks, "sections": sections}, json.loads(json.dumps(expected))

    def scenarios(self):
        cases = []
        # Months of play: the goal rises, a protector saves a week, cash and rewards, a CV undone after spending.
        game, clock = self.game("largo", MONDAY)
        for week in range(4):
            clock["now"] = MONDAY + timedelta(weeks=week, hours=week)
            self.send(game)
        clock["now"] = MONDAY + timedelta(weeks=4); first = self.send(game); self.send(game)
        game.redeem({"shield": True})
        clock["now"] = MONDAY + timedelta(weeks=6, days=4)
        game.save_reward({"name": "Cena fuera", "price": 300})
        game.redeem({"reward_id": game.state()["rewards"][0]["id"]})
        spent = game.redeem({"pounds": "1.255"})["event"]
        game.undo(spent["id"])
        game.on_state({"id": first, "title": "x", "employer": "y"}, "enviada", "interesa")
        game.on_state({"id": "p1", "title": "Prep", "employer": "Z"}, "interesa", "preparada")
        cases.append(self.case(game, clock))
        # British summer time: Sunday 23:30 UTC is already Monday in London.
        game, clock = self.game("verano", datetime(2027, 3, 22, 9, tzinfo=timezone.utc))
        for moment in ("2027-03-28T00:30:00+00:00", "2027-03-28T23:30:00+00:00", "2027-04-04T22:59:00+00:00", "2027-10-31T00:30:00+00:00"):
            clock["now"] = datetime.fromisoformat(moment); self.send(game)
        clock["now"] = datetime(2027, 11, 3, 12, tzinfo=timezone.utc)
        cases.append(self.case(game, clock))
        # New rules from one week on, an odd rate for pounds and a negative balance after an undo.
        game, clock = self.game("reglas", MONDAY)
        early = self.send(game); game.redeem({"pounds": "1.5"})
        clock["now"] = MONDAY + timedelta(weeks=1)
        game.save_rules({"cv_sent": 70, "goal_start": 2, "coins_per_pound": 3, "weekly_goal": 0})
        last = self.send(game); self.send(game)
        game.on_state({"id": last, "title": "x", "employer": "y"}, "enviada", "nueva")
        game.on_state({"id": early, "title": "x", "employer": "y"}, "enviada", "interesa")  # Spent, then undone: below zero.
        clock["now"] = MONDAY + timedelta(weeks=3, days=6)
        cases.append(self.case(game, clock))
        # Two devices joined, plus the stored bonuses an older DOBBY left behind.
        game, clock = self.game("dos", MONDAY)
        phone, phone_clock = self.game("celular", MONDAY + timedelta(hours=1))
        self.send(game, "same"); self.send(phone, "same"); self.send(phone, "solo-celular")
        game.merge(phone.export())
        legacy = [{"id": "viejo", "created_at": MONDAY.isoformat(), "device": "pc-viejo", "kind": "earn", "reason": "weekly_goal",
                   "coins": 50, "ref": "2026-11-23", "week": "2026-11-23", "detail": "{}"},
                  {"id": "viejo-2", "created_at": MONDAY.isoformat(), "device": "pc-viejo", "kind": "shield_used", "reason": "shield_used",
                   "coins": 0, "ref": "2026-11-16", "week": "2026-11-23", "detail": "{}"}]
        cases.append(self.case(game, clock, legacy))
        # 0.1.71: weeks with LinkedIn topics pending ask for a post; a post that came later carries the bonus.
        game, clock = self.game("linkedin", MONDAY)
        game.sync_linkedin(2)
        clock["now"] = MONDAY + timedelta(weeks=1); game.sync_linkedin(2); self.send(game)
        clock["now"] = MONDAY + timedelta(weeks=1, days=2); game.on_post("draft:a", "Post A")
        clock["now"] = MONDAY + timedelta(weeks=2); game.sync_linkedin(1); self.send(game)  # No post: the week fails.
        clock["now"] = MONDAY + timedelta(weeks=3); game.sync_linkedin(1); self.send(game); game.sync_linkedin(0)  # No topics left.
        clock["now"] = MONDAY + timedelta(weeks=4, hours=2); game.sync_linkedin(3); game.on_post("project:p", "P")
        clock["now"] = MONDAY + timedelta(weeks=4, hours=3); game.undo_post("project:p")
        cases.append(self.case(game, clock))
        # 0.1.72: tasks of each day, week and once; days in a row (with a gap); one undone; the phone marked one too.
        game, clock = self.game("tareas", MONDAY)
        for name, coins, every in (("Gym", 30, "dia"), ("Estudiar inglés", 40, "dia"), ("Limpiar el cuarto", 60, "semana"), ("Hacer el CV", 200, "una")):
            game.save_task({"name": name, "coins": coins, "every": every})
        ids = {task["name"]: task["id"] for task in game.state()["tasks"]}
        for day in (0, 1, 2, 4, 5):
            clock["now"] = MONDAY + timedelta(days=day, hours=1)
            game.do_task(ids["Gym"])
        clock["now"] = MONDAY + timedelta(days=5, hours=2); game.do_task(ids["Limpiar el cuarto"]); slip = game.do_task(ids["Estudiar inglés"])
        game.undo(slip["changes"][0]["id"])
        clock["now"] = MONDAY + timedelta(days=8, hours=1); game.do_task(ids["Hacer el CV"]); self.send(game)
        game.delete_task(ids["Estudiar inglés"])
        twin = dict(game.export()["events"][-2]); twin.update({"id": "phone-twin", "device": "celular-1", "created_at": "2026-12-01T20:00:00+00:00"})
        cases.append(self.case(game, clock, extra=[twin]))
        # 0.1.80: sections (one deleted, one of his own), 3 times a day, extra times, twice a week and mass on Sundays.
        game, clock = self.game("secciones", MONDAY)
        game.save_section({"name": "Estudio", "icon": "📚"})
        for name, data in (("Dientes", {"coins": 3, "times": 3, "section": "salud"}), ("Gym", {"extra": True, "section": "salud"}),
                           ("Correr", {"every": "semana", "times": 2, "section": "salud"}), ("Misa", {"every": "dias", "days": [6], "section": "emocional"}),
                           ("Inglés", {"every": "dias", "days": [0, 2, 4], "times": 2, "section": "trabajo"}), ("Leer", {"section": "trabajo"})):
            game.save_task({"name": name, "coins": 30, "every": "dia", **data})
        ids = {task["name"]: task["id"] for task in game.state()["tasks"]}
        for day, names in ((0, ["Dientes"] * 3 + ["Gym", "Gym", "Inglés", "Inglés", "Correr"]), (1, ["Dientes", "Gym", "Leer"]),
                           (2, ["Dientes"] * 3 + ["Correr", "Inglés"]), (6, ["Misa", "Gym"]), (7, ["Dientes"] * 2 + ["Inglés", "Inglés"]),
                           (9, ["Gym", "Gym", "Gym"])):
            for index, name in enumerate(names):
                clock["now"] = MONDAY + timedelta(days=day, minutes=index)
                game.do_task(ids[name])
        slip = game.export()["events"][-1]; game.undo(slip["id"])
        game.delete_section("trabajo")
        clock["now"] = MONDAY + timedelta(days=13, hours=3)  # A Sunday: mass is due again.
        cases.append(self.case(game, clock))
        clock["now"] = MONDAY + timedelta(days=9, hours=5)  # The same, seen on a Wednesday.
        cases.append(self.case(game, clock))
        # Nothing yet: the first day.
        game, clock = self.game("nuevo", MONDAY + timedelta(days=5))
        cases.append(self.case(game, clock))
        return cases

    def test_the_phone_counts_exactly_like_the_pc(self):
        cases = self.scenarios()
        answer = run_js({"cases": [case for case, _ in cases]})
        for index, ((_, expected), got) in enumerate(zip(cases, answer["states"])):
            with self.subTest(case=index):
                self.assertEqual(got, expected)
        self.assertGreater(cases[0][1]["streak"]["best"], 3)  # The scenarios really reach the interesting rules.
        self.assertIn("protegida", [week["status"] for week in cases[0][1]["weeks"]])
        self.assertLess(cases[2][1]["balance"], 0)

    def test_weeks_and_pounds_are_read_the_same(self):
        moments = ["2026-03-29T00:30:00+00:00", "2026-03-29T01:30:00+00:00", "2026-10-25T00:30:00+00:00", "2026-10-25T23:59:59+00:00",
                   "2027-07-04T23:30:00+00:00", "2026-11-29T23:59:59+00:00", "2026-11-30T00:00:00+00:00", "2028-02-29T12:00:00+00:00"]
        pounds = ["2.505", "2.515", "0,456", "£3", "1.2349", ".5", "abc", "", "-1"]
        answer = run_js({"cases": [], "moments": moments, "pounds": pounds})
        for moment, got in zip(moments, answer["moments"]):
            with self.subTest(moment=moment):
                week = week_of(moment)
                day = london(datetime.fromisoformat(moment)).date()
                self.assertEqual(got, {"week": week.isoformat(), "start": london_start(day).isoformat(timespec="seconds")})
        self.assertEqual(answer["pounds"], [250, 252, 46, 300, 123, 50, None, None, None])


class DriveFixture(unittest.TestCase):
    """A temporary folder plays Google Drive for desktop; the phone is a JSON file written by hand."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="movil-drive-")  # Outside DOBBY's folder, like the real Drive.
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.drive = base / "G" / "Mi unidad" / "Proyectos"; self.drive.mkdir(parents=True)
        self.data = base / "data"; self.data.mkdir()
        (self.data / "respaldo-destino.txt").write_text(str(self.drive), encoding="utf-8")
        (self.data / "empleo").mkdir(); (self.data / "empleo" / "perfil.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        self.store = Store(self.data / "workbench.sqlite3"); self.store.seed()
        self.moment = MONDAY
        def no_network(*args, **kwargs): raise AssertionError("Sync is local: Google Drive moves the files")
        self.jobs = JobSearch(self.store, ChatService(self.store, providers={"ChatGPT": FakeProvider()}), self.data / "empleo",
                              fetch=no_network, clock=lambda: self.moment)
        self.mobile = MobileSync(self.store, self.jobs, ROOT, self.data, clock=lambda: self.moment, find=lambda: None)
        item = {"title": "PLC Technician", "employer": "Hull Robotics", "location": "Hull", "url": "https://example.org/plc", "source": "Prueba local",
                "description": "Part time PLC work. Closing date: 5 December 2026"}
        self.vacancy = self.jobs._store_found("fixture", [item], self.jobs.criteria(), london(self.moment).date())[0][0]
        self.folder = self.drive / "DOBBY-celular"

    def pc(self):
        return json.loads((self.folder / "datos" / "pc.json").read_text(encoding="utf-8"))

    def phone(self, **parts):
        mine = {"format": "dobby-celular-1", "device": "celular-prueba", "events": [], "vacancy_changes": [], "applications": [],
                "rewards": [], "rules": [], "appearance": None, "saved_at": (self.moment + timedelta(minutes=5)).isoformat()}
        mine.update(parts)
        (self.folder / "datos" / "celular.json").write_text(json.dumps(mine), encoding="utf-8")

    def earn(self, identifier, ref, at, coins=100, reason="cv_sent"):
        return {"id": identifier, "created_at": at, "device": "celular-prueba", "kind": "earn", "reason": reason, "coins": coins,
                "ref": ref, "week": "2026-11-23", "detail": {"title": "Puesto", "employer": "Empresa"}}



class ThroughDrive(DriveFixture):
    def test_your_own_app_is_built_with_the_logo_and_the_google_code_knows_its_address(self):
        # 0.1.73: the phone app on its own page (GitHub Pages): icon, manifest, offline copy; no D, no white strip.
        target = Path(self.tmp.name) / "dobby-celular-web"
        built = self.mobile.build_own_app(str(target))
        self.assertEqual(built["files"], [".nojekyll", "iconos/dobby-180.png", "iconos/dobby-192.png", "iconos/dobby-512.png",
                                          "index.html", "manifest.webmanifest", "sw.js", "version.json"])
        page = (target / "index.html").read_text(encoding="utf-8")
        for piece in ('rel="apple-touch-icon" href="iconos/dobby-180.png"', 'rel="manifest"', 'content="black-translucent"',
                      'src="iconos/dobby-192.png"', 'id="m-connect"', "DobbyJuego"):
            self.assertIn(piece, page)
        self.assertNotIn("__LOGO__", page); self.assertNotIn("<!--WEB-->", page); self.assertNotIn(">D</div>", page)
        manifest = json.loads((target / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual((manifest["display"], manifest["start_url"]), ("standalone", "./"))
        self.assertEqual([item["url"] for item in manifest["shortcuts"]], ["./?app=racha", "./?app=tareas", "./?app=empleo"])
        self.assertIn(built["version"], (target / "sw.js").read_text(encoding="utf-8"))
        self.assertEqual((target / "iconos" / "dobby-512.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        # Google's page in Drive also shows the logo now (inside the page: it cannot have files next to it).
        self.mobile.activate()
        drive_page = (self.folder / "app" / "index.html").read_text(encoding="utf-8")
        self.assertIn('class="m-mark m-logo" src="data:image/png;base64,', drive_page); self.assertNotIn("apple-touch-icon", drive_page)
        for html in (page, drive_page):
            self.assertEqual(html.count('url("data:image/webp;base64,'), 2)
            self.assertNotIn('url("ilustraciones/', html)
            for card in ("01","02","03","04","05","12"):
                for finish in ("normal","cromatica"):
                    self.assertIn(f'"{card}-{finish}": "data:image/webp;base64,', html)
            self.assertNotIn('"ilustraciones/cartas/', html)
        # Its address goes into the Google code, so crearLlave e-mails a link that opens your app.
        self.assertIn("var APP_WEB = '';", self.mobile.status()["script"])
        status = self.mobile.save_own_app("https://carlos.github.io/dobby-celular")
        self.assertEqual(status["own_app"], "https://carlos.github.io/dobby-celular/")
        self.assertIn("var APP_WEB = 'https://carlos.github.io/dobby-celular/';", status["script"])
        for wrong in ("http://carlos.github.io/x/", "https://script.google.com/macros/s/abc/exec", "javascript:alert(1)", "https://carlos.github.io/a b/"):
            with self.assertRaises(MobileError):
                self.mobile.save_own_app(wrong)
        self.assertIsNone(self.mobile.save_own_app("")["own_app"])
        with self.assertRaises(MobileError):  # Never into DOBBY's data.
            self.mobile.build_own_app(str(self.data / "web"))

    def test_tasks_made_and_done_on_the_phone_reach_the_pc(self):
        # 0.1.72: a task created on the phone and marked there; the PC keeps both and pays it once.
        self.mobile.activate()
        at = (self.moment + timedelta(minutes=2)).isoformat()
        task = {"id": "t-gym", "name": "Gym", "coins": 30, "every": "dia", "created_at": at, "updated_at": at, "deleted_at": None}
        day = london(self.moment).date().isoformat()
        done = {"id": "f-gym", "created_at": at, "device": "celular-prueba", "kind": "earn", "reason": "task", "coins": 30,
                "ref": "t-gym|" + day, "week": "2026-11-23", "detail": {"name": "Gym", "task": "t-gym", "period": day}}
        self.phone(tasks=[task], events=[done])
        self.mobile.sync()
        state = self.jobs.game.state()
        self.assertEqual([(item["name"], item["done"]) for item in state["tasks"]], [("Gym", True)])
        self.assertEqual((state["balance"], state["days"]["today"]), (30, True))
        self.assertEqual([item["id"] for item in self.pc()["game"]["tasks"]], ["t-gym"])  # And it goes back to the phone.
        self.mobile.sync(force=True)
        self.assertEqual(self.jobs.game.state()["balance"], 30)  # Nothing twice.

    def test_activating_leaves_the_app_and_the_data_in_drive(self):
        self.assertEqual(self.mobile.status()["suggested"], str(self.folder))
        status = self.mobile.activate()
        self.assertTrue(status["active"] and status["found"]); self.assertIsNone(status["error"])
        html = (self.folder / "app" / "index.html").read_text(encoding="utf-8")
        version = json.loads((ROOT / "VERSION.json").read_text(encoding="utf-8-sig"))["version"]
        self.assertIn(f'window.DOBBY_APP_VERSION = "{version}"', html)
        self.assertNotIn("/*JUEGO*/", html); self.assertNotIn("__VERSION__", html)
        self.assertIn("DobbyJuego", html); self.assertIn('[data-scope="light-blue"]', html)
        pc = self.pc()
        self.assertEqual((pc["format"], pc["version"], pc["applied"]), ("dobby-pc-1", version, []))
        self.assertEqual([(item["id"], item["closing"], item["closing_from_ad"]) for item in pc["vacancies"]], [(self.vacancy, "2026-12-05", True)])
        self.assertEqual(pc["game"]["format"], "dobby-juego-1")
        self.assertNotIn("reed_key", json.dumps(pc))
        self.assertIn("script.google.com", status["script"]); self.assertIn("function guardar", status["script"])

    def test_what_the_phone_did_reaches_the_pc_once(self):
        self.mobile.activate()
        at = (self.moment + timedelta(minutes=3)).isoformat()
        self.phone(events=[self.earn("e1", self.vacancy, at), self.earn("e2", "m1", at)],
                   vacancy_changes=[{"id": "c1", "vacancy": self.vacancy, "state": "enviada", "note": "Por su web, desde el celular", "at": at}],
                   applications=[{"id": "m1", "title": "Junior Developer", "employer": "Remote Co", "url": "https://remote.example/1", "note": "LinkedIn", "at": at}],
                   rewards=[{"id": "r1", "name": "Cine", "price": 400, "created_at": at, "updated_at": at, "deleted_at": None}],
                   appearance={"theme": "dark", "accent": "green", "sections": {"jobs": "light-blue", "nada": "rosa"}, "updated_at": at})
        self.moment += timedelta(minutes=10)
        self.assertIsNone(self.mobile.sync()["error"])
        state = self.jobs.state()
        cards = {item["id"]: item for item in state["vacancies"]}
        self.assertEqual((cards[self.vacancy]["state"], cards[self.vacancy]["notes"]), ("enviada", "Por su web, desde el celular"))
        self.assertEqual((cards["m1"]["state"], cards["m1"]["sources"]), ("enviada", ["Registrada en el celular"]))
        self.assertEqual((state["game"]["balance"], state["game"]["cvs"]), (250, 2))  # 2 CVs + the week's bonus, nothing twice.
        self.assertEqual([item["name"] for item in state["game"]["rewards"]], ["Cine"])
        self.assertEqual(self.mobile.appearance()["sections"], {"jobs": "light-blue"})
        self.assertEqual(sorted(self.pc()["applied"]), ["c1", "m1"])
        self.mobile.sync(force=True); self.mobile.sync(force=True)
        self.assertEqual(self.jobs.state()["game"]["balance"], 250)
        self.assertEqual(len([item for item in self.jobs.state()["vacancies"] if item["id"] == "m1"]), 1)

    def test_a_later_change_on_the_pc_wins(self):
        self.mobile.activate()
        early = (self.moment + timedelta(minutes=1)).isoformat()
        self.moment += timedelta(minutes=5)
        self.jobs.update_vacancy(self.vacancy, "descartada", "No me convence")
        self.phone(vacancy_changes=[{"id": "c1", "vacancy": self.vacancy, "state": "interesa", "note": "", "at": early}])
        self.mobile.sync()
        self.assertEqual(self.jobs.state(include_discarded=True)["vacancies"][0]["state"], "descartada")
        self.assertIn("c1", self.pc()["applied"])

    def test_a_broken_phone_file_is_reported_and_sync_goes_on(self):
        self.mobile.activate()
        (self.folder / "datos" / "celular.json").write_text("{a medio", encoding="utf-8")
        self.assertIn("no se puede leer", self.mobile.sync()["error"])
        self.phone()
        self.assertIsNone(self.mobile.sync()["error"])

    def test_pc_json_is_written_when_something_changes_or_every_half_hour(self):
        self.mobile.activate()
        first = self.pc()["exported_at"]
        self.moment += timedelta(minutes=5); self.mobile.sync()
        self.assertEqual(self.pc()["exported_at"], first)
        self.jobs.update_vacancy(self.vacancy, "interesa", "")
        self.mobile.sync()
        self.assertEqual(self.pc()["vacancies"][0]["state"], "interesa")
        self.moment += timedelta(minutes=31); self.mobile.sync()
        self.assertNotEqual(self.pc()["exported_at"], first)

    def test_the_phone_app_follows_the_pc_version(self):
        self.mobile.activate()
        self.mobile.version, self.mobile.running = (lambda: "9.9.9"), "9.9.9"  # DOBBY restarted with a new version.
        self.mobile.sync()
        self.assertIn('window.DOBBY_APP_VERSION = "9.9.9"', (self.folder / "app" / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(json.loads((self.folder / "app" / "version.json").read_text(encoding="utf-8"))["version"], "9.9.9")

    def test_settings_are_checked(self):
        with self.assertRaises(MobileError):
            self.mobile.save_url("https://evil.example/macros/s/x/exec")
        self.assertEqual(self.mobile.save_url("https://script.google.com/macros/s/AKfy_cb-1/exec")["url"], "https://script.google.com/macros/s/AKfy_cb-1/exec")
        with self.assertRaises(MobileError):
            self.mobile.activate(str(Path(self.tmp.name) / "no-existe" / "aqui"))
        with self.assertRaises(MobileError):
            self.mobile.activate(str(ROOT / "docs"))
        newer = self.mobile.save_appearance({"theme": "light", "accent": "blue", "sections": {}, "updated_at": "2026-11-23T10:05:00+00:00"})
        older = self.mobile.save_appearance({"theme": "dark", "accent": "gray", "sections": {}, "updated_at": "2026-11-23T10:00:00+00:00"})
        self.assertEqual((newer["theme"], older["theme"]), ("light", "light"))
        self.mobile.activate()
        self.assertFalse(self.mobile.deactivate()["active"])
        self.assertTrue((self.folder / "app" / "index.html").is_file())  # Turning it off never deletes the folder.


class Recados(DriveFixture):
    """What is heavy in the phone's chat reaches the PC as a recado and DOBBY's normal chat answers it."""
    def message(self, identifier, text, thread="t1", route="pc", minutes=1, answer=None, **extra):
        item = {"id": identifier, "thread": thread, "text": text, "route": route, "at": (self.moment + timedelta(minutes=minutes)).isoformat()}
        if answer:
            item["answer"] = {"text": answer, "model": "gemini-3.8-flash"}
        item.update(extra)
        return item

    def general(self):
        return [item for item in self.store.projects(include_general=True) if item["kind"] == "general"][0]["id"]

    def test_a_recado_is_answered_once_and_gemini_turns_go_into_the_same_chat_in_order(self):
        self.mobile.activate()
        self.phone(messages=[self.message("m1", "Arregla el script de respaldo"),
                             self.message("g1", "¿Qué es un PLC?", route="gemini", minutes=2, answer="Un **controlador**."),
                             self.message("m2", "¿Y cómo lo pruebo?", minutes=3, web=True),
                             self.message("g2", "Gracias", route="gemini", minutes=4, answer="De nada."),
                             self.message("x1", "Hola", thread="t2", route="gemini", answer="¡Hola!"),
                             self.message("x2", "Pensando aún", thread="t2", route="gemini", minutes=2)])
        self.mobile.sync()
        self.assertEqual([item["id"] for item in self.mobile.pending()], ["m1", "m2"])  # Gemini's questions stay on the phone.
        chats = {item["thread"]: item for item in self.pc()["chats"]}
        self.assertEqual([message["text"] for message in chats["t2"]["messages"]], ["Hola", "¡Hola!"])  # Another topic: saved at once.
        self.assertEqual(chats["t2"]["messages"][1]["who"], "Gemini gratis · gemini-3.8-flash")
        self.assertNotIn("t1", chats)  # Nothing of t1 before its first recado is answered: Chats keep the order.
        first = self.mobile.answer_pending()
        self.assertEqual((first["status"], first["text"], first["provider"]), ("ok", "Respuesta de prueba", "ChatGPT"))
        second = self.mobile.answer_pending()
        self.assertIsNone(self.mobile.answer_pending())
        self.assertEqual(first["conversation_id"], second["conversation_id"])  # Same topic, same conversation on the PC.
        calls = self.jobs.chat.providers["ChatGPT"].calls
        self.assertIn("Un **controlador**.", json.dumps(calls[-1]["history"], ensure_ascii=False))  # The PC's AI sees what Gemini said.
        self.assertTrue(all("desde el chat de DOBBY en su celular" in call["prompt"] for call in calls))  # Text only, small screen.
        self.assertIn("no puede buscar", calls[-1]["prompt"])  # m2 asked for the internet; this test AI cannot search, and says so.
        self.assertIn("No pudo buscar en internet", second["text"])
        items = self.jobs.chat.history(self.general(), first["conversation_id"])["items"]
        self.assertEqual([item["content"] for item in items], ["Arregla el script de respaldo", "Respuesta de prueba", "¿Qué es un PLC?", "Un **controlador**.",
                                                               "¿Y cómo lo pruebo?", "Respuesta de prueba", "Gracias", "De nada."])
        self.mobile.sync(force=True); self.mobile.sync(force=True)
        self.assertEqual(len(self.jobs.chat.history(self.general(), first["conversation_id"])["items"]), 8)  # Nothing twice.
        conversations = {item["id"]: item for item in self.jobs.chat.conversations(0)}
        self.assertEqual(conversations[first["conversation_id"]]["title"], "📱 Arregla el script de respaldo")
        self.assertEqual(sorted(self.pc()["answers"]), ["m1", "m2"])
        self.assertEqual((self.mobile.status()["recados"]["pending"], self.mobile.status()["recados"]["answered"]), (0, 2))
        chat = {item["thread"]: item for item in self.pc()["chats"]}["t1"]
        self.assertEqual(chat["id"], first["conversation_id"]); self.assertIsNone(chat["project"])
        self.assertEqual(chat["messages"][0]["request"], task_id("m1"))  # The phone hides its own copy with this.

    def test_a_phone_topic_moved_to_a_project_keeps_working(self):
        # 0.1.71: the error seen on 7-dec — the chat of a phone topic moved to a project, then a new recado in that topic.
        self.mobile.activate()
        self.phone(messages=[self.message("m1", "Ideas para el juego")])
        self.mobile.sync()
        first = self.mobile.answer_pending()
        project = self.store.create_project("Juegos", "Ideas de juegos")
        self.jobs.chat.move_conversation(first["conversation_id"], project)
        self.phone(messages=[self.message("m1", "Ideas para el juego"), self.message("m2", "¿Y con vacas?", minutes=5)])
        self.mobile.sync()
        second = self.mobile.answer_pending()
        self.assertEqual((second["status"], second["conversation_id"]), ("ok", first["conversation_id"]))
        items = self.jobs.chat.history(project, first["conversation_id"])["items"]
        self.assertEqual([item["content"] for item in items][-2:], ["¿Y con vacas?", "Respuesta de prueba"])

    def test_the_phone_continues_a_chat_of_the_pc_in_its_project(self):
        project = self.store.create_project("Juegos", "Ideas de juegos")
        conversation = str(uuid.uuid4())
        self.jobs.chat.send({"id": str(uuid.uuid4()), "conversation_id": conversation, "project_id": project, "task": "Idea de un juego de granjas"})
        self.mobile.activate()
        chats = {item["id"]: item for item in self.pc()["chats"]}
        self.assertEqual((chats[conversation]["project"], chats[conversation]["thread"]), ("Juegos", None))
        self.assertEqual([message["who"] for message in chats[conversation]["messages"]], ["Tú", "ChatGPT · gpt-6.1-sol"])
        self.phone(messages=[self.message("c1", "¿Y con vacas?", thread="pc:" + conversation, conversation=conversation)])
        self.mobile.sync()
        answer = self.mobile.answer_pending()
        self.assertEqual(answer["conversation_id"], conversation)
        self.assertEqual(len(self.jobs.chat.history(project, conversation)["items"]), 4)
        self.assertNotIn("📱", {item["id"]: item for item in self.jobs.chat.conversations(0)}[conversation]["title"])
        self.mobile.share_chats(False)
        self.assertEqual(self.pc()["chats"], [])
        self.assertFalse(self.mobile.status()["share_chats"])

    def test_the_internet_button_is_yes_or_no(self):
        with self.assertRaises(ValueError):
            self.jobs.chat.send({"id": str(uuid.uuid4()), "conversation_id": str(uuid.uuid4()), "project_id": self.general(), "task": "Hola", "web": "sí"})

    def test_quota_questions_and_errors_come_back_as_an_answer(self):
        self.mobile.activate()
        self.phone(messages=[self.message("m1", "Uno"), self.message("m2", "Dos", minutes=2), self.message("m3", "Tres", minutes=3)])
        self.mobile.sync()
        seen, real = [], self.mobile.chat
        class Chat:
            def __init__(self, failures): self.failures = failures
            def __getattr__(self, name): return getattr(real, name)  # Chats and conversations: the real ones.
            def send(self, request):
                seen.append(request)
                raise self.failures.pop(0)
        self.mobile.chat = Chat([ChatError("Queda poca cuota.", 409, {"code": "quota_confirmation_required"}), ChatError("Sin conexión.", 503, {"code": "chat_unavailable"}),
                                 ChatError("Ya va.", 409, {"code": "chat_pending"})])
        self.assertEqual(self.mobile.answer_pending()["status"], "needs_pc")
        self.assertEqual(self.mobile.answer_pending()["text"], "Sin conexión.")
        self.assertIsNone(self.mobile.answer_pending())  # Running already: read next time, not marked as failed.
        self.assertEqual([item["id"] for item in self.mobile.pending()], ["m3"])
        self.assertTrue(all("persona" not in request and "elf_access" not in request for request in seen))  # Normal mode only.
        self.assertIn("confirmar la cuota", self.pc()["answers"]["m1"]["text"])

    def test_a_newer_dobby_saved_on_disk_waits_for_a_restart(self):
        self.mobile.activate()
        app = self.folder / "app" / "version.json"
        written = json.loads(app.read_text(encoding="utf-8"))
        self.assertEqual((written["version"], self.mobile.status()["restart"]), (self.mobile.running, None))
        self.mobile.version = lambda: "9.9.9"  # VERSION.json changed on disk; this process still runs the code it started with.
        self.moment += timedelta(minutes=3)
        self.mobile.sync(force=True)
        self.assertEqual(json.loads(app.read_text(encoding="utf-8")), written)  # The phone keeps the app that matches this code.
        self.assertEqual((self.mobile.status()["version"], self.mobile.status()["restart"]), (self.mobile.running, "9.9.9"))
        self.assertEqual((self.pc()["version"], self.pc()["restart"]), (self.mobile.running, "9.9.9"))
        alive = json.loads((self.folder / "datos" / "pc-vivo.json").read_text(encoding="utf-8"))
        self.assertEqual((alive["version"], alive["restart"]), (self.mobile.running, "9.9.9"))

    def test_the_pc_says_it_is_on_every_two_minutes(self):
        self.mobile.activate()
        alive = self.folder / "datos" / "pc-vivo.json"
        first = json.loads(alive.read_text(encoding="utf-8"))["at"]
        self.moment += timedelta(minutes=1); self.mobile.sync()
        self.assertEqual(json.loads(alive.read_text(encoding="utf-8"))["at"], first)
        self.moment += timedelta(minutes=2); self.mobile.sync()
        self.assertNotEqual(json.loads(alive.read_text(encoding="utf-8"))["at"], first)


@unittest.skipUnless(shutil.which("node"), "Hace falta Node.js para probar la app del celular.")
class PhoneApp(unittest.TestCase):
    def node(self, script):
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=ROOT)
        if result.returncode:
            raise AssertionError(result.stderr)
        return json.loads(result.stdout)

    def test_the_phone_shows_its_changes_until_the_pc_applies_them(self):
        answer = self.node(r"""
const juego = require("./static/movil/juego.js"); const movil = require("./static/movil/movil.js");
const pc = {version:"0.1.63", exported_at:"2026-11-23T10:00:00+00:00", applied:["c0"], featured:["v1"],
  vacancies:[{id:"v1", title:"PLC", employer:"Hull", state:"nueva"}, {id:"v2", title:"IT", employer:"NHS", state:"interesa"}],
  appearance:{theme:"dark", accent:"green", sections:{jobs:"light-blue"}, updated_at:"2026-11-23T09:00:00+00:00"},
  game:{format:"dobby-juego-1", started_week:"2026-11-23", rules:[], rewards:[{id:"r1", name:"Cine", price:500, updated_at:"2026-11-23T09:00:00+00:00"}],
    events:[{id:"e0", created_at:"2026-11-23T09:00:00+00:00", device:"pc-1", kind:"earn", reason:"cv_sent", coins:100, ref:"v0", week:"2026-11-23", detail:"{}"}]}};
const mine = movil.emptyMine("celular-1");
const game = movil.play(pc, mine, "2026-11-24");
const facts = juego.onState(game.result, game.rules, pc.vacancies[0], "enviada", {now:new Date("2026-11-24T08:00:00Z"), device:"celular-1"});
mine.events.push(...facts);
mine.vacancy_changes.push({id:"c1", vacancy:"v1", state:"enviada", note:"web", at:"2026-11-24T08:00:00+00:00"}, {id:"c0", vacancy:"v2", state:"descartada", at:"2026-11-24T07:00:00+00:00"});
mine.applications.push({id:"m1", title:"Junior", employer:"Remote", note:"LinkedIn", at:"2026-11-24T08:01:00+00:00"});
mine.rewards.push({id:"r1", name:"Cine", price:500, updated_at:"2026-11-24T08:00:00+00:00", deleted_at:"2026-11-24T08:00:00+00:00"});
mine.appearance = {theme:"light", accent:"blue", sections:{}, updated_at:"2026-11-24T08:00:00+00:00"};
const after = movil.play(pc, mine, "2026-11-24");
const list = movil.vacancies(pc, mine);
process.stdout.write(JSON.stringify({
  facts: facts.map(f => [f.kind, f.reason, f.coins, f.ref, f.week, f.device]), balance: after.view.balance, rewards: after.view.rewards,
  list: list.map(v => [v.id, v.state, Boolean(v.pending)]), waiting: movil.waiting(pc, mine), look: movil.appearanceOf(pc, mine).theme,
  closing: [movil.closingText("2026-11-24", "2026-11-24", true), movil.closingText("2026-11-30", "2026-11-24"), movil.closingText("2026-11-20", "2026-11-24")],
  coins: [movil.coinText(1234567), movil.coinText(-1500)]}));
""")
        self.assertEqual(answer["facts"], [["earn", "cv_sent", 100, "v1", "2026-11-23", "celular-1"]])
        self.assertEqual(answer["balance"], 250)  # PC's CV + the phone's CV + the week's bonus once.
        self.assertEqual(answer["rewards"], [])  # Deleted on the phone, newer than the PC's copy.
        self.assertEqual(answer["list"], [["m1", "enviada", True], ["v1", "enviada", True], ["v2", "interesa", False]])  # c0 was already applied.
        self.assertEqual(answer["waiting"], 2)  # The CV marked Enviada and the one registered; their coins go with them.
        self.assertEqual(answer["look"], "light")
        self.assertEqual(answer["closing"], ["Cierra hoy · según el anuncio", "Cierra en 6 días", "Cerró el 2026-11-20"])
        self.assertEqual(answer["coins"], ["1,234,567", "-1,500"])

    def test_the_phone_does_tasks_and_counts_them_like_the_pc(self):
        answer = self.node(r"""
const juego = require("./static/movil/juego.js"); const movil = require("./static/movil/movil.js");
const pc = {game:{format:"dobby-juego-1", started_week:"2026-11-23", rules:[], rewards:[{id:"r1", name:"Tenis", price:300, updated_at:"2026-11-23T09:00:00+00:00"}], events:[],
  tasks:[{id:"t1", name:"Gym", coins:30, every:"dia", updated_at:"2026-11-23T09:00:00+00:00"}, {id:"t2", name:"Leer", coins:20, every:"semana", updated_at:"2026-11-23T09:00:00+00:00"}]}};
const mine = movil.emptyMine("celular-1");
mine.tasks.push({id:"t2", name:"Leer", coins:20, every:"semana", updated_at:"2026-11-24T09:00:00+00:00", deleted_at:"2026-11-24T09:00:00+00:00"});
let game = movil.play(pc, mine, "2026-11-24");
const context = {now:new Date("2026-11-24T08:00:00Z"), device:"celular-1"};
const first = juego.doTask(game.result, game.tasks, "t1", context, game.today);
mine.events.push(first.fact);
game = movil.play(pc, mine, "2026-11-24");
const again = juego.doTask(game.result, game.tasks, "t1", context, game.today);
const undo = juego.undo(game.result, game.view.tasks[0].fact, context);
process.stdout.write(JSON.stringify({fact: [first.fact.kind, first.fact.reason, first.fact.coins, first.fact.ref], again: again.error,
  tasks: game.view.tasks.map(t => [t.name, t.done]), days: game.view.days, balance: game.view.balance, waiting: movil.waiting(pc, mine),
  undo: [undo.fact.kind, undo.fact.ref === first.fact.id]}));
""")
        self.assertEqual(answer["fact"], ["earn", "task", 30, "t1|2026-11-24"])
        self.assertEqual(answer["again"], "Ya la marcaste hoy.")
        self.assertEqual(answer["tasks"], [["Gym", True]])  # «Leer» was taken off on the phone.
        self.assertEqual((answer["days"], answer["balance"], answer["waiting"]),
                         ({"current": 1, "best": 1, "today": True, "week": [False, True, False, False, False, False, False]}, 30, 1))
        self.assertEqual(answer["undo"], ["undo", True])

    def test_the_phone_makes_sections_and_tasks_of_times_and_days(self):
        # 0.1.80: a section and tasks made on the phone, extra times, mass only on Sundays; the PC takes them in.
        answer = self.node(r"""
const juego = require("./static/movil/juego.js"); const movil = require("./static/movil/movil.js");
const pc = {game:{format:"dobby-juego-1", started_week:"2026-11-23", rules:[], rewards:[], events:[], tasks:[],
  sections:[{id:"salud", name:"Salud", icon:"💪", position:0, updated_at:"2026-11-23T09:00:00+00:00"}]}};
const mine = movil.emptyMine("celular-1"), now = "2026-11-24T08:00:00+00:00";
const errors = [movil.newTask({name:"X", coins:"3.3", every:"dia"}, [], now).error, movil.newTask({name:"X", coins:3, every:"dias", days:[]}, [], now).error,
  movil.newTask({name:"X", coins:3, every:"dia", times:21}, [], now).error, movil.newTask({name:"X", coins:3, every:"dia", section:"nada"}, [], now).error,
  movil.newSection({name:"salud"}, movil.play(pc, mine, "2026-11-24").sections, now).error];
const section = movil.newSection({name:" Estudio ", icon:"📚"}, movil.play(pc, mine, "2026-11-24").sections, now).section;
mine.sections.push(section);
const gym = movil.newTask({name:"Gym", coins:"30", every:"dia", extra:true, section:"salud"}, movil.play(pc, mine, "2026-11-24").sections, now).task;
const mass = movil.newTask({name:"Misa", coins:50, every:"dias", days:["6"], section:section.id}, movil.play(pc, mine, "2026-11-24").sections, now).task;
mine.tasks.push(gym, mass);
const context = {now:new Date("2026-11-24T08:00:00Z"), device:"celular-1"};
for (let i = 0; i < 2; i++) { const game = movil.play(pc, mine, "2026-11-24"); mine.events.push(juego.doTask(game.result, game.tasks, gym.id, context, game.today).fact); }
let game = movil.play(pc, mine, "2026-11-24");
const refused = juego.doTask(game.result, game.tasks, mass.id, context, game.today).error;
const view = game.view;
process.stdout.write(JSON.stringify({errors, section:[section.name, section.icon, section.position], gym:[gym.extra, gym.times, gym.days], mass:[mass.days, mass.times],
  refs: mine.events.map(event => event.ref.replace(gym.id, "gym")), refused, balance: view.balance,
  tasks: view.tasks.map(task => [task.name, task.section === "salud" ? "salud" : task.section === section.id ? "estudio" : task.section, task.count, task.can, task.today, task.when]),
  sections: view.sections.map(item => [item.name, item.tasks, item.today, item.done]), mine}));
""")
        self.assertEqual(answer["errors"], ["Las monedas de la tarea son un número entero, sin decimales.", "Elige qué días toca la tarea.", "Las veces van de 1 a 20.",
                                            "Esa sección ya no existe: elige otra.", "Ya tienes una sección «salud»."])
        self.assertEqual((answer["section"], answer["gym"], answer["mass"]), (["Estudio", "📚", 1], [True, 1, ""], ["6", 1]))
        self.assertEqual(answer["refs"], ["gym|2026-11-24", "gym|2026-11-24|2"])
        self.assertEqual((answer["refused"], answer["balance"]), ("«Misa» toca los domingos; hoy no cuenta.", 60))
        self.assertEqual(answer["tasks"], [["Gym", "salud", 2, True, True, "cada día"], ["Misa", "estudio", 0, False, False, "los domingos"]])
        self.assertEqual(answer["sections"], [["Salud", 1, 1, 1], ["Estudio", 1, 0, 0]])
        # The PC takes in what the phone made: the section, both tasks with their times and days, and both times of the gym.
        mine, folder = answer["mine"], tempfile.TemporaryDirectory(prefix="movil-", dir=Path(__file__).parent)
        self.addCleanup(folder.cleanup)
        store = Store(Path(folder.name) / "pc.sqlite3"); store.seed()
        game = JobGame(store, lambda: datetime(2026, 11, 24, 9, tzinfo=timezone.utc))
        game.merge({"format": "dobby-juego-1", "events": mine["events"], "tasks": mine["tasks"], "sections": mine["sections"]})
        state = game.state()
        self.assertIn("Estudio", [item["name"] for item in state["sections"]])
        mass = next(task for task in state["tasks"] if task["name"] == "Misa")
        self.assertEqual((mass["every"], mass["days"], mass["section"] == mine["sections"][0]["id"]), ("dias", [6], True))
        self.assertEqual(sum(1 for item in state["history"] if item["label"].startswith("Tarea · Gym")), 2)

    def test_auto_sends_what_is_heavy_to_the_pc_and_reads_gemini(self):
        answer = self.node(r"""
const movil = require("./static/movil/movil.js");
const routes = ["¿Qué es un PLC?", "Arregla el código de mi script", "Busca en internet el precio del bitcoin", "Que DOBBY mejore su chat",
  "Abre el archivo de mi CV", "Recuerda que me gusta el té", "x".repeat(1600), "Dame 3 ideas para un post"].map(text => movil.routeFor(text));
const ok = body => ({status:200, body:JSON.stringify(body)});
const read = [
  movil.readGemini(ok({candidates:[{content:{parts:[{text:"Pensando", thought:true}, {text:"Un PLC es un controlador."}]}}]})),
  movil.readGemini(ok({candidates:[{content:{parts:[{text:"[[PC]] necesita tus archivos"}]}}]})),
  movil.readGemini(ok({candidates:[{content:{parts:[{text:"[[WEB]] GTA 6 es reciente"}]}}]})),
  movil.readGemini({status:429, body:"{}"}), movil.readGemini({status:0, body:"", error:"sin_clave"}),
  movil.readGemini({status:400, body:JSON.stringify({error:{message:"Clave no válida"}})}), movil.readGemini(ok({candidates:[]}))];
const restart = [movil.restartNotice({version:"0.1.65", restart:"0.1.66"}, null), movil.restartNotice({version:"0.1.66", restart:null}, {version:"0.1.66"})];
process.stdout.write(JSON.stringify({routes, read, restart, models: movil.GEMINI_MODELS,
  online: [movil.pcOnline({at:new Date(Date.now() - 60000).toISOString()}, Date.now()).online,
           movil.pcOnline({at:new Date(Date.now() - 3600000).toISOString()}, Date.now()).online, movil.pcOnline(null, Date.now()).online]}));
""")
        self.assertEqual([item["route"] for item in answer["routes"]], ["gemini", "pc", "pc", "pc", "pc", "pc", "pc", "gemini"])
        self.assertEqual([bool(item.get("web")) for item in answer["routes"]], [False, False, True, False, False, False, False, False])  # «Busca en internet»: the PC searches.
        self.assertEqual(answer["read"], [{"text": "Un PLC es un controlador."}, {"escalate": "necesita tus archivos"},
                                          {"escalate": "GTA 6 es reciente", "web": True}, {"retry": True, "status": 429},
                                          {"missingKey": True}, {"error": "Clave no válida"}, {"retry": True, "status": 200}])
        self.assertEqual(answer["online"], [True, False, False])
        self.assertEqual(answer["models"], ["gemini-3.8-flash", "gemini-3.5-flash-lite"])
        self.assertIn("guardada la versión 0.1.66, pero DOBBY sigue abierto con la 0.1.65", answer["restart"][0])
        self.assertEqual(answer["restart"][1], "")

    def test_one_conversation_joins_the_phone_and_the_pc(self):
        answer = self.node(r"""
const movil = require("./static/movil/movil.js");
const conv = "11111111-2222-4333-8444-555555555555", other = "66666666-7777-4888-9999-000000000000";
const pc = {answers:{"AAAAAAAA-0000-4000-8000-000000000001":{status:"ok", text:"Hecho en la PC", provider:"Claude", model:"claude-haiku-5-5", searched:true}},
  chats:[{id:conv, title:"📱 Hola", thread:"t", project:null, updated_at:"2026-11-27T03:40:00+00:00", messages:[
      {role:"user", text:"Hola", who:"Tú", request:"bbbbbbbb-0000-4000-8000-000000000002"},
      {role:"assistant", text:"¡Hola!", who:"Gemini gratis · gemini-3.8-flash", request:"bbbbbbbb-0000-4000-8000-000000000002"},
      {role:"user", text:"Arregla esto", who:"Tú", request:"aaaaaaaa-0000-4000-8000-000000000001"},
      {role:"assistant", text:"Hecho en la PC", who:"Claude · claude-haiku-5-5", request:"aaaaaaaa-0000-4000-8000-000000000001"},
      {role:"user", text:"Y en la PC le pregunté esto", who:"Tú", request:"cccccccc-0000-4000-8000-000000000003"},
      {role:"assistant", text:"Respuesta escrita en la PC", who:"ChatGPT · gpt-6.1-sol", request:"cccccccc-0000-4000-8000-000000000003"}]},
    {id:other, title:"Idea de un juego", thread:null, project:"Juegos", updated_at:"2026-11-27T02:00:00+00:00",
     messages:[{role:"user", text:"Idea", who:"Tú", request:"x"}, {role:"assistant", text:"Una granja", who:"ChatGPT · gpt-6.1-sol", request:"x"}]}]};
const mine = movil.emptyMine("celular-1");
mine.messages = [
  {id:"bbbbbbbb-0000-4000-8000-000000000002", thread:"t", at:"2026-11-27T03:30:00+00:00", text:"Hola", route:"gemini", answer:{text:"¡Hola!", model:"gemini-3.8-flash"}},
  {id:"AAAAAAAA-0000-4000-8000-000000000001", thread:"t", at:"2026-11-27T03:31:00+00:00", text:"Arregla esto", route:"pc", reason:"habla de programar", web:true},
  {id:"dddddddd-0000-4000-8000-000000000004", thread:"t", at:"2026-11-27T03:45:00+00:00", text:"¿Ya?", route:"pc", reason:"elegiste Mi PC"},
  {id:"eeeeeeee-0000-4000-8000-000000000005", thread:"t", at:"2026-11-27T03:46:00+00:00", text:"Rápido", route:"gemini"},
  {id:"ffffffff-0000-4000-8000-000000000006", thread:"pc:" + other, conversation:other, at:"2026-11-27T03:50:00+00:00", text:"¿Y con vacas?", route:"pc", reason:"sigue un chat de tu PC"},
  {id:"99999999-0000-4000-8000-000000000007", thread:"suelto", at:"2026-11-27T01:00:00+00:00", text:"Un tema   sin   PC", route:"gemini", answer:{text:"Ok", model:"gemini-3.5-flash-lite", note:"gemini-3.8-flash no respondió (429)"}}];
const view = movil.conversationView(pc, mine, "t", {"eeeeeeee-0000-4000-8000-000000000005": true});
const body = movil.geminiRequest(view, "Nueva");
process.stdout.write(JSON.stringify({
  view: view.map(item => [item.role, item.text || null, item.who || null, item.state || null, item.why || null]),
  list: movil.chatList(pc, mine).map(item => [item.key, item.title, item.project, item.phone]),
  pcChat: movil.conversationView(pc, mine, "pc:" + other, {}).map(item => [item.role, item.text || null, item.state || null]),
  fallback: movil.conversationView(pc, mine, "suelto", {})[1].why,
  roles: body.contents.map(c => c.role), last: body.contents.at(-1).parts[0].text, system: body.systemInstruction.parts[0].text.includes("[[WEB]]")}));
""")
        self.assertEqual(answer["view"], [
            ["me", "Hola", None, None, None], ["it", "¡Hola!", "Gemini gratis · gemini-3.8-flash", "ok", None],
            ["me", "Arregla esto", None, None, None],
            ["it", "Hecho en la PC", "Tu PC · Claude · claude-haiku-5-5 · 🌐 buscó en internet", "ok", "Fue a tu PC: habla de programar · con búsqueda en internet"],
            ["me", "Y en la PC le pregunté esto", None, None, None], ["it", "Respuesta escrita en la PC", "ChatGPT · gpt-6.1-sol", "ok", None],
            ["me", "¿Ya?", None, None, None], ["it", None, "Recado para tu PC", "wait", "Fue a tu PC: elegiste Mi PC"],
            ["me", "Rápido", None, None, None], ["it", None, "Gemini gratis", "thinking", None]])
        self.assertEqual(answer["list"], [["pc:66666666-7777-4888-9999-000000000000", "Idea de un juego", "Juegos", False],
                                          ["t", "Hola", None, True], ["suelto", "Un tema sin PC", None, True]])
        self.assertEqual(answer["pcChat"], [["me", "Idea", None], ["it", "Una granja", "ok"], ["me", "¿Y con vacas?", None], ["it", None, "wait"]])
        self.assertEqual(answer["fallback"], "gemini-3.8-flash no respondió (429)")
        self.assertEqual(answer["roles"], ["user", "model", "user", "model", "user", "model", "user"])  # Finished turns only, alternating.
        self.assertEqual(answer["last"], "Nueva"); self.assertTrue(answer["system"])

    def test_answers_show_bold_lists_and_code_without_html(self):
        answer = self.node(r"""
const movil = require("./static/movil/movil.js");
process.stdout.write(JSON.stringify(movil.blocks("### Plan\n**Sigue** con las `misiones`.\n\n\n- uno\n* dos\n2) tres\n---\n```\nx = 1\n```\n<b>no</b>\n\n")));
""")
        self.assertEqual(answer, [
            {"kind": "heading", "parts": [{"text": "Plan"}]},
            {"kind": "line", "parts": [{"text": "Sigue", "strong": True}, {"text": " con las "}, {"text": "misiones", "code": True}, {"text": "."}]},
            {"kind": "gap"},
            {"kind": "item", "mark": "•", "parts": [{"text": "uno"}]}, {"kind": "item", "mark": "•", "parts": [{"text": "dos"}]},
            {"kind": "item", "mark": "2.", "parts": [{"text": "tres"}]}, {"kind": "gap"},
            {"kind": "code", "text": "x = 1"}, {"kind": "line", "parts": [{"text": "<b>no</b>"}]}])  # Text, never markup.

    def test_links_open_only_http_addresses_and_the_greeting_follows_london_time(self):
        answer = self.node(r"""
const movil = require("./static/movil/movil.js");
process.stdout.write(JSON.stringify({
  line: movil.blocks("- [Infobae: **horarios**](https://www.infobae.com/tecno/2026/11/17/a-que-hora-sale-gta-6/) y más en https://www.forbes.com/sites/erikkain/2026/11/16/gta-6-release-date-time-ps5-xbox.")[0],
  unsafe: movil.blocks("[premio](javascript:alert(1)) o [dato](data:text/html,hola)")[0],
  hello: [3, 9, 15, 21].map(movil.greeting)}));
""")
        self.assertEqual(answer["line"], {"kind": "item", "mark": "•", "parts": [
            {"text": "Infobae: horarios", "href": "https://www.infobae.com/tecno/2026/11/17/a-que-hora-sale-gta-6/"}, {"text": " y más en "},
            {"text": "forbes.com/sites/erikkain/2026/11/16/gta-…", "href": "https://www.forbes.com/sites/erikkain/2026/11/16/gta-6-release-date-time-ps5-xbox"},
            {"text": "."}]})  # The final dot is not part of the address.
        self.assertTrue(all("href" not in part for part in answer["unsafe"]["parts"]))  # Never javascript: or data: links.
        self.assertEqual(answer["hello"], ["Buenas noches, {{owner}}", "Buenos días, {{owner}}", "Buenas tardes, {{owner}}", "Buenas noches, {{owner}}"])

    def test_the_google_script_calls_gemini_only_with_the_saved_key(self):
        answer = self.node(r"""
const fs = require("fs"); const code = fs.readFileSync("static/movil/Code.gs", "utf8");
const saved = {}, fetched = [];
const PropertiesService = {getUserProperties: () => ({getProperty: k => saved[k] || null, setProperty: (k, v) => { saved[k] = v; }, deleteProperty: k => { delete saved[k]; }})};
const UrlFetchApp = {fetch: (url, options) => { fetched.push([url, options.headers["x-goog-api-key"], JSON.parse(options.payload).contents.length]);
  return {getResponseCode: () => 200, getContentText: () => "{}"}; }};
const run = new Function("PropertiesService", "UrlFetchApp", code + "; return {version, gemini, geminiGuardarClave, geminiTieneClave, geminiBorrarClave};")(PropertiesService, UrlFetchApp);
const out = {version: run.version(), before: run.gemini("gemini-3.8-flash", {contents:[]}), has: run.geminiTieneClave()};
try { run.geminiGuardarClave("no"); } catch (error) { out.bad = error.message; }
run.geminiGuardarClave(" AIzaSyA-1234567890_abcdefghijklmnop ");
out.after = run.gemini("gemini-3.8-flash", {contents:[{role:"user"}]});
try { run.gemini("../../otra-cosa", {}); } catch (error) { out.model = error.message; }
run.geminiBorrarClave(); out.cleared = run.geminiTieneClave(); out.fetched = fetched;
process.stdout.write(JSON.stringify(out));
""")
        self.assertEqual(answer["version"], 4)
        self.assertEqual((answer["before"]["error"], answer["has"]), ("sin_clave", False))
        self.assertIn("no parece una clave", answer["bad"])
        self.assertEqual(answer["after"], {"status": 200, "body": "{}"})
        self.assertIn("no es válido", answer["model"])
        self.assertFalse(answer["cleared"])
        self.assertEqual(answer["fetched"], [["https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
                                              "AIzaSyA-1234567890_abcdefghijklmnop", 1]])

    def test_the_google_script_answers_your_own_app_only_with_the_key(self):
        # 0.1.73: «Cualquier persona» can reach the address, so without the key nothing is read or saved.
        answer = self.node(r"""
const fs = require("fs"); const code = fs.readFileSync("static/movil/Code.gs", "utf8").replace("__APP_WEB__", "https://carlos.github.io/dobby-celular/");
const props = {}, mails = [], slept = [];
const store = {getProperty: k => props[k] || null, setProperty: (k, v) => { props[k] = v; }, deleteProperty: k => { delete props[k]; }};
const PropertiesService = {getScriptProperties: () => store, getUserProperties: () => store};
const ContentService = {MimeType: {JSON: "json"}, createTextOutput: text => ({text, setMimeType(type) { this.type = type; return this; }})};
const Utilities = {sleep: ms => slept.push(ms), getUuid: (() => { let n = 0; return () => "1234abcd-0000-4000-8000-00000000000" + (n++); })()};
let who = {me: "carlos@gmail.com", active: ""};
const Session = {getEffectiveUser: () => ({getEmail: () => who.me}), getActiveUser: () => ({getEmail: () => who.active})};
const ScriptApp = {getService: () => ({getUrl: () => "https://script.google.com/macros/s/AKfy-123/exec"})};
const MailApp = {sendEmail: (to, subject, body) => mails.push([to, subject, body])};
const HtmlService = {createHtmlOutput: html => ({html, setTitle() { return this; }, addMetaTag() { return this; }})};
const DriveApp = {getFoldersByName: () => ({hasNext: () => false})};
const Logger = {log: () => {}};
const run = new Function("PropertiesService", "ContentService", "Utilities", "Session", "ScriptApp", "MailApp", "HtmlService", "DriveApp", "Logger",
  code + "; return {doGet, doPost, crearLlave};")(PropertiesService, ContentService, Utilities, Session, ScriptApp, MailApp, HtmlService, DriveApp, Logger);
const post = body => JSON.parse(run.doPost({postData: {contents: typeof body === "string" ? body : JSON.stringify(body)}}).text);
const out = {noKeyYet: post({fn: "version", args: [], llave: "x"})};
run.crearLlave();
const key = props.DOBBY_LLAVE, link = mails[0][2].split("\n").find(line => line.startsWith("https://"));
out.key = /^[a-f0-9]{64}$/.test(key); out.mail = [mails[0][0], mails[0][1]];
out.link = link === "https://carlos.github.io/dobby-celular/#conectar=" + encodeURIComponent("https://script.google.com/macros/s/AKfy-123/exec") + "&llave=" + key;
out.wrong = post({fn: "datos", args: [], llave: key.slice(0, -1) + (key.endsWith("a") ? "b" : "a")});
out.short = post({fn: "datos", llave: "abc"});
out.ok = post({fn: "version", args: [], llave: key});
out.unknown = post({fn: "eval", args: [], llave: key});
out.proto = post({fn: "constructor", args: [], llave: key});
out.broken = post("no es json");
out.slept = slept.length;
out.strangerPage = run.doGet().text;
who.active = "otra@gmail.com"; out.otherPage = run.doGet().text;
who.active = "carlos@gmail.com"; out.minePage = typeof run.doGet().html;
process.stdout.write(JSON.stringify(out));
""")
        self.assertEqual(answer["noKeyYet"], {"ok": False, "error": "llave"})
        self.assertTrue(answer["key"]); self.assertTrue(answer["link"])
        self.assertEqual(answer["mail"], ["carlos@gmail.com", "Conecta tu DOBBY del celular"])
        self.assertEqual((answer["wrong"], answer["short"]), ({"ok": False, "error": "llave"}, {"ok": False, "error": "llave"}))
        self.assertEqual(answer["ok"], {"ok": True, "valor": 4})
        self.assertFalse(answer["unknown"]["ok"]); self.assertFalse(answer["proto"]["ok"])
        self.assertEqual(answer["broken"], {"ok": False, "error": "No entendí el pedido."})
        self.assertEqual(answer["slept"], 3)  # Every wrong key waits a second.
        # The page with your data is only for your own Google account; anyone else only learns what this is.
        self.assertIn("Abre tu app: https://carlos.github.io/dobby-celular/", answer["strangerPage"])
        self.assertIn("código 4", answer["otherPage"])
        self.assertEqual(answer["minePage"], "string")

    def test_your_own_app_connects_with_the_emailed_link_and_asks_google_with_the_key(self):
        answer = self.node(r"""
const juego = require("./static/movil/juego.js"); const movil = require("./static/movil/movil.js");
const exec = "https://script.google.com/macros/s/AKfy_x-1/exec", key = "ab".repeat(32);
const out = {link: movil.connectFrom("#conectar=" + encodeURIComponent(exec) + "&llave=" + key),
  badUrl: movil.connectFrom("#conectar=" + encodeURIComponent("https://evil.example/exec") + "&llave=" + key),
  badKey: movil.connectFrom("#conectar=" + encodeURIComponent(exec) + "&llave=XYZ"),
  other: movil.connectFrom("#algo=1"), empty: movil.connectFrom("")};
const sent = [];
const fetcher = answer => (url, options) => { sent.push([url, options.method, options.headers["Content-Type"], JSON.parse(options.body)]);
  return Promise.resolve({ok: answer.status === undefined, status: answer.status || 200, text: () => Promise.resolve(answer.text)}); };
(async () => {
  out.value = await movil.request(fetcher({text: JSON.stringify({ok: true, valor: {pc: "{}"}})}), {url: exec, key}, "datos", []);
  for (const [name, answer] of [["key", {text: JSON.stringify({ok: false, error: "llave"})}], ["page", {text: "<html>login</html>"}],
                                ["status", {status: 403, text: ""}], ["error", {text: JSON.stringify({ok: false, error: "Sin Drive"})}]]) {
    try { await movil.request(fetcher(answer), {url: exec, key}, "version", []); out[name] = "no error"; } catch (error) { out[name] = error.message; }
  }
  out.sent = sent[0];
  process.stdout.write(JSON.stringify(out));
})();
""")
        exec_url, key = "https://script.google.com/macros/s/AKfy_x-1/exec", "ab" * 32
        self.assertEqual(answer["link"], {"url": exec_url, "key": key})
        self.assertEqual(answer["badUrl"], {"url": "", "key": key})  # Only Google's own address gets the key.
        self.assertEqual(answer["badKey"], {"url": exec_url, "key": ""})
        self.assertIsNone(answer["other"]); self.assertIsNone(answer["empty"])
        self.assertEqual(answer["value"], {"pc": "{}"})
        # Plain text, so the browser does not ask Google first (it would say no).
        self.assertEqual(answer["sent"], [exec_url, "POST", "text/plain;charset=utf-8", {"fn": "datos", "args": [], "llave": key}])
        self.assertIn("La llave no coincide", answer["key"])
        self.assertIn("código versión 4", answer["page"])
        self.assertIn("403", answer["status"]); self.assertIn("Cualquier persona", answer["status"])
        self.assertEqual(answer["error"], "Sin Drive")

    def test_the_google_script_joins_two_copies_without_losing_anything(self):
        answer = self.node(r"""
const fs = require("fs"); const code = fs.readFileSync("static/movil/Code.gs", "utf8");
const run = new Function(code + "; return {unir_: unir_};")();
const old = {format:"dobby-celular-1", device:"celular-1", events:[{id:"a"}, {id:"b"}], rules:[{from_week:"2026-11-23", values:{cv_sent:100}, updated_at:"1"}],
  rewards:[{id:"r", name:"Cine", updated_at:"2026-11-24T08:00:00+00:00"}], appearance:{theme:"dark", updated_at:"2026-11-24T09:00:00+00:00"}, saved_at:"x"};
const tab = {format:"dobby-celular-1", device:"celular-1", events:[{id:"b"}, {id:"c"}], rules:[{from_week:"2026-11-23", values:{cv_sent:200}, updated_at:"2"}],
  rewards:[{id:"r", name:"Cine 2", updated_at:"2026-11-24T07:00:00+00:00"}], appearance:{theme:"light", updated_at:"2026-11-24T08:00:00+00:00"}, saved_at:"y"};
const joined = run.unir_(old, tab);
process.stdout.write(JSON.stringify({events: joined.events.map(e => e.id), rule: joined.rules[0].values.cv_sent, reward: joined.rewards[0].name,
  theme: joined.appearance.theme, saved: joined.saved_at}));
""")
        self.assertEqual(answer, {"events": ["a", "b", "c"], "rule": 200, "reward": "Cine", "theme": "dark", "saved": "y"})


if __name__ == "__main__":
    unittest.main()


class JobsFromThePhone(DriveFixture):
    """0.1.92: Empleo on the phone: stars and verdict in pc.json, requests the PC answers, CV PDFs through Drive."""
    def test_rate_cv_and_upload_requests_are_answered_once_and_cvs_reach_drive(self):
        self.mobile.activate()
        calls = []
        def rate(data):
            calls.append(("rate", data["text"]))
            item = self.jobs.vacancy_view(self.vacancy)
            item["insight"] = {"stars": 5, "verdict": "si", "why": "Pide PLC.", "provider": "ChatGPT", "pros": ["PLC"], "cons": [], "check": []}
            return {"vacancy": item, "verdict": "si", "by_ai": True, "error": None}
        self.jobs.insights.rate = rate
        pdf = b"%PDF-1.4\n1 0 obj << /Type /Page >> endobj\n%%EOF"
        def for_vacancy(data):
            calls.append(("cv", data["vacancy_id"], data["new"]))
            with self.store.connection() as db:
                db.execute("INSERT INTO job_cvs(id,title,focus,language,source,vacancy_id,pdf,html,used,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                           ("11111111-2222-4333-8444-555555555555", "PLC Technician", "Automatización", "en", "dobby", data["vacancy_id"], 1, 1,
                            json.dumps([data["vacancy_id"]]), "2026-11-30T10:00:00+00:00"))
            (self.jobs.cvs.folder / "11111111-2222-4333-8444-555555555555.pdf").write_bytes(pdf)
            with self.store.connection() as db:
                cv = self.jobs.cvs._public(self.jobs.cvs._get(db, "11111111-2222-4333-8444-555555555555"))
            return {"action": "made", "cv": cv, "why": "Nuevo.", "confirm": ["Fechas"]}
        self.jobs.cvs.for_vacancy = for_vacancy
        upload = "99999999-2222-4333-8444-555555555555"
        self.phone(job_requests=[
            {"id": "r1", "kind": "rate", "text": "PLC technician part time " * 5, "at": "2026-11-30T09:00:00Z"},
            {"id": "r2", "kind": "cv", "vacancy": self.vacancy, "at": "2026-11-30T09:01:00Z"},
            {"id": "r3", "kind": "cv_add", "file": upload, "name": "CV fábrica.pdf", "focus": "Manufactura", "at": "2026-11-30T09:02:00Z"},
            {"id": "r4", "kind": "borrar todo", "at": "2026-11-30T09:03:00Z"}])
        self.mobile.sync(force=True)
        self.assertEqual([item["id"] for item in self.mobile.jobs_pending()], ["r1", "r2", "r3"])  # Unknown kinds are ignored.
        self.assertEqual(self.mobile.answer_jobs()["verdict"], "si")
        self.assertEqual(self.mobile.answer_jobs()["action"], "made")
        self.assertIsNone(self.mobile.answer_jobs())  # The uploaded PDF has not reached the PC yet: it waits.
        (self.folder / "subidos").mkdir(); (self.folder / "subidos" / f"{upload}.pdf").write_bytes(pdf)
        added = self.mobile.answer_jobs()
        self.assertEqual((added["cv"]["focus"], added["cv"]["source"]), ("Manufactura", "subido"))
        self.assertIsNone(self.mobile.answer_jobs())
        self.mobile.sync(force=True)  # The same phone file again: nothing is done twice.
        self.assertEqual(self.mobile.jobs_pending(), [])
        self.assertEqual([call[0] for call in calls], ["rate", "cv"])
        pc = self.pc()
        self.assertEqual(set(pc["job_answers"]), {"r1", "r2", "r3"})
        self.assertEqual(pc["job_answers"]["r1"]["rating"]["stars"], 5)
        vacancy = next(item for item in pc["vacancies"] if item["id"] == self.vacancy)
        self.assertIsInstance(vacancy["stars"], int); self.assertIn(vacancy["rating"]["verdict"], ("si", "tal_vez", "no"))
        self.assertEqual(vacancy["cv"]["id"], "11111111-2222-4333-8444-555555555555")
        self.assertEqual(len(pc["cvs"]), 2)
        self.assertEqual((self.folder / "cvs" / "11111111-2222-4333-8444-555555555555.pdf").read_bytes(), pdf)

    def test_a_request_that_fails_says_why(self):
        self.mobile.activate()
        self.phone(job_requests=[{"id": "r1", "kind": "cv", "vacancy": "no-existe", "at": "2026-11-30T09:00:00Z"}])
        self.mobile.sync(force=True)
        self.assertIn("No encontré esa vacante", self.mobile.answer_jobs()["error"])


class LinkedInFromThePhone(DriveFixture):
    """0.1.104: LinkedIn on the phone. pc.json carries the posts; the PC publishes, schedules, saves and writes, never on its own."""
    def post(self, identifier="d1", text="Terminé mi brazo robótico con Arduino.", published=None):
        with self.store.connection() as db:
            db.execute("INSERT INTO job_drafts(id,kind,title,content,provider,created_at,published_at) VALUES(?,?,?,?,?,?,?)",
                       (identifier, "linkedin_post", "Post de LinkedIn · Brazo", text, "Gemini", "2026-11-22T10:00:00+00:00", published))
        return identifier

    def connect(self):
        with self.store.connection() as db:
            for key, value in (("linkedin_token", "token-de-prueba"), ("linkedin_person", "urn:li:person:x"), ("linkedin_name", "Ana Prueba"),
                               ("linkedin_expires", (self.moment + timedelta(days=50)).isoformat())):
                self.jobs._set(db, key, value)

    def ask(self, *requests):
        self.phone(job_requests=[{"at": (self.moment - timedelta(minutes=3)).isoformat(), **item} for item in requests])
        self.mobile.sync(force=True)
        for _ in requests:
            self.mobile.answer_jobs()
        answers = self.mobile._get("job_answers", {})
        return [answers[item["id"]] for item in requests]

    def test_pc_json_carries_the_account_the_posts_and_the_topics(self):
        self.mobile.activate()
        self.connect(); self.post(); self.post("d0", "Un post viejo.", "2026-11-01T10:00:00+00:00")
        self.mobile.sync(force=True)
        linkedin = self.pc()["linkedin"]
        self.assertEqual((linkedin["connected"], linkedin["name"]), (True, "Ana Prueba"))
        self.assertEqual([(post["id"], post["status"]) for post in linkedin["posts"]], [("d1", "draft"), ("d0", "published")])
        self.assertEqual(linkedin["posts"][0]["rev"], mobile.text_rev("Terminé mi brazo robótico con Arduino."))
        self.assertNotIn("token-de-prueba", json.dumps(self.pc()))  # The LinkedIn permission never leaves the PC.
        self.assertIsInstance(linkedin["topics"], list)

    def test_publish_needs_confirmation_the_same_text_and_a_fresh_request(self):
        self.mobile.activate()
        self.connect(); self.post()
        sent = []
        self.jobs.linkedin_publish = lambda draft, text, confirmed, photos: sent.append((draft, text, confirmed, photos)) or {"published": True}
        rev = mobile.text_rev("Terminé mi brazo robótico con Arduino.")
        answers = self.ask({"id": "l1", "kind": "li_publish", "draft": "d1", "rev": rev},  # No confirmation.
                           {"id": "l2", "kind": "li_publish", "draft": "d1", "rev": "otro", "confirmed": True},  # Text changed on the PC.
                           {"id": "l3", "kind": "li_publish", "draft": "d1", "rev": rev, "confirmed": True, "at": "2026-11-01T10:00:00+00:00"},  # Old.
                           {"id": "l4", "kind": "li_publish", "draft": "d1", "rev": rev, "confirmed": True})
        self.assertIn("confirmación", answers[0]["error"]); self.assertIn("cambió en tu PC", answers[1]["error"])
        self.assertIn("más de 2 días", answers[2]["error"]); self.assertEqual(answers[3]["done"], "Publicado en LinkedIn.")
        self.assertEqual(sent, [("d1", "Terminé mi brazo robótico con Arduino.", True, [])])

    def test_save_a_text_schedule_it_and_cancel_it(self):
        self.mobile.activate()
        self.connect(); self.post()
        rev = mobile.text_rev("Terminé mi brazo robótico con Arduino.")
        saved, = self.ask({"id": "l1", "kind": "li_save", "draft": "d1", "rev": rev, "text": "Terminé mi brazo robótico de 4 ejes."})
        self.assertEqual(saved["done"], "Texto guardado.")
        self.mobile.sync(force=True)
        post = self.pc()["linkedin"]["posts"][0]
        self.assertEqual(post["text"], "Terminé mi brazo robótico de 4 ejes.")
        planned, = self.ask({"id": "l2", "kind": "li_schedule", "draft": "d1", "rev": post["rev"], "confirmed": True, "when": "2026-11-25T09:30"})
        self.assertEqual(planned["done"], "Programado.")
        self.mobile.sync(force=True)
        post = self.pc()["linkedin"]["posts"][0]
        self.assertEqual(post["status"], "scheduled"); self.assertTrue(post["scheduled_at"].startswith("2026-11-25T09:30"))
        cancelled, = self.ask({"id": "l3", "kind": "li_cancel", "draft": "d1", "schedule": post["schedule"]})
        self.assertEqual(cancelled["done"], "Programación cancelada.")
        self.mobile.sync(force=True)
        self.assertEqual(self.pc()["linkedin"]["posts"][0]["status"], "draft")

    def test_a_new_post_is_written_by_the_pc(self):
        self.mobile.activate()
        made = []
        self.jobs.draft = lambda kind, vacancy, project: made.append((kind, vacancy, project)) or {"id": "d9", "title": "Post de LinkedIn · Brazo", "provider": "Gemini"}
        answer, = self.ask({"id": "l1", "kind": "li_post", "project": "brazo"})
        self.assertEqual((answer["draft"], made), ("d9", [("linkedin_post", None, "brazo")]))


class ElfoFromThePhone(DriveFixture):
    """0.1.96: free mode from the phone. Each action asks on the phone; its «Sí» comes back through Drive."""
    message = Recados.message
    def test_an_elfo_message_asks_on_the_phone_and_waits_for_its_answer(self):
        import threading
        self.mobile.activate()
        seen, chosen = {}, {}
        original = self.mobile.chat.send
        def send(request):
            seen.update(request)
            chosen["value"] = self.mobile.chat.elf.approvals.wait(request["id"], {"kind": "command", "title": "Usar la terminal",
                                                                                   "target": "dir", "command": "dir C:\\", "provider": "ChatGPT"})
            return {"answer": "Listo: " + chosen["value"], "provider": "ChatGPT", "model": "gpt"}
        self.mobile.chat.send = send
        identifier = "6b0e1f0a-3f1c-4c55-9f6c-0d6b1f3a9e10"
        self.phone(messages=[self.message(identifier, "Lista mi disco C", elfo=True), self.message("m2", "Normal", minutes=2, elfo="sí")])
        self.mobile.sync()
        self.assertEqual([item.get("elfo") for item in self.mobile.pending()], [True, False])  # Only a real true.
        worker = threading.Thread(target=self.mobile.answer_pending); worker.start()
        for _ in range(100):
            if self.mobile.elf_questions(): break
            threading.Event().wait(0.02)
        self.assertEqual((seen["persona"], seen["id"]), ("elfo", identifier))
        self.assertIn("{{free_mode}}", seen["details"]); self.assertNotIn("elf_access", seen)  # Never on its own: always asks.
        self.mobile.sync(force=True)
        question = self.pc()["elf_questions"][identifier]
        self.assertEqual((question["title"], question["target"]), ("Usar la terminal", "dir C:\\"))
        # A forged answer for another request and «allow this folder» do nothing; the real «Sí» does.
        self.phone(messages=[self.message(identifier, "Lista mi disco C", elfo=True)],
                   elf_answers=[{"id": "a0", "request": "otra", "permission": question["id"], "choice": "allow"},
                                {"id": "a1", "request": question["request"], "permission": question["id"], "choice": "allow_folder"},
                                {"id": "a2", "request": question["request"], "permission": question["id"], "choice": "allow"}])
        self.mobile.sync()
        worker.join(5)
        self.assertEqual(chosen["value"], "allow")
        self.assertEqual(self.mobile.elf_questions(), {})
        self.mobile.chat.send = original


class RestartDobby(DriveFixture):
    """0.1.98: DOBBY restarts for a saved new version when the phone asks, or by itself after 2 h; never mid-task."""
    def test_phone_button_and_two_hours_restart_only_when_nothing_runs(self):
        self.mobile.activate()
        restarts = []
        self.mobile.reopen = lambda: restarts.append(self.moment)
        self.assertIsNone(self.mobile.restart_check())  # Nothing new saved: nothing happens.
        self.mobile.version = lambda: "9.9.9"
        self.mobile.sync(force=True)
        due = self.pc()["restart_at"]
        self.assertEqual(datetime.fromisoformat(due) - self.moment, timedelta(hours=2))
        self.assertIsNone(self.mobile.restart_check())  # Not yet, and nobody asked.
        # The phone asks: it restarts, but not while an answer is being written.
        self.phone(restart_requests=[{"id": "r1", "at": self.moment.isoformat(), "version": "9.9.9"}])
        self.mobile.sync()
        with self.mobile._answering:
            self.assertIsNone(self.mobile.restart_check())
        self.assertEqual(self.mobile.restart_check(), "celular")
        self.assertEqual(len(restarts), 1)
        self.mobile.sync()  # The same request again does nothing.
        self.assertIsNone(self.mobile.restart_check())
        # By itself after 2 h, unless a task is running.
        self.moment += timedelta(hours=2, minutes=1)
        task = self.mobile.chat.activity.start("t1", "Una tarea")
        self.assertIsNone(self.mobile.restart_check())
        self.mobile.chat.activity.finish("t1", "ok")
        self.assertEqual(self.mobile.restart_check(), "solo")
        self.assertEqual(len(restarts), 2)
