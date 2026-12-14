"""Propuestas de criterios: proveedores simulados, ninguna cuenta ni base real."""
import json
import threading
import unittest
import uuid

import test_jobs as fixtures
from test_chat import FakeProvider
from workbench import job_matching
from workbench.jobs import search_prompt
from workbench.search_assistant import ProposalPendingError


class Proposer(FakeProvider):
    def __init__(self):
        super().__init__()
        self.response=json.dumps({"changes":{"profile_description":"Ingeniería mecatrónica y máster en IA en curso."}})
        self.usage={"inputTokens":180,"outputTokens":35,"totalTokens":215}
        self.credits=False

    def config(self):
        result=super().config()
        for index,item in enumerate(result["models"]):
            item.update(tier="light" if index==0 else "normal",needs_credits=self.credits)
        return result

    def complete(self,*args,**kwargs):
        result=super().complete(*args,**kwargs);result["answer"]=self.response
        return result


class SearchAssistantTests(unittest.TestCase):
    setUp=fixtures.JobTests.setUp

    def spec(self,**changes):
        self.provider=getattr(self,"provider",None) or Proposer()
        self.chat.providers={"ChatGPT":self.provider}
        config=self.jobs.state()["search_preferences"]
        return {"id":str(uuid.uuid4()),"revision":config["revision"],"preferences":config["preferences"],
                "message":"Pon que estudio mecatrónica y un máster en IA.","provider":"Automático",**changes}

    def test_propose_calls_once_with_only_public_form_and_does_not_save(self):
        request=self.spec();original=(self.jobs.folder/"perfil.json").read_bytes()
        result=self.jobs.search_assistant.propose(request)
        self.assertEqual(len(self.provider.calls),1)
        call=self.provider.calls[0]
        self.assertEqual(call["history"],[]);self.assertEqual(call["effort"],"low")
        self.assertLessEqual(len(call["prompt"]),8000)
        self.assertNotIn("PRIVADO",call["prompt"]);self.assertNotIn("S7-1200",call["prompt"])
        self.assertEqual(result["usage"]["totalTokens"],215)
        self.assertEqual(self.jobs.criteria()["profile_description"] if "profile_description" in self.jobs.criteria() else "","")
        self.assertEqual((self.jobs.folder/"perfil.json").read_bytes(),original)
        self.assertEqual(self.web.requests,[])
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0],0)

    def test_confirmation_saves_description_without_changing_academic_evidence(self):
        result=self.jobs.search_assistant.propose(self.spec())
        self.jobs.save_search_preferences({"revision":result["revision"],"preferences":result["preferences"]})
        criteria=self.jobs.criteria();self.assertIn("máster",criteria["profile_description"])
        prompt=search_prompt(self.jobs.profile(),criteria,[],self.moment.date())
        self.assertIn("Descripción personal declarada",prompt)
        self.assertIn("máster en IA en curso",prompt)
        comparison=job_matching.requirements({"description":"Must have completed bachelor degree required."},self.jobs.profile(),criteria)
        self.assertTrue(any(item["status"]=="no_cumple" for item in comparison["items"]))
        self.assertEqual(len(self.provider.calls),1)

    def test_low_unknown_quota_and_paid_models_do_not_start_generation(self):
        for kind in ("low","unknown","credits"):
            self.provider=Proposer();request=self.spec()
            if kind=="low":
                bucket=self.provider.quota_info["limits"]["buckets"][0]["primary"];bucket.update(remaining_percent=9,used_percent=91)
            elif kind=="unknown":self.provider.quota_info["limits"]={}
            else:self.provider.credits=True
            with self.subTest(kind=kind),self.assertRaisesRegex(ValueError,"cuota comprobable"):
                self.jobs.search_assistant.propose(request)
            self.assertEqual(self.provider.calls,[])

    def test_bad_json_or_fields_do_not_save_or_retry_but_keep_measured_usage(self):
        for response in ("not json",'{"changes":{"secret":"x"}}','{"changes":{"max_hours":false}}'):
            request=self.spec();self.provider.response=response
            with self.assertRaises(ValueError):self.jobs.search_assistant.propose(request)
            calls=len(self.provider.calls)
            with self.assertRaises(ValueError):self.jobs.search_assistant.propose(request)
            self.assertEqual(len(self.provider.calls),calls)
        with self.store.connection() as db:
            rows=db.execute("SELECT outcome,total_tokens FROM model_attempts WHERE request_id LIKE 'criterios-%'").fetchall()
        self.assertEqual(len(rows),3)
        self.assertTrue(all(row["outcome"]=="error" and row["total_tokens"]==215 for row in rows))
        self.assertFalse(self.jobs.state()["search_preferences"]["custom"])

    def test_retry_returns_cached_proposal_and_id_cannot_change_meaning(self):
        request=self.spec();first=self.jobs.search_assistant.propose(request)
        second=self.jobs.search_assistant.propose({**request,"id":request["id"].upper()})
        self.assertEqual(second["preferences"],first["preferences"])
        self.assertTrue(second["cached"]);self.assertEqual(len(self.provider.calls),1)
        with self.assertRaisesRegex(ValueError,"otra propuesta"):
            self.jobs.search_assistant.propose({**request,"message":"Otra cosa"})

    def test_concurrent_duplicate_does_not_call_two_models(self):
        request=self.spec();entered=threading.Event();release=threading.Event();results=[]
        original=self.provider.complete
        def waiting(*args,**kwargs):
            entered.set();release.wait(3);return original(*args,**kwargs)
        self.provider.complete=waiting
        worker=threading.Thread(target=lambda:results.append(self.jobs.search_assistant.propose(request)))
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            with self.assertRaisesRegex(ProposalPendingError,"sigue en curso"):
                self.jobs.search_assistant.propose(request)
        finally:release.set();worker.join(5)
        self.assertEqual(len(results),1);self.assertEqual(len(self.provider.calls),1)

    def test_preview_includes_manual_draft_and_stale_confirmation_is_rejected(self):
        request=self.spec();request["preferences"]["city"]="Leeds"
        result=self.jobs.search_assistant.propose(request)
        self.assertTrue(any(item["field"]=="city" and item["before"]=="Hull" for item in result["changes"]))
        self.jobs.save_search_preferences({"revision":request["revision"],"preferences":{**request["preferences"],"city":"York"}})
        with self.assertRaisesRegex(ValueError,"otra ventana"):
            self.jobs.save_search_preferences({"revision":result["revision"],"preferences":result["preferences"]})
        self.assertEqual(self.jobs.criteria()["city"],"York")

    def test_long_context_and_stale_revision_are_rejected_before_generation(self):
        request=self.spec(revision="stale")
        with self.assertRaisesRegex(ValueError,"otra ventana"):self.jobs.search_assistant.propose(request)
        request=self.spec()
        for key,count in (("areas",24),("adjacent",24),("excluded",24),("sites",20)):
            request["preferences"][key]=[str(i)+"x"*90 for i in range(count)]
        with self.assertRaisesRegex(ValueError,"demasiado extensos"):
            self.jobs.search_assistant.propose(request)
        self.assertEqual(self.provider.calls,[])


if __name__=="__main__":unittest.main()
