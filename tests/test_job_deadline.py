"""Fecha límite que dice el propio anuncio (job_deadline.py), con datos ficticios y sin internet."""
from datetime import date, datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from test_chat import FakeProvider
from test_jobs import PROFILE, FakeWeb, SearchingGpt, REED
from workbench import job_deadline, jobs
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch, london

# The case found in the owner's Empleo on 26 Nov 2026: Reed kept 30 Nov, the advert said 1 Nov.
REED_SNIPPET = ("Hours: Monday to Friday, 8:00am-5:00pm Contract: Full-time, permanent Closing date: Sunday 1st November 2026 "
                "About us We are one of Hull's leading independent suppliers.")


class ReadingTheDeadline(unittest.TestCase):
    def test_the_date_after_the_deadline_words_in_english_and_spanish(self):
        posted = date(2026, 10, 19)
        cases = {
            REED_SNIPPET: date(2026, 11, 1),
            "Closing Date: 01/12/2026": date(2026, 12, 1),
            "Closing date: 12/12/26. Apply soon.": date(2026, 12, 12),
            "Applications close at midnight on 30th November.": date(2026, 11, 30),
            "Closes: November 28, 2026": date(2026, 11, 28),
            "Closing date 2026-11-20": date(2026, 11, 20),
            "Fecha límite: 20 de noviembre de 2026": date(2026, 11, 20),
            "La convocatoria cierra el 3 de diciembre.": date(2026, 12, 3),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(job_deadline.from_text(text, posted), expected)

    def test_with_several_deadlines_the_latest_counts(self):
        self.assertEqual(job_deadline.from_text("Apply by 1 Nov 2026 for early interviews. Closing date: 30 Nov 2026."), date(2026, 11, 30))

    def test_other_dates_and_phrases_are_not_deadlines(self):
        for text in ("the ability to manage your workload to changing deadlines are fundamental. Start date: 1st December 2026",
                     "Closing date: ongoing. Start date 1 December 2026", "Closing date: TBC | Start: 1 Dec 2026",
                     "Apply by clicking the button below.", "36,795 + 39 Days Holiday + Christmas Closure + Pension",
                     "Closing date: interviews on 2 Dec 2026", "Working closely with the team since 1 March 2026."):
            with self.subTest(text=text):
                self.assertIsNone(job_deadline.from_text(text, date(2026, 10, 1)))

    def test_without_a_year_it_needs_the_publication_day_and_never_goes_backwards(self):
        self.assertIsNone(job_deadline.from_text("Closing date: 1st November"))
        self.assertEqual(job_deadline.from_text("Closing date: 1st November", date(2026, 10, 19)), date(2026, 11, 1))
        # Seen first on 20 November and no publication day: the next 1 November, so it is not removed by a guess.
        vacancy = {"description": "Closing date: 1st November", "first_seen": "2026-11-20T09:00:00+00:00"}
        self.assertEqual(job_deadline.effective(vacancy), (date(2027, 11, 1), "anuncio"))

    def test_invalid_dates_are_not_guessed(self):
        for value in ("2026-02-30", "por confirmar", "", None, "31/11/2026"):
            with self.subTest(value=value):
                self.assertIsNone(job_deadline.parse_date(value))
        self.assertEqual(job_deadline.iso("30 Nov 2026"), "2026-11-30")

    def test_the_earliest_of_source_and_advert(self):
        both = {"closing": "2026-11-30", "description": REED_SNIPPET, "posted": "2026-10-19"}
        self.assertEqual(job_deadline.effective(both), (date(2026, 11, 1), "anuncio"))
        later = {"closing": "2026-11-30", "description": "Closing date: 15 December 2026"}
        self.assertEqual(job_deadline.effective(later), (date(2026, 11, 30), "fuente"))
        self.assertEqual(job_deadline.effective({"closing": None, "description": "PLC work."}), (None, None))

    def test_an_advert_that_says_it_closed(self):
        for text in ("This job has expired.", "Applications are now closed.", "The role has now closed", "Esta oferta ya está cerrada"):
            with self.subTest(text=text):
                self.assertTrue(job_deadline.says_closed(text))
        for text in ("If you have not heard from us within 14 days, please assume the position has been filled.",
                     "Experience with control applications, closed-loop systems and PLCs.", "We may close early.", None):
            with self.subTest(text=text):
                self.assertFalse(job_deadline.says_closed(text))


class ArchivingWhatTheAdvertSays(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="job-deadline-", dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.store = Store(root / "test.sqlite3"); self.store.seed()
        folder = root / "empleo"; folder.mkdir(); (folder / "perfil.json").write_text(json.dumps(PROFILE), encoding="utf8")
        self.moment = datetime(2026, 11, 26, 9, 30, tzinfo=timezone.utc)
        self.provider = FakeProvider(); chat = ChatService(self.store, providers={"ChatGPT": self.provider})
        def no_network(*args, **kwargs): raise AssertionError("Expiry must stay local")
        self.jobs = JobSearch(self.store, chat, folder, fetch=no_network, clock=lambda: self.moment)

    def add(self, name, closing, description, state="nueva", posted="2026-10-19", link=None):
        item = {"title": name, "url": "https://example.org/jobs/" + name, "source": "Prueba local", "closing": closing, "posted": posted,
                "employer": "Empresa ficticia", "location": "Hull", "description": description}
        if link:
            item["link_status"] = link
        identifier = self.jobs._store_found("fixture", [item], self.jobs.criteria(), london(self.moment).date())[0][0]
        if state != "nueva":
            self.jobs.update_vacancy(identifier, state, "Evidencia ficticia de la prueba")
        return identifier

    def raw(self, identifier):
        with self.store.connection() as db:
            row = dict(db.execute("SELECT * FROM job_vacancies WHERE id=?", (identifier,)).fetchone())
        row["history"] = json.loads(row["history"])
        return row

    def test_a_deadline_in_the_advert_archives_it_even_if_the_board_says_later(self):
        identifier = self.add("procurement", "2026-11-30", REED_SNIPPET, "interesa")
        state = self.jobs.state()
        self.assertEqual(state["vacancies"], [])
        row = self.raw(identifier)
        self.assertEqual((row["state"], row["closing"]), ("caducada", "2026-11-01"))
        event = row["history"][-1]
        self.assertEqual((event["reason"], event["previous_state"], event["automatic"]), ("ad_deadline_passed", "interesa", True))
        self.assertIn("2026-11-01", event["note"]); self.assertIn("la fuente decía 2026-11-30", event["note"])
        self.assertEqual(row["notes"], "Evidencia ficticia de la prueba")
        self.assertEqual(self.provider.calls, [])

    def test_a_future_deadline_in_the_advert_shows_on_the_card(self):
        identifier = self.add("soon", "2026-12-20", "Part time PLC technician, 15 hours per week. Closing date: 5th December 2026.")
        card = self.jobs.state()["vacancies"][0]
        self.assertEqual((card["id"], card["state"], card["closing"], card["closing_from_ad"]), (identifier, "nueva", "2026-12-05", True))
        plain = self.add("plain", "2026-12-20", "Part time PLC technician, 15 hours per week.")
        self.assertFalse(next(item for item in self.jobs.state()["vacancies"] if item["id"] == plain)["closing_from_ad"])

    def test_the_closing_day_itself_stays(self):
        self.add("today", None, "Part time PLC technician. Closing date: 26 November 2026")
        self.assertEqual(len(self.jobs.state()["vacancies"]), 1)
        self.moment = datetime(2026, 11, 27, tzinfo=timezone.utc)
        self.assertEqual(self.jobs.state()["vacancies"], [])

    def test_an_advert_that_says_it_closed_or_a_closed_link(self):
        closed = self.add("closed", None, "This vacancy has now closed. Thank you for your interest.")
        link = self.add("gone", None, "Part time PLC technician.", "preparada", link="no_existe")
        self.assertEqual(self.jobs.state()["vacancies"], [])
        self.assertEqual(self.raw(closed)["history"][-1]["reason"], "ad_says_closed")
        self.assertEqual(self.raw(link)["history"][-1]["reason"], "link_closed")
        self.assertEqual(self.raw(link)["history"][-1]["previous_state"], "preparada")

    def test_sent_ones_and_ones_carlos_brought_back_stay(self):
        sent = self.add("sent", "2026-11-30", REED_SNIPPET, "enviada")
        back = self.add("back", "2026-11-30", REED_SNIPPET)
        self.jobs.state()
        self.jobs.update_vacancy(back, "interesa", "Me dijeron que siguen recibiendo candidaturas")
        state = self.jobs.state(); self.jobs.state()
        self.assertEqual({item["id"] for item in state["vacancies"]}, {sent, back})
        self.assertEqual(self.raw(sent)["state"], "enviada")
        self.assertEqual([event["state"] for event in self.raw(back)["history"]], ["caducada", "interesa"])


class SearchingWithTheAdvertsDate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="job-deadline-run-", dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.store = Store(root / "jobs.sqlite3"); self.store.seed()
        (root / "empleo").mkdir(); (root / "empleo" / "perfil.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        self.gpt = SearchingGpt(); self.web = FakeWeb()
        self.moment = datetime(2026, 11, 26, 9, 30, tzinfo=timezone.utc)
        self.jobs = jobs.JobSearch(self.store, ChatService(self.store, providers={"ChatGPT": self.gpt}), root / "empleo",
                                   fetch=self.web, clock=lambda: self.moment)
        self.jobs.save_keys({"reed_key": "REED"})
        self.original = json.loads(json.dumps(REED))
        self.addCleanup(lambda: REED.update(self.original))

    def test_a_reed_offer_whose_advert_closed_is_not_featured_and_goes_to_discarded(self):
        REED["results"] = [{"jobId": 601, "jobTitle": "Automation Technician", "employerName": "Hull Robotics", "locationName": "Hull",
                            "jobDescription": "Part time PLC work, 15 hours per week. Closing date: Sunday 1st November 2026.",
                            "jobUrl": "https://www.reed.co.uk/jobs/automation-technician/601", "date": "19/10/2026", "expirationDate": "30/11/2026"}]
        self.jobs.run("manual")
        state = self.jobs.state()
        self.assertNotIn("Automation Technician", [item["title"] for item in state["vacancies"]])
        self.assertNotIn("Automation Technician", json.dumps(self.gpt.searches[0]["prompt"]))  # Not offered to ChatGPT as a candidate.
        archived = [item for item in self.jobs.state(include_discarded=True)["vacancies"] if item["title"] == "Automation Technician"][0]
        self.assertEqual((archived["state"], archived["closing"]), ("caducada", "2026-11-01"))
        self.assertIn("La fecha de cierre ya pasó.", archived["gaps"])

    def test_chatgpt_dates_in_words_are_read_before_cutting_them(self):
        found, _ = jobs.parse_search_answer('```json\n{"vacantes": [{"titulo": "Controls Intern", "url": "https://careers.example.com/1", '
                                            '"publicada": "19 October 2026", "cierre": "30 Nov 2026"}]}\n```')
        self.assertEqual((found[0]["posted"], found[0]["closing"]), ("2026-10-19", "2026-11-30"))


if __name__ == "__main__":
    unittest.main()
