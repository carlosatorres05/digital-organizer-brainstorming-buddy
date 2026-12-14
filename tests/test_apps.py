"""DOBBY como centro de apps (0.1.72): abrir una app sola, su acceso directo y la línea de cada app. Sin Windows ni internet."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from test_chat import FakeProvider
from test_jobs import PROFILE
from workbench import apps
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch, london
from workbench.notices import Notices

THURSDAY = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)


class OpenAlone(unittest.TestCase):
    def test_an_app_opens_alone_in_an_app_window(self):
        started = []
        result = apps.open_app("Empleo", 8765, browser=r"C:\Edge\msedge.exe", start=lambda args, **kwargs: started.append(args))
        self.assertEqual(result, {"opened": True, "url": "http://127.0.0.1:8765/?app=empleo"})
        self.assertEqual(started, [[r"C:\Edge\msedge.exe", "--app=http://127.0.0.1:8765/?app=empleo", "--new-window"]])

    def test_without_chrome_or_edge_the_page_opens_it(self):
        self.assertEqual(apps.open_app("racha", 8765, browser="", start=lambda *a, **k: self.fail("nada que abrir")),
                         {"opened": False, "url": "http://127.0.0.1:8765/?app=racha"})

    def test_only_known_apps(self):
        for name in ("finanzas", "../../x", "", None, "empleo&x=1"):
            with self.assertRaises(apps.AppError):
                apps.url(name, 8765)


class Shortcut(unittest.TestCase):
    def test_the_values_go_as_environment_variables(self):
        seen = {}

        class Done:
            returncode, stdout, stderr = 0, "C:\\Users\\ana\\OneDrive\\Escritorio\\DOBBY Tareas.lnk\n", ""

        def run(args, **kwargs):
            seen.update(args=args, env=kwargs["env"])
            return Done()
        result = apps.make_shortcut("tareas", r"C:\Users\ana\Projects\ai-workbench", run=run)
        self.assertEqual(result, {"path": "C:\\Users\\ana\\OneDrive\\Escritorio\\DOBBY Tareas.lnk", "name": "DOBBY Tareas.lnk"})
        self.assertEqual(seen["args"][-1], apps.SHORTCUT)  # The command never carries the paths.
        self.assertEqual((seen["env"]["DOBBY_APP"], seen["env"]["DOBBY_LINK_NAME"]), ("tareas", "DOBBY Tareas.lnk"))
        self.assertTrue(seen["env"]["DOBBY_LAUNCHER"].endswith("abrir-dobby.ps1"))
        self.assertIn("-Abrir -App", apps.SHORTCUT)

    def test_a_failure_says_why(self):
        class Failed:
            returncode, stdout, stderr = 1, "", "Acceso denegado"
        with self.assertRaisesRegex(apps.AppError, "Acceso denegado"):
            apps.make_shortcut("empleo", "C:\\DOBBY", run=lambda *a, **k: Failed())
        with self.assertRaises(apps.AppError):
            apps.make_shortcut("empleo", 'C:\\DO"BBY', run=lambda *a, **k: Failed())

    def test_the_launcher_knows_the_same_apps(self):
        launcher = (Path(__file__).resolve().parent.parent / "abrir-dobby.ps1").read_text(encoding="utf-8")
        self.assertIn("'^(" + "|".join(apps.APPS) + ")$'", launcher)
        self.assertIn("[string]$App=''", launcher)


class Lines(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="apps-", dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.store = Store(root / "apps.sqlite3"); self.store.seed()
        (root / "empleo").mkdir()
        (root / "empleo" / "perfil.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        self.moment = THURSDAY
        self.jobs = JobSearch(self.store, ChatService(self.store, providers={"ChatGPT": FakeProvider()}), root / "empleo",
                              fetch=lambda *a, **k: self.fail("sin internet"), clock=lambda: self.moment)
        self.notices = Notices(self.store, self.jobs)

    def test_each_app_says_what_matters_now(self):
        lines = self.notices.apps()["lines"]
        self.assertEqual(lines["racha"], "🔥 0 semanas · 🪙 0")
        self.assertEqual(lines["tareas"], "Crea tus tareas y gana monedas")
        self.assertEqual(lines["empleo"], "Esta semana 0 de 1 CV")
        game = self.jobs.game
        game.save_task({"name": "Gym", "coins": 30, "every": "dia"}); game.save_task({"name": "Leer", "coins": 20, "every": "dia"})
        game.do_task(game.state()["tasks"][0]["id"])
        self.jobs.add_application({"title": "Junior Developer", "employer": "Remote Co", "note": "LinkedIn Easy Apply"})
        lines = self.notices.apps()["lines"]
        self.assertEqual(lines["tareas"], "1 de 2 de hoy · ⚡ 1 día")
        self.assertEqual(lines["empleo"], "Esta semana ✓ cumplida")
        self.assertEqual(lines["racha"], "🔥 1 semana · 🪙 180")
        # 0.1.80: a task of fixed days counts as today's only on its days (Thursday yes, Sunday no).
        game.save_task({"name": "Clase", "coins": 20, "every": "dias", "days": [3]}); game.save_task({"name": "Misa", "coins": 50, "every": "dias", "days": [6]})
        self.assertEqual(self.notices.apps()["lines"]["tareas"], "1 de 3 de hoy · ⚡ 1 día")


if __name__ == "__main__":
    unittest.main()
