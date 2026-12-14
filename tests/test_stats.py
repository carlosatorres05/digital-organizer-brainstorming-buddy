"""Weekly figures per model, recorded by DOBBY for the owner's own study."""
import csv
import json
import tempfile
import unittest
import uuid
from pathlib import Path

from test_chat import FakeProvider
from workbench import stats
from workbench.chat import ChatService
from workbench.core import Store


class StatsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "stats.sqlite3")
        self.store.seed()
        self.gpt = FakeProvider()
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt})
        self.folder = Path(self.tmp.name) / "estadisticas"

    def send(self, task="Organiza las actividades de mi semana."):
        return self.chat.send({"project_id": 1, "conversation_id": str(uuid.uuid4()), "id": str(uuid.uuid4()), "task": task})

    def table(self, name):
        with open(self.folder / name, encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))

    def test_weeks_follow_the_iso_calendar(self):
        self.assertEqual(stats.week_of("2026-11-07T17:00:00+00:00"), "2026-W45")
        self.assertEqual(stats.week_of("2026-01-01T00:00:00Z"), "2026-W01")
        self.assertEqual(stats.week_start("2026-W45"), "2026-11-02")

    def test_each_answer_updates_the_weekly_files(self):
        self.gpt.usage = {"totalTokens": 120, "inputTokens": 100, "outputTokens": 20}
        self.send()
        self.send()
        rows = self.table("semanas-por-modelo.csv")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["ia"], row["modelo"], row["intentos"], row["respondidos"], row["fallidos"]), ("ChatGPT", "gpt-6.1-sol", "2", "2", "0"))
        self.assertEqual((row["tokens_total"], row["tokens_total_promedio"], row["con_tokens"]), ("240", "120.0", "2"))
        task = self.table("semanas-por-tarea.csv")[0]
        self.assertEqual((task["forma_de_trabajar"], task["respondidos"]), ("General", "2"))
        report = json.loads((self.folder / "resumen.json").read_text(encoding="utf-8"))
        self.assertEqual(report["intentos"], 2)

    def test_unreported_tokens_stay_empty_not_zero(self):
        self.send()
        row = self.table("semanas-por-modelo.csv")[0]
        self.assertEqual((row["tokens_total"], row["tokens_total_promedio"], row["con_tokens"]), ("", "", "0"))

    def test_without_a_comparable_meter_reading_the_quota_stays_empty(self):
        with self.store.connection() as db:
            stats.record(db, "r1", "2026-11-07T10:00:00+00:00", "Gemini", "ok", model="gemini-4-argon")
            row = stats.weekly(db)["por_modelo"][0]
        self.assertEqual((row["puntos_cuota_5h"], row["puntos_cuota_7d"], row["con_cuota_7d"]), (None, None, 0))

    def test_failures_are_counted(self):
        from workbench.chat import ChatError
        self.gpt.failure = ChatError("Falla simulada.")
        with self.assertRaises(ChatError):
            self.send()
        row = self.table("semanas-por-modelo.csv")[0]
        self.assertEqual((row["intentos"], row["respondidos"], row["fallidos"]), ("1", "0", "1"))

    def test_quota_points_come_from_the_observed_change(self):
        with self.store.connection() as db:
            stats.record(db, "r1", "2026-11-07T10:00:00+00:00", "Claude", "ok", model="claude-opus-5-5",
                         quota={"observed_delta": {"comparable": True, "windows": [
                             {"window_minutes": 300, "used_percentage_points": 2}, {"window_minutes": 10080, "used_percentage_points": 1}]}})
            stats.record(db, "r2", "2026-11-07T11:00:00+00:00", "Claude", "ok", model="claude-opus-5-5",
                         quota={"observed_delta": {"comparable": False, "windows": []}})
            row = stats.weekly(db)["por_modelo"][0]
        self.assertEqual((row["puntos_cuota_5h"], row["con_cuota_5h"], row["puntos_cuota_7d"], row["con_cuota_7d"]), (2, 1, 1, 1))

    def test_the_weekly_figures_are_served_locally(self):
        import test_chat
        self.send()
        status, body = test_chat.ChatTests.request(self, "GET", "/api/stats/weekly")
        self.assertEqual(status, 200)
        self.assertEqual(body["por_modelo"][0]["respondidos"], 1)

    def test_history_saved_before_the_table_also_counts(self):
        self.send()
        with self.store.connection() as db:
            db.execute("DELETE FROM model_attempts")
        reopened = ChatService(Store(self.store.path), providers={"ChatGPT": self.gpt})
        self.assertEqual(reopened.weekly_stats()["intentos"], 1)
        ChatService(Store(self.store.path), providers={"ChatGPT": self.gpt})  # Starting again adds nothing twice.
        self.assertEqual(reopened.weekly_stats()["intentos"], 1)


if __name__ == "__main__":
    unittest.main()
