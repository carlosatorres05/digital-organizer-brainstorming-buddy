"""Avisos de DOBBY (notices.py, 0.1.71) y su archivo para Muse, con reloj y datos ficticios, sin internet ni IA."""
from datetime import datetime, timedelta, timezone
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from test_chat import FakeProvider
from test_jobs import PROFILE
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch, london
from workbench.mobile import MobileSync
from workbench.notices import MUSE_FILE, Notices, lacking

THURSDAY = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)  # Winter: London = UTC.


class NoticesTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="notices-", dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / "notices.sqlite3"); self.store.seed()
        (self.root / "empleo").mkdir()
        (self.root / "empleo" / "perfil.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        self.moment = THURSDAY
        self.provider = FakeProvider()
        def no_network(*args, **kwargs): raise AssertionError("Los avisos no usan internet")
        self.jobs = JobSearch(self.store, ChatService(self.store, providers={"ChatGPT": self.provider}), self.root / "empleo",
                              fetch=no_network, clock=lambda: self.moment)
        self.notices = Notices(self.store, self.jobs)

    def vacancy(self, title, closing=None, description="Part time PLC work."):
        item = {"title": title, "employer": "Hull Robotics", "location": "Hull", "url": "https://example.org/" + title.replace(" ", "-"),
                "source": "Prueba local", "description": description, "closing": closing}
        return self.jobs._store_found("fixture", [item], self.jobs.criteria(), london(self.moment).date())[0][0]

    def done_run(self, identifier="run-1", days_ago=0):
        started = (self.moment - timedelta(days=days_ago)).isoformat(timespec="seconds")
        with self.store.connection() as db:
            db.execute("INSERT INTO job_runs(id, trigger, started_at, finished_at, status, found, new) VALUES(?, 'programada', ?, ?, 'done', 1, 1)",
                       (identifier, started, started))

    def kinds(self, state=None):
        state = state or self.notices.state()
        return [(item["kind"], item["level"]) for item in state["items"]]


class Ordering(NoticesTestCase):
    def test_urgent_first_and_each_notice_has_an_action(self):
        self.done_run()
        self.jobs.insights.annotate = lambda vacancies: [item.update({"stars": {"stars": 3}, "insight": None}) for item in vacancies]
        self.vacancy("PLC Technician", closing="2026-12-04")  # Tomorrow, but only 'nueva' and 3 stars: not on the list.
        liked = self.vacancy("Controls Intern", closing="2026-12-04")
        self.jobs.update_vacancy(liked, "interesa")
        state = self.notices.state()
        kinds = self.kinds(state)
        self.assertEqual(kinds[0], ("vence", "urgente"))
        self.assertIn(("racha", "importante"), kinds)  # Thursday, no CV yet: 3 days left.
        self.assertEqual([item["level"] for item in state["items"]], sorted((item["level"] for item in state["items"]),
                                                                              key=["urgente", "importante", "info"].index))
        closing = state["items"][0]
        self.assertEqual(closing["title"], "«Controls Intern» cierra mañana")
        self.assertEqual(closing["action"], {"label": "Ver vacantes", "place": "jobs"})
        for item in state["items"]:
            self.assertTrue(item["id"] and item["title"] and item["text"] and item["action"]["place"] and item["since"])
        self.assertEqual(self.provider.calls, [])

    def test_stars_count_for_new_vacancies(self):
        self.done_run()
        identifier = self.vacancy("Automation Technician", closing="2026-12-08")
        self.jobs.insights.annotate = lambda vacancies: [item.update({"stars": {"stars": 5}, "insight": None}) for item in vacancies]
        notice = [item for item in self.notices.state()["items"] if item["kind"] == "vence"][0]
        self.assertEqual((notice["level"], notice["text"]), ("importante", "Hull Robotics · Tiene 5 estrellas. Manda tu CV antes de que cierre."))
        self.jobs.update_vacancy(identifier, "descartada")
        self.assertNotIn("vence", [kind for kind, _ in self.kinds()])

    def test_a_met_week_has_no_streak_notice(self):
        self.done_run()
        self.jobs.add_application({"title": "Junior Developer", "employer": "Remote Co", "note": "LinkedIn Easy Apply"})
        self.assertNotIn("racha", [kind for kind, _ in self.kinds()])

    def test_streak_levels_follow_the_days_left(self):
        self.done_run()
        self.vacancy("PLC Technician")
        self.moment = datetime(2026, 11, 30, 10, tzinfo=timezone.utc)  # Monday: just a reminder.
        self.assertIn(("racha", "info"), self.kinds())
        self.moment = datetime(2026, 12, 5, 10, tzinfo=timezone.utc)  # Saturday.
        self.assertIn(("racha", "urgente"), self.kinds())

    def test_one_broken_part_does_not_hide_the_rest(self):
        self.done_run()
        liked = self.vacancy("Controls Intern", closing="2026-12-04")
        self.jobs.update_vacancy(liked, "interesa")
        self.notices._streak = lambda jobs, today: 1 / 0
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.kinds()[0], ("vence", "urgente"))


class EachNotice(NoticesTestCase):
    def test_time_to_search(self):
        self.assertIn(("buscar", "importante"), self.kinds())
        self.done_run(days_ago=9)
        notice = [item for item in self.notices.state()["items"] if item["kind"] == "buscar"][0]
        self.assertIn("hace 9 días", notice["text"])
        self.done_run("run-2")
        self.vacancy("PLC Technician")
        self.assertNotIn("buscar", [kind for kind, _ in self.kinds()])

    def test_no_open_vacancies_means_search(self):
        self.done_run()
        notice = [item for item in self.notices.state()["items"] if item["kind"] == "buscar"][0]
        self.assertEqual(notice["text"], "No te quedan vacantes abiertas para mandar el CV de esta semana.")

    def test_new_vacancies_of_the_last_search(self):
        self.done_run("run-1")
        with self.store.connection() as db:
            db.execute("UPDATE job_vacancies SET first_run='run-1'")
        self.vacancy("PLC Technician")
        with self.store.connection() as db:
            db.execute("UPDATE job_vacancies SET first_run='run-1'")
        notice = [item for item in self.notices.state()["items"] if item["kind"] == "nuevas"][0]
        self.assertEqual(notice["title"], "1 vacante nueva por revisar")

    def test_follow_up_after_ten_days(self):
        self.done_run()
        identifier = self.vacancy("PLC Technician")
        self.moment = THURSDAY - timedelta(days=12)
        self.jobs.update_vacancy(identifier, "enviada", "Por correo")
        self.moment = THURSDAY
        notice = [item for item in self.notices.state()["items"] if item["kind"] == "seguimiento"][0]
        self.assertIn("hace 12 días", notice["text"])

    def test_pending_topics_empty_for_a_month(self):
        self.done_run()
        self.jobs.archive_project("plc", True)
        self.assertNotIn("pendientes", [kind for kind, _ in self.kinds()])
        self.moment = THURSDAY + timedelta(days=31)
        self.done_run("run-2")
        notice = [item for item in self.notices.state()["items"] if item["kind"] == "pendientes"][0]
        self.assertEqual((notice["level"], notice["action"]["place"]), ("importante", "jobs-linkedin"))
        self.jobs.archive_project("plc", False)
        self.assertNotIn("pendientes", [kind for kind, _ in self.kinds()])

    def test_the_post_rule_is_announced_before_it_starts(self):
        self.done_run()
        notice = [item for item in self.notices.state()["items"] if item["kind"] == "regla-linkedin"][0]
        self.assertIn("Desde el lunes 7 dic", notice["text"])
        self.moment = THURSDAY + timedelta(days=4)  # Monday 7: the rule is on, the week asks for a post.
        self.done_run("run-2")
        self.vacancy("PLC Technician")
        kinds = self.kinds()
        self.assertNotIn("regla-linkedin", [kind for kind, _ in kinds])
        racha = [item for item in self.notices.state()["items"] if item["kind"] == "racha"][0]
        self.assertTrue(racha["text"].startswith("Te faltan 1 CV y 1 post de LinkedIn"))

    def test_scheduled_post_that_did_not_go_out(self):
        self.done_run()
        state = self.jobs.state()
        state["drafts"] = [{"id": "d1", "title": "Robot", "published_at": None, "deleted_at": None,
                            "schedule": {"id": "s1", "status": "missed", "scheduled_at": "2026-12-02T09:00:00+00:00"}}]
        self.jobs.state = lambda *args: state
        self.assertEqual(self.kinds()[0], ("post", "urgente"))

    def test_linkedin_permission_about_to_expire(self):
        self.done_run()
        state = self.jobs.state()
        state["linkedin"] = {"connected": True, "expires": (THURSDAY + timedelta(days=3)).isoformat()}
        self.jobs.state = lambda *args: state
        notice = [item for item in self.notices.state()["items"] if item["kind"] == "linkedin"][0]
        self.assertEqual(notice["title"], "El permiso de LinkedIn vence en 3 días")

    def test_a_reward_you_can_afford(self):
        self.done_run()
        self.jobs.game.save_reward({"name": "Cine", "price": 100})
        self.jobs.add_application({"title": "Junior Developer", "employer": "Remote Co", "note": "LinkedIn Easy Apply"})
        self.assertIn(("premio", "info"), self.kinds())

    def test_lacking_words(self):
        self.assertEqual(lacking({"goal": 2, "count": 0})[0], "Te faltan 2 CVs")
        self.assertEqual(lacking({"goal": 1, "count": 1, "needs_post": True, "posts": 0})[0], "Te falta 1 post de LinkedIn")


class ForMuse(NoticesTestCase):
    def setUp(self):
        super().setUp()
        drive = tempfile.TemporaryDirectory(prefix="muse-drive-")  # Outside DOBBY's folder, like the real Drive.
        self.addCleanup(drive.cleanup)
        self.drive = Path(drive.name) / "Mi unidad"; self.drive.mkdir()
        self.mobile = MobileSync(self.store, self.jobs, Path(__file__).resolve().parent.parent, self.root, clock=lambda: self.moment,
                                 find=lambda: self.drive)
        self.mobile.notices = self.notices
        self.notices.mobile = self.mobile
        self.mobile.activate()
        self.file = self.drive / "DOBBY-celular" / MUSE_FILE

    def test_the_file_lists_notices_by_urgency_and_marks_new_ones(self):
        liked = self.vacancy("Controls Intern", closing="2026-12-04")
        self.jobs.update_vacancy(liked, "interesa")
        self.mobile.sync(force=True)
        text = self.file.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("AVISOS DE DOBBY\nActualizado: jueves 3 dic 2026, 10:00 (Europe/London)"))
        self.assertIn("1. [URGENTE] [NUEVO] «Controls Intern» cierra mañana", text)
        self.assertIn("RESUMEN\n- Racha: 0 semanas", text)
        self.assertNotIn("PRIVADO", text)  # Nothing from the contact data of the profile.
        self.moment += timedelta(days=1, minutes=10)
        self.mobile.sync(force=True)
        self.assertNotIn("[NUEVO] «Controls Intern»", self.file.read_text(encoding="utf-8"))

    def test_only_rewritten_when_something_changes(self):
        self.mobile.sync(force=True)
        first = self.file.stat().st_mtime_ns
        self.moment += timedelta(minutes=6)
        self.mobile.sync()
        self.assertEqual(self.file.stat().st_mtime_ns, first)
        liked = self.vacancy("Controls Intern", closing="2026-12-04")
        self.jobs.update_vacancy(liked, "interesa")
        self.moment += timedelta(minutes=6)
        self.mobile.sync()
        self.assertIn("Controls Intern", self.file.read_text(encoding="utf-8"))

    def test_switching_it_off_says_so_in_the_file(self):
        self.mobile.sync(force=True)
        status = self.mobile.muse(False)
        self.assertFalse(status["muse"]["on"])
        self.assertIn("apagados", self.file.read_text(encoding="utf-8"))
        self.assertIn("Avisos de DOBBY", status["muse"]["prompt"])
        with self.assertRaises(ValueError):
            self.mobile.muse("sí")


class Route(unittest.TestCase):
    def test_the_page_reads_the_notices_and_switches_muse(self):
        from types import SimpleNamespace
        from app import Handler
        from test_workbench import MemorySocket
        tmp = tempfile.TemporaryDirectory(prefix="notices-http-", dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / "http.sqlite3"); store.seed()
        server = SimpleNamespace(server_address=("127.0.0.1", 8765))

        def request(method, path, data=None):
            body = b"" if data is None else json.dumps(data).encode()
            head = (f"{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\nX-Workbench-Token: t\r\n\r\n")
            sock = MemorySocket(head.encode() + body)
            Handler(sock, ("127.0.0.1", 12345), server, store=store, csrf="t")
            top, payload = bytes(sock.output).split(b"\r\n\r\n", 1)
            return int(top.split(b" ")[1]), json.loads(payload)

        with contextlib.redirect_stderr(io.StringIO()):
            code, state = request("GET", "/api/notices")
        self.assertEqual(code, 200)
        self.assertEqual(set(state), {"items", "counts", "at"})
        code, status = request("GET", "/api/mobile/status")
        self.assertEqual((code, status["muse"]["available"], status["muse"]["on"]), (200, True, True))
        code, status = request("POST", "/api/mobile/muse", {"on": False})
        self.assertEqual((code, status["muse"]["on"]), (200, False))


if __name__ == "__main__":
    unittest.main()
