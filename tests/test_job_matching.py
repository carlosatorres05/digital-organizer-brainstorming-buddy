"""Selección y requisitos de Empleo, siempre con perfiles y fuentes ficticios."""
from datetime import date, timedelta
import json
from pathlib import Path
import unittest

import test_jobs as job_fixtures
from test_jobs import PROFILE, SearchingGpt
from workbench import jobs, job_matching


class RequirementTests(unittest.TestCase):
    criteria = jobs.criteria_of(PROFILE)

    def compare(self, description, profile=None, **extra):
        return job_matching.requirements({"description": description, **extra}, PROFILE if profile is None else profile, self.criteria)

    def test_known_basic_skill_needs_explicit_evidence_and_advanced_is_not_assumed(self):
        basic = self.compare("Basic knowledge of TIA Portal required. SQL essential.")["items"]
        self.assertTrue(any(item["requirement"].startswith("TIA Portal") and item["status"] == "cumple" for item in basic))
        self.assertTrue(any(item["requirement"].startswith("SQL") and item["status"] == "por_confirmar" for item in basic))
        intermediate = self.compare("Intermediate TIA Portal knowledge required.")["items"]
        self.assertFalse(any(item["status"] == "cumple" for item in intermediate))
        advanced = self.compare("Advanced TIA Portal with 5 years professional experience required.")["items"]
        self.assertFalse(any(item["status"] == "cumple" for item in advanced))
        self.assertTrue(any("No acredita por sí solo" in item["profile_evidence"] for item in advanced))

    def test_absence_is_unknown_and_permission_never_inferred(self):
        rows = self.compare("Python essential. Full UK driving licence required.", profile={})["items"]
        self.assertTrue(rows)
        self.assertEqual({item["status"] for item in rows}, {"por_confirmar"})
        self.assertTrue(any("Permiso" in item["requirement"] for item in rows))
        self.assertNotIn("+44 PRIVADO", json.dumps(rows))

    def test_degree_in_progress_does_not_meet_a_required_finished_degree(self):
        required = self.compare("Completed degree required.")["items"]
        self.assertTrue(any(item["status"] == "no_cumple" for item in required))
        for description in ("Completed degree desirable.", "Completed degree or equivalent experience required.", "No degree required."):
            with self.subTest(description=description):
                self.assertFalse(any(item["status"] == "no_cumple" for item in self.compare(description)["items"]))

    def test_negative_requirements_do_not_create_false_demands(self):
        rows = self.compare("No experience required, but knowledge of TIA Portal essential.")["items"]
        self.assertTrue(any(item["status"] == "cumple" and "TIA Portal" in item["requirement"] for item in rows))
        self.assertFalse(any(item["requirement"].startswith("No experience") for item in rows))

    def test_hours_use_upper_bound_and_flexible_range_is_not_a_fixed_conflict(self):
        for phrase in ("8–40 hours per week", "8 to 40 hrs pw", "8-40 hours/week"):
            self.assertEqual(jobs._hours(phrase), 40)
            row = self.compare(phrase)["items"][0]
            self.assertEqual(row["status"], "por_confirmar")
        self.assertEqual(self.compare("40 hours per week")["items"][0]["status"], "no_cumple")
        self.assertEqual(self.compare("12 hours per week")["items"][0]["status"], "cumple")
        self.assertEqual(jobs._hours("Technician 15 12 hours per week"), 12)
        self.assertEqual(jobs._hours("Role 2026, 12 hours per week"), 12)
        self.assertEqual(jobs._hours("15 horas por semana"), 15)

    def test_negative_or_planned_profile_evidence_does_not_count_as_skill(self):
        for evidence in ("Sin experiencia en Python", "No knowledge of Python", "Learning Python", "Python pendiente", "Never used Python"):
            profile = {"skills": [{"area": "Python", "items": ["Python"], "evidence": evidence}]}
            rows = self.compare("Python knowledge essential.", profile=profile)["items"]
            self.assertFalse(any(item["status"] == "cumple" for item in rows), evidence)

    def test_related_skills_are_not_interchangeable(self):
        profile = {"skills": [{"area": "C programming", "items": ["C programming", "Lean"], "evidence": "Academic practice"}]}
        rows = self.compare("C++ knowledge essential. Six Sigma knowledge required.", profile=profile)["items"]
        self.assertFalse(any(item["status"] == "cumple" for item in rows))

    def test_late_blocking_requirement_is_not_lost_after_many_skills(self):
        description = ". ".join(name+" knowledge required" for name in job_matching.SKILLS) + ". Completed degree required."
        comparison = self.compare(description)
        self.assertGreater(len(comparison["items"]), 14)
        self.assertTrue(any(item["status"] == "no_cumple" for item in comparison["items"]))
        self.assertFalse(job_matching.eligible({"state": "nueva"}, comparison, date(2026, 11, 9)))

    def test_an_early_desirable_degree_does_not_hide_a_later_required_one(self):
        comparison = self.compare("Degree desirable. Completed degree required.")
        self.assertTrue(any(item["status"] == "no_cumple" for item in comparison["items"]))
        self.assertFalse(job_matching.eligible({"state": "nueva"}, comparison, date(2026, 11, 9)))
        rows = self.compare("Basic TIA Portal knowledge desirable. Advanced TIA Portal required.")["items"]
        self.assertTrue(any(item["status"] == "por_confirmar" and "nivel" in item["requirement"] for item in rows))

    def test_prompt_excerpt_prioritizes_requirements_after_marketing_text(self):
        description = "Marketing. " * 80 + "Advanced Python required. 40 hours per week."
        excerpt = job_matching.excerpt({"description": description})
        self.assertTrue(excerpt.startswith("Advanced Python required."))
        self.assertIn("40 hours per week", excerpt)
        self.assertLessEqual(len(excerpt), 550)

    def test_closed_discarded_and_conflicting_roles_stay_out_of_recommendations(self):
        today = date(2026, 11, 9)
        base = {"id": "a", "description": "PLC knowledge essential", "score": 40, "state": "nueva"}
        for patch in ({"closing": "2026-11-08"}, {"state": "descartada"}, {"link_status": "parece_cerrada"},
                      {"description": "40 hours per week"}, {"gaps": ["Parece un puesto sénior."]}):
            with self.subTest(patch=patch):
                self.assertEqual(job_matching.local_order([{**base, **patch}], PROFILE, self.criteria, today), [])
        self.assertEqual(len(job_matching.local_order([base], PROFILE, self.criteria, today)), 1)


def reed_items(count=50):
    return {"results": [{"jobId": index + 1, "jobTitle": f"PLC Technician {index:02}", "employerName": f"Example {index}",
                         "locationName": "Hull", "jobDescription": "12 hours per week. Knowledge of TIA Portal required. " + "Description. " * 100,
                         "jobUrl": f"https://www.reed.co.uk/jobs/plc/{index + 1}", "date": "09/11/2026", "expirationDate": "30/11/2026"}
                        for index in range(count)]}


class Selector(SearchingGpt):
    def __init__(self):
        super().__init__(); self.candidates = []; self.extra_web = []; self.empty = False

    def complete(self, prompt, history, model="Automático", effort="Automático", **kwargs):
        self.assert_web = kwargs.get("web_search")
        self.searches.append({"prompt": prompt, "model": model, "effort": effort})
        self.candidates = json.loads(prompt.strip().splitlines()[-1])
        choices = [{"ref": item["ref"], "motivo": "Jornada y conocimientos compatibles; verificar turnos."} for item in reversed(self.candidates[:3])]
        choices += choices[:1] + [{"ref": "api:999", "motivo": "Inventada"}, {"url": "https://unknown.example/jobs/9", "motivo": "Inventada"}]
        choices += [{"url": item["url"], "motivo": "Opción web"} for item in self.extra_web]
        if kwargs.get("on_web_search"):
            kwargs["on_web_search"]("PLC part time jobs Hull")
        return {"answer": json.dumps({"vacantes": self.extra_web, "seleccion": [] if self.empty else choices, "resumen": "Prueba local"}),
                "model": model, "effort": effort, "usage": {"totalTokens": 2222}, "web_searches": 1}


class RankingTests(unittest.TestCase):
    setUp = job_fixtures.JobTests.setUp

    def prepare(self, count=50):
        self.selector = Selector(); self.chat.providers["ChatGPT"] = self.selector
        self.jobs.save_keys({"reed_key": "FAKE-REED-SECRET"})
        original = self.web
        self.jobs.fetch = lambda url, **kw: (200, {}, json.dumps(reed_items(count)).encode()) if "reed.co.uk/api" in url else original(url, **kw)

    def test_many_results_are_shortlisted_ranked_once_and_cached_with_scope(self):
        self.prepare()
        result = self.jobs.run()
        selected = result["report"]["selection"]
        self.assertTrue(self.selector.assert_web)
        self.assertEqual(len(self.selector.searches), 1)
        self.assertEqual(len(self.selector.candidates), 30)
        self.assertFalse(any("key" in item for item in self.selector.candidates))
        self.assertLess(len(json.dumps(self.selector.candidates, ensure_ascii=False)), 24100)
        self.assertLess(len(self.selector.searches[0]["prompt"]), 36000)
        self.assertNotIn("+44 PRIVADO", self.selector.searches[0]["prompt"])
        self.assertEqual((selected["api_total"], selected["api_reviewed"], selected["current_total"]), (50, 30, 50))
        self.assertEqual((len(selected["items"]), selected["ai_count"], selected["local_count"]), (10, 3, 7))
        self.assertEqual(len(set(result["report"]["top"])), 10)
        state = self.jobs.state()
        by_id = {item["id"]: item for item in state["vacancies"]}
        self.assertEqual(by_id[selected["items"][0]["id"]]["title"], self.selector.candidates[2]["title"])
        self.assertEqual(state["featured"]["items"], selected["items"])
        self.jobs.state(); self.assertEqual(len(self.selector.searches), 1)
        self.assertTrue(all(item["requirements"]["items"] for item in state["vacancies"]))

    def test_query_log_is_attempted_public_parameters_not_authenticated_urls(self):
        self.prepare(4)
        result = self.jobs.run()
        reed = next(item for item in result["sources"] if item["name"] == "Reed")
        self.assertEqual(len(reed["queries"]), 12)
        self.assertEqual([item["terms"] for item in reed["queries"]], list(jobs.REED_KEYWORDS))
        self.assertEqual({item["status"] for item in reed["queries"]}, {"respondió"})
        public = json.dumps(self.jobs.state())
        self.assertNotIn("FAKE-REED-SECRET", public); self.assertNotIn("Authorization", public)
        self.assertEqual(result["sources"][-1]["queries"][0]["terms"], "PLC part time jobs Hull")

    def test_failed_api_keeps_the_attempt_but_never_claims_all_queries_ran(self):
        self.prepare(4)
        def fail(*args, **kwargs):
            raise TimeoutError("offline")
        self.jobs.fetch = fail
        result = self.jobs.run()
        reed = next(item for item in result["sources"] if item["name"] == "Reed")
        self.assertEqual(len(reed["queries"]), 1)
        self.assertEqual(reed["queries"][0]["status"], "intentada")
        self.assertFalse(reed["ok"])

    def test_closed_web_choice_is_rejected_after_link_check_and_unknown_urls_cannot_enter(self):
        self.prepare(4)
        self.selector.extra_web = [{"titulo": "PLC Intern", "empresa": "Gone", "url": "https://gone.example.org/job/9", "ubicacion": "Hull", "evidencia": "12 hours per week"}]
        self.jobs.run()
        state = self.jobs.state(include_discarded=True)
        gone = next(item for item in state["vacancies"] if item["employer"] == "Gone")
        self.assertEqual(gone["state"], "caducada")
        self.assertNotIn(gone["id"], [item["id"] for item in state["featured"]["items"]])
        self.assertEqual(len(state["featured"]["items"]), 4)

    def test_reopening_revalidates_profile_state_and_closing_dates_without_calls(self):
        self.prepare(4); self.jobs.run()
        first = self.jobs.state()["featured"]["items"][0]["id"]
        self.jobs.update_vacancy(first, "descartada")
        self.assertNotIn(first, [item["id"] for item in self.jobs.state()["featured"]["items"]])
        self.moment += timedelta(days=30)
        self.assertEqual(self.jobs.state()["featured"]["items"], [])
        self.assertEqual(len(self.selector.searches), 1)

    def test_a_new_empty_run_does_not_resurrect_old_unchecked_choices(self):
        self.prepare(4); self.jobs.run()
        self.jobs.save_keys({"reed_key": ""}); self.selector.empty = True
        result = self.jobs.run()
        self.assertEqual(result["report"]["selection"]["items"], [])
        self.assertEqual(self.jobs.state()["featured"]["items"], [])

    def test_low_quota_keeps_a_local_selection_and_does_not_call_chatgpt(self):
        self.prepare(12)
        self.selector.quota_info["limits"]["buckets"][0]["primary"]["remaining_percent"] = 5
        result = self.jobs.run()
        self.assertEqual(self.selector.searches, [])
        self.assertEqual(result["report"]["selection"]["ai_count"], 0)
        self.assertEqual(result["report"]["selection"]["local_count"], 10)
        self.assertEqual(result["report"]["selection"]["api_reviewed"], 0)

    def test_selected_id_beyond_the_300_row_inbox_is_still_included(self):
        self.prepare(4); self.jobs.run()
        chosen = self.jobs.state()["featured"]["items"][0]["id"]
        with self.store.connection() as db:
            template = dict(db.execute("SELECT * FROM job_vacancies WHERE id=?", (chosen,)).fetchone())
            db.execute("UPDATE job_vacancies SET score=1, state='interesa' WHERE id=?", (chosen,))
            for index in range(305):
                row = {**template, "id": f"old-{index}", "dedup_key": f"old-{index}", "title": f"Old PLC {index}", "score": 99, "state": "nueva"}
                db.execute("INSERT INTO job_vacancies("+",".join(row)+") VALUES("+",".join("?" * len(row))+")", tuple(row.values()))
        state = self.jobs.state()
        self.assertIn(chosen, [item["id"] for item in state["vacancies"]])
        self.assertIn(chosen, [item["id"] for item in state["featured"]["items"]])
        self.assertEqual(len(self.selector.searches), 1)

    def test_unrelated_web_role_is_not_recommended_even_if_ai_picks_it(self):
        self.prepare(4)
        self.selector.extra_web = [{"titulo": "Shop Assistant", "empresa": "Retail", "url": "https://www.linkedin.com/jobs/view/123",
                                   "ubicacion": "Hull", "evidencia": "15 hours per week in retail sales."}]
        self.jobs.run()
        state = self.jobs.state()
        retail = next(item for item in state["vacancies"] if item["employer"] == "Retail")
        self.assertNotIn(retail["id"], [item["id"] for item in state["featured"]["items"]])

    def test_fresh_requirements_and_dates_replace_old_facts_and_expiry_preserves_user_notes(self):
        self.prepare(4); self.jobs.run()
        chosen = self.jobs.state()["featured"]["items"][0]["id"]
        self.jobs.update_vacancy(chosen, "interesa", "Mi nota")
        payload = reed_items(4)
        for item in payload["results"]:
            item["jobDescription"] = "40 hours per week. Completed degree required."
            item["expirationDate"] = "08/11/2026"
        self.jobs.fetch = lambda *args, **kwargs: (200, {}, json.dumps(payload).encode())
        result = self.jobs.run()
        self.assertEqual(result["report"]["selection"]["items"], [])
        self.assertNotIn(chosen, [item["id"] for item in self.jobs.state()["vacancies"]])
        updated = next(item for item in self.jobs.state(include_discarded=True)["vacancies"] if item["id"] == chosen)
        self.assertEqual(updated["closing"], "2026-11-08")
        self.assertEqual(updated["description"], "40 hours per week. Completed degree required.")
        self.assertEqual(updated["state"], "caducada")
        self.assertEqual(updated["notes"], "Mi nota")
        self.assertEqual(updated["history"][0]["state"], "interesa")
        self.assertEqual(updated["history"][-1]["previous_state"], "interesa")
        self.assertTrue(any(row["status"] == "no_cumple" for row in updated["requirements"]["items"]))

    def test_conflicting_fresh_sources_keep_both_requirements_and_exclude_the_role(self):
        criteria = jobs.criteria_of(PROFILE)
        a = {"source": "Reed", "source_id": "1", "title": "PLC Technician", "employer": "Test", "location": "Hull",
             "description": "12 hours per week. Knowledge of PLC required.", "url": "https://reed.co.uk/jobs/1"}
        b = {**a, "source": "Adzuna", "source_id": "2", "description": "40 hours per week. Completed degree required."}
        new, seen = self.jobs._store_found("r", [a, b], criteria, self.moment.date())
        self.assertEqual(len(new), 1)
        state = self.jobs.state()
        self.assertIn("40 hours", state["vacancies"][0]["description"])
        self.assertEqual(state["featured"]["items"], [])
        new, seen = self.jobs._store_found("r2", [{**a, "description": "PLC role; working hours not stated."}], criteria, self.moment.date())
        updated = self.jobs.state()["vacancies"][0]
        self.assertNotIn("40 hours", updated["description"])
        self.assertFalse(any(row["requirement"].startswith("Jornada") for row in updated["requirements"]["items"]))

    def test_invalid_json_keeps_reported_token_usage_in_statistics(self):
        self.gpt.answer = "Invalid JSON"
        result = self.jobs.run()
        self.assertEqual(result["sources"][-1]["usage"]["totalTokens"], 9000)
        with self.store.connection() as db:
            row = dict(db.execute("SELECT * FROM model_attempts WHERE mode='Empleo'").fetchone())
        self.assertEqual(row["outcome"], "error")
        self.assertEqual(row["total_tokens"], 9000)


class QueryTraceTests(unittest.TestCase):
    def client(self, events):
        class TraceRpc(job_fixtures.FakeRpc):
            def call(self, method, params, timeout=None):
                result = super().call(method, params, timeout)
                if method == "turn/start":
                    self.events[:0] = events
                return result
        from workbench.codex_client import CodexClient
        return CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=TraceRpc)

    def event(self, method, item):
        return {"method": method, "params": {"threadId": "test-thread", "turnId": "test-turn", "item": {"type": "webSearch", **item}}}

    def test_real_queries_survive_completion_and_repeats_but_page_opens_are_not_queries(self):
        events = [self.event("item/started", {"id": "a"}),
                  self.event("item/completed", {"id": "a", "action": {"queries": ["PLC Hull", "CAD Hull"]}}),
                  self.event("item/started", {"id": "b", "query": "PLC Hull"}),
                  self.event("item/completed", {"id": "b", "query": "PLC Hull"}),
                  self.event("item/started", {"id": "open", "action": {"url": "https://example.test/?secret=not-a-query"}})]
        seen = []
        result = self.client(events).complete("Busca", [], web_search=True, on_web_search=seen.append)
        self.assertEqual(seen, ["PLC Hull", "CAD Hull", "PLC Hull"])
        self.assertEqual(result["web_queries"], seen)
        self.assertEqual(result["web_searches"], 3)
        self.assertFalse(result["web_queries_truncated"])

    def test_query_log_is_bounded_and_the_callback_keeps_partial_results_on_failure(self):
        events = [self.event("item/started", {"id": str(index), "query": "Q"+str(index)}) for index in range(45)]
        seen = []
        result = self.client(events).complete("Busca", [], web_search=True, on_web_search=seen.append)
        self.assertEqual(len(seen), 40)
        self.assertTrue(result["web_queries_truncated"])
        events = [self.event("item/started", {"id": "a", "query": "PLC Hull"}),
                  {"method": "item/started", "params": {"threadId": "test-thread", "turnId": "test-turn", "item": {"type": "commandExecution"}}}]
        seen = []
        with self.assertRaises(job_fixtures.ChatError):
            self.client(events).complete("Busca", [], web_search=True, on_web_search=seen.append)
        self.assertEqual(seen, ["PLC Hull"])


if __name__ == "__main__":
    unittest.main()
