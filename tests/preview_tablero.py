"""Vista de prueba con datos inventados: Empleo, Racha y tareas llenos, para revisar cómo se ven (0.1.102).

Ejecutar: ``python tests/preview_tablero.py`` y abrir http://127.0.0.1:8770/
Base temporal y sin internet: no toca ``data/`` y ninguna IA responde.
"""
from __future__ import annotations

import json
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))
sys.path.insert(0, str(REPOSITORY / "tests"))

import app  # noqa: E402
from workbench import identity  # noqa: E402
from workbench.connections import Connections  # noqa: E402

PORT = 8770
JOBS = [
    ("Graduate Mechatronics Engineer", "Acme Robotics", "Leeds", "enviada", 92, 12),
    ("Junior Controls Engineer", "Northern Automation", "York", "enviada", 85, 20),
    ("Product Design Intern", "Blue Kite", "Remote", "seguimiento", 88, 18),
    ("Part-time Lab Assistant", "City University", "Leeds", "preparada", 80, 5),
    ("Embedded Software Trainee", "Volt Systems", "Sheffield", "interesa", 78, 3),
    ("Manufacturing Engineer", "Steelworks Ltd", "Hull", "interesa", 74, 9),
    ("Robotics Summer Placement", "Orbit Labs", "Manchester", "nueva", 81, 2),
    ("CAD Technician", "Draft & Co", "Leeds", "nueva", 66, 14),
    ("Quality Inspector", "Precision Parts", "Bradford", "nueva", 58, 7),
    ("Electrical Apprentice", "GridCo", "Leeds", "descartada", 40, 0),
    ("Research Assistant", "Innovation Hub", "Durham", "nueva", 72, 25),
    ("Maintenance Technician", "FoodPack", "Wakefield", "caducada", 50, -3),
]


def seed(server):
    store, jobs = server.chat.store, server.workbench_jobs
    now = datetime.now(timezone.utc)
    with store.connection() as db:
        for title, employer, place, state, score, closes in JOBS:
            stamp = (now - timedelta(days=abs(hash(title)) % 20)).isoformat(timespec="seconds")
            db.execute("""INSERT INTO job_vacancies(id,dedup_key,url,title,employer,location,mode,hours,contract,salary,closing,description,
                          sources,state,score,fits,gaps,confirm,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (str(uuid.uuid4()), title + employer, "https://example.com/" + str(abs(hash(title))), title, employer, place, "Presencial",
                        "Medio tiempo", "Temporal", "£12/h", (date.today() + timedelta(days=closes)).isoformat(), "Vacante de ejemplo.",
                        json.dumps(["Ejemplo"]), state, score, json.dumps(["Encaja con tus estudios"]), json.dumps(["Pide experiencia"]),
                        json.dumps([]), stamp, stamp))
    game = jobs.game
    real = game.clock
    for weeks_ago, count in ((5, 1), (4, 2), (3, 0), (2, 2), (1, 1), (0, 2)):
        for index in range(count):
            moment = now - timedelta(weeks=weeks_ago, days=index)
            game.clock = lambda moment=moment: moment
            game.on_state({"id": str(uuid.uuid4()), "title": "CV de ejemplo", "employer": "Empresa"}, "preparada", "enviada")
    game.clock = real
    for name, every in (("Buscar 3 vacantes", "dia"), ("Practicar entrevista", "semana"), ("Actualizar LinkedIn", "semana")):
        game.save_task({"name": name, "every": every, "coins": 20})
    if "--sin-perfil" not in sys.argv:
        profile = {"prepared_at": "2026-12-01", "person": {"full_name": "Ana Prueba"}, "professional_summary": "Estudiante de Mecatrónica con prácticas en automatización.",
                   "education": [{"institution": "Universidad de Ejemplo", "program": "Ingeniería Mecatrónica", "status": "in_progress"}],
                   "languages": [{"language": "Español", "level": "Nativo"}, {"language": "Inglés", "cefr": "B2", "reported_scores": {"ielts": 6.5}, "score_dates": None,
                                 "score_caveat": "Confirmar la fecha del examen."}, {"language": "Alemán", "cefr": "A1"}],
                   "certificates_and_courses": [{"title": "Lean Six Sigma Yellow Belt", "issuer": "Escuela de Ejemplo", "completion_date": "2026-05-10",
                                                 "evidence_status": "certificate_image_inspected"},
                                                {"title": "SOLIDWORKS certification", "evidence_status": "goal_only"}],
                   "skills": [{"area": "Automatización", "items": ["PLC", "TIA Portal", "SCADA"], "evidence": "Prácticas"}, {"area": "Diseño", "items": ["SOLIDWORKS", "Fusion 360"], "evidence": "Proyectos"}],
                   "projects": [{"id": "brazo", "title": "Brazo robótico de 4 ejes", "type": "hackathon", "technologies": ["Arduino", "Fusion 360"]},
                                {"id": "linea", "title": "Línea de clasificación con visión", "type": "academic", "technologies": ["Python", "OpenCV", "PLC"]}],
                   "missing_information": ["Horario de clases", "Fecha de titulación"]}
        (Path(store.path).parent / "empleo").mkdir(exist_ok=True)
        (Path(store.path).parent / "empleo" / "perfil.json").write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
        # 0.1.104: a CV made by DOBBY, to see «Elegir viñetas» (no printer here: it stays as HTML).
        from workbench import job_cvs
        cv = job_cvs.read_cv({"enfoque": "Automatización", "titular": "Mechatronics student", "resumen": "Estudiante de Mecatrónica con prácticas.",
                              "formacion": [{"titulo": "Ingeniería Mecatrónica (en curso)", "lugar": "Universidad de Ejemplo", "fechas": "2022–2027"}],
                              "experiencia": [{"titulo": "Brazo robótico de 4 ejes", "lugar": "Hackathon", "fechas": "2025", "usar": True,
                                               "puntos": [{"texto": "Diseñé las piezas en Fusion 360 y las imprimí en 3D.", "usar": True},
                                                          {"texto": "Programé el control de los servos con Arduino.", "usar": True},
                                                          {"texto": "Presenté el prototipo ante 5 jueces.", "usar": False}]},
                                              {"titulo": "Línea de clasificación con visión", "lugar": "Proyecto de la carrera", "fechas": "2024", "usar": True,
                                               "puntos": [{"texto": "Entrené un clasificador de piezas con OpenCV.", "usar": True}]},
                                              {"titulo": "Prácticas en automatización", "lugar": "Empresa de ejemplo", "usar": False,
                                               "puntos": [{"texto": "Documenté programas de PLC en TIA Portal.", "usar": False}]}],
                              "por_que": "Prioricé los proyectos con PLC y visión."})
        with store.connection() as db:
            db.execute("""INSERT INTO job_cvs(id,title,focus,language,source,pdf,html,pages,text,content,provider,created_at)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", ("cv-ejemplo", "Controls Engineer · Ejemplo", cv["focus"], "es", "dobby", 0, 1, None,
                                                                job_cvs.cv_text(cv), json.dumps(cv, ensure_ascii=False), "Gemini", now.isoformat()))


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        server = app.make_server(PORT, Path(folder) / "workbench.sqlite3")
        server.workbench_connections = Connections(server.chat.store, server.chat, Path(folder) / ".env")
        identity.save(server.chat.store, {"owner": "Ana"}, finish=True)
        seed(server)
        print(f"Tablero de prueba: http://127.0.0.1:{PORT}/  (Ctrl+C para salir)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
