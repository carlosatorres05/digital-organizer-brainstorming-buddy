"""Contexto, fechas, fotos y cierre mensual con profesionales y proveedores ficticios."""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_linkedin_media as fixtures
from test_jobs import SearchingGpt, Writer
from workbench.chat import EXPECTED_AUTH
from workbench.editorial import exact_date, photo_advice, recency, timeline_issues


class CheapProvider:
    def __init__(self, name, remaining=80, fail=False):
        self.name, self.remaining, self.fail, self.calls = name, remaining, fail, []
        self.auth, self.tier, self.credits = EXPECTED_AUTH[name], "light", False

    def config(self):
        return {"available": True, "provider": self.name, "auth_type": self.auth, "default_model": "light-model",
                "models": [{"id": "light-model", "tier": self.tier, "efforts": ["low"], "needs_credits": self.credits}]}

    def usage_limits(self):
        return SearchingGpt(remaining=self.remaining).usage_limits()

    def complete(self, prompt, history, model, effort):
        self.calls.append((prompt, history, model, effort))
        if self.fail:
            raise TimeoutError()
        return {"answer": "Propuesta de prueba: revisar el prototipo; confirmar resultados y contribución antes de redactar.",
                "model": model, "usage": {"totalTokens": 50, "inputTokens": 40, "outputTokens": 10}}


class EditorialTests(unittest.TestCase):
    setUp = fixtures.LinkedInMediaTests.setUp
    connect = fixtures.LinkedInMediaTests.connect
    post = fixtures.LinkedInMediaTests.post
    add = fixtures.LinkedInMediaTests.add

    def context(self, **extra):
        return self.jobs.editorial.save_context({"project_id": "plc", "event_date": "2026-11-08", "previous_id": "", "learning": "", **extra})

    def providers(self, **options):
        adapters = {name: CheapProvider(name, **options) for name in ("ChatGPT", "Claude", "Gemini")}
        self.chat.providers = adapters
        return adapters

    def test_unrelated_projects_and_common_tools_do_not_invent_a_learning_transfer(self):
        identity = self.jobs.editorial.add_project("Other project", "Another project also used PLC.")["id"]
        profile = self.jobs.profile()
        selected = next(item for item in profile["projects"] if item["id"] == "plc")
        self.assertEqual(self.jobs.editorial.context(selected, profile)["related_projects"], [])
        self.context(previous_id=identity, learning="Apliqué el diagnóstico que aprendí en ese proyecto.")
        writer = Writer("Gemini")
        self.chat.providers["Gemini"] = writer
        self.jobs.draft("linkedin_post", project_id="plc")
        self.assertIn("Other project", writer.prompts[0])
        self.assertIn("Apliqué el diagnóstico", writer.prompts[0])
        self.assertIn("Common technologies alone do not prove", writer.prompts[0])
        self.assertEqual(len(writer.prompts), 1)

    def test_recorded_project_context_and_new_projects_do_not_rewrite_the_profile_file(self):
        profile_file = self.jobs.folder / "perfil.json"
        original = profile_file.read_bytes()
        identity = self.jobs.editorial.add_project("New robot", "Construimos un robot en un equipo de tres personas.")["id"]
        self.context(previous_id=identity, learning="El ajuste de sensores fue útil.")
        self.assertEqual(profile_file.read_bytes(), original)
        self.assertTrue(any(item["id"] == identity for item in self.jobs.state()["profile"]["projects"]))
        with self.assertRaises(ValueError):
            self.context(previous_id="plc", learning="Self link")
        with self.assertRaises(ValueError):
            self.context(event_date="2026-11")

    def test_recency_requires_exact_dates_and_the_actual_previous_weekend(self):
        self.assertIsNone(exact_date("2026-11"))
        self.assertEqual(recency(date(2026, 11, 8), date(2026, 11, 9))["cue"], "Last weekend / El fin de semana pasado")
        self.assertEqual(recency(date(2026, 11, 5), date(2026, 11, 9))["cue"], "Recently / Recientemente")
        self.assertIsNone(recency(date(2024, 11, 8), date(2026, 11, 9))["cue"])
        self.assertIsNone(recency(None, date(2026, 11, 9))["cue"])
        self.assertFalse(timeline_issues("Today I want to share an older project.", "2024-11-08", date(2026, 11, 9)))

    def test_natural_variants_of_weekend_and_today_do_not_bypass_the_date_check(self):
        for phrase in ("El pasado fin de semana participé en el hackathon.", "El anterior fin de semana participé.",
                       "I completed this project today.", "Terminé este proyecto hoy."):
            with self.subTest(phrase=phrase):
                self.assertTrue(any(issue["blocking"] for issue in timeline_issues(phrase, "2024-01-01", date(2026, 11, 9))))
        self.assertFalse(timeline_issues("Hoy quiero compartir el proyecto que terminé en 2024.", "2024-01-01", date(2026, 11, 9)))
        self.assertFalse(timeline_issues("I completed it in 2024 and today I want to share it.", "2024-01-01", date(2026, 11, 9)))

    def test_photos_are_a_local_suggestion_without_a_model_call(self):
        self.assertTrue(photo_advice("A physical robot prototype")["recommended"])
        self.assertFalse(photo_advice("What I learned from this experience")["recommended"])
        self.assertIn("2 foto", photo_advice("anything", 2)["message"])
        draft = self.post()
        calls = len(self.chat.providers["Gemini"].prompts)
        advice = self.jobs.editorial.review_post(draft["id"], "Our robot prototype")
        self.assertTrue(advice["photo"]["recommended"])
        self.jobs.state()
        self.assertEqual(len(self.chat.providers["Gemini"].prompts), calls)
        self.assertEqual(self.web.requests, [])

    def test_a_post_correct_today_needs_neutral_wording_when_scheduled_later(self):
        self.connect()
        self.context()
        draft = self.post()
        text = "Last weekend I participated in this project.\n\nEl fin de semana pasado participé en este proyecto."
        self.assertFalse(self.jobs.editorial.review_post(draft["id"], text)["timeline"])
        review = self.jobs.posts.preview({"items": [{"draft_id": draft["id"], "text": text, "image_ids": []}], "start_local": "2026-12-10T10:00"})
        self.assertTrue(review["plan"]["items"][0]["advice"]["timeline"][0]["blocking"])
        with self.assertRaises(ValueError):
            self.jobs.posts.confirm({**review, "confirmed": True})
        review = self.jobs.posts.preview({"items": [{"draft_id": draft["id"], "text": "During the project we built a prototype.", "image_ids": []}], "start_local": "2026-12-10T10:00"})
        self.jobs.posts.confirm({**review, "confirmed": True})
        self.assertEqual(self.web.requests, [])

    def test_publish_now_also_checks_relative_event_references_without_rewriting(self):
        self.connect()
        self.context(event_date="2025-01-01")
        draft = self.post()
        text = "Last weekend I completed this robot."
        with self.assertRaises(ValueError):
            self.jobs.linkedin_publish(draft["id"], text, True)
        self.assertEqual(self.web.requests, [])
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT content FROM job_drafts WHERE id=?", (draft["id"],)).fetchone()[0], draft["content"])

    def test_monthly_has_one_brief_call_per_subscription_and_reuses_the_results(self):
        adapters = self.providers()
        self.jobs.monthly.save({"enabled": True, "notes": "Terminamos un prototipo en equipo y quiero confirmar qué parte contar."})
        self.jobs.monthly.run()
        original = self.jobs.monthly.state()["review"]["evidence"]
        self.jobs.monthly.save({"enabled": True, "notes": "Una nota nueva no debe repetir consultas ya gastadas este mes."})
        self.jobs.monthly.run()
        for adapter in adapters.values():
            self.assertEqual(len(adapter.calls), 1)
            prompt, history, model, effort = adapter.calls[0]
            self.assertLess(len(prompt), 7000)
            self.assertEqual((history, model, effort), ([], "light-model", "low"))
        self.assertEqual(self.jobs.monthly.state()["review"]["evidence"], original)
        self.assertEqual(len(self.jobs.monthly.state()["answers"]), 3)

    def test_no_new_evidence_costs_no_calls_and_private_notes_are_never_shared(self):
        adapters = self.providers()
        self.store.save_note(None, "Private", "PRIVATE-APPROVED-MEMORY", True)
        self.store.create_project("Private project", "PRIVATE-GOAL")
        self.jobs.monthly.run()
        self.assertTrue(all(not adapter.calls for adapter in adapters.values()))
        self.assertEqual(self.jobs.monthly.state()["review"]["status"], "no_evidence")
        self.jobs.monthly.save({"enabled": True, "notes": "Avance profesional público que quiero revisar."})
        self.jobs.monthly.run()
        for adapter in adapters.values():
            self.assertNotIn("PRIVATE-", adapter.calls[0][0])
            self.assertNotIn("+44 PRIVADO", adapter.calls[0][0])
            self.assertIn("No tienes acceso a chats", adapter.calls[0][0])

    def test_low_quota_paid_auth_heavy_models_and_failures_do_not_trigger_fallbacks(self):
        adapters = self.providers()
        adapters["ChatGPT"].remaining = 5
        adapters["Claude"].auth = "api_key"
        adapters["Gemini"].tier = "heavy"
        self.jobs.monthly.save({"enabled": True, "notes": "Un avance registrado para revisión."})
        self.jobs.monthly.run()
        self.assertTrue(all(not adapter.calls for adapter in adapters.values()))
        self.moment = datetime(2026, 12, 2, tzinfo=timezone.utc)
        adapters = self.providers(fail=True)
        self.jobs.monthly.save({"enabled": True, "notes": "Otro avance registrado."})
        self.jobs.monthly.run(); self.jobs.monthly.run()
        self.assertTrue(all(len(adapter.calls) == 1 for adapter in adapters.values()))
        self.assertTrue(all(row["status"] == "error" for row in self.jobs.monthly.state()["answers"]))

    def test_month_end_slot_is_london_and_does_not_run_retroactively_on_install(self):
        self.providers()
        with patch.object(self.jobs.monthly, "start") as start:
            self.jobs.monthly.tick()
            start.assert_not_called()
            self.moment = datetime(2026, 11, 30, 17, 59, tzinfo=timezone.utc)
            self.jobs.monthly.tick(); start.assert_not_called()
            self.moment += timedelta(minutes=1)
            self.jobs.monthly.tick(); start.assert_called_once_with("2026-11")

    def test_an_empty_early_review_does_not_prevent_the_real_month_end_review(self):
        adapters = self.providers()
        self.jobs.monthly.run()
        self.jobs.monthly.save({"enabled": True, "notes": "Un avance añadido después de revisar sin evidencia."})
        self.moment = datetime(2026, 11, 30, 18, tzinfo=timezone.utc)
        with patch.object(self.jobs.monthly, "start") as start:
            self.jobs.monthly.tick()
            start.assert_called_once_with("2026-11")
        self.jobs.monthly.run()
        self.assertTrue(all(len(adapter.calls) == 1 for adapter in adapters.values()))

    def test_published_projects_stay_known_after_local_deletion_or_external_retirement(self):
        self.connect()
        draft = self.post()
        self.jobs.linkedin_publish(draft["id"], "A reviewed post.", True)
        self.jobs.set_draft_deleted(draft["id"], True)
        self.moment += timedelta(minutes=1)
        self.context()
        packet = self.jobs.monthly.evidence("2026-11")
        self.assertTrue(next(item for item in packet["projects"] if item["id"] == "plc")["already_posted"])
        identity = self.jobs.editorial.add_project("External", "A project posted outside this application.")["id"]
        self.jobs.archive_project(identity, True)
        self.moment += timedelta(minutes=1)
        self.jobs.editorial.save_context({"project_id": identity, "event_date": "2026-11-09", "previous_id": "", "learning": ""})
        packet = self.jobs.monthly.evidence("2026-11")
        self.assertTrue(next(item for item in packet["projects"] if item["id"] == identity)["already_posted"])

    def test_pausing_monthly_stops_automatic_checks_but_not_an_explicit_review(self):
        adapters = self.providers()
        self.jobs.monthly.save({"enabled": False, "notes": "A public project update."})
        self.moment = datetime(2026, 11, 30, 19, tzinfo=timezone.utc)
        with patch.object(self.jobs.monthly, "start") as start:
            self.jobs.monthly.tick(); start.assert_not_called()
        self.jobs.monthly.run()
        self.assertTrue(all(len(adapter.calls) == 1 for adapter in adapters.values()))

    def test_a_previously_skipped_connection_gets_only_its_first_call_at_month_end(self):
        adapters = self.providers()
        adapters["ChatGPT"].remaining = 5
        self.jobs.monthly.save({"enabled": True, "notes": "Un avance profesional revisable."})
        self.jobs.monthly.run()
        self.assertEqual(len(adapters["ChatGPT"].calls), 0)
        self.moment = datetime(2026, 11, 30, 18, tzinfo=timezone.utc)
        adapters["ChatGPT"].remaining = 80
        with patch.object(self.jobs.monthly, "start") as start:
            self.jobs.monthly.tick(); start.assert_called_once_with("2026-11")
        self.jobs.monthly.run()
        self.jobs.monthly.run()
        self.assertTrue(all(len(adapter.calls) == 1 for adapter in adapters.values()))

    def test_unchanged_already_published_projects_and_repeated_saves_do_not_spend_reviews(self):
        self.connect()
        self.context()
        draft = self.post()
        self.jobs.linkedin_publish(draft["id"], "A reviewed post.", True)
        previous = self.jobs.editorial.contexts()["plc"]["updated_at"]
        self.moment += timedelta(minutes=1)
        self.context()
        self.assertEqual(self.jobs.editorial.contexts()["plc"]["updated_at"], previous)
        adapters = self.providers()
        self.jobs.monthly.run()
        self.assertTrue(all(not adapter.calls for adapter in adapters.values()))

    def test_summer_utc_midnight_does_not_make_a_published_london_event_look_new(self):
        self.moment = datetime(2027, 6, 30, 23, 30, tzinfo=timezone.utc)  # July 1 in London.
        self.connect()
        self.context(event_date="2027-07-01")
        draft = self.post()
        self.jobs.linkedin_publish(draft["id"], "A reviewed post.", True)
        self.assertEqual(self.jobs.monthly.evidence("2027-07")["projects"], [])

    def test_structured_links_require_an_actual_learning_from_a_different_project(self):
        previous = self.jobs.editorial.add_project("Previous", "An earlier project with sensors.")["id"]
        profile = self.jobs.profile()
        selected = next(item for item in profile["projects"] if item["id"] == "plc")
        for link in ({"project_id": previous, "learning": "  "}, {"project_id": "plc", "learning": "Same project"}):
            selected["learning_connections"] = [link]
            self.assertEqual(self.jobs.editorial.context(selected, profile)["related_projects"], [])
        selected["learning_connections"] = [{"project_id": previous, "learning": "Sensor checks improved integration."}]
        self.assertEqual(len(self.jobs.editorial.context(selected, profile)["related_projects"]), 1)

    def test_professional_activity_is_an_indication_not_a_claim_of_completion(self):
        self.post()
        evidence = self.jobs.monthly.evidence("2026-11")
        self.assertTrue(evidence["projects"])
        self.assertIn("no acredita", " ".join(evidence["projects"][0]["signals"]))
        self.assertIsNone(evidence["projects"][0]["event_date"])


if __name__ == "__main__":
    unittest.main()
