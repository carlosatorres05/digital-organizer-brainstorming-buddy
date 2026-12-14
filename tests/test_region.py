from datetime import date, datetime, timezone
import unittest
from unittest.mock import patch

from test_job_game import GameTestCase
from workbench import region
from workbench.job_game import clean_event
from workbench.jobs import weekly_slot
from workbench.memory_review import monthly_slot
from workbench.stats import week_of


class CalendarTests(unittest.TestCase):
    def test_same_instant_two_dates_and_dst(self):
        now = datetime.fromisoformat("2026-12-11T02:28:00+00:00")
        self.assertEqual(region.to_local(now, "America/Mexico_City").isoformat(), "2026-12-10T20:28:00")
        self.assertEqual(region.to_local(now, "Europe/London").day, 11)
        self.assertEqual(region.candidates(datetime(2026, 3, 29, 1, 30), "Europe/London"), [])
        self.assertEqual(len(region.candidates(datetime(2026, 10, 25, 1, 30), "Europe/London")), 2)
        for zone in ["America/Mexico_City", "Asia/Kathmandu", "Pacific/Auckland"]:
            for slot, hour in [(weekly_slot(now, zone=zone), 9), (monthly_slot(now, zone=zone), 18)]:
                self.assertEqual(region.to_local(slot, zone).time().isoformat(), f"{hour:02d}:00:00")
        self.assertEqual(week_of("2026-12-14T02:00:00Z", "America/Mexico_City"), "2026-W50")


class RegionGame(GameTestCase):
    def test_pack_day_survives_travel_and_sync(self):
        clock = self.store.region = region.Region(self.store)
        with patch.object(region, "system_zone", return_value="America/Mexico_City"):
            self.assertEqual(clock.zone, "America/Mexico_City")
            self.moment = datetime.fromisoformat("2026-12-11T02:28:00+00:00")
            for name in ["Leer", "Caminar", "Entrenar"]:
                tasks = self.game.save_task({"name":name, "coins":2, "every":"dia"})["tasks"]
                self.game.do_task(next(t["id"] for t in tasks if t["name"] == name))
            state = self.game.state()
            self.assertEqual(state["album"]["ready"], ["2026-12-10"])
            self.game.album_action("open", "2026-12-10")
            self.assertTrue(state["days"]["today"])
        london = {"zone":"Europe/London","currency":"MXN","rate":23.55,"updated_at":"2026-12-11T03:00:00Z"}
        clock.save(london)
        clock.save(dict(london, zone="UTC", updated_at="2026-12-11T02:59:00Z"))
        self.assertEqual(region.Region(self.store).prefs["rate"], 23.55)
        self.assertEqual(self.game._today(), date(2026, 12, 11))
        copy = self.game.export()
        for fact in copy["events"]:
            self.assertEqual(clean_event(fact)["week"], fact["week"])
        self.game.merge(copy)
        after = self.game.state()
        self.assertEqual(after["balance"], state["balance"])
        self.assertIn("2026-12-10", after["album"]["opened"])
        self.assertFalse(after["days"]["today"])
