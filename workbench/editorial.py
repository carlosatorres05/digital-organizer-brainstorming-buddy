"""Contexto profesional explícito y consejos locales; ninguna función llama a una IA."""
from datetime import date, timedelta
import json
import re
import uuid


def exact_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def event_date(project):
    return next((value for key in ("event_date", "end_date", "completed_on", "date")
                 if (value := exact_date(project.get(key)))), None)


def recency(event, publication):
    event = exact_date(event) if isinstance(event, str) else event
    if event is None or not 0 <= (publication - event).days <= 14:
        return {"event_date": event.isoformat() if event else None, "cue": None,
                "rule": "Use neutral wording; do not emphasize age or say years ago. Unknown dates never imply recent participation."}
    monday = publication - timedelta(days=publication.weekday())
    weekend = monday - timedelta(days=2) <= event <= monday - timedelta(days=1)
    return {"event_date": event.isoformat(), "cue": "Last weekend / El fin de semana pasado" if weekend else "Recently / Recientemente",
            "rule": "Optional, only if it describes this verified experience. Do not invent completion, dates or achievements."}


def timeline_issues(text, event, publication):
    """Solo bloquea contradicciones comprobables; las fechas desconocidas son un consejo."""
    event = exact_date(event)
    issues = []
    weekend = re.search(r"\b(?:last|this past) weekend\b|\bel (?:(?:pasado|anterior) fin de semana|fin de semana (?:pasado|anterior))\b", text, re.I)
    recent = re.search(r"\brecently\b|\brecientemente\b", text, re.I)
    verbs = r"(?:completed|finished|participated|terminé|participé|concluí)"
    today = re.search(r"\b(?:today|hoy)[,\s]+(?:(?:I|we|yo|nosotros)\s+)?(?:(?:finally|por fin)\s+)?" + verbs + r"\b", text, re.I)
    after = re.search(r"\b" + verbs + r"\b([^\n.!?;]{0,60})\b(?:today|hoy)\b", text, re.I)
    if after and not re.search(r"\b(?:and|but|now|y|pero|ahora)\b", after[1], re.I):
        today = after
    if weekend:
        monday = publication - timedelta(days=publication.weekday())
        valid = event is not None and monday - timedelta(days=2) <= event <= monday - timedelta(days=1)
        if not valid:
            issues.append({"blocking": event is not None, "message": "La referencia al fin de semana pasado no coincide con la fecha verificada o falta la fecha. Usa una frase neutral o revisa el evento."})
    if recent and event and not 0 <= (publication - event).days <= 14:
        issues.append({"blocking": True, "message": "Para esa publicación el evento queda fuera de las dos semanas recientes. Quita «recientemente / recently» y usa una frase neutral."})
    if today and event and event != publication:
        issues.append({"blocking": True, "message": "El texto sitúa la participación o finalización hoy, pero la fecha verificada es otra. Revisa esa frase."})
    return issues


def photo_advice(text, count=0):
    if count:
        return {"recommended": True, "message": f"Ya añadiste {count} foto(s). Elige las que mejor muestren el resultado real.", "source": "Regla local · sin consultas IA"}
    if re.search(r"prototip|prototype|tractor|robot|hardware|\bplc\b|circuit|electromech|mecatr", text, re.I):
        message = "Recomiendo una foto real del prototipo o una captura técnica que muestre el resultado. El texto puede publicarse solo si no tienes una imagen útil."
        recommended = True
    elif re.search(r"aplicación|software|interfaz|dashboard|\bapp\b|programa|website", text, re.I):
        message, recommended = "Una captura del resultado o de la interfaz puede aportar más que una imagen decorativa.", True
    else:
        message, recommended = "El texto puede funcionar solo. Añade una foto únicamente si ayuda a entender esta experiencia.", False
    return {"recommended": recommended, "message": message, "source": "Regla local · sin consultas IA"}


class Editorial:
    def __init__(self, jobs, local_time):
        self.jobs, self.store, self.local_time = jobs, jobs.store, local_time
        with self.store.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS job_portfolio_projects (id TEXT PRIMARY KEY,title TEXT NOT NULL,summary TEXT NOT NULL,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS job_project_context (project_id TEXT PRIMARY KEY,event_date TEXT,previous_id TEXT,learning TEXT,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS job_draft_editorial (draft_id TEXT PRIMARY KEY REFERENCES job_drafts(id),event_date TEXT,context TEXT NOT NULL);
            """)

    def merge(self, profile):
        if not profile:
            return profile
        with self.store.connection() as db:
            extra = [dict(row) for row in db.execute("SELECT id,title,summary FROM job_portfolio_projects ORDER BY created_at")]
        return {**profile, "projects": [*(profile.get("projects") or []), *extra]}

    def contexts(self):
        with self.store.connection() as db:
            return {row["project_id"]: dict(row) for row in db.execute("SELECT * FROM job_project_context")}

    def add_project(self, title, summary, identity=None):
        """A pending topic for posts. Acciones de DOBBY pass a fixed identity, so a repeated
        press or a retry adds it once."""
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 140 or not isinstance(summary, str) or not 10 <= len(summary.strip()) <= 3000:
            raise ValueError("Pon un título de hasta 140 caracteres y una descripción comprobable de 10 a 3000 caracteres.")
        if not self.jobs.profile():
            raise ValueError("Configura tu perfil antes de añadir proyectos.")
        identity = identity or "user-" + str(uuid.uuid4())
        with self.store.connection() as db:
            db.execute("INSERT OR IGNORE INTO job_portfolio_projects VALUES(?,?,?,?)", (identity, title.strip(), summary.strip(), self.jobs._now()))
        return {"id": identity}

    def save_context(self, request):
        projects = {item.get("id"): item for item in (self.jobs.profile() or {}).get("projects", [])}
        identity, previous = request.get("project_id"), request.get("previous_id") or None
        learning, event = request.get("learning", ""), request.get("event_date") or None
        if identity not in projects or previous is not None and (previous not in projects or previous == identity):
            raise ValueError("Elige proyectos distintos de tu perfil.")
        if not isinstance(learning, str) or len(learning) > 800 or previous and not learning.strip() or learning.strip() and not previous:
            raise ValueError("Para enlazar proyectos elige el anterior y escribe qué aprendizaje aprovechaste, hasta 800 caracteres.")
        if event is not None and exact_date(event) is None:
            raise ValueError("La fecha debe ser exacta, con formato año-mes-día, o quedar vacía.")
        with self.store.connection() as db:
            db.execute("INSERT INTO job_project_context VALUES(?,?,?,?,?) ON CONFLICT(project_id) DO UPDATE SET event_date=excluded.event_date,previous_id=excluded.previous_id,learning=excluded.learning,updated_at=excluded.updated_at WHERE job_project_context.event_date IS NOT excluded.event_date OR job_project_context.previous_id IS NOT excluded.previous_id OR job_project_context.learning IS NOT excluded.learning",
                       (identity, event, previous, learning.strip(), self.jobs._now()))
        return {"ok": True}

    def context(self, project, profile):
        saved = self.contexts().get(project.get("id"), {})
        when = exact_date(saved.get("event_date")) or event_date(project)
        all_projects = {item.get("id"): item for item in profile.get("projects", [])}
        links = []
        if saved.get("previous_id") in all_projects and saved.get("learning"):
            previous = all_projects[saved["previous_id"]]
            links.append({"id": previous["id"], "title": previous.get("title"), "learning_transfer": saved["learning"], "source": "{{owner}} confirmed this connection"})
        # Structured links are evidence only when the learning itself was recorded, not merely common tools.
        recorded = project.get("learning_connections") or []
        for link in (recorded if isinstance(recorded, list) else [])[:2]:
            if (isinstance(link, dict) and link.get("project_id") in all_projects and link["project_id"] != project.get("id")
                    and isinstance(link.get("learning"), str) and link["learning"].strip()):
                previous = all_projects[link["project_id"]]
                links.append({"id": previous["id"], "title": previous.get("title"), "learning_transfer": link["learning"][:800], "source": "Recorded in project evidence"})
        today = self.local_time(self.jobs.clock()).date()
        return {"event_date": when.isoformat() if when else None, "publication_date": today.isoformat(), "temporal": recency(when, today),
                "related_projects": links[:2], "connection_rule": "Use at most one recorded connection if it helps. Common technologies alone do not prove that an earlier project enabled this one. Omit forced links."}

    def record(self, db, draft_id, context):
        db.execute("INSERT INTO job_draft_editorial VALUES(?,?,?)", (draft_id, context.get("event_date"), json.dumps(context, ensure_ascii=False)))

    def review(self, db, draft, text, publication, photo_count):
        row = db.execute("SELECT event_date,context FROM job_draft_editorial WHERE draft_id=?", (draft["id"],)).fetchone()
        when = row["event_date"] if row else None
        return {"event_date": when, "photo": photo_advice(draft["title"] + " " + text, photo_count), "timeline": timeline_issues(text, when, publication)}

    def review_post(self, draft_id, text):
        if not isinstance(text, str):
            raise ValueError("Falta el texto del post.")
        with self.store.connection() as db:
            draft = db.execute("SELECT id,title FROM job_drafts WHERE id=?", (draft_id,)).fetchone()
            if draft is None:
                raise ValueError("No encontré ese borrador.")
            count = db.execute("SELECT COUNT(*) FROM job_draft_images WHERE draft_id=?", (draft_id,)).fetchone()[0]
            return self.review(db, draft, text, self.local_time(self.jobs.clock()).date(), count)
