"""0.1.102: Empleo open to anyone: nothing is searched before you say what you look for, and the profile is made with an AI."""
import io
import json
import tempfile
import unittest
from pathlib import Path

from test_identity import GOOGLE, FakeWeb, Response
from workbench import api_keys, profile_builder
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch

ANSWER = {"person": {"full_name": "Ana Ruiz", "location": "Monterrey", "phone": "no-se-guarda"},
          "professional_summary": "Estudiante de Mecatrónica.", "education": [{"institution": "Uni", "program": "Mecatrónica", "status": "inventado", "end": "2027-06"}],
          "languages": [{"language": "Inglés", "cefr": "B2"}, {"language": "Francés", "cefr": "experto"}],
          "skills": [{"area": "PLC", "items": ["TIA Portal", "", "S7-1200"], "evidence": "Clase"}],
          "projects": [{"title": "Brazo robótico", "technologies": ["Arduino"]}], "missing_information": ["Horario"], "salary": 999}


class ProfileWeb(FakeWeb):
    def __call__(self, request, timeout=None):
        if request.full_url.endswith(":generateContent"):
            self.requests.append(request)
            text = "Aquí está:\n```json\n" + json.dumps(ANSWER) + "\n```"
            return Response(json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]}).encode("utf-8"))
        return super().__call__(request, timeout)


class OpenEmpleo(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        root = Path(self.folder.name)
        self.store = Store(root / "w.sqlite3")
        self.store.seed()
        api_keys.write_env(root / ".env", "GEMINI_API_KEY", GOOGLE)
        self.web = ProfileWeb()
        api_keys.urlopen, real = self.web, api_keys.urlopen
        self.addCleanup(setattr, api_keys, "urlopen", real)
        self.chat = ChatService(self.store, providers={"Gemini": api_keys.ApiKeyClient("Gemini", root / ".env")})
        self.jobs = JobSearch(self.store, self.chat, root / "empleo", fetch=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("sin red")))

    def test_nothing_is_searched_before_saying_what_you_look_for(self):
        self.assertTrue(self.jobs.needs_setup())
        started = self.jobs.start("manual")
        self.assertFalse(started["started"])
        self.assertTrue(started["needs_setup"])
        self.assertTrue(self.jobs.state()["search_preferences"]["needs_setup"])
        with self.store.connection() as db:  # An install that already searched keeps working as before.
            db.execute("INSERT INTO job_runs(id,trigger,started_at,status) VALUES('r','manual','2026-12-01T09:00:00+00:00','done')")
        self.assertFalse(self.jobs.needs_setup())

    def test_the_profile_is_made_with_an_ai_checked_and_saved_only_once(self):
        with self.assertRaises(profile_builder.ProfileError):
            self.jobs.profile_builder.propose({"text": "hola"})
        proposal = self.jobs.profile_builder.propose({"text": "Soy Ana, estudio Mecatrónica en Monterrey y programo PLC con TIA Portal.", "provider": "Automático"})
        self.assertEqual(proposal["provider"], "Gemini")  # A key that never reports its quota can still do this.
        profile = proposal["profile"]
        self.assertEqual(profile["person"], {"full_name": "Ana Ruiz", "location": "Monterrey"})
        self.assertEqual(profile["education"][0]["status"], "completed")  # An unknown status is not kept as is.
        self.assertEqual(profile["languages"], [{"language": "Inglés", "cefr": "B2"}, {"language": "Francés"}])
        self.assertEqual(profile["skills"][0]["items"], ["TIA Portal", "S7-1200"])
        self.assertEqual(profile["projects"][0]["id"], "brazo-robotico")
        self.assertNotIn("salary", profile)
        self.assertFalse((Path(self.folder.name) / "empleo" / "perfil.json").exists())  # Proposing saves nothing.
        saved = self.jobs.profile_builder.save({"profile": profile})
        self.assertEqual(saved["profile"]["name"], "Ana Ruiz")
        self.assertEqual([item["title"] for item in saved["profile"]["project_cards"]], ["Brazo robótico"])
        on_disk = json.loads((Path(self.folder.name) / "empleo" / "perfil.json").read_text(encoding="utf-8"))
        self.assertIn("evidence_policy", on_disk)
        with self.assertRaises(profile_builder.ProfileError):  # An existing profile is never replaced from here.
            self.jobs.profile_builder.save({"profile": profile})
        with self.assertRaises(profile_builder.ProfileError):
            self.jobs.profile_builder.propose({"text": "Soy Ana, estudio Mecatrónica en Monterrey y programo PLC con TIA Portal."})

    def test_an_answer_without_data_is_refused(self):
        with self.assertRaises(profile_builder.ProfileError):
            profile_builder.clean({"person": {}, "skills": "PLC"})
        with self.assertRaises(profile_builder.ProfileError):
            profile_builder.clean(["no", "es", "perfil"])


class Chips(unittest.TestCase):
    """0.1.103: what each chip shows, from the owner's kind of profile and from the builder's."""

    PROFILE = {"languages": [{"language": "Español", "level": "Nativo"},
                             {"language": "Inglés", "cefr": "B2", "reported_scores": {"toefl_ibt": 80, "ielts": 6.5}, "score_dates": None,
                              "score_documents_inspected": False, "score_caveat": "Confirmar fechas."},
                             {"language": "Francés", "cefr": "B1", "certificate": {"name": "DELF B1", "date": "2025-06"}}],
               "certificates_and_courses": [{"title": "Lean Six Sigma Yellow Belt", "issuer": "Escuela", "completion_date": "2026-05-10",
                                             "evidence_status": "certificate_image_inspected"},
                                            {"title": "SOLIDWORKS certification", "evidence_status": "goal_only"}],
               "skills": [{"area": "CAD", "items": ["SOLIDWORKS", "IP"], "evidence": "Proyectos"}]}

    def test_languages_say_their_proof_and_when_a_certificate_is_recommended(self):
        spanish, english, french = profile_builder.languages(self.PROFILE)
        self.assertEqual((spanish["native"], spanish["recommend"]), (True, False))
        self.assertEqual([proof["name"] for proof in english["proofs"]], ["TOEFL iBT", "IELTS"])
        self.assertTrue(english["recommend"])  # Scores without a date: a dated certificate is recommended.
        self.assertEqual(english["note"], "Confirmar fechas.")
        self.assertEqual((french["proofs"][0]["date"], french["recommend"]), ("2025-06", False))

    def test_courses_and_the_skills_they_prove(self):
        belt, solidworks = profile_builder.certificates(self.PROFILE)
        self.assertEqual((belt["date"], belt["status"], belt["recommend"]), ("2026-05-10", "Certificado revisado", False))
        self.assertEqual((solidworks["status"], solidworks["recommend"]), ("Es una meta", True))
        items = profile_builder.skills(self.PROFILE, [belt, solidworks])[0]["items"]
        self.assertEqual(items[0], {"name": "SOLIDWORKS", "certificate": "SOLIDWORKS certification", "recommend": True})
        self.assertIsNone(items[1]["certificate"])  # «IP» is not «princIPios»: whole words only.

    def test_the_builder_keeps_certificates_in_the_same_shape(self):
        profile = profile_builder.clean({**ANSWER, "languages": [{"language": "Inglés", "cefr": "C1", "certificate": {"name": "IELTS", "score": "7", "date": "2026-01"}}],
                                         "certifications": [{"title": "CCNA", "issuer": "Cisco", "date": "2025-11"}]})
        self.assertEqual(profile["languages"][0]["certificate"], {"name": "IELTS", "score": "7", "date": "2026-01"})
        self.assertEqual(profile_builder.certificates(profile)[0]["recommend"], False)
        self.assertFalse(profile_builder.languages(profile)[0]["recommend"])


if __name__ == "__main__":
    unittest.main()
