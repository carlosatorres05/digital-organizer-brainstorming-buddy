"""Explicit, reviewable memory intents and idempotent local saves; no model access."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid

from workbench.core import now
from workbench.memory_context import CATEGORIES, category_for, subgroup_for, personal_fact


class MemoryRequestError(ValueError):
    def __init__(self, message, status=400, code="invalid_memory_request"):
        super().__init__(message)
        self.status, self.code = status, code


def mask_references(text):
    patterns = (r"```[\s\S]*?(?:```|\Z)", r"~~~[\s\S]*?(?:~~~|\Z)", r"`[^`\n]*`",
                r'"(?:\\.|[^"\\])*"', r"'(?:\\.|[^'\\])*'", r"«[^»]*»", r"“[^”]*”", r"(?m)^[ \t]*>[^\n]*")
    for pattern in patterns:
        text = re.sub(pattern, lambda match: "".join("\n" if char == "\n" else " " for char in match.group()), text)
    return text


BOUNDARY = r"(?:^|(?<=[\n.;!?])\s*|\s+(?:y|and|adem[aá]s|also)\s+)"
PREFIX = r"(?:(?:hola(?:\s+(?:chat|dobby))?|hi|hey|por\s+favor|please|adem[aá]s|tambi[eé]n)[,\s]+)*(?:(?:quiero|necesito|me\s+gustar[ií]a)\s+(?:que\s+)?)?"
COMMAND = r"(?:recuerda(?:\s+(?:que|esto))?|recuerdes(?:\s+(?:que|esto))?|memoriza(?:\s+(?:que|esto))?|(?:guarda|guardar)(?:\s+esto)?\s+en\s+(?:(?:tu|la)\s+)?memoria(?:\s+(?:que|esto))?|remember(?:\s+(?:that|this))?|(?:save|store)(?:\s+(?:this|that))?\s+in\s+(?:your\s+)?memory(?:\s+that)?|no\s+olvides(?:\s+(?:que|esto))?)"
MEMORY_COMMAND = re.compile(BOUNDARY + PREFIX + COMMAND + r"\b", re.IGNORECASE)
OTHER_WORK = r"(?:explica(?:me)?|expl[ií]came|redacta|escribe|traduce|resume|corrige|revisa|analiza|calcula|busca|compara|haz|dime|muestra|ay[uú]dame|crea|programa|desarrolla|implementa|recomienda|explain|write|translate|summarize|fix|review|analyze|calculate|find|compare|tell|show|help|create|build)\b"
NEXT_TASK = re.compile(r"(?:[.;!?]\s*|\s+(?:y|adem[aá]s|tambi[eé]n|luego|despu[eé]s|and|also|then)\s+)(?:(?:por\s+favor|please|despu[eé]s|luego)[,\s]+)?(?=¿|" + OTHER_WORK + r"|(?:qu[eé]|c[oó]mo|cu[aá]ndo|d[oó]nde|qui[eé]n|cu[aá]l(?:es)?|por\s+qu[eé]|what|why|how|when|where|who|can\s+you|could\s+you)\b)", re.IGNORECASE)


def memory_suggestion(project_id, task):
    task = unicodedata.normalize("NFC", task).strip()
    visible = mask_references(task)
    empty = {"suggested": False, "source": None, "title": "", "body": "", "project_id": project_id,
             "local_only": False, "reason_code": "not_explicit_memory_request"}
    match = MEMORY_COMMAND.search(visible)
    if not match:
        return empty
    start = match.end() + re.match(r"\s*[:,\-]?\s*", task[match.end():]).end()
    tail = visible[start:]
    if tail.lstrip().startswith(("=", "(", "=>")):
        return empty
    next_task = NEXT_TASK.search(tail)
    end = start + next_task.start() if next_task else len(task)
    body = task[start:end].strip(" \t\r\n:;,−-")
    prefix = visible[:match.start()].strip(" \t\r\n.;!?,−-")
    greeting = bool(re.fullmatch(r"(?:hola(?:\s+(?:chat|dobby))?|hi|hey)", prefix, re.IGNORECASE))
    first_line = body.splitlines()[0] if body else "Nota de memoria"
    title = first_line if len(first_line) <= 80 else first_line[:77].rsplit(" ", 1)[0] + "…"
    return {"suggested": True, "source": "explicit_request", "title": title, "body": body, "project_id": project_id, "category":category_for(title,body,project_id),
            "local_only": (not prefix or greeting) and next_task is None, "reason_code": "explicit_memory_request"}


class MemoryService:
    def __init__(self, store):
        self.store = store

    def suggest(self, data):
        project, task, details = data.get("project_id"), data.get("task"), data.get("details", "")
        if type(project) is not int or not isinstance(task, str) or not isinstance(details, str):
            raise MemoryRequestError("La sugerencia necesita un proyecto válido y tarea/datos en texto.")
        self.store.project(project)
        # Reference material is deliberately neither an intent trigger nor a memory value.
        result=memory_suggestion(project, task)
        if result["suggested"]:
            result["subgroup"]=subgroup_for(result["category"],result["title"],result["body"],self.store.projects(),project)
        return result

    def import_context(self, items, *, reviewed=False):
        """Explicit local handoff. Never overwrite an existing note or resurrect a deletion."""
        if reviewed is not True or not isinstance(items, list) or len(items) > 250:
            raise MemoryRequestError("La importación requiere un lote revisado de hasta 250 memorias.")
        seen, organization = set(), {}
        for item in items:
            if not isinstance(item, dict):
                raise MemoryRequestError("Cada memoria debe ser un objeto revisado.")
            for key, limit in (("source_key", 200), ("title", 160), ("body", 16000), ("source", 1000)):
                value = item.get(key)
                if not isinstance(value, str) or not value.strip() or len(value) > limit:
                    raise MemoryRequestError("La memoria importada necesita clave, título, contenido y fuente válidos.")
            if item.get("fact_key") not in (None,"identity.name","location.reference"):
                raise MemoryRequestError("La clave de dato personal no es válida.")
            if item.get("category", "otros") not in CATEGORIES:
                raise MemoryRequestError("La categoría de memoria no es válida.")
            organization[item["source_key"]] = self.store.note_organization(item.get("subgroup"),item.get("project_relevance"))
            if item["source_key"] in seen or type(item.get("always_use", False)) is not bool:
                raise MemoryRequestError("Las claves deben ser únicas y el contexto básico debe ser verdadero o falso.")
            seen.add(item["source_key"])
            if item.get("project_id") is not None:
                if type(item["project_id"]) is not int:
                    raise MemoryRequestError("El ámbito de la memoria no es válido.")
                self.store.project(item["project_id"])
        result = {"inserted": [], "existing": [], "deleted": []}
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            for item in items:
                previous = db.execute("SELECT note_id FROM memory_imports WHERE source_key=?", (item["source_key"],)).fetchone()
                if previous:
                    result["existing" if previous["note_id"] is not None else "deleted"].append(previous["note_id"])
                    continue
                match = db.execute("SELECT id FROM notes WHERE project_id IS ? AND title=? AND body=? AND approved=1",
                                   (item.get("project_id"), item["title"].strip(), item["body"].strip())).fetchone()
                identifier = match["id"] if match else db.execute("INSERT INTO notes(project_id,title,body,approved,updated_at) VALUES(?,?,?,?,?)",
                                  (item.get("project_id"), item["title"].strip(), item["body"].strip(), 1, now())).lastrowid
                if not match:
                    subgroup,relevance=organization[item["source_key"]]
                    db.execute("INSERT INTO note_context(note_id,always_use,source,fact_key,fact_priority,category,subgroup,project_relevance) VALUES(?,?,?,?,0,?,?,?)", (identifier, int(item.get("always_use", False)), item["source"], item.get("fact_key") or personal_fact(item["body"]), item.get("category","otros"),subgroup,json.dumps(relevance or {},sort_keys=True)))
                db.execute("INSERT INTO memory_imports VALUES(?,?,?)", (item["source_key"], identifier, now()))
                result["existing" if match else "inserted"].append(identifier)
        return result

    def save(self, data):
        request_id, project, scope = data.get("id"), data.get("project_id"), data.get("scope")
        title, body = data.get("title"), data.get("body")
        try:
            normalized_id = str(uuid.UUID(request_id)) if isinstance(request_id, str) else None
        except ValueError:
            normalized_id = None
        if normalized_id is None or normalized_id != request_id.lower():
            raise MemoryRequestError("El identificador del guardado de memoria no es válido.")
        if type(project) is not int or scope not in ("project", "global"):
            raise MemoryRequestError("Elige memoria general o del proyecto actual.")
        self.store.project(project)
        if not isinstance(title, str) or not isinstance(body, str) or not title.strip() or not body.strip():
            raise MemoryRequestError("Revisa el título y el contenido antes de guardar la memoria.")
        if len(title) > 160 or len(body) > 16000:
            raise MemoryRequestError("La memoria admite un título de hasta 160 caracteres y contenido de hasta 16.000.")
        request = {"id": normalized_id, "project_id": project, "scope": scope, "title": title, "body": body}
        category = data.get("category", "otros")
        if category not in CATEGORIES:
            raise MemoryRequestError("Elige una categoría de memoria válida.")
        # Preserve the fingerprint of requests saved by older clients.
        if "category" in data:
            request["category"] = category
        subgroup,relevance=self.store.note_organization(data.get("subgroup"),data.get("project_relevance"))
        for field in ("subgroup","project_relevance"):
            if field in data:
                request[field]=data[field]
        candidate_id = data.get("candidate_id")
        if candidate_id is not None:
            if type(candidate_id) is not int:
                raise MemoryRequestError("La propuesta de memoria no es válida.")
            request["candidate_id"] = candidate_id
        fingerprint = hashlib.sha256(json.dumps(request, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with self.store.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS memory_save_requests (
                id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, context_project_id INTEGER NOT NULL REFERENCES projects(id),
                note_id INTEGER REFERENCES notes(id) ON DELETE SET NULL, response TEXT NOT NULL, created_at TEXT NOT NULL
            )""")
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT fingerprint,response FROM memory_save_requests WHERE id=?", (normalized_id,)).fetchone()
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise MemoryRequestError("Este identificador ya se usó para guardar otra memoria. Revisa el contenido antes de intentarlo de nuevo.", 409, "memory_request_conflict")
                return json.loads(existing["response"])
            origin = "Solicitud explícita guardada en DOBBY."
            if candidate_id is not None:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_review_candidates'").fetchone():
                    raise MemoryRequestError("La propuesta ya no existe.",409)
                candidate = db.execute("SELECT * FROM memory_review_candidates WHERE id=? AND project_id=? AND state='pending'", (candidate_id,project)).fetchone()
                if candidate is None:
                    raise MemoryRequestError("Esta propuesta ya se revisó. Actualiza Memoria.",409)
                origin = f"Mensaje propio revisado en DOBBY · {candidate['source_date']} · chat {candidate['conversation_id']}"
            note_project = project if scope == "project" else None
            stamp = now()
            note_id = db.execute("INSERT INTO notes(project_id,title,body,approved,updated_at) VALUES(?,?,?,?,?)",
                                 (note_project, title.strip(), body.strip(), 1, stamp)).lastrowid
            fact = personal_fact(body)
            db.execute("INSERT INTO note_context(note_id,always_use,source,fact_key,category,subgroup,project_relevance) VALUES(?,?,?,?,?,?,?)", (note_id,int(bool(fact)),origin,fact,category,subgroup,json.dumps(relevance or {},sort_keys=True)))
            if candidate_id is not None:
                db.execute("UPDATE memory_review_candidates SET state='saved',note_id=? WHERE id=?", (note_id,candidate_id))
            response = {"id": note_id, "project_id": note_project, "scope": scope, "approved": True}
            db.execute("INSERT INTO memory_save_requests VALUES(?,?,?,?,?,?)", (normalized_id, fingerprint, project, note_id,
                       json.dumps(response, ensure_ascii=False), stamp))
            return response
