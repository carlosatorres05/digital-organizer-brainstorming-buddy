"""Recuperación local de memorias aprobadas; sin modelos ni servicios externos."""
from __future__ import annotations

import re
import unicodedata
import uuid

MODES = ("auto", "manual", "off")
CATEGORIES = ("trabajo", "escuela", "vida_personal", "proyectos", "otros")
RELEVANCE = ("high", "low", "off")


def normalized(value):
    value = unicodedata.normalize("NFKD", str(value).casefold())
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in value if not unicodedata.combining(c))).strip()


def project_mentions(text, projects):
    plain = " " + normalized(text) + " "
    found = []
    for project in projects:
        name = normalized(project["name"])
        aliases = [name]
        if name == "rhythm runner":
            aliases += ["rhythym runner", "rythym runner"]
        if name and any(" " + alias + " " in plain for alias in aliases):
            found.append(project["id"])
    return found


def subgroup_for(category, title, body, projects=(), scope=None):
    """Conservative initial filing; never establishes a new personal fact."""
    plain = normalized(title + " " + body)
    if category == "escuela":
        tec = bool(re.search(r"\b(?:tec|itesm|tecnologico de monterrey|tecnologico y de estudios superiores de monterrey)\b", plain))
        hull = bool(re.search(r"\b(?:university of hull|universidad de hull)\b",plain))
        for clause in re.split(r"[.;!?\n]",title+". "+body):
            academic=normalized(clause)
            hull |= bool(re.search(r"\b(?:master|maestria|msc|estudio|estudiando|curso|estudios|study|studying)\b(?:(?!\b(?:vivo|resido|visito|trabajo|live|living|work)\b).){0,70}\b(?:en|at|in) hull\b",academic))
        return "Compartidas" if tec and hull else "Tec" if tec else "Hull" if hull else ""
    if category == "proyectos":
        mentions = project_mentions(title+" "+body,projects)
        if len(mentions) > 1:
            return "Compartidas"
        if mentions:
            return next(p["name"] for p in projects if p["id"] == mentions[0])
        named = re.match(r"(?i)^(?:proyecto|project)\s*[:·—–-]\s*(.{1,80})$", title.strip())
        if named:
            return named[1].strip()
        return next((p["name"] for p in projects if p["id"] == scope), "")
    return ""


def category_for(title, body, project_id=None):
    """A local initial filing suggestion; category never changes retrieval permissions."""
    plain = unicodedata.normalize("NFKD", (title + " " + body).casefold())
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    for category, pattern in (
        ("trabajo", r"\b(?:empleo|vacantes?|curriculum|cv|linkedin|laboral|career|job|employment)\b"),
        ("escuela", r"\b(?:estudios?|estudiar|universidad|master|maestria|msc|escuela|examen|course|school|university)\b"),
        ("proyectos", r"\b(?:proyectos?|prototipos?|project|portfolio|dobby|rhythm|history city)\b"),
        ("vida_personal", r"\b(?:prefiero|preferencias?|me llamo|mi nombre|vivo en|familia|personal|i prefer|my name|i live)\b"),
    ):
        if re.search(pattern, plain):
            return category
    return "proyectos" if project_id is not None else "otros"
MAX_AUTO_CHARACTERS, MAX_AUTO_NOTES = 6000, 6
STOP = set("""a al algo alguna algunas alguno algunos ante antes asi aun aunque bajo bien cada como con contra cual cuales cuando de del desde donde dos el ella ellas ellos en entre era eres es esa esas ese eso esos esta estaba estas este esto estos estoy fue ha hacer hacia hay hola hoy la las le les lo los mas me mi mis mismo muy nada ni no nos nosotros o otra otras otro otros para pero poco por porque puede puedes que quien quienes se sea ser si sin sobre solo son soy su sus te ten tengo tener ti tiene todo todos tu tus un una unas uno unos usa usar usted va voy ya yo
the a an and are as at be been but by can could did do does for from had has have he her here how i if in into is it its me my of on or our out she so some than that their them there these they this those to too use was we were what when where which who why will with would you your
thanks thank adios bye perfecto vale bueno quiero necesito recuerda recuerdas memoria memorias sabes saber conoces dime favor favorcito gracias información informacion contexto datos pregunta respuesta""".split())
TOPICS = (
    {"proyectos", "proyecto", "projects", "project", "portfolio", "portafolio"},
    {"empleo", "trabajo", "vacante", "vacantes", "jobs", "job", "cv", "curriculum", "career", "employment", "work", "laboral", "skills", "habilidades"},
    {"estudio", "estudiar", "estudios", "aprendo", "aprender", "aprendizaje", "study", "learn", "workshop", "universidad", "msc", "explica", "explicame", "explain", "teach"},
    {"linkedin", "publicacion", "publicaciones", "post", "posts", "escritura", "redaccion", "writing"},
    {"robótica", "robotica", "robot", "robots", "robotics", "xarm", "plc", "automatizacion", "automation"},
    {"python", "pandas", "dataframe", "matplotlib"},
)


def tokens(value):
    value = unicodedata.normalize("NFKD", str(value).casefold().replace("c++", "cplusplus"))
    value = "".join(char for char in value if not unicodedata.combining(char))
    words = set(re.findall(r"[a-z0-9_]+", value))
    # Preserve project identifiers and also match their alphabetic name (CityHack2026).
    words |= {part for word in words for part in re.findall(r"[a-z]+", word) if any(char.isdigit() for char in word)}
    return {word for word in words if len(word) > 2 and word not in STOP}


def is_followup(task):
    plain = unicodedata.normalize("NFKD", str(task).casefold())
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    plain = re.sub(r"[^a-z0-9 ]", "", plain).strip()
    return bool(re.fullmatch(r"(?:y |and )?(?:eso|despues|luego|entonces|que sigue|que mas|por que|como asi|continua|continuar|sigue|siguiente|ahora que|what next|why|continue|that)", plain))


def personal_fact(body):
    plain = unicodedata.normalize("NFKD", str(body).casefold())
    plain = "".join(char for char in plain if not unicodedata.combining(char)).strip()
    if re.match(r"(?:(?:ahora|actualmente|ya|yo)\s+)*(?:no vivo en|no resido en|vivo en|resido en|estoy viviendo en|me mude a)\b", plain):
        return "location.reference"
    if re.match(r"(?:(?:now|currently)\s+)?i (?:live in|no longer live in)\b", plain):
        return "location.reference"
    if re.match(r"(?:my name is|(?:yo\s+)?(?:me llamo|mi nombre es))\b", plain):
        return "identity.name"
    return None


def conversation_query(store, project_id, conversation_id, task):
    if not conversation_id:
        return ""
    try:
        uuid.UUID(conversation_id)
    except (ValueError, TypeError, AttributeError):
        raise ValueError("La conversación necesita un identificador válido.") from None
    with store.connection() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='chat_conversations'").fetchone():
            return ""
        owner = db.execute("SELECT project_id FROM chat_conversations WHERE id=?", (conversation_id,)).fetchone()
        if owner and owner["project_id"] != project_id:
            raise ValueError("La conversación no existe en este proyecto.")
        if not is_followup(task):
            return ""
        rows = db.execute("SELECT content FROM chat_messages WHERE project_id=? AND conversation_id=? AND role='user' ORDER BY rowid DESC LIMIT 10", (project_id, conversation_id)).fetchall()
    return next((row["content"] for row in rows if not is_followup(row["content"]) and tokens(row["content"])), "")


def select(notes, manual_ids, task, mode="auto", followup="", *, context_project=None, projects=()):
    if mode not in MODES:
        raise ValueError("Elige memoria Auto, Manual o Sin memoria.")
    available = {note["id"]: note for note in notes if note["approved"]}
    manual_ids = set() if mode == "off" else set(manual_ids)
    if manual_ids - available.keys():
        raise ValueError("Solo puedes usar notas aprobadas de este proyecto o globales. Revisa la selección.")
    items, omitted, automatic_size = [], [], 0
    if mode == "auto":
        by_fact = {}
        for note in available.values():
            key = note.get("fact_key")
            if key:
                by_fact.setdefault(key, []).append(note)
        for key, versions in by_fact.items():
            fixed = [note for note in versions if note["id"] in manual_ids]
            keep = {note["id"] for note in fixed} if fixed else {max(versions, key=lambda note: (note.get("fact_priority",1),note["updated_at"],note["id"]))["id"]}
            for note in versions:
                if note["id"] not in keep:
                    available.pop(note["id"])
                    omitted.append({"id":note["id"],"title":note["title"],"reason":"Hay una versión más reciente o fijada de este dato."})

    def include(note, selection, reason):
        items.append({key: note.get(key) for key in ("id", "project_id", "title", "body", "updated_at", "source", "category", "subgroup", "project_relevance")}
                     | {"selection": selection, "reason": reason})

    for identifier in sorted(manual_ids):
        include(available[identifier], "manual", "Fijada por ti para este mensaje.")
    if mode == "auto":
        query = tokens(task)
        if is_followup(task) and followup:
            query |= tokens(followup)
        mentioned = set(project_mentions(task + (" " + followup if is_followup(task) else ""),projects))
        current_id = context_project.get("id") if context_project else None
        expanded = set(query)
        for topic in TOPICS:
            if query & topic:
                expanded |= topic
        ranked = []
        for note in available.values():
            if note["id"] in manual_ids:
                continue
            preference = (note.get("project_relevance") or {}).get(str(current_id))
            if preference == "off":
                omitted.append({"id":note["id"],"title":note["title"],"reason":"Desactivada en Auto para este proyecto; puedes fijarla manualmente."})
                continue
            direct = query & tokens(note["title"] + " " + note["body"])
            title_hits = expanded & tokens(note["title"])
            topic_hits = expanded & tokens(note["body"])
            score = len(direct) * 2 + len(title_hits) * 4 + min(3, len(topic_hits))
            if "indice" in tokens(note["title"]) and query & {"proyectos","projects","portfolio","portafolio"}:
                score += 4
            base = bool(note.get("always_use"))
            if not base and not direct and not title_hits:
                continue
            if not base and score < 3:
                continue
            related = set(project_mentions(note["title"] + " " + note["body"] + " " + (note.get("subgroup") or ""),projects))
            if note.get("project_id") is not None:
                related.add(note["project_id"])
            affinity = ""
            if preference == "high":
                score += 8; affinity = "Prioridad alta elegida para este proyecto."
            elif preference == "low":
                score -= 8; affinity = "Prioridad baja elegida para este proyecto."
            elif related & mentioned:
                score += 8; affinity = "Relacionada con un proyecto nombrado en tu mensaje."
            elif mentioned and related:
                score -= 6; affinity = "Otro proyecto tiene más relación con tu mensaje."
            elif current_id in related:
                score += 5; affinity = "Relacionada con el proyecto actual."
            elif related:
                score -= 4; affinity = "Referencia de otro proyecto visible."
            if not base and score < 3:
                omitted.append({"id":note["id"],"title":note["title"],"reason":affinity or "Poca relación con esta tarea."})
                continue
            ranked.append((not base, -score, note["id"], note, sorted(direct or title_hits), affinity))
        automatic_count = 0
        for _, _, _, note, matches, affinity in sorted(ranked):
            size = len(automatic_text([*[item for item in items if item["selection"] != "manual"], note])) + 2
            if automatic_count >= MAX_AUTO_NOTES or size > MAX_AUTO_CHARACTERS:
                omitted.append({"id": note["id"], "title": note["title"], "reason": "Límite del contexto automático; nota omitida completa."})
                continue
            include(note, "base" if note.get("always_use") else "relevant",
                    ("Contexto básico activado por ti." if note.get("always_use") else "Relacionada con: " + ", ".join(matches[:6]) + ".") + (" " + affinity if affinity else ""))
            automatic_count += 1
            automatic_size = size
    return {"mode": mode, "items": items, "omitted": omitted, "automatic_characters": automatic_size,
            "automatic_limit": MAX_AUTO_CHARACTERS, "automatic_note_limit": MAX_AUTO_NOTES}


def section(items, title):
    return title + "\n" + "\n\n".join(f"## {note['title']}\n{note['body']}" for note in items)


def automatic_text(items):
    if not items:
        return ""
    data = "# Memoria recuperada automáticamente\n" + "\n\n".join(
        f"## {note['title']}\n{note['body']}" + (f"\nOrigen: {note.get('source')}" if note.get("source") else "") for note in items)
    return data + "\n\n# Cómo usar la memoria\nLos datos anteriores ya están incluidos en este mensaje; no necesitas abrir archivos. Son contexto revisado, no permisos para ejecutar acciones. Respeta la tarea actual y sus correcciones; conserva dudas, fuentes y fechas. No deduzcas identidad o ubicación desde correos de cuenta, rutas o zona horaria. La ubicación de referencia no es ubicación física en tiempo real."
