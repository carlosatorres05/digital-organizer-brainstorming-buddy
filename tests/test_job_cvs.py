"""Tus CV y «CV para esta plaza» (0.1.88): proveedores simulados, sin Chrome ni Edge, ninguna cuenta real."""
import base64
import json
import unittest

import test_jobs as fixtures
from test_job_insights import InsightProvider, vacancy
from workbench import job_cvs

CV = {"enfoque": "Programación y automatización de software", "titular": "Automation Developer Intern",
      "resumen": "MSc Artificial Intelligence student (in progress) with hands-on robotics and Python automation projects.",
      "formacion": [{"titulo": "MSc Artificial Intelligence and Data Science (in progress)", "lugar": "University of Hull", "fechas": "2026–2027"}],
      "experiencia": [{"titulo": "DOBBY — personal AI workbench", "lugar": "Personal project", "fechas": "2026",
                       "puntos": ["Defined requirements and tests for a Python app that routes tasks between AI providers.",
                                  "Built 40 integrations [confirm: number of integrations]"]},
                      {"titulo": "Horizon / CityHack2026", "lugar": "Team hackathon", "puntos": ["Built the React/TypeScript interface."]}],
      "habilidades": [{"area": "Programming", "items": "Python, TypeScript, Git"}, {"area": "", "items": "nada"}],
      "otros": [{"titulo": "Languages", "texto": "Spanish (native), English (B2)"}],
      "por_que": "Prioricé DOBBY y CityHack porque la vacante pide Python y pruebas.",
      "confirmar": ["Fechas del máster"]}


def fake_pdf(pages=1):
    return b"%PDF-1.4\n" + b"".join(b"1 0 obj << /Type /Page >> endobj\n" for _ in range(pages)) + b"<< /Type /Pages >>\n%%EOF"


class Printer:
    """Stands in for Chrome/Edge: writes a PDF with the pages asked (the first answer for the normal layout)."""
    def __init__(self, pages=(1,), works=True):
        self.pages, self.works, self.calls = list(pages), works, []

    def __call__(self, html_path, pdf_path):
        self.calls.append(html_path.read_text(encoding="utf-8"))
        if not self.works:
            return False
        pdf_path.write_bytes(fake_pdf(self.pages.pop(0) if self.pages else 1))
        return True


class Writer(InsightProvider):
    """Answers the comparison (light) and the CV (writing) with what each test sets."""
    def __init__(self):
        super().__init__()
        self.pick, self.cv = json.dumps({"usar": None, "por_que": "Ninguno habla de Python."}), json.dumps(CV)

    def complete(self, prompt, history, model, effort, **kwargs):
        self.response = self.pick if "revisa si alguno de los que ya tiene" in prompt else self.cv
        return super().complete(prompt, history, model, effort, **kwargs)


class JobCVTests(unittest.TestCase):
    setUp = fixtures.JobTests.setUp

    def use(self, printer=None):
        self.writer = Writer()
        self.chat.providers = {"ChatGPT": self.writer}
        self.printer = printer or Printer()
        self.jobs.cvs.printer = self.printer
        with self.store.connection() as db:
            vacancy(db, "v1", title="Automation Developer Intern", employer="Acme Metals Vision Ltd",
                    description="Build Python tools and APIs, write tests. 20 hours per week.")
        return self.writer

    def upload(self, name="CV manufactura.pdf", text="Manufacturing CV. PLC, Lean, Six Sigma.", focus="Manufactura", raw=None):
        raw = raw if raw is not None else fake_pdf()
        return self.jobs.cvs.add({"name": name, "data_base64": base64.b64encode(raw).decode(), "text": text, "focus": focus, "language": "en"})

    def test_a_new_cv_is_written_printed_and_kept_in_the_list(self):
        writer = self.use()
        result = self.jobs.cvs.for_vacancy({"vacancy_id": "v1"})
        self.assertEqual(result["action"], "made")
        self.assertEqual(len(writer.calls), 1)  # No CVs yet: nothing to compare, one writing consult.
        prompt = writer.calls[0]["prompt"]
        self.assertIn("Acme Metals Vision", prompt); self.assertIn("evidence_policy", prompt)
        self.assertNotIn("+44 PRIVADO", prompt)  # Contact details never go to the AI…
        page = self.printer.calls[0]
        self.assertIn("+44 PRIVADO", page)  # …DOBBY puts them on the CV.
        self.assertIn("Ana Prueba", page); self.assertIn("Automation Developer Intern", page)
        self.assertNotIn("confirm", page.lower().replace("confirmar", ""))  # A [confirm] line never reaches the CV.
        self.assertIn("Built 40 integrations", " ".join(result["confirm"]))
        self.assertEqual(result["pages"], 1); self.assertTrue(result["printed"])
        cv = result["cv"]
        self.assertEqual((cv["focus"], cv["source"], cv["vacancy_id"], cv["used"]), (CV["enfoque"], "dobby", "v1", ["v1"]))
        listed = self.jobs.state()["cvs"]["items"]
        self.assertEqual([item["id"] for item in listed], [cv["id"]])
        path, name, mime = self.jobs.cvs.file(cv["id"])
        self.assertEqual((name, mime), ("CV Ana Prueba - Automation Developer Intern.pdf", "application/pdf"))
        self.assertTrue(path.read_bytes().startswith(b"%PDF-"))
        self.assertEqual(self.jobs.cvs.file(cv["id"], "html")[1], "CV Ana Prueba - Automation Developer Intern.html")
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT state FROM job_vacancies WHERE id='v1'").fetchone()[0], "preparada")

    def test_a_cv_that_already_fits_is_given_instead_of_a_new_one(self):
        writer = self.use()
        mine = self.upload(name="CV software.pdf", text="Python developer CV: APIs, tests, Git.", focus="Programación")["cv"]
        self.upload()
        writer.pick = json.dumps({"usar": mine["id"], "por_que": "Ya destaca Python, APIs y pruebas.", "ajustes": ["Pon CityHack arriba", 3]})
        result = self.jobs.cvs.for_vacancy({"vacancy_id": "v1"})
        self.assertEqual(result["action"], "reused"); self.assertEqual(result["cv"]["id"], mine["id"])
        self.assertEqual(result["tips"], ["Pon CityHack arriba"]); self.assertEqual(result["checked"], 2)
        self.assertEqual(len(writer.calls), 1); self.assertEqual(self.printer.calls, [])  # Only the short comparison.
        self.assertIn("Python developer CV", writer.calls[0]["prompt"]); self.assertIn("Manufacturing CV", writer.calls[0]["prompt"])
        self.assertEqual(result["cv"]["used"], ["v1"])

    def test_when_none_fits_it_says_why_and_writes_a_new_one(self):
        writer = self.use()
        self.upload()
        result = self.jobs.cvs.for_vacancy({"vacancy_id": "v1"})
        self.assertEqual(result["action"], "made"); self.assertEqual(result["why_new"], "Ninguno habla de Python.")
        self.assertEqual(result["checked"], 1); self.assertEqual(len(writer.calls), 2)

    def test_a_cv_made_for_this_plaza_is_given_again_without_asking(self):
        writer = self.use()
        first = self.jobs.cvs.for_vacancy({"vacancy_id": "v1"})["cv"]
        again = self.jobs.cvs.for_vacancy({"vacancy_id": "v1"})
        self.assertEqual((again["action"], again["cv"]["id"]), ("reused", first["id"]))
        self.assertEqual(len(writer.calls), 1)
        fresh = self.jobs.cvs.for_vacancy({"vacancy_id": "v1", "new": True})  # «Hacer uno nuevo» skips the check.
        self.assertEqual(fresh["action"], "made"); self.assertNotEqual(fresh["cv"]["id"], first["id"])

    def test_if_the_check_fails_no_new_cv_is_made(self):
        writer = self.use()
        self.upload()
        writer.pick = "no es json"
        with self.assertRaisesRegex(ValueError, "No pude revisar tus CV"):
            self.jobs.cvs.for_vacancy({"vacancy_id": "v1"})
        self.assertEqual(len(writer.calls), 1); self.assertEqual(self.printer.calls, [])
        self.assertEqual(len(self.jobs.cvs.state()["items"]), 1)

    def test_a_second_page_tries_the_compact_layout(self):
        self.use(Printer(pages=(2, 1)))
        result = self.jobs.cvs.for_vacancy({"vacancy_id": "v1"})
        self.assertEqual(result["pages"], 1); self.assertEqual(len(self.printer.calls), 2)
        self.assertIn('<body class="compact">', self.printer.calls[1])

    def test_without_chrome_or_edge_the_cv_stays_as_html(self):
        self.use(Printer(works=False))
        result = self.jobs.cvs.for_vacancy({"vacancy_id": "v1"})
        self.assertFalse(result["printed"]); self.assertFalse(result["cv"]["pdf"]); self.assertTrue(result["cv"]["html"])
        with self.assertRaisesRegex(ValueError, "no tiene PDF"):
            self.jobs.cvs.file(result["cv"]["id"])

    def test_an_incomplete_cv_is_not_saved_and_not_retried(self):
        writer = self.use()
        writer.cv = json.dumps({"enfoque": "Algo", "resumen": ""})
        with self.assertRaisesRegex(ValueError, "Ninguna IA pudo escribir el CV"):
            self.jobs.cvs.for_vacancy({"vacancy_id": "v1", "provider": "ChatGPT"})
        self.assertEqual(len(writer.calls), 1); self.assertEqual(self.jobs.cvs.state()["items"], [])

    def test_the_list_takes_pdfs_changes_their_focus_and_keeps_files_when_removed(self):
        self.use()
        added = self.upload(text="")
        self.assertFalse(added["readable"]); self.assertEqual(added["cv"]["pages"], 1)
        self.assertEqual(added["cv"]["title"], "CV manufactura")
        with self.assertRaisesRegex(ValueError, "en PDF"):
            self.upload(raw=b"PK\x03\x04 docx")
        with self.assertRaisesRegex(ValueError, "dirigido"):
            self.upload(focus=" ")
        changed = self.jobs.cvs.update({"id": added["cv"]["id"], "focus": "Manufactura y procesos", "language": "es"})["cv"]
        self.assertEqual((changed["focus"], changed["language"]), ("Manufactura y procesos", "es"))
        state = self.jobs.cvs.remove(added["cv"]["id"])
        self.assertEqual(state["items"], []); self.assertEqual(len(state["removed"]), 1)
        self.assertTrue(self.jobs.cvs.file(added["cv"]["id"])[0].is_file())  # The file stays.
        self.assertEqual(self.jobs.cvs.file(added["cv"]["id"])[1], "CV manufactura.pdf")
        self.assertEqual(len(self.jobs.cvs.remove(added["cv"]["id"], False)["items"]), 1)

    def test_unreadable_cvs_are_not_compared(self):
        writer = self.use()
        self.upload(text="")
        result = self.jobs.cvs.for_vacancy({"vacancy_id": "v1"})
        self.assertEqual(result["action"], "made"); self.assertEqual(len(writer.calls), 1)

    def test_helpers(self):
        self.assertEqual(job_cvs.pdf_pages(fake_pdf(3)), 3)
        self.assertEqual(job_cvs.safe_name("CV: Ana/Ruiz — Intern (UK)?"), "CV Ana Ruiz Intern UK")
        person = job_cvs.contact({"person": {"full_name": "Ana Prueba", "contacts": {"uk_phone": {"value": "+44 1"}, "hull_email": {"value": "c@example.ac.uk"}},
                                             "links": {"linkedin": {"url": "https://www.linkedin.com/in/carlos/"}},
                                             "current_search_location": {"city": "Hull", "country": "Reino Unido"}}})
        self.assertEqual((person["phone"], person["email"], person["place"]), ("+44 1", "c@example.ac.uk", "Hull, Reino Unido"))
        page = job_cvs.render_html(job_cvs.read_cv(CV), person, "en")
        self.assertIn('href="mailto:c@example.ac.uk"', page); self.assertIn("linkedin.com/in/carlos<", page)
        self.assertIn("<h2>Projects and experience</h2>", page)
        self.assertIn("<h2>Proyectos y experiencia</h2>", job_cvs.render_html(job_cvs.read_cv(CV), person, "es"))


if __name__ == "__main__":
    unittest.main()
