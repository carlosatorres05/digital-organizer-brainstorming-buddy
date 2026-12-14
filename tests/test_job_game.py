"""Racha y monedas de Empleo (job_game.py), con reloj y datos ficticios, sin internet ni IA."""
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
from workbench.job_game import GameError, JobGame
from workbench.jobs import JobError, JobSearch, london

MONDAY = datetime(2026, 11, 23, 10, tzinfo=timezone.utc)  # Winter: London = UTC.


class GameTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="job-game-", dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "game.sqlite3"); self.store.seed()
        self.moment = MONDAY
        self.game = JobGame(self.store, lambda: self.moment)
        self.game.state()  # The game starts this week.
        self.count = 0

    def at(self, weeks=0, days=0, hours=0):
        self.moment = MONDAY + timedelta(weeks=weeks, days=days, hours=hours)

    def send(self, identifier=None, previous="interesa"):
        self.count += 1
        identifier = identifier or f"v{self.count}"
        return self.game.on_state({"id": identifier, "title": "Puesto " + identifier, "employer": "Empresa ficticia"}, previous, "enviada")

    def move(self, identifier, previous, state):
        return self.game.on_state({"id": identifier, "title": "Puesto", "employer": "Empresa"}, previous, state)


class Coins(GameTestCase):
    def test_a_cv_gives_100_and_the_first_of_the_week_meets_the_goal(self):
        first = self.send()
        self.assertEqual([(change["reason"], change["coins"]) for change in first["changes"]], [("cv_sent", 100), ("weekly_goal", 50)])
        self.assertEqual(first["changes"][0]["label"], "CV enviado · Puesto v1 · Empresa ficticia")
        second = self.send()
        self.assertEqual([(change["reason"], change["coins"]) for change in second["changes"]], [("cv_sent", 100)])
        state = self.game.state()
        self.assertEqual((state["balance"], state["pounds"], state["cvs"], state["week"]["count"], state["week"]["met"]), (250, "2.50", 2, 2, True))

    def test_the_same_vacancy_counts_once_and_a_slip_is_undone(self):
        self.send("a")
        self.move("a", "enviada", "seguimiento")
        self.assertEqual(self.game.balance(), 180)  # 100 + 50 + 30 for the follow-up.
        self.move("a", "seguimiento", "enviada")  # Back to Enviada: the follow-up was a slip, the CV is not sent twice.
        self.assertEqual(self.game.balance(), 150)
        undone = self.move("a", "enviada", "interesa")  # It was never sent.
        self.assertEqual(sorted(change["coins"] for change in undone["changes"]), [-100, -50])
        self.assertEqual(self.game.balance(), 0)
        self.send("a")
        self.assertEqual(self.game.balance(), 150)

    def test_a_rejection_keeps_the_coins(self):
        self.send("a")
        self.move("a", "enviada", "descartada")
        self.assertEqual(self.game.balance(), 150)

    def test_preparing_counts_once_and_a_follow_up_needs_a_cv_first(self):
        self.move("p", "interesa", "preparada")
        self.move("p", "preparada", "preparada")
        self.move("q", "interesa", "seguimiento")
        self.assertEqual(self.game.balance(), 20)
        self.assertEqual([item["label"] for item in self.game.state()["history"]], ["Candidatura preparada · Puesto · Empresa"])


class Streak(GameTestCase):
    def test_the_goal_rises_every_four_weeks_in_a_row_with_a_bonus(self):
        for week in range(4):
            self.at(weeks=week)
            self.assertEqual(self.game.state()["week"]["goal"], 1)
            self.send()
        state = self.game.state()
        self.assertEqual((state["streak"]["current"], state["balance"]), (4, 4 * 150 + 200))
        self.assertIn("Racha · 4 semanas seguidas", [item["label"] for item in state["history"]])
        self.at(weeks=4)
        state = self.game.state()
        self.assertEqual((state["week"]["goal"], state["streak"]["current"], state["streak"]["alive"]), (2, 4, True))
        self.send()
        self.assertFalse(self.game.state()["week"]["met"])
        self.send()
        state = self.game.state()
        self.assertEqual((state["week"]["met"], state["streak"]["current"], state["week"]["goal_rises_in"]), (True, 5, 4))

    def test_a_missed_week_resets_the_streak_and_the_goal(self):
        for week in range(4):
            self.at(weeks=week); self.send()
        self.at(weeks=4); self.send(); self.send()  # The fifth week asks for 2.
        self.at(weeks=6)  # Week 5 had nothing.
        state = self.game.state()
        self.assertEqual((state["streak"]["current"], state["streak"]["best"], state["week"]["goal"]), (0, 5, 1))
        self.assertEqual([item["status"] for item in state["weeks"]][-3:], ["cumplida", "fallida", "en_curso"])

    def test_the_week_ends_on_sunday_night_in_london(self):
        self.moment = datetime(2027, 7, 4, 23, 30, tzinfo=timezone.utc)  # Sunday 23:30 UTC = Monday 00:30 in London (summer).
        self.assertEqual(london(self.moment).weekday(), 0)
        self.send()
        self.assertEqual(self.game.state()["week"]["start"], "2027-07-05")

    def test_a_protector_saves_one_missed_week(self):
        self.send(); self.send(); self.send()  # 350: the protector costs 300.
        self.game.redeem({"shield": True})
        self.at(weeks=2)  # Week 1 missed: the protector goes.
        state = self.game.state()
        self.assertEqual([item["status"] for item in state["weeks"]], ["cumplida", "protegida", "en_curso"])
        self.assertEqual((state["streak"]["current"], state["streak"]["alive"], state["shields"]), (1, True, 0))
        used = [item for item in state["history"] if item["reason"] == "shield_used"][0]
        with self.assertRaisesRegex(GameError, "ya cuidó"):
            self.game.undo([item for item in state["history"] if item["reason"] == "shield"][0]["id"])
        self.at(weeks=3)  # Week 2 missed too, with no protector left.
        self.assertEqual(self.game.state()["streak"]["current"], 0)
        self.assertEqual(self.game.state()["history"].count(used), 1)  # Used once, not again on every refresh.

    def test_a_protector_bought_after_the_missed_week_does_not_reach_back(self):
        self.send(); self.send(); self.send()
        self.at(weeks=2)
        self.game.redeem({"shield": True})
        state = self.game.state()
        self.assertEqual([item["status"] for item in state["weeks"]], ["cumplida", "fallida", "en_curso"])
        self.assertEqual((state["shields"], state["streak"]["current"]), (1, 0))

    def test_the_risk_warning_comes_from_friday(self):
        self.send(); self.at(weeks=1, days=3)
        self.assertFalse(self.game.state()["streak"]["at_risk"])
        self.at(weeks=1, days=4)
        state = self.game.state()
        self.assertTrue(state["streak"]["at_risk"]); self.assertEqual(state["week"]["days_left"], 2)


class Shop(GameTestCase):
    def test_rewards_and_pounds_never_cost_more_than_the_balance(self):
        self.send(); self.send(); self.send()  # 350
        self.game.save_reward({"name": "  Cena   fuera ", "price": 300})
        self.game.save_reward({"name": "Juego nuevo", "price": 2000})
        rewards = {item["name"]: item for item in self.game.state()["rewards"]}
        self.assertEqual(set(rewards), {"Cena fuera", "Juego nuevo"})
        with self.assertRaisesRegex(GameError, "Te faltan 1650 monedas"):
            self.game.redeem({"reward_id": rewards["Juego nuevo"]["id"]})
        state = self.game.redeem({"reward_id": rewards["Cena fuera"]["id"]})
        self.assertEqual((state["balance"], state["event"]["label"]), (50, "Premio · Cena fuera"))
        cash = self.game.redeem({"pounds": "0,456"})
        self.assertEqual((cash["balance"], cash["cash_total"], cash["event"]["label"]), (4, "0.46", "Dinero para gastar · £0.46"))
        for wrong in ("", "abc", "-1", "NaN", "Infinity", "20000"):
            with self.subTest(wrong=wrong), self.assertRaises(GameError):
                self.game.redeem({"pounds": wrong})

    def test_a_purchase_is_undone_once(self):
        self.send()
        spend = self.game.redeem({"pounds": "1"})["event"]
        self.assertEqual(self.game.undo(spend["id"])["balance"], 150)
        with self.assertRaisesRegex(GameError, "ya estaba deshecho"):
            self.game.undo(spend["id"])
        earned = [item for item in self.game.state()["history"] if item["reason"] == "cv_sent"][0]
        with self.assertRaisesRegex(GameError, "Solo se deshacen"):
            self.game.undo(earned["id"])

    def test_a_deleted_reward_leaves_the_shop(self):
        self.game.save_reward({"name": "Cine", "price": 500})
        reward = self.game.state()["rewards"][0]
        self.game.save_reward({"id": reward["id"], "name": "Cine con palomitas", "price": 600})
        self.assertEqual([(item["name"], item["price"]) for item in self.game.state()["rewards"]], [("Cine con palomitas", 600)])
        self.assertEqual(self.game.delete_reward(reward["id"])["rewards"], [])
        with self.assertRaises(GameError):
            self.game.redeem({"reward_id": reward["id"]})
        for wrong in ({"name": "", "price": 5}, {"name": "x", "price": 0}, {"name": "x", "price": "mucho"}):
            with self.subTest(wrong=wrong), self.assertRaises(GameError):
                self.game.save_reward(wrong)


class Rules(GameTestCase):
    def test_new_rules_count_from_this_week_and_past_weeks_keep_theirs(self):
        self.send()
        self.at(weeks=1)
        self.game.save_rules({"cv_sent": 200, "weekly_goal": 0, "goal_start": 2})
        state = self.game.state()
        self.assertEqual((state["rules"]["cv_sent"], state["week"]["goal"], state["weeks"][0]["status"]), (200, 2, "cumplida"))
        self.send()
        self.assertEqual(self.game.balance(), 150 + 200)  # Last week's bonus stays; this week has no bonus and needs 2.
        for wrong in ({"goal_max": 0}, {"coins_per_pound": 0}, {"cv_sent": "x"}, {"goal_start": 5, "goal_max": 3}):
            with self.subTest(wrong=wrong), self.assertRaises(GameError):
                self.game.save_rules(wrong)


class PhoneCopy(GameTestCase):
    def test_two_copies_join_without_duplicating_bonuses(self):
        phone_store = Store(Path(self.tmp.name) / "phone.sqlite3"); phone_store.seed()
        phone = JobGame(phone_store, lambda: self.moment)
        self.send("pc-1")
        phone.on_state({"id": "phone-1", "title": "Puesto", "employer": "Otra"}, "interesa", "enviada")
        phone.save_reward({"name": "Salida", "price": 100})
        merged = self.game.merge(phone.export())
        # Both copies earned the same week's bonus: same id, counted once.
        self.assertEqual((merged["balance"], merged["cvs"]), (250, 2))
        self.assertEqual([item["name"] for item in merged["rewards"]], ["Salida"])
        again = self.game.merge(phone.export())
        self.assertEqual(again["balance"], 250)
        phone.merge(self.game.export())
        self.assertEqual(phone.balance(), 250)
        devices = {event["device"] for event in self.game.export()["events"]}
        self.assertEqual(len(devices), 2)
        with self.assertRaises(GameError):
            self.game.merge({"format": "otra-cosa"})


class TwoDevices(GameTestCase):
    def test_bonuses_stored_by_0_1_62_are_calculated_instead(self):
        self.send()
        with self.store.connection() as db:  # What 0.1.62 left in the base: a stored bonus and its undo, and a used protector.
            for row in (("old-bonus", "earn", "weekly_goal", 50, MONDAY.date().isoformat()), ("old-undo", "undo", "weekly_goal", -50, "old-bonus"),
                        ("old-bonus-2", "earn", "weekly_goal", 50, MONDAY.date().isoformat()), ("old-shield", "shield_used", "shield_used", 0, "2026-11-16")):
                db.execute("INSERT INTO game_events(id,created_at,device,kind,reason,coins,ref,week,detail) VALUES(?,?,?,?,?,?,?,?,'{}')",
                           (row[0], MONDAY.isoformat(), "pc-viejo", row[1], row[2], row[3], row[4], "2026-11-23"))
        state = self.game.state()
        self.assertEqual(state["balance"], 150)
        self.assertEqual([item["reason"] for item in state["history"]], ["weekly_goal", "cv_sent"])
        self.assertNotIn("old-bonus-2", [event["id"] for event in self.game.export()["events"]])

    def test_the_same_vacancy_marked_on_both_devices_counts_once(self):
        phone_store = Store(Path(self.tmp.name) / "phone.sqlite3"); phone_store.seed()
        phone = JobGame(phone_store, lambda: self.moment)
        self.send("v1")
        self.at(hours=2)
        phone.on_state({"id": "v1", "title": "Puesto", "employer": "Empresa"}, "interesa", "enviada")
        merged = self.game.merge(phone.export())
        self.assertEqual((merged["balance"], merged["cvs"], merged["week"]["count"]), (150, 1, 1))
        # Undone here: every copy of that CV goes, so it does not come back from the other device.
        undone = self.move("v1", "enviada", "interesa")
        self.assertEqual(sorted(change["coins"] for change in undone["changes"]), [-100, -100, -50])
        self.assertEqual(self.game.balance(), 0)

    def test_a_copy_with_strange_facts_is_refused_whole(self):
        good = {"id": "ok", "created_at": MONDAY.isoformat(), "device": "celular-1", "kind": "earn", "reason": "cv_sent", "coins": 100, "ref": "v9", "detail": {}}
        for bad in ({**good, "kind": "regalo"}, {**good, "coins": "muchas"}, {**good, "created_at": "ayer"}, {**good, "id": ""}, "texto"):
            with self.subTest(bad=bad), self.assertRaises(GameError):
                self.game.merge({"format": "dobby-juego-1", "events": [good, bad]})
        self.assertEqual(self.game.balance(), 0)


class LinkedInWeeks(GameTestCase):
    """0.1.71: weeks with LinkedIn topics pending ask for 1 post too."""

    def test_the_rule_starts_the_next_monday(self):
        self.assertFalse(self.game.sync_linkedin(3))
        self.assertEqual(self.game.linkedin_start(), "2026-11-30")
        self.send()
        self.assertTrue(self.game.state()["week"]["met"])  # This week only asked for the CV.

    def test_a_week_with_topics_needs_a_post(self):
        self.game.sync_linkedin(2)
        self.at(weeks=1)
        self.assertTrue(self.game.sync_linkedin(2))
        self.assertFalse(self.game.sync_linkedin(2))  # Marked once per week.
        self.send()
        week = self.game.state()["week"]
        self.assertEqual((week["met"], week["needs_post"], week["posts"], week["status"]), (False, True, 0, "en_curso"))
        self.at(weeks=1, days=2)
        moved = self.game.on_post("draft:d1", "Robot de reciclaje")
        self.assertEqual([change["reason"] for change in moved["changes"]], ["linkedin_post", "weekly_goal"])
        self.assertTrue(self.game.state()["week"]["met"])
        self.assertEqual(self.game.on_post("draft:d1", "Robot de reciclaje")["changes"], [])  # Counted once.
        self.assertEqual(self.game.state()["history"][0]["label"], "Meta de la semana · semana del 30 nov · meta de 1")

    def test_without_a_post_the_week_fails(self):
        self.game.sync_linkedin(1)
        self.at(weeks=1)
        self.game.sync_linkedin(1); self.send()
        self.at(weeks=2)
        state = self.game.state()
        self.assertEqual((state["weeks"][-2]["count"], state["weeks"][-2]["status"]), (1, "fallida"))
        self.assertEqual(state["streak"]["current"], 0)

    def test_a_week_already_met_is_not_marked(self):
        self.game.sync_linkedin(1)
        self.at(weeks=1)
        self.send()
        self.assertFalse(self.game.sync_linkedin(4))
        self.assertTrue(self.game.state()["week"]["met"])

    def test_no_topics_left_undoes_the_mark(self):
        self.game.sync_linkedin(1)
        self.at(weeks=1)
        self.game.sync_linkedin(1); self.send()
        self.assertFalse(self.game.state()["week"]["met"])
        self.assertTrue(self.game.sync_linkedin(0))
        self.assertTrue(self.game.state()["week"]["met"])

    def test_undoing_the_post_takes_back_the_coins(self):
        self.game.on_post("project:p1", "Brazo robótico")
        self.assertEqual(self.game.state()["balance"], 50)
        self.at(hours=1)
        self.game.undo_post("project:p1")
        state = self.game.state()
        self.assertEqual(state["balance"], 0)
        self.assertEqual(state["history"][0]["label"], "Deshecho · Post de LinkedIn · Brazo robótico")

    def test_the_rule_can_be_switched_off(self):
        self.game.sync_linkedin(1)
        self.at(weeks=1)
        self.game.save_rules({"linkedin_weekly": 0, "linkedin_post": 0})
        self.game.sync_linkedin(1); self.send()
        self.assertTrue(self.game.state()["week"]["met"])
        with self.assertRaises(GameError):
            self.game.save_rules({"linkedin_weekly": 2})


class Tasks(GameTestCase):
    """0.1.72: tasks of the owner that give coins, and the streak of days."""

    def task(self, name, coins=30, every="dia"):
        state = self.game.save_task({"name": name, "coins": coins, "every": every})
        return next(task for task in state["tasks"] if task["name"] == name)["id"]

    def test_a_daily_task_counts_once_a_day_and_keeps_a_streak(self):
        gym = self.task("Gym")
        moved = self.game.do_task(gym)
        self.assertEqual((moved["changes"][0]["label"], moved["balance"]), ("Tarea · Gym", 30))
        with self.assertRaises(GameError):
            self.game.do_task(gym)
        self.at(days=1); self.game.do_task(gym)
        self.at(days=2)
        state = self.game.state()
        task = state["tasks"][0]
        self.assertEqual((task["done"], task["streak"]), (False, 2))  # Today still open: the streak is alive.
        self.assertEqual({key: state["days"][key] for key in ("current", "best", "today")}, {"current": 2, "best": 2, "today": False})
        self.assertEqual(state["days"]["week"], [True, True, False, False, False, False, False])
        self.at(days=4)
        self.assertEqual(self.game.state()["days"]["current"], 0)

    def test_weekly_and_once_tasks(self):
        weekly, once = self.task("Limpiar", 60, "semana"), self.task("Hacer el CV", 200, "una")
        self.game.do_task(weekly); self.game.do_task(once)
        self.at(days=3)
        with self.assertRaises(GameError):
            self.game.do_task(weekly)  # Same week.
        self.at(weeks=5)
        with self.assertRaises(GameError):
            self.game.do_task(once)  # Once is once.
        state = self.game.state()
        self.assertEqual([(task["name"], task["done"]) for task in state["tasks"]], [("Limpiar", False), ("Hacer el CV", True)])

    def test_a_cv_also_keeps_the_days_going(self):
        self.send()
        self.assertEqual(self.game.state()["days"], {"current": 1, "best": 1, "today": True, "week": [True] + [False] * 6})

    def test_undo_a_task_and_delete_one(self):
        gym = self.task("Gym")
        fact = self.game.do_task(gym)["changes"][0]["id"]
        self.at(hours=1)
        state = self.game.undo(fact)
        self.assertEqual((state["balance"], state["tasks"][0]["done"]), (0, False))
        self.assertEqual(state["history"][0]["label"], "Deshecho · Tarea · Gym")
        self.game.do_task(gym)
        state = self.game.delete_task(gym)
        self.assertEqual((state["tasks"], state["balance"]), ([], 30))  # Off the list; what it earned stays.

    def test_wrong_tasks_are_refused(self):
        for data in ({"name": "", "coins": 10}, {"name": "X", "coins": 0}, {"name": "X", "coins": 10, "every": "mes"}, {"name": "X", "coins": "mucho"}):
            with self.assertRaises(GameError):
                self.game.save_task(data)
        with self.assertRaises(GameError):
            self.game.do_task("no-existe")

    def test_tasks_travel_with_the_copy(self):
        gym = self.task("Gym")
        other = JobGame(Store(Path(self.tmp.name) / "otro.sqlite3"), lambda: self.moment)
        other.store.seed(); other.state()
        other.merge(self.game.export())
        self.assertEqual([task["name"] for task in other.state()["tasks"]], ["Gym"])
        self.at(hours=1)  # The newest change wins.
        self.game.save_task({"id": gym, "name": "Gym 1 hora", "coins": 50, "every": "dia"})
        other.merge(self.game.export())
        self.assertEqual(other.state()["tasks"][0]["coins"], 50)


class SectionsTimesDays(GameTestCase):
    """0.1.80: sections of his own, tasks of N times a day or a week (extra times pay too) and tasks of some days."""

    def task(self, name, **data):
        state = self.game.save_task({"name": name, "coins": 30, "every": "dia", **data})
        return next(task for task in state["tasks"] if task["name"] == name)

    def mine(self, name):
        return next(task for task in self.game.state()["tasks"] if task["name"] == name)

    def test_three_sections_to_start_and_carlos_makes_his_own(self):
        state = self.game.state()
        self.assertEqual([(item["id"], item["name"], item["icon"]) for item in state["sections"]],
                         [("salud", "Salud", "💪"), ("trabajo", "Trabajo", "💼"), ("emocional", "Emocional", "💛")])
        state = self.game.save_section({"name": "  Estudio ", "icon": "📚"})
        self.assertEqual([item["name"] for item in state["sections"]], ["Salud", "Trabajo", "Emocional", "Estudio"])
        with self.assertRaises(GameError):
            self.game.save_section({"name": "salud"})  # Already there.
        with self.assertRaises(GameError):
            self.game.save_section({"name": " "})
        self.game.save_section({"id": "emocional", "name": "Emocional y familia", "icon": "🫶"})
        gym = self.task("Gym", section="salud")
        self.assertEqual(gym["section"], "salud")
        summary = {item["id"]: item for item in self.game.state()["sections"]}
        self.assertEqual((summary["salud"]["tasks"], summary["salud"]["today"], summary["salud"]["done"]), (1, 1, 0))
        self.assertEqual(summary["emocional"]["name"], "Emocional y familia")
        state = self.game.delete_section("salud")
        self.assertEqual((self.mine("Gym")["section"], [item["id"] for item in state["sections"]][:1]), ("", ["trabajo"]))
        again = JobGame(self.store, lambda: self.moment)  # Opening DOBBY again does not bring a deleted section back.
        self.assertNotIn("salud", [item["id"] for item in again.state()["sections"]])
        with self.assertRaises(GameError):
            self.task("Correr", section="salud")

    def test_three_times_a_day_pays_each_time_and_its_streak_needs_all(self):
        teeth = self.task("Lavarse los dientes", coins=3, times=3, section="salud")
        self.assertEqual((teeth["when"], teeth["count"], teeth["can"], teeth["today"]), ("3 veces al día", 0, True, True))
        for _ in range(3):
            moved = self.game.do_task(teeth["id"])
        self.assertEqual(moved["changes"][0]["label"], "Tarea · Lavarse los dientes · 3.ª vez")
        state = moved["state"]
        view = state["tasks"][0]
        self.assertEqual((state["balance"], view["count"], view["done"], view["can"], view["streak"]), (9, 3, True, False, 1))
        with self.assertRaisesRegex(GameError, "Ya la hiciste las 3 veces de hoy."):
            self.game.do_task(teeth["id"])
        refs = [event["ref"] for event in self.game.export()["events"]]
        self.assertEqual(refs, [teeth["id"] + "|2026-11-23", teeth["id"] + "|2026-11-23|2", teeth["id"] + "|2026-11-23|3"])
        self.at(days=1); self.game.do_task(teeth["id"])
        view = self.mine("Lavarse los dientes")
        self.assertEqual((view["count"], view["done"], view["streak"]), (1, False, 1))  # Today is still open.
        self.at(days=2)
        self.assertEqual(self.mine("Lavarse los dientes")["streak"], 0)  # Yesterday only 1 of 3.
        self.assertEqual(self.game.state()["days"]["current"], 2)  # The streak of days counts any time.

    def test_extra_times_also_give_coins_and_undo_takes_the_last(self):
        gym = self.task("Gym", extra=True)
        self.game.do_task(gym["id"]); self.at(hours=5)
        second = self.game.do_task(gym["id"])
        view = second["state"]["tasks"][0]
        self.assertEqual((second["balance"], view["count"], view["done"], view["can"], view["streak"]), (60, 2, True, True, 1))
        state = self.game.undo(view["fact"])
        self.assertEqual((state["balance"], state["tasks"][0]["count"]), (30, 1))
        self.at(hours=6); self.game.do_task(gym["id"])
        self.assertEqual(self.game.export()["events"][-1]["ref"], gym["id"] + "|2026-11-23|2")
        plain = self.task("Leer")
        self.game.do_task(plain["id"])
        with self.assertRaisesRegex(GameError, "Ya la marcaste hoy."):
            self.game.do_task(plain["id"])  # Without extra, once is its goal.

    def test_twice_a_week(self):
        run = self.task("Correr", every="semana", times=2)
        self.assertEqual(run["when"], "2 veces por semana")
        self.game.do_task(run["id"]); self.at(days=2); self.game.do_task(run["id"])
        with self.assertRaisesRegex(GameError, "Ya la hiciste las 2 veces de esta semana."):
            self.game.do_task(run["id"])
        self.at(weeks=1)
        self.assertEqual((self.mine("Correr")["count"], self.mine("Correr")["streak"]), (0, 1))

    def test_mass_on_sundays_only_counts_on_sunday(self):
        mass = self.task("Misa", every="dias", days=[6], coins=50, section="emocional")
        self.assertEqual((mass["when"], mass["today"], mass["can"], mass["next"], mass["days"]), ("los domingos", False, False, "2026-11-29", [6]))
        with self.assertRaisesRegex(GameError, "«Misa» toca los domingos; hoy no cuenta."):
            self.game.do_task(mass["id"])
        self.at(days=6)
        view = self.mine("Misa")
        self.assertEqual((view["today"], view["can"], view["next"]), (True, True, None))
        self.game.do_task(mass["id"])
        self.at(days=7)
        self.assertEqual(self.mine("Misa")["streak"], 1)  # The days between do not break it.
        self.at(days=13)
        self.assertEqual(self.mine("Misa")["streak"], 1)  # Sunday again, not yet: still alive.
        self.at(days=14)
        self.assertEqual(self.mine("Misa")["streak"], 0)  # That Sunday went by.
        gym = self.task("Gym", every="dias", days="4,0,2,2")
        self.assertEqual((gym["days"], gym["when"]), ([0, 2, 4], "los lunes, miércoles y viernes"))
        self.assertEqual(self.task("Trabajo", every="dias", days=[0, 1, 2, 3, 4])["when"], "de lunes a viernes")
        self.assertEqual(self.task("Lavar", every="semana", days=[6])["days"], [])  # Days only for «dias».

    def test_wrong_values_are_refused_in_words(self):
        for data, words in (({"times": 0}, "veces van de 1 a 20"), ({"times": 21}, "veces van de 1 a 20"), ({"times": "2.5"}, "entero"),
                            ({"coins": 3.3}, "sin decimales"), ({"every": "dias", "days": []}, "qué días"), ({"section": "no-existe"}, "sección")):
            with self.subTest(data=data), self.assertRaisesRegex(GameError, words):
                self.game.save_task({"name": "X", "coins": 3, "every": "dia", **data})
        self.assertEqual(self.task("Hecho", coins=3.0, every="una", times=5, extra=True)["times"], 1)  # Once is once.

    def test_sections_and_new_fields_travel_with_the_copy(self):
        self.game.save_section({"name": "Estudio", "icon": "📚"})
        teeth = self.task("Dientes", times=3, extra=True, section="salud")
        other = JobGame(Store(Path(self.tmp.name) / "otro.sqlite3"), lambda: self.moment)
        other.store.seed(); other.state()
        other.merge(self.game.export())
        view = other.state()
        self.assertEqual([item["name"] for item in view["sections"]], ["Salud", "Trabajo", "Emocional", "Estudio"])
        self.assertEqual({key: view["tasks"][0][key] for key in ("section", "times", "extra")}, {"section": "salud", "times": 3, "extra": True})
        self.at(hours=1)  # An older copy (no section, times or days) renames it: the rest stays.
        old = {"id": teeth["id"], "name": "Lavarse los dientes", "coins": 3, "every": "dia", "created_at": MONDAY.isoformat(),
               "updated_at": self.moment.isoformat(), "deleted_at": None}
        self.game.merge({"format": "dobby-juego-1", "tasks": [old]})
        view = self.mine("Lavarse los dientes")
        self.assertEqual((view["section"], view["times"], view["extra"]), ("salud", 3, True))


class InEmpleo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="job-game-empleo-", dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.store = Store(root / "jobs.sqlite3"); self.store.seed()
        (root / "empleo").mkdir(); (root / "empleo" / "perfil.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        self.moment = MONDAY
        self.provider = FakeProvider()
        def no_network(*args, **kwargs): raise AssertionError("The game stays local")
        self.jobs = JobSearch(self.store, ChatService(self.store, providers={"ChatGPT": self.provider}), root / "empleo",
                              fetch=no_network, clock=lambda: self.moment)

    def vacancy(self, title="PLC Technician", description="Part time PLC work."):
        item = {"title": title, "employer": "Hull Robotics", "location": "Hull", "url": "https://example.org/" + title,
                "source": "Prueba local", "description": description}
        return self.jobs._store_found("fixture", [item], self.jobs.criteria(), london(self.moment).date())[0][0]

    def test_marking_enviada_earns_coins_and_empleo_shows_the_game(self):
        identifier = self.vacancy()
        result = self.jobs.update_vacancy(identifier, "enviada", "Enviada por la web de la empresa el 23 nov")
        self.assertEqual([change["reason"] for change in result["game"]["changes"]], ["cv_sent", "weekly_goal"])
        state = self.jobs.state()
        self.assertEqual((state["game"]["balance"], state["game"]["streak"]["current"]), (150, 1))
        self.assertEqual(self.provider.calls, [])

    def test_a_cv_sent_outside_dobby_goes_in_the_board(self):
        result = self.jobs.add_application({"title": "Junior Developer", "employer": "Remote Co", "url": "https://remote.example/jobs/1",
                                            "note": "LinkedIn Easy Apply, 23 nov"})
        self.assertEqual(result["game"]["balance"], 150)
        card = [item for item in self.jobs.state()["vacancies"] if item["id"] == result["id"]][0]
        self.assertEqual((card["state"], card["sources"], card["notes"]), ("enviada", ["Registrada a mano"], "LinkedIn Easy Apply, 23 nov"))
        for wrong in ({"title": "x", "employer": "y"}, {"title": "", "employer": "y", "note": "z"},
                      {"title": "x", "employer": "y", "note": "z", "url": "javascript:alert(1)"}):
            with self.subTest(wrong=wrong), self.assertRaises(JobError):
                self.jobs.add_application(wrong)

    def test_registering_a_known_vacancy_keeps_its_advert(self):
        identifier = self.vacancy(description="Part time PLC work, 15 hours per week.")
        result = self.jobs.add_application({"title": "PLC Technician", "employer": "Hull Robotics", "location": "Hull", "note": "Correo a RR. HH."})
        self.assertEqual(result["id"], identifier)
        card = [item for item in self.jobs.state()["vacancies"] if item["id"] == identifier][0]
        self.assertEqual((card["state"], card["description"]), ("enviada", "Part time PLC work, 15 hours per week."))

    def test_ya_lo_publique_counts_as_the_post(self):
        project = PROFILE["projects"][0]["id"]
        result = self.jobs.archive_project(project, True)
        self.assertEqual(result["game"]["changes"][0]["reason"], "linkedin_post")
        self.assertEqual(self.jobs.state()["game"]["balance"], 50)
        self.assertEqual(self.jobs.archive_project(project, False)["game"]["balance"], 0)

    def test_pending_topics_mark_the_week(self):
        self.jobs.state()  # First look: the rule starts next Monday.
        self.moment = MONDAY + timedelta(weeks=1)
        week = self.jobs.state()["game"]["week"]
        self.assertEqual((week["needs_post"], week["posts"]), (True, 0))

    def test_a_broken_game_does_not_break_empleo(self):
        identifier = self.vacancy()
        def broken(*args, **kwargs): raise RuntimeError("fallo de prueba")
        self.jobs.game.on_state = broken; self.jobs.game.state = broken
        with contextlib.redirect_stderr(io.StringIO()):  # The traceback goes to DOBBY's black window.
            self.assertEqual(self.jobs.update_vacancy(identifier, "enviada", "Por correo")["game"], None)
            state = self.jobs.state()
        self.assertIsNone(state["game"])
        self.assertEqual(state["vacancies"][0]["state"], "enviada")


if __name__ == "__main__":
    unittest.main()
