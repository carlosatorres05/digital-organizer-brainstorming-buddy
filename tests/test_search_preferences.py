"""Cambios de mercado y disponibilidad: solo bases/proveedores ficticios."""
import json
import unittest
from urllib.parse import parse_qs,urlsplit

import test_jobs as job_fixtures
from test_jobs import PROFILE, Writer
from workbench import jobs, job_matching, search_preferences


class SearchPreferencesTests(unittest.TestCase):
    setUp=job_fixtures.JobTests.setUp

    def config(self):
        return self.jobs.state()["search_preferences"]

    def save(self, **changes):
        current=self.config()
        return self.jobs.save_search_preferences({"revision":current["revision"],"preferences":{**current["preferences"],**changes}})

    def mexico(self, **changes):
        return self.save(country="México",city="Monterrey",ideal_min=30,ideal_max=40,max_hours=40,leave_by="",sites=["Portales de empresas"],**changes)

    def vacancy(self, **changes):
        return {"source":"Fixture","title":"Automation technician","location":"Monterrey","description":"Automation, 40 hours per week, permanent.","url":"https://fixture.example/jobs/1",**changes}

    def test_save_is_local_persistent_and_keeps_profile_notes_and_history(self):
        path=self.jobs.folder/"perfil.json";original=path.read_bytes()
        with self.store.connection() as db:
            notes=[tuple(r) for r in db.execute("SELECT * FROM notes")]
        self.mexico(notes="Tiempo completo a partir de agosto.")
        reopened=jobs.JobSearch(self.store,self.chat,self.jobs.folder,fetch=self.web,clock=lambda:self.moment)
        self.assertEqual(reopened.state()["search_preferences"]["preferences"]["city"],"Monterrey")
        self.assertEqual(self.web.requests,[]);self.assertEqual(self.gpt.searches,[])
        self.assertEqual(path.read_bytes(),original)
        with self.store.connection() as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT * FROM notes")],notes)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0],0)
        public=json.dumps(reopened.state()["search_preferences"])
        self.assertNotIn("contacts",public)

    def test_invalid_fields_and_stale_revisions_cannot_replace_saved_preferences(self):
        current=self.config();form=current["preferences"]
        invalid=[{"max_hours":True},{"ideal_min":41},{"leave_by":"2027-13"},{"work_modes":[]},{"work_modes":["magic"]},{"country":""},{"keywords":["a"]*13},{"notes":"a"*601},{"secret":"not allowed"}]
        for patch in invalid:
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                self.jobs.save_search_preferences({"revision":current["revision"],"preferences":{**form,**patch}})
            self.assertEqual(self.config()["revision"],current["revision"])
        self.mexico(excluded=[])
        with self.assertRaisesRegex(ValueError,"otra ventana"):
            self.jobs.save_search_preferences({"revision":current["revision"],"preferences":form})
        self.assertEqual(self.config()["preferences"]["excluded"],[])

    def test_running_search_blocks_saves(self):
        current=self.config();self.jobs._running="fixture-running"
        with self.assertRaisesRegex(ValueError,"termine"):
            self.jobs.save_search_preferences({"revision":current["revision"],"preferences":current["preferences"]})
        self.jobs._running=None
        self.assertFalse(self.config()["custom"])

    def test_uk_city_and_keywords_reach_actual_api_queries_and_snapshot(self):
        job_fixtures.JobTests.keys(self)
        self.save(city="Leeds",keywords=["automation"],work_modes=["onsite"])
        result=self.jobs.run()
        requests=[parse_qs(urlsplit(url).query) for method,url,headers,data in self.web.requests if "/api/" in url]
        self.assertEqual(len(requests),2)
        self.assertTrue(all(query.get("where")==["Leeds"] or query.get("locationName")==["Leeds"] for query in requests))
        self.assertEqual(result["report"]["search_preferences"]["city"],"Leeds")
        self.assertEqual(result["report"]["search_preferences_revision"],self.config()["revision"])

    def test_mexico_skips_uk_apis_and_uses_current_web_preferences_without_old_deadline(self):
        job_fixtures.JobTests.keys(self)
        self.mexico(notes="Prácticas a partir de agosto.",work_modes=["hybrid","remote"])
        self.gpt.answer=json.dumps({"vacantes":[],"resumen":"Fixture"})
        result=self.jobs.run()
        self.assertEqual(self.web.requests,[])
        self.assertEqual(len(self.gpt.searches),1)
        target=self.gpt.searches[0]["prompt"].split("Qué busca:")[1].split("Ya conocidas")[0]
        self.assertIn("Monterrey",target);self.assertIn("México",target)
        self.assertNotIn("Hull",target);self.assertNotIn("2027-07",target)
        self.assertIn("Prácticas a partir de agosto",target)
        self.assertTrue(all("Reino Unido" in source["error"] for source in result["sources"][:2]))

    def test_current_assessment_handles_location_hours_modes_exclusions_and_custom_areas(self):
        self.mexico(work_modes=["hybrid"],excluded=[])
        criteria=self.jobs.criteria()
        hybrid=self.vacancy(description="Modalidad híbrida, automation, 40 hours per week. freelance.")
        result=jobs.assess(hybrid,criteria,self.moment.date())
        self.assertFalse(any("Modalidad excluida" in gap or "autónomo" in gap or "Pide 40" in gap for gap in result["gaps"]))
        self.assertFalse(any(row["status"]=="no_cumple" for row in job_matching.requirements(hybrid,PROFILE,criteria)["items"]))
        onsite=jobs.assess(self.vacancy(mode="presencial"),criteria,self.moment.date())
        self.assertTrue(any("Modalidad excluida" in gap for gap in onsite["gaps"]))
        unknown=jobs.assess(self.vacancy(description="Automation, 8 hours per week."),criteria,self.moment.date())
        self.assertFalse(any("Modalidad excluida" in gap for gap in unknown["gaps"]))
        self.assertTrue(any("Modalidad no especificada" in item for item in unknown["confirm"]))
        self.assertTrue(any("por debajo de tu ideal" in item for item in unknown["confirm"]))
        self.assertTrue(any("fuera de Monterrey" in gap for gap in jobs.assess(self.vacancy(location="Hull"),criteria)["gaps"]))
        self.save(areas=["Marketing"],adjacent=[],keywords=["marketing"],exclude_senior=False)
        criteria=self.jobs.criteria()
        self.assertTrue(jobs.technical(self.vacancy(title="Senior marketing analyst",description="Marketing"),criteria))
        self.assertFalse(jobs.technical(self.vacancy(title="PLC technician",description="PLC programming"),criteria))

    def test_old_vacancies_stay_reassessed_even_after_a_new_search_with_new_preferences(self):
        old=jobs.criteria_of(PROFILE)
        a=self.vacancy();b=self.vacancy(location="Hull",url="https://fixture.example/jobs/2")
        ids,_=self.jobs._store_found("old",[a,b],old,self.moment.date())
        self.mexico()
        self.gpt.answer=json.dumps({"vacantes":[],"resumen":"Fixture"})
        self.jobs.run()
        current={item["location"]:item for item in self.jobs.state()["vacancies"]}
        self.assertFalse(self.config()["changed_since_search"])
        self.assertTrue(any("En Monterrey" in fit for fit in current["Monterrey"]["fits"]))
        self.assertFalse(any("Pide 40" in gap for gap in current["Monterrey"]["gaps"]))
        self.assertTrue(any("fuera de Monterrey" in gap for gap in current["Hull"]["gaps"]))
        with self.store.connection() as db:
            original=json.loads(db.execute("SELECT gaps FROM job_vacancies WHERE id=?",(ids[0],)).fetchone()["gaps"])
        self.assertTrue(any("Pide 40" in gap for gap in original))

    def test_search_report_uses_one_snapshot_even_if_preferences_change_mid_run(self):
        before=self.config()
        def search(*args,**kwargs):
            self.mexico()
            return {"source":{"name":"Fixture","ok":True,"count":0},"items":[]}
        self.jobs._search_with_chatgpt=search
        result=self.jobs.run()
        self.assertEqual(result["report"]["search_preferences"]["city"],"Hull")
        self.assertEqual(result["report"]["search_preferences_revision"],before["revision"])
        self.assertTrue(self.config()["changed_since_search"])
        self.assertEqual(self.jobs.state()["featured"]["ai_count"],0)

    def test_application_draft_receives_preferences_without_claiming_a_move(self):
        self.mexico(notes="Disponible desde agosto; no afirmar que ya me mudé.")
        ids,_=self.jobs._store_found("fixture",[self.vacancy()],self.jobs.criteria(),self.moment.date())
        writer=Writer("Fixture");self.chat.providers["Gemini"]=writer
        self.jobs.draft("cover_letter",ids[0])
        self.assertIn("Monterrey",writer.prompts[0])
        self.assertIn("not proof of residence",writer.prompts[0])
        self.assertIn("Disponible desde agosto",writer.prompts[0])


if __name__=="__main__":
    unittest.main()
