"""Empleo: búsqueda, orden explicable, programación semanal, borradores y LinkedIn, sin internet."""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import ssl
import tempfile
import unittest
from urllib import error as urlerror, parse

from test_chat import FakeProvider, FakeRpc
from workbench import jobs
from workbench.chat import ChatError, ChatService
from workbench.codex_client import SEARCH_INSTRUCTIONS, CodexClient, JsonRpcProcess
from workbench.core import Store

PROFILE = {
    "prepared_at": "2026-11-08", "person": {"full_name": "Ana Prueba", "contacts": {"uk_phone": {"value": "+44 PRIVADO"}}},
    "professional_summary": "Estudiante de Mecatrónica.",
    "evidence_policy": {"rules": ["No convertir proyectos con socios formadores en empleos."]},
    "education": [{"institution": "Tec", "program": "Ingeniería en Mecatrónica", "status": "in_progress"}],
    "languages": [{"language": "Inglés", "cefr": "B2"}],
    "skills": [{"area": "PLC/HMI/OT", "items": ["TIA Portal", "S7-1200"], "evidence": "Prácticas"}],
    "projects": [{"id": "plc", "title": "Integración PLC S7-1200 y xArm", "type": "academic_practice", "technologies": ["S7-1200"]}],
    "employment": {"note": "Sin empleo formal acreditado."},
    "missing_information": ["Horario de clases"],
    "search_configuration": {"preferred_hours_week": {"min": 8, "max": 15}, "operational_max_hours_week_during_term": 20,
                             "uk_departure_latest_month": "2027-07", "preferred_areas": ["Automation", "PLC/SCADA"],
                             "adjacent_areas": ["Technical support"], "sources_to_discover": ["Indeed UK", "LinkedIn Jobs"]},
}
ADZUNA = {"results": [
    {"id": 11, "title": "<strong>Automation</strong> Technician", "company": {"display_name": "Hull Robotics Ltd"},
     "location": {"display_name": "Hull, East Riding Of Yorkshire"}, "description": "Part time, 15 hours per week. PLC and SCADA.",
     "redirect_url": "https://www.adzuna.co.uk/jobs/land/ad/11?se=x&utm_source=y", "created": "2026-11-05T10:00:00Z",
     "salary_min": 12.5, "salary_max": 12.5, "salary_is_predicted": "0", "contract_time": "part_time"},
    {"id": 12, "title": "Shop Assistant", "company": {"display_name": "Corner Shop"}, "location": {"display_name": "Hull"},
     "description": "Retail sales.", "redirect_url": "https://www.adzuna.co.uk/jobs/land/ad/12", "created": "2026-11-05T10:00:00Z"},
]}
REED = {"results": [
    {"jobId": 501, "jobTitle": "Automation Technician", "employerName": "Hull Robotics", "locationName": "Hull",
     "jobDescription": "PLC work.", "jobUrl": "https://www.reed.co.uk/jobs/automation-technician/501", "date": "05/11/2026",
     "expirationDate": "30/11/2026", "minimumSalary": 24000, "maximumSalary": 26000},
    {"jobId": 502, "jobTitle": "Senior CAD Engineer", "employerName": "Beverley Design", "locationName": "Beverley",
     "jobDescription": "Full time CAD role.", "jobUrl": "https://www.reed.co.uk/jobs/senior-cad/502", "date": "01/11/2026",
     "expirationDate": "01/11/2026"},
]}
AI_ANSWER = """Encontré estas.
```json
{"vacantes": [
 {"titulo": "Controls Engineering Intern", "empresa": "Siemens Test", "url": "https://careers.example-employer.com/jobs/77?utm=1",
  "sitio": "portal de la empresa", "ubicacion": "Hull", "modalidad": "presencial", "horas": "16 hours per week", "contrato": "internship",
  "salario": null, "publicada": "2026-11-02", "cierre": "2026-12-01", "por_que_encaja": ["Usa PLC como en tus prácticas."],
  "que_no_cumple": [], "que_falta_confirmar": ["Fechas de inicio."], "evidencia": "Controls intern, 16 hours per week"},
 {"titulo": "Embedded Developer", "empresa": "Remote Co", "url": "https://www.linkedin.com/jobs/view/123", "sitio": "LinkedIn",
  "ubicacion": "United Kingdom", "modalidad": "remoto", "horas": null, "contrato": null, "salario": null, "publicada": null, "cierre": null,
  "por_que_encaja": [], "que_no_cumple": [], "que_falta_confirmar": [], "evidencia": "Remote embedded role"},
 {"titulo": "Robot Cell Technician", "empresa": "Gone Ltd", "url": "https://gone.example.org/job/9", "sitio": "empresa",
  "ubicacion": "Hull", "modalidad": null, "horas": null, "contrato": null, "salario": null, "publicada": null, "cierre": null,
  "por_que_encaja": [], "que_no_cumple": [], "que_falta_confirmar": [], "evidencia": null},
 {"titulo": "", "empresa": "Sin título", "url": "https://x.example.com", "sitio": "x"}
], "resumen": "Tres opciones; la de Siemens es la más cercana."}
```"""


class FakeWeb:
    """Answers like Adzuna, Reed, the employers' pages and LinkedIn. Records every request."""
    def __init__(self):
        self.requests = []
        self.posted = None

    def __call__(self, url, headers=None, data=None, method="GET", timeout=20, limit=None):
        self.requests.append((method, url, headers or {}, data))
        host = parse.urlsplit(url).hostname
        if host == "api.adzuna.com":
            return 200, {}, json.dumps(ADZUNA).encode()
        if host == "www.reed.co.uk":
            return 200, {}, json.dumps(REED).encode()
        if url.endswith("/robots.txt"):
            return 200, {}, b"User-agent: *\nDisallow: /private\n"
        if host == "careers.example-employer.com":
            return 200, {}, b"<html>Controls intern. Apply now.</html>"
        if host == "gone.example.org":
            return 404, {}, b""
        if url == "https://www.linkedin.com/oauth/v2/accessToken":
            return 200, {}, json.dumps({"access_token": "TOKEN-PRIVADO", "expires_in": 5184000}).encode()
        if url == "https://api.linkedin.com/v2/userinfo":
            return 200, {}, json.dumps({"sub": "abc123", "name": "Ana Prueba"}).encode()
        if url == "https://api.linkedin.com/v2/ugcPosts":
            self.posted = json.loads(data)
            return 201, {"X-RestLi-Id": "urn:li:share:999"}, b""
        raise AssertionError("Unexpected request: " + url)


class SearchingGpt(FakeProvider):
    def __init__(self, answer=AI_ANSWER, remaining=80):
        super().__init__()
        self.answer, self.searches, self.web_searches = answer, [], 4
        self.quota_info["limits"]["buckets"][0]["primary"]["remaining_percent"] = remaining
        self.quota_info["limits"]["buckets"][0]["primary"]["used_percent"] = 100 - remaining

    def usage_limits(self):
        return json.loads(json.dumps(self.quota_info["limits"]))

    def complete(self, prompt, history, model="Automático", effort="Automático", *, web_search=False, on_progress=None, **extra):
        if web_search:
            self.searches.append({"prompt": prompt, "model": model, "effort": effort})
            if on_progress:
                on_progress("ChatGPT está buscando en la web (1): automation jobs Hull")
            return {"answer": self.answer, "usage": {"totalTokens": 9000, "inputTokens": 7000, "outputTokens": 2000},
                    "model": model, "effort": effort, "web_searches": self.web_searches}
        return super().complete(prompt, history, model, effort, **extra)


class Writer:
    def __init__(self, name, fail=False):
        self.name, self.fail, self.prompts = name, fail, []

    def config(self):
        return {"available": True, "models": [], "default_model": None}

    def complete(self, prompt, history, model="Automático", effort="Automático", **extra):
        self.prompts.append(prompt)
        if self.fail:
            raise ChatError("Llegaste al límite de " + self.name + ".", 429)
        return {"answer": "Draft by " + self.name, "usage": {"totalTokens": 50}, "model": self.name.lower() + "-model", "effort": "medium"}


class JobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.store = Store(root / "jobs.sqlite3")
        self.store.seed()
        (root / "empleo").mkdir()
        (root / "empleo" / "perfil.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        self.gpt = SearchingGpt()
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt})
        self.web = FakeWeb()
        self.moment = datetime(2026, 11, 9, 9, 30, tzinfo=timezone.utc)
        self.jobs = jobs.JobSearch(self.store, self.chat, root / "empleo", fetch=self.web, clock=lambda: self.moment)

    def keys(self):
        self.jobs.save_keys({"adzuna_app_id": "ID", "adzuna_app_key": "KEY", "reed_key": "REED"})

    def vacancies(self):
        return {item["title"]: item for item in self.jobs.state(include_discarded=True)["vacancies"]}

    def test_a_search_gathers_ranks_and_explains_every_source(self):
        self.keys()
        result = self.jobs.run("manual")
        names = {source["name"]: source for source in result["sources"]}
        self.assertEqual((names["Adzuna"]["count"], names["Adzuna"]["skipped"]), (1, 1))  # The shop job stays out.
        self.assertTrue(names["ChatGPT (gpt-6.1-sol, búsqueda web)"]["ok"])
        found = self.vacancies()
        technician = found["Automation Technician"]
        self.assertEqual(sorted(technician["sources"]), ["Adzuna", "Reed"])  # Same job on two boards counts once.
        self.assertEqual(technician["fits"][0], "Encaja con tus áreas: automatización, PLC/SCADA.")
        self.assertIn("15 h por semana, dentro de tu ideal (8–15).", technician["fits"])
        self.assertIn("Que tu permiso de trabajo cubra este puesto (horas y fechas).", technician["confirm"])
        senior = found["Senior CAD Engineer"]
        self.assertIn("Parece un puesto sénior.", senior["gaps"])
        self.assertTrue(any("fuera de Hull" in gap for gap in senior["gaps"]))
        self.assertIn("La fecha de cierre ya pasó.", senior["gaps"])
        intern = found["Controls Engineering Intern"]
        self.assertEqual(intern["link_text"], "El enlace abre.")
        self.assertIn("Usa PLC como en tus prácticas.", intern["fits"])
        self.assertIn("Fechas de inicio.", intern["confirm"])
        self.assertGreater(intern["score"], senior["score"])
        remote = found["Embedded Developer"]
        self.assertEqual(remote["link_status"], "no_permitido")
        self.assertIn("Remoto anunciado; falta confirmar trabajo íntegro desde Hull.", remote["confirm"])
        self.assertEqual(found["Robot Cell Technician"]["state"], "caducada")
        self.assertNotIn("Sin título", json.dumps(found))
        self.assertFalse(any("linkedin.com/jobs" in url for _, url, _, _ in self.web.requests))  # LinkedIn pages are never opened.
        prompt = self.gpt.searches[0]["prompt"]
        self.assertIn("Hull", prompt)
        self.assertNotIn("+44 PRIVADO", prompt)
        self.assertEqual((self.gpt.searches[0]["model"], self.gpt.searches[0]["effort"]), ("gpt-6.1-sol", "high"))
        report = self.jobs.state()["runs"][0]["report"]
        self.assertIn("vacantes nuevas", report["summary"])
        self.assertEqual(report["ai_summary"], "Tres opciones; la de Siemens es la más cercana.")
        self.assertLessEqual(len(report["top"]), 5)

    def test_without_keys_the_web_search_still_runs(self):
        result = self.jobs.run("manual")
        errors = {source["name"]: source.get("error") for source in result["sources"]}
        self.assertEqual((errors["Adzuna"], errors["Reed"]), ("Sin usar: su API cuesta £8 al mes.", "Falta tu clave."))
        self.assertEqual(len(self.gpt.searches), 1)

    def test_an_answer_without_web_searches_is_not_used(self):
        # 8 Nov 2026: ChatGPT answered that it had no web tool. Nothing it says without searching is used.
        self.gpt.web_searches = 0
        result = self.jobs.run("manual")
        source = result["sources"][-1]
        self.assertFalse(source["ok"])
        self.assertEqual(source["error"], "ChatGPT respondió sin usar la búsqueda web, así que su respuesta no se usó.")
        self.assertEqual(self.vacancies(), {})
        self.assertIsNone(self.jobs.state()["runs"][0]["report"]["ai_summary"])

    def test_a_source_that_fails_says_why(self):
        self.jobs.save_keys({"reed_key": "REED"})

        def offline(url, **kwargs):
            if "reed.co.uk" in url:
                raise urlerror.URLError("getaddrinfo failed")
            return self.web(url, **kwargs)
        self.jobs.fetch = offline
        reed = next(source for source in self.jobs.run("manual")["sources"] if source["name"] == "Reed")
        self.assertEqual(reed["error"], "No respondió: no hubo conexión (getaddrinfo failed).")

    def test_little_chatgpt_quota_skips_the_web_search(self):
        self.gpt.quota_info["limits"]["buckets"][0]["primary"]["remaining_percent"] = 5
        result = self.jobs.run("manual")
        self.assertEqual(self.gpt.searches, [])
        self.assertIn("5 %", result["sources"][-1]["error"])

    def test_a_second_search_tells_new_from_known(self):
        self.keys()
        self.jobs.run("manual")
        again = self.jobs.run("manual")
        self.assertEqual(again["new"], 0)
        self.assertIn("ya conocías", again["report"]["summary"])

    def test_keys_never_come_back_to_the_screen(self):
        state = self.jobs.save_keys({"reed_key": "SECRETO-REED"})
        self.assertEqual(state["keys"]["reed_key"], True)
        self.assertNotIn("SECRETO-REED", json.dumps(state))

    def test_sent_needs_evidence(self):
        self.keys()
        self.jobs.run("manual")
        vacancy = self.vacancies()["Automation Technician"]
        with self.assertRaises(jobs.JobError):
            self.jobs.update_vacancy(vacancy["id"], "enviada", "")
        self.jobs.update_vacancy(vacancy["id"], "enviada", "Enviada por Reed el 9 nov")
        updated = self.vacancies()["Automation Technician"]
        self.assertEqual((updated["state"], updated["notes"]), ("enviada", "Enviada por Reed el 9 nov"))

    def test_the_weekly_search_runs_on_monday_morning_and_catches_up(self):
        self.assertTrue(self.jobs.due()[0])
        self.assertEqual(self.jobs.due()[1], datetime(2026, 11, 9, 9, 0, tzinfo=timezone.utc))  # GMT in November.
        self.jobs.run("programada")
        self.assertFalse(self.jobs.due()[0])
        self.moment = datetime(2026, 11, 17, 15, 0, tzinfo=timezone.utc)  # DOBBY was closed on Monday.
        self.assertTrue(self.jobs.due()[0])

    def test_a_search_cut_short_by_closing_dobby_is_repeated(self):
        with self.store.connection() as db:
            db.execute("INSERT INTO job_runs(id, trigger, started_at, status) VALUES('cut', 'programada', '2026-11-09T09:05:00+00:00', 'running')")
        self.assertFalse(self.jobs.due()[0])  # While it runs, it counts.
        reopened = jobs.JobSearch(self.store, self.chat, Path(self.tmp.name) / "empleo", fetch=self.web, clock=lambda: self.moment)
        reopened.mark_interrupted()  # DOBBY was closed in the middle and opened again.
        self.assertEqual(reopened.state()["runs"][0]["status"], "interrumpida")
        self.assertTrue(reopened.due()[0])

    def test_a_failed_search_says_why_and_waits_for_next_week(self):
        def full(*args):
            raise RuntimeError("disco lleno")
        self.jobs._store_found = full
        self.jobs._run_safely("fallo", "programada")
        run = self.jobs.state()["runs"][0]
        self.assertEqual((run["status"], run["report"]["summary"]), ("failed", "La búsqueda falló: RuntimeError: disco lleno"))
        self.assertFalse(self.jobs.due()[0])  # Not retried every 5 minutes.

    def test_british_summer_time_moves_the_hour(self):
        self.assertEqual(jobs.weekly_slot(datetime(2026, 7, 8, 12, 0, tzinfo=timezone.utc)), datetime(2026, 7, 6, 8, 0, tzinfo=timezone.utc))
        self.assertEqual(jobs.weekly_slot(datetime(2026, 11, 9, 8, 59, tzinfo=timezone.utc)), datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc))

    def test_drafts_go_to_gemini_first_and_use_only_the_profile(self):
        gemini, writer = Writer("Gemini", fail=True), Writer("Claude")
        self.chat.providers.update({"Gemini": gemini, "Claude": writer})
        draft = self.jobs.draft("linkedin_post", project_id="plc")
        self.assertEqual(len(gemini.prompts), 1)
        self.assertEqual((draft["content"], draft["provider"]), ("Respuesta de prueba", "ChatGPT"))  # Gemini failed; Claude not needed.
        self.assertEqual(writer.prompts, [])
        self.assertIn("Integración PLC S7-1200 y xArm", draft["title"])
        self.assertNotIn("+44 PRIVADO", gemini.prompts[0])
        self.assertIn("evidence_policy", gemini.prompts[0])
        with self.assertRaises(jobs.JobError):
            self.jobs.draft("linkedin_post", project_id="no-existe")

    def test_linkedin_post_receives_carlos_bilingual_voice_with_separate_factual_evidence(self):
        writer = Writer("Gemini")
        self.chat.providers["Gemini"] = writer
        draft = self.jobs.draft("linkedin_post", project_id="plc")
        prompt = writer.prompts[0]
        instructions, evidence = prompt.split("\n\nevidence_policy:\n", 1)
        self.assertIn("English first", instructions)
        self.assertIn("COMPLETE Spanish version", instructions)
        self.assertIn("same facts, team attribution, uncertainty and tone", instructions)
        self.assertIn("Style reference ONLY, not factual evidence", instructions)
        self.assertIn("Hoy terminé la certificación", instructions)
        self.assertIn("Today I completed", instructions)
        self.assertIn("not a CV opening", instructions)
        self.assertIn("omit the personal claim", instructions)
        self.assertIn("[confirm: ...]", instructions)
        self.assertNotIn("Cisco Networking Academy", evidence)
        self.assertNotIn("Rockwell Automation", evidence)
        self.assertNotIn("+44 PRIVADO", prompt)
        self.assertEqual(draft["provider"], "Gemini")
        self.assertTrue(draft["title"].startswith("Post de LinkedIn · "))
        self.assertEqual(self.web.requests, [], "Redactar nunca publica ni abre LinkedIn")

    def test_selected_project_does_not_send_an_unrelated_project_to_the_post_writer(self):
        profile = json.loads((self.jobs.folder / "perfil.json").read_text(encoding="utf-8"))
        profile["projects"].append({"id": "otro", "title": "PROYECTO AJENO AL POST", "summary": "No mezclar logros"})
        (self.jobs.folder / "perfil.json").write_text(json.dumps(profile), encoding="utf-8")
        writer = Writer("Gemini")
        self.chat.providers["Gemini"] = writer
        self.jobs.draft("linkedin_post", project_id="plc")
        self.assertIn("Integración PLC S7-1200 y xArm", writer.prompts[0])
        self.assertNotIn("PROYECTO AJENO AL POST", writer.prompts[0])

    def test_other_professional_formats_keep_english_and_do_not_copy_the_linkedin_reference(self):
        writer = Writer("Gemini")
        self.chat.providers["Gemini"] = writer
        for kind in ("cover_letter", "cv_points", "linkedin_profile", "linkedin_projects"):
            with self.subTest(kind=kind):
                self.jobs.draft(kind)
                prompt = writer.prompts[-1]
                self.assertIn("English only", prompt)
                self.assertIn("evidence_policy", prompt)
                self.assertNotIn("COMPLETE post in Spanish", prompt)
                self.assertNotIn("Hoy terminé la certificación", prompt)

    def test_fallback_writers_receive_the_same_bilingual_instructions(self):
        gemini, gpt, claude = Writer("Gemini", fail=True), Writer("ChatGPT", fail=True), Writer("Claude")
        self.chat.providers.update({"Gemini": gemini, "ChatGPT": gpt, "Claude": claude})
        draft = self.jobs.draft("linkedin_post", project_id="plc")
        self.assertEqual(draft["provider"], "Claude")
        self.assertEqual(gemini.prompts, gpt.prompts)
        self.assertEqual(gemini.prompts, claude.prompts)
        self.assertIn("English first", claude.prompts[0])

    def test_linkedin_connects_with_state_and_publishes_only_when_confirmed(self):
        with self.assertRaises(jobs.JobError):
            self.jobs.linkedin_auth_url("http://localhost:8765/api/linkedin/callback")
        self.jobs.save_keys({"linkedin_client_id": "CID", "linkedin_client_secret": "CSECRET"})
        url = self.jobs.linkedin_auth_url("http://localhost:8765/api/linkedin/callback")
        query = dict(parse.parse_qsl(parse.urlsplit(url).query))
        self.assertEqual(query["scope"], "openid profile w_member_social")
        with self.assertRaises(jobs.JobError):
            self.jobs.linkedin_callback("code", "otro-estado", "http://localhost:8765/api/linkedin/callback")
        url = self.jobs.linkedin_auth_url("http://localhost:8765/api/linkedin/callback")
        state = dict(parse.parse_qsl(parse.urlsplit(url).query))["state"]
        connected = self.jobs.linkedin_callback("code", state, "http://localhost:8765/api/linkedin/callback")
        self.assertTrue(connected["connected"])
        public = self.jobs.state()
        self.assertTrue(public["linkedin"]["connected"])
        self.assertNotIn("TOKEN-PRIVADO", json.dumps(public))
        post = self.jobs.draft("linkedin_post", project_id="plc")
        with self.assertRaises(jobs.JobError):
            self.jobs.linkedin_publish(post["id"], "Texto", False)
        result = self.jobs.linkedin_publish(post["id"], "Texto revisado por {{owner}}", True)
        self.assertEqual(result["reference"], "urn:li:share:999")
        self.assertEqual(self.web.posted["author"], "urn:li:person:abc123")
        self.assertEqual(self.web.posted["specificContent"]["com.linkedin.ugc.ShareContent"]["shareCommentary"]["text"], "Texto revisado por {{owner}}")
        with self.assertRaises(jobs.JobError):
            self.jobs.linkedin_publish(post["id"], "Otra vez", True)
        profile = self.jobs.draft("linkedin_profile")
        with self.assertRaises(jobs.JobError):
            self.jobs.linkedin_publish(profile["id"], "No es un post", True)

    def test_linkedin_failures_say_what_happened_without_private_data(self):
        self.jobs.save_keys({"linkedin_client_id": "CID", "linkedin_client_secret": "CSECRET"})
        redirect = "http://localhost:8765/api/linkedin/callback"

        def connect(answer):
            state = dict(parse.parse_qsl(parse.urlsplit(self.jobs.linkedin_auth_url(redirect)).query))["state"]
            self.jobs.fetch = answer
            try:
                with self.assertRaises(jobs.JobError) as caught:
                    self.jobs.linkedin_callback("CODIGO-PRIVADO", state, redirect)
            finally:
                self.jobs.fetch = self.web
            return str(caught.exception)

        def offline(url, **_):
            raise urlerror.URLError(ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"))
        unreachable = connect(offline)
        self.assertIn("No se pudo terminar la conexión con LinkedIn: no hubo conexión", unreachable)
        self.assertIn("CERTIFICATE_VERIFY_FAILED", unreachable)
        refused = connect(lambda url, **_: (400, {}, json.dumps({"error": "invalid_request", "error_description":
                                                                 "Unable to retrieve access token: appid/redirect uri/code verifier does not match authorization code."}).encode()))
        self.assertIn("código 400", refused)
        self.assertIn("redirect uri", refused)
        incomplete = connect(lambda url, **_: (200, {}, b'{"expires_in": 60}'))
        self.assertIn("le faltó el dato access_token", incomplete)
        for message in (unreachable, refused, incomplete):
            self.assertNotIn("CSECRET", message)
            self.assertNotIn("CODIGO-PRIVADO", message)
        self.assertFalse(self.jobs.state()["linkedin"]["connected"])

    def test_publishing_is_not_retried_when_the_connection_fails(self):
        self.jobs.save_keys({"linkedin_client_id": "CID", "linkedin_client_secret": "CSECRET"})
        url = self.jobs.linkedin_auth_url("http://localhost:8765/api/linkedin/callback")
        self.jobs.linkedin_callback("code", dict(parse.parse_qsl(parse.urlsplit(url).query))["state"], "http://localhost:8765/api/linkedin/callback")
        post, calls = self.jobs.draft("linkedin_post", project_id="plc"), []

        def cut(url, **_):
            calls.append(url)
            raise TimeoutError("timed out")
        self.jobs.fetch = cut
        with self.assertRaises(jobs.JobError) as caught:
            self.jobs.linkedin_publish(post["id"], "Texto", True)
        self.assertEqual(str(caught.exception), "No se pudo confirmar con LinkedIn: no respondió a tiempo. Revisa tu perfil antes de volver a publicar.")
        self.assertEqual(len(calls), 1)

    def test_the_search_counts_in_the_weekly_figures(self):
        self.jobs.run("manual")
        rows = [row for row in self.chat.weekly_stats()["por_tarea"] if row["forma_de_trabajar"] == "Empleo"]
        self.assertEqual((rows[0]["ia"], rows[0]["modelo"], rows[0]["respondidos"]), ("ChatGPT", "gpt-6.1-sol", 1))

    def test_without_profile_it_says_where_to_put_it(self):
        empty = jobs.JobSearch(self.store, self.chat, Path(self.tmp.name) / "otro", fetch=self.web)
        self.assertFalse(empty.state()["profile"]["available"])
        self.assertIn("perfil.json", empty.state()["profile"]["message"])


class RuleTests(unittest.TestCase):
    criteria = jobs.criteria_of(PROFILE)

    def assess(self, **vacancy):
        return jobs.assess({"title": "Automation technician", **vacancy}, self.criteria, date(2026, 11, 9))

    def test_rules(self):
        self.assertTrue(any("tiempo completo" in gap for gap in self.assess(location="Hull", description="Full time role")["gaps"]))
        self.assertTrue(any("Pide 37.5 h" in gap for gap in self.assess(location="Hull", description="37.5 hours per week")["gaps"]))
        self.assertTrue(any("junto a Hull" in item for item in self.assess(location="Cottingham")["confirm"]))
        self.assertTrue(any("comisión" in gap for gap in self.assess(location="Hull", description="Commission only sales")["gaps"]))
        self.assertTrue(any("carné" in item for item in self.assess(location="Hull", description="Full UK licence needed")["confirm"]))
        self.assertTrue(any("título" in item for item in self.assess(location="Hull", description="Degree required")["confirm"]))

    def test_solihull_is_not_hull(self):
        self.assertTrue(any("fuera de Hull" in gap for gap in self.assess(location="Solihull")["gaps"]))
        self.assertNotEqual(jobs.dedup_key({"employer": "A", "title": "B", "location": "Solihull"}),
                            jobs.dedup_key({"employer": "A", "title": "B", "location": "Hull"}))

    def test_tracking_parameters_do_not_split_a_job(self):
        self.assertEqual(jobs.canonical_url("https://uk.indeed.com/viewjob?jk=abc&from=serp"), "https://uk.indeed.com/viewjob?jk=abc")
        self.assertEqual(jobs.canonical_url("https://www.example.com/jobs/1/?utm_source=x"), "https://example.com/jobs/1")


class CodexSearchTests(unittest.TestCase):
    def test_only_the_job_search_turns_web_search_on(self):
        class SearchRpc(FakeRpc):
            def call(self, method, params, timeout=None):
                result = super().call(method, params, timeout)
                if method == "turn/start":
                    self.events[:0] = [{"method": "item/started", "params": {"threadId": "test-thread", "turnId": "test-turn",
                                        "item": {"id": "s1", "type": "webSearch", "query": "automation jobs Hull"}}}]
                    self.events[1]["params"]["item"]["type"] = "agentMessage"
                return result
        rpc, seen = SearchRpc(), []
        client = CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: rpc)
        result = client.complete("Busca", [], web_search=True, on_progress=lambda text, thought=None: seen.append(text))
        thread = next(params for method, params in rpc.calls if method == "thread/start")
        self.assertEqual(thread["config"]["web_search"], "live")
        self.assertEqual(thread["baseInstructions"], SEARCH_INSTRUCTIONS)
        self.assertEqual(result["web_searches"], 1)
        self.assertIn("ChatGPT está buscando en la web (1): automation jobs Hull", seen)
        rpc = SearchRpc()
        client = CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: rpc)
        with self.assertRaises(ChatError):
            client.complete("Hola", [])  # The normal chat still refuses any tool.

    def test_the_search_stops_if_codex_keeps_web_search_off(self):
        class OffRpc(FakeRpc):
            def call(self, method, params, timeout=None):
                result = super().call(method, params, timeout)
                if method == "config/read":
                    result["config"]["web_search"] = "disabled"
                return result
        rpc = OffRpc()
        client = CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: rpc)
        with self.assertRaises(ChatError) as caught:
            client.complete("Busca", [], web_search=True)
        self.assertIn("no activó la búsqueda web (quedó en «disabled»)", str(caught.exception))
        self.assertNotIn("turn/start", [method for method, _ in rpc.calls])

    def test_the_search_process_starts_with_live_search(self):
        client = CodexClient(Path(__file__).parent / "unused-runtime")
        self.assertEqual(client.search_transport_factory().web_search, "live")
        self.assertEqual(client.transport_factory().web_search, "disabled")
        self.assertEqual(JsonRpcProcess("x").web_search, "disabled")


if __name__ == "__main__":
    unittest.main()
