"""The first layer of the brain. All decisions run locally without an AI call."""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from workbench import memory_context

PROVIDERS = ("ChatGPT", "Claude", "Gemini", "Grok")
MODES = ("General", "Desarrollo", "Estudio", "Escritura")
MAX_PROJECT_DEPTH = 3  # 0.1.75: Maestría › Clase › Tema.
AUTOMATIC = "Automático"


def now():
    return datetime.now(timezone.utc).isoformat()


def plain_text(text):
    plain = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in plain if not unicodedata.combining(c))


def words(text):
    plain = plain_text(text)
    stop = {"para", "como", "esta", "este", "quiero", "hacer", "with", "that", "from", "tengo"}
    return {w for w in re.findall(r"[a-z0-9_]+", plain) if len(w) > 2 and w not in stop}


def infer_mode(task):
    """Match the first explicit task action, never reference data or memory."""
    plain = plain_text(task)
    rules = (
        ("Estudio", r"\b(?:estudiar|estudia|aprender|aprende|repasar|repasa|practicar|practica|entender|explicame|explica|ensename|ensena|teach|explain|study|learn)\b"),
        ("Escritura", r"\b(?:redact(?:a|ar|ame|as|e|es)|reescrib(?:e|ir|as|a)|resum(?:e|ir)|sintetiza(?:r)?|traduce|traducir|draft|rewrite|summarize|translate)\b"),
        ("Escritura", r"\b(?:escrib(?:e(?:me)?|ir(?:me)?|as|a)|prepar(?:a|ar|as|e|es)|cre(?:a|ar|as|e|es)|corrige|corregir|corrij(?:a|as)|revisa|edita(?:r)?|mejora(?:r)?|haz|hacer|hagas|write|prepare|create|make|edit|review)\s+(?:(?:un|una|el|la|mi|este|esta|the|a|an|my|this)\s+)?(?:correo|email|carta|texto|historia|cuento|relato|publicacion|post|informe|resumen|ensayo|cv|curriculum|mensaje|documentacion|readme|presentacion|articulo|ortografia|gramatica|letter|essay|report|documentation)\b"),
        ("Desarrollo", r"\b(?:depura(?:r)?|debug(?:ging)?|refactoriza(?:r)?|refactor)\b"),
        ("Desarrollo", r"\b(?:implement(?:a|ar|as|e|es)|program(?:a|ar|as|e|es)|desarroll(?:a|ar|as|e|es)|arregla(?:r)?|corrige|corregir|corrij(?:a|as)|repara(?:r)?|cre(?:a|ar|as|e|es)|escrib(?:e(?:me)?|ir(?:me)?|as|a)|genera(?:r)?|genera(?:me)?|haz(?:me)?|hacer(?:me)?|hag(?:a|as|an)|cre(?:a|ar)me|dame|necesito|ocupo|quiero|construye|construir|write|implement|build|create|make|fix|repair)\b(?:\s+\w+){0,5}\s+(?:codigo|scripts?|funcion(?:es)?|apps?|aplicacion(?:es)?|api|bug|componente|interfaz|selector|endpoint|programas?|programita|algoritmos?|bots?|calculadora|(?:video)?juegos?|pagina web|sitio web|code|function|program|interface|ui|frontend|backend|python|javascript|typescript|sql|html|css|java)\b"),
        ("Desarrollo", r"\b(?:programa|script|algoritmo)\s+(?:que|para)\b"),
    )
    # Only handle simple clauses and explicit negation. Ambiguous tasks stay neutral.
    negation = r"\b(?:no|not|never|without|sin|nunca)\b|\b(?:don|doesn|didn|won|can)['’]t\b"
    for clause in re.split(r"[,;.!?\n]+|\b(?:pero|but)\b", plain):
        matches = []
        for priority, (mode, pattern) in enumerate(rules):
            for match in re.finditer(pattern, clause):
                if not re.search(negation, clause[:match.start()]):
                    matches.append((match.start(), priority, mode, match.group()))
        # An error needs a software cue; "error" and "programar una cita" alone are neutral.
        tokens = words(clause)
        if tokens & {"error", "falla", "traceback", "bug"} and tokens & {
            "codigo", "code", "python", "javascript", "typescript", "sql", "script", "funcion", "api", "traceback", "bug"
        }:
            match = re.search(r"\b(?:error|falla|traceback|bug)\b", clause)
            if not re.search(negation, clause[:match.start()]):
                matches.append((match.start(), len(rules), "Desarrollo", match.group()))
        if matches:
            _, _, mode, signal = min(matches)
            return mode, f"detecté la señal «{signal}» en la tarea"
    return "General", "no encontré una intención explícita de estudiar, redactar o desarrollar en la tarea"


HEAVY_TASK = re.compile(r"\b(?:arquitectura|disen(?:a|ar|ame)|optimiza(?:r)?|analiza(?:r)?|compara(?:r)?|demuestra(?:r)?|investiga(?:r)?|estrategia|a fondo|paso a paso|detallad[oa]|complej[oa]|architecture|design|optimize|analyze|compare|prove|in depth)\b")
SIMPLE_TASK = re.compile(r"\b(?:sencill[oa]s?|simples?|basic[oa]s?|rapid[oa]s?|pequen[oa]s?|cort[oa]s?|facil(?:es)?|quick|small|easy)\b")
WEIGHTS = ("light", "normal", "heavy")


def is_large(task, details="", attachments=0):
    return len(task) + len(details) >= 1500 or attachments >= 3


def task_weight(task, mode, details="", attachments=0):
    """A quick local reading of how demanding a task looks. It never calls a model."""
    size, plain = len(task) + len(details), plain_text(task)
    if is_large(task, details, attachments) or HEAVY_TASK.search(plain):
        return "heavy"
    if mode == "Desarrollo":
        return "normal" if SIMPLE_TASK.search(plain) else "heavy"
    return "light" if mode == "General" and size < 200 and not attachments else "normal"


SMALL_TALK = re.compile(r"(?:hola|holi|buenas|buenos dias|buen dia|buenas tardes|buenas noches|que onda|que tal|hey|hi|hello|"
                        r"gracias|muchas gracias|mil gracias|thanks|thank you|adios|hasta luego|nos vemos|bye)(?: dobby)?")


def is_small_talk(task):
    """Only a greeting, a thanks or a goodbye: it asks for nothing and continues no task.

    «ok», «vale» or «sí» are left out on purpose: they often answer «¿lo hago?» and
    must keep the model of the task they approve.
    """
    plain = re.sub(r"[^a-z0-9 ]", "", plain_text(task))
    return bool(SMALL_TALK.fullmatch(" ".join(plain.split())))


PREFERRED = {"Desarrollo": "Claude", "Estudio": "Gemini", "Escritura": "Gemini"}


def preferred_provider(mode):
    """Starting point agreed with the owner on 7 November 2026 from public comparisons: Claude
    programs best, Gemini invents least and people prefer its writing, and ChatGPT spends
    the fewest tokens for everything else. DOBBY's weekly figures will tell if it holds."""
    return PREFERRED.get(mode, "ChatGPT")


def resolve_routing(task, mode=AUTOMATIC, provider=AUTOMATIC):
    """Resolve independent user choices with provisional, explainable local rules."""
    if not isinstance(mode, str) or not isinstance(provider, str):
        raise ValueError("El modo y el destino deben ser texto.")
    requested_mode, requested_provider = mode.strip() or AUTOMATIC, provider.strip() or AUTOMATIC
    auto_mode, auto_provider = requested_mode == AUTOMATIC, requested_provider == AUTOMATIC
    if requested_mode not in (*MODES, AUTOMATIC) or requested_provider not in (*PROVIDERS, AUTOMATIC):
        raise ValueError("El modo o el destino no es válido.")
    if auto_mode:
        mode, cue = infer_mode(task)
        mode_reason = f"Forma de trabajar: {mode}, porque {cue}."
    else:
        mode = requested_mode
        mode_reason = f"Forma de trabajar: {mode}, elegida por ti."
    if auto_provider:
        provider = preferred_provider(mode)
        provider_reason = f"Destino: {provider}, según la regla local provisional para {mode}."
    else:
        provider = requested_provider
        provider_reason = f"Destino: {provider}, elegido por ti."
    return {
        "mode": mode, "provider": provider,
        "requested_mode": requested_mode, "requested_provider": requested_provider,
        "auto_mode": auto_mode, "auto_provider": auto_provider,
        "reason": f"{mode_reason} {provider_reason} Esta orientación no mide superioridad, consumo ni acceso a una cuenta.",
    }


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS projects (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, goal TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id),
                    title TEXT NOT NULL, body TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS note_context (
                    note_id INTEGER PRIMARY KEY REFERENCES notes(id) ON DELETE CASCADE,
                    always_use INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT '', fact_key TEXT, fact_priority INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS memory_imports (
                    source_key TEXT PRIMARY KEY, note_id INTEGER REFERENCES notes(id) ON DELETE SET NULL,
                    imported_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS packets (
                    id TEXT PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
                    task TEXT NOT NULL, mode TEXT NOT NULL, provider TEXT NOT NULL,
                    prompt TEXT NOT NULL, note_ids TEXT NOT NULL, created_at TEXT NOT NULL,
                    response TEXT, rating INTEGER, input_tokens INTEGER, output_tokens INTEGER,
                    cost_usd REAL, usage_source TEXT NOT NULL DEFAULT 'unknown'
                );
            """)
            if "fact_key" not in {row["name"] for row in db.execute("PRAGMA table_info(note_context)")}:
                db.execute("ALTER TABLE note_context ADD COLUMN fact_key TEXT")
            if "fact_priority" not in {row["name"] for row in db.execute("PRAGMA table_info(note_context)")}:
                db.execute("ALTER TABLE note_context ADD COLUMN fact_priority INTEGER NOT NULL DEFAULT 1")
            if "category" not in {row["name"] for row in db.execute("PRAGMA table_info(note_context)")}:
                db.execute("ALTER TABLE note_context ADD COLUMN category TEXT")
            if "subgroup" not in {row["name"] for row in db.execute("PRAGMA table_info(note_context)")}:
                db.execute("ALTER TABLE note_context ADD COLUMN subgroup TEXT")
            if "project_relevance" not in {row["name"] for row in db.execute("PRAGMA table_info(note_context)")}:
                db.execute("ALTER TABLE note_context ADD COLUMN project_relevance TEXT NOT NULL DEFAULT '{}'")
            # 0.1.49: starred projects show in the top selector; "general" is DOBBY without a project.
            columns = {row["name"] for row in db.execute("PRAGMA table_info(projects)")}
            if "pinned" not in columns:
                db.execute("ALTER TABLE projects ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
            if "kind" not in columns:
                db.execute("ALTER TABLE projects ADD COLUMN kind TEXT NOT NULL DEFAULT ''")
            # 0.1.75: projects inside projects (Maestría › one per class) and the mode each one starts with.
            if "parent_id" not in columns:
                db.execute("ALTER TABLE projects ADD COLUMN parent_id INTEGER")
            if "default_mode" not in columns:
                db.execute("ALTER TABLE projects ADD COLUMN default_mode TEXT NOT NULL DEFAULT ''")
            # 0.1.68: instructions and files of each project (workbench/project_knowledge.py).
            from workbench import modes, project_knowledge
            db.executescript(project_knowledge.SCHEMA)
            # 0.1.75: custom modes (workbench/modes.py). «Aprender» and «Harto» come once, the first time.
            new_modes = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='custom_modes'").fetchone() is None
            db.executescript(modes.SCHEMA)
            if new_modes:
                modes.seed(db)
            modes.migrate(db)  # 0.1.82: groups of modes (Estudio: Aprender y Harto).
        self.knowledge = project_knowledge.ProjectKnowledge(self)
        self.modes = modes.CustomModes(self)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def seed(self):
        """Drafts from the project plans; approval is deliberately opt-in."""
        with self.connection() as db:
            db.execute("UPDATE projects SET name='DOBBY' WHERE id=1 AND name='AI Workbench'")
            if db.execute("SELECT COUNT(*) FROM projects").fetchone()[0]:
                return
            db.executemany("INSERT INTO projects(id,name,goal) VALUES(?,?,?)", [
                (1, "DOBBY", "Crear un cerebro personal con memoria revisable, contexto compacto y selección explicada de herramientas de IA."),
                (2, "Rhythm Runner", "Prototipar un juego de ritmo con carriles, puntuación y combo."),
                (3, "History City", "Crear un constructor de ciudades para aprender historia mediante recursos, edificios y misiones."),
            ])
            drafts = [
                (None, "Aprender programando", "El código debe ser comprensible para {{owner}}, para que pueda modificarlo y explicar sus decisiones técnicas."),
                (None, "Modo de estudio", "En ejercicios de estudio, empezar con pistas y preguntas. Dar la solución completa solo cuando se solicite."),
                (1, "Presupuesto y consultas", "Priorizar los planes ya contratados. No activar una API de pago ni una segunda opinión sin elección explícita. Las cuotas de proveedores son independientes."),
                (1, "Desarrollo por etapas", "Primero memoria y selección local, después validar una conexión oficial, registrar uso disponible y evaluar con tareas reales. No prometer ahorro antes de medirlo."),
                (2, "Primer prototipo", "Una pista breve, tres o cuatro carriles, una acción, puntuación, combo y reinicio. Las canciones personales se mantienen separadas del código publicado."),
                (3, "Experiencia del juego", "Sin microtransacciones. Progresión entretenida. Una época, pocos recursos y una misión inicial; la civilización todavía no está elegida."),
            ]
            db.executemany("INSERT INTO notes(project_id,title,body,updated_at) VALUES(?,?,?,?)", [(*row, now()) for row in drafts])

    def projects(self, include_general=False):
        """Real projects. «Sin proyecto» only comes with include_general (the top selector and Chats)."""
        with self.connection() as db:
            self._ensure_general(db)
            where = "" if include_general else " WHERE kind!='general'"
            items = [dict(r) for r in db.execute("SELECT * FROM projects" + where + " ORDER BY kind='general' DESC, id")]
            alive = {f"mode:{row[0]}" for row in db.execute("SELECT id FROM custom_modes")}
        # 0.1.75: where each one is (Maestría › Estadística), how deep, and the mode it starts with (its own or the one above).
        by_id = {item["id"]: item for item in items}
        for item in items:
            chain, current, seen = [], item, set()
            while current is not None and current["id"] not in seen:
                seen.add(current["id"]); chain.append(current)
                current = by_id.get(current.get("parent_id"))
            chain.reverse()
            item["path"] = " › ".join(part["name"] for part in chain)
            item["depth"] = len(chain) - 1
            item["start_mode"] = next((part["default_mode"] for part in reversed(chain) if part.get("default_mode") in alive), "")
        return items

    @staticmethod
    def _ensure_general(db):
        """«Sin proyecto»: DOBBY used for anything, not tied to one project. Chats and files still need a place."""
        if db.execute("SELECT 1 FROM projects WHERE kind='general'").fetchone() is None and db.execute("SELECT COUNT(*) FROM projects").fetchone()[0]:
            db.execute("INSERT INTO projects(name,goal,kind) VALUES('Sin proyecto','Uso general de DOBBY, sin un proyecto concreto.','general')")

    def set_pinned(self, project_id, pinned):
        project = self.project(project_id)
        if project.get("kind") == "general":
            raise ValueError("«Sin proyecto» siempre aparece arriba.")
        with self.connection() as db:
            db.execute("UPDATE projects SET pinned=? WHERE id=?", (1 if pinned else 0, project_id))
        return {"id": project_id, "pinned": bool(pinned)}

    def project(self, project_id):
        with self.connection() as db:
            row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise ValueError("El proyecto no existe.")
        return dict(row)

    def create_project(self, name, goal, parent_id=None):
        if not name.strip() or not goal.strip():
            raise ValueError("Escribe el nombre y el objetivo del proyecto.")
        with self.connection() as db:
            if parent_id is not None:
                self._check_parent(db, None, parent_id)
            return db.execute("INSERT INTO projects(name,goal,parent_id) VALUES(?,?,?)", (name.strip(), goal.strip(), parent_id)).lastrowid

    # Proyectos dentro de proyectos (0.1.75): Maestría › Estadística › … hasta MAX_PROJECT_DEPTH niveles.
    def _check_parent(self, db, project_id, parent_id):
        """Can project_id (None: a new one) go inside parent_id? Raises the reason in plain words if not."""
        if type(parent_id) is not int:
            raise ValueError("El proyecto de arriba no es válido.")
        parent = db.execute("SELECT * FROM projects WHERE id=?", (parent_id,)).fetchone()
        if parent is None:
            raise ValueError("El proyecto de arriba ya no existe.")
        if parent["kind"] == "general":
            raise ValueError("«Sin proyecto» no puede tener proyectos dentro.")
        chain = self._chain(db, parent_id)
        if project_id is not None and project_id in [item["id"] for item in chain]:
            raise ValueError("Un proyecto no puede ir dentro de sí mismo ni de uno de los suyos.")
        below = self._height(db, project_id) if project_id is not None else 1
        if len(chain) + below > MAX_PROJECT_DEPTH:
            raise ValueError(f"Caben {MAX_PROJECT_DEPTH} niveles (por ejemplo Maestría › Clase › Tema). Ponlo más arriba.")

    @staticmethod
    def _chain(db, project_id):
        """From the top project down to project_id: [{id, name, goal, kind, default_mode}, …]."""
        chain, seen, current = [], set(), project_id
        while current is not None and current not in seen and len(chain) <= MAX_PROJECT_DEPTH + 2:
            seen.add(current)
            row = db.execute("SELECT id,name,goal,kind,default_mode,parent_id FROM projects WHERE id=?", (current,)).fetchone()
            if row is None:
                break
            chain.append(dict(row))
            current = row["parent_id"]
        return list(reversed(chain))

    @staticmethod
    def _height(db, project_id):
        """Levels from project_id down to its deepest subproject (1 when it has none)."""
        level, current = 1, [project_id]
        while current and level <= MAX_PROJECT_DEPTH + 2:
            marks = ",".join("?" * len(current))
            current = [row[0] for row in db.execute(f"SELECT id FROM projects WHERE parent_id IN ({marks})", current)]
            if current:
                level += 1
        return level

    def project_chain(self, project_id):
        with self.connection() as db:
            return self._chain(db, project_id)

    def project_path(self, project_id):
        """«Maestría › Estadística»: how the project is named where its place matters."""
        return " › ".join(item["name"] for item in self.project_chain(project_id))

    def move_project(self, project_id, parent_id):
        """Put a project inside another (parent_id) or back at the top (None). Its chats, files and subprojects go with it."""
        project = self.project(project_id)
        if project.get("kind") == "general":
            raise ValueError("«Sin proyecto» no se puede mover.")
        with self.connection() as db:
            if parent_id is not None:
                self._check_parent(db, project_id, parent_id)
            db.execute("UPDATE projects SET parent_id=? WHERE id=?", (parent_id, project_id))
        return {"id": project_id, "parent_id": parent_id, "path": self.project_path(project_id)}

    def set_project_mode(self, project_id, value):
        """The mode the project starts with: '' (Normal, or the one of the project above) or «mode:<id>»."""
        from workbench.modes import ModeError, mode_id
        project = self.project(project_id)
        if project.get("kind") == "general":
            raise ValueError("«Sin proyecto» empieza siempre en Normal.")
        identifier = mode_id(value)
        if identifier is not None:
            self.modes.get(identifier)
        with self.connection() as db:
            db.execute("UPDATE projects SET default_mode=? WHERE id=?", ("" if identifier is None else f"mode:{identifier}", project_id))
        return {"id": project_id, "default_mode": "" if identifier is None else f"mode:{identifier}", "start_mode": self.start_mode(project_id)}

    def start_mode(self, project_id):
        """The project's own mode, or the nearest one above it that still exists; '' is Normal."""
        with self.connection() as db:
            chain = self._chain(db, project_id)
            alive = {f"mode:{row[0]}" for row in db.execute("SELECT id FROM custom_modes")}
        for item in reversed(chain):
            if item.get("default_mode") in alive:
                return item["default_mode"]
        return ""

    def update_project(self, project_id, name, goal):
        """Change the name and goal of a project (0.1.68). «Sin proyecto» keeps its own."""
        if not isinstance(name, str) or not isinstance(goal, str) or not name.strip() or not goal.strip():
            raise ValueError("Escribe el nombre y el objetivo del proyecto.")
        if len(name.strip()) > 100 or len(goal.strip()) > 2000:
            raise ValueError("El nombre admite 100 caracteres y el objetivo 2.000.")
        if self.project(project_id).get("kind") == "general":
            raise ValueError("«Sin proyecto» no se puede renombrar.")
        with self.connection() as db:
            db.execute("UPDATE projects SET name=?,goal=? WHERE id=?", (name.strip(), goal.strip(), project_id))
        return {"id": project_id, "name": name.strip(), "goal": goal.strip()}

    def notes(self, project_id):
        self.project(project_id)
        with self.connection() as db:
            items = [dict(r) for r in db.execute(
                "SELECT n.*,COALESCE(c.always_use,0) always_use,COALESCE(c.source,'') source,c.fact_key,COALESCE(c.fact_priority,1) fact_priority,c.category,c.subgroup,COALESCE(c.project_relevance,'{}') project_relevance FROM notes n LEFT JOIN note_context c ON c.note_id=n.id WHERE n.project_id=? OR n.project_id IS NULL ORDER BY n.id", (project_id,))]
        projects = self.projects()
        for note in items:
            if note["category"] is None:
                note["category"] = memory_context.category_for(note["title"],note["body"],note["project_id"])
            note["subgroup_suggested"] = note["subgroup"] is None
            if note["subgroup"] is None:
                note["subgroup"] = memory_context.subgroup_for(note["category"],note["title"],note["body"],projects,note["project_id"])
            note["project_relevance"] = json.loads(note["project_relevance"])
        return items

    def note_organization(self, subgroup=None, project_relevance=None):
        if subgroup is not None:
            if not isinstance(subgroup,str) or len(subgroup)>80 or any(ord(c)<32 for c in subgroup):
                raise ValueError("El subgrupo admite hasta 80 caracteres de texto en una línea.")
            subgroup = unicodedata.normalize("NFC", " ".join(subgroup.split()))
        if project_relevance is not None:
            if not isinstance(project_relevance,dict) or len(project_relevance)>50:
                raise ValueError("La prioridad por proyecto no es válida.")
            available={str(p["id"]) for p in self.projects()}
            if any(str(key) not in available or type(value) is not str or value not in memory_context.RELEVANCE for key,value in project_relevance.items()):
                raise ValueError("Elige una prioridad válida para proyectos existentes.")
            project_relevance={str(key):value for key,value in project_relevance.items()}
        return subgroup, project_relevance

    def save_note(self, project_id, title, body, approved=False, note_id=None, always_use=None, source=None, category=None, subgroup=None, project_relevance=None):
        if always_use is not None and type(always_use) is not bool:
            raise ValueError("Incluir siempre debe ser verdadero o falso.")
        if category is not None and category not in memory_context.CATEGORIES:
            raise ValueError("Elige una categoría de memoria válida.")
        subgroup, project_relevance = self.note_organization(subgroup,project_relevance)
        if project_id is not None:
            self.project(project_id)
        if not title.strip() or not body.strip():
            raise ValueError("La nota necesita título y contenido.")
        with self.connection() as db:
            if note_id is not None:
                previous = db.execute("SELECT body,updated_at FROM notes WHERE id=?", (note_id,)).fetchone()
                if previous is None:
                    raise ValueError("La nota ya no existe.")
                changed = previous["body"] != body.strip()
                result = db.execute("UPDATE notes SET project_id=?,title=?,body=?,approved=?,updated_at=? WHERE id=?",
                                    (project_id, title.strip(), body.strip(), int(approved), now() if changed else previous["updated_at"], note_id))
                if result.rowcount == 0:
                    raise ValueError("La nota ya no existe.")
                if always_use is not None:
                    db.execute("INSERT INTO note_context(note_id,always_use) VALUES(?,?) ON CONFLICT(note_id) DO UPDATE SET always_use=excluded.always_use", (note_id,int(always_use)))
                if changed:
                    db.execute("INSERT INTO note_context(note_id,fact_key) VALUES(?,?) ON CONFLICT(note_id) DO UPDATE SET fact_key=excluded.fact_key,fact_priority=1", (note_id,memory_context.personal_fact(body)))
                if category is not None:
                    db.execute("INSERT INTO note_context(note_id,category) VALUES(?,?) ON CONFLICT(note_id) DO UPDATE SET category=excluded.category", (note_id,category))
                if subgroup is not None:
                    db.execute("INSERT INTO note_context(note_id,subgroup) VALUES(?,?) ON CONFLICT(note_id) DO UPDATE SET subgroup=excluded.subgroup",(note_id,subgroup))
                if project_relevance is not None:
                    db.execute("INSERT INTO note_context(note_id,project_relevance) VALUES(?,?) ON CONFLICT(note_id) DO UPDATE SET project_relevance=excluded.project_relevance",(note_id,json.dumps(project_relevance,sort_keys=True)))
                return note_id
            note_id = db.execute("INSERT INTO notes(project_id,title,body,approved,updated_at) VALUES(?,?,?,?,?)",
                                 (project_id, title.strip(), body.strip(), int(approved), now())).lastrowid
            db.execute("INSERT INTO note_context(note_id,always_use,source,fact_key,category,subgroup,project_relevance) VALUES(?,?,?,?,?,?,?)", (note_id,int(bool(always_use)),source or "Escrita en DOBBY.",memory_context.personal_fact(body),category or "otros",subgroup,json.dumps(project_relevance or {},sort_keys=True)))
            return note_id

    def delete_note(self, note_id):
        with self.connection() as db:
            db.execute("DELETE FROM notes WHERE id=?", (note_id,))

    def prepare(self, project_id, task, mode=AUTOMATIC, provider=AUTOMATIC, note_ids=(), details="", memory_mode="auto", memory_query="", custom_mode=None):
        project = self.project(project_id)
        if not isinstance(task, str) or not task.strip():
            raise ValueError("Escribe una tarea para preparar el contexto.")
        routing = resolve_routing(task, mode, provider)
        mode, provider = routing["mode"], routing["provider"]
        memory = memory_context.select(self.notes(project_id), note_ids, task, memory_mode, memory_query, context_project=project, projects=self.projects())
        selected = [note for note in memory["items"] if note["selection"] == "manual"]
        automatic = [note for note in memory["items"] if note["selection"] != "manual"]
        requested = {note["id"] for note in memory["items"]}
        missing = []
        if mode == "Desarrollo" and words(task) & {"error", "traceback", "bug", "falla", "debug", "depurar", "corrige"} and not details.strip():
            missing.append("Pega el código, el error completo y qué esperabas que ocurriera en Datos de la tarea.")
        if len(task.strip()) < 12:
            missing.append("Explica qué resultado necesitas y con qué datos cuentas.")
        instructions = {
            "General": "Responde a la tarea de forma directa y útil. Usa los datos aportados y señala la información que falte sin asumir que es un ejercicio o una tarea de programación.",
            "Estudio": "Guíame con una pista y una pregunta a la vez. No des la solución completa salvo que la solicite explícitamente.",
            "Desarrollo": "Propón un cambio pequeño y explica cómo comprobar su comportamiento. Señala los datos que falten.",
            "Escritura": "Redacta con claridad y conserva los hechos aportados. No inventes logros, cifras ni experiencias.",
        }
        # 0.1.75: a subproject says where it is (Maestría › Estadística), and its project above's goal comes too.
        chain = self.project_chain(project_id) if project.get("parent_id") else [project]
        place = "\n".join([" › ".join(item["name"] for item in chain), *(f"Dentro de «{item['name']}»: {item['goal']}" for item in chain[:-1])])
        # 0.1.75: a custom mode (workbench/modes.py) replaces the usual way of working with the owner's own rules.
        if custom_mode:
            way = (f"# Forma de trabajar: modo «{custom_mode['name']}»\n{{{{owner}}}} eligió este modo para este mensaje y escribió sus reglas. "
                   "Respétalas por encima de cualquier otra forma de trabajar; si antes en el chat había otro modo, ya no aplica.\n"
                   + custom_mode["rules"].strip())
        else:
            way = f"# Forma de trabajar\n{instructions[mode]}"
        sections = [f"# Proyecto\n{place}\n{project['goal']}", way]
        if selected:
            notes_text = "\n\n".join(f"## {n['title']}\n{n['body']}" for n in selected)
            sections.append(f"# Memoria elegida por el usuario\n{notes_text}")
        replay_sections = list(sections)
        if automatic:
            sections.append(memory_context.automatic_text(automatic))
        # 0.1.68: what the owner saved in the project (instructions and files). Only in this message, never in the
        # replayed history: every message carries the current version once.
        knowledge = None if project.get("kind") == "general" else self.knowledge.context(project_id, task + "\n" + (memory_query or ""))
        if knowledge:
            sections.append(knowledge["text"])
        sections.append(f"# Tarea\n{task.strip()}")
        replay_sections.append(f"# Tarea\n{task.strip()}")
        if details.strip():
            sections.append(f"# Datos de la tarea\n{details.strip()}")
            replay_sections.append(f"# Datos de la tarea\n{details.strip()}")
        if missing:
            sections.append("# Información pendiente\n" + "\n".join(missing))
        prompt = "\n\n".join(sections)
        return {
            "project_id": project_id, "task": task.strip(), **routing,
            "note_ids": sorted(requested), "manual_note_ids": sorted(set(note_ids)) if memory_mode != "off" else [],
            "memory": memory, "knowledge": knowledge["summary"] if knowledge else None,
            "history_prompt": "\n\n".join(replay_sections), "prompt": prompt, "missing": missing,
            "recommendation": f"Completa los datos; después continúa en {provider} ({mode})." if missing else f"Continuar en {provider} ({mode}).",
            "characters": len(prompt), "estimated_tokens": (len(prompt) + 3) // 4,
            "input_tokens": None, "output_tokens": None, "cost_usd": None,
        }

    def suggest_notes(self, project_id, task):
        """Word matching suggests notes; it never selects them for the user."""
        query = words(task)
        matches = []
        for note in self.notes(project_id):
            if not note["approved"]:
                continue
            overlap = query & words(note["title"] + " " + note["body"])
            if overlap:
                matches.append({"id": note["id"], "score": len(overlap), "matched_words": sorted(overlap)})
        return sorted(matches, key=lambda m: (-m["score"], m["id"]))[:5]

    def save_packet(self, packet_id, packet):
        if not re.fullmatch(r"[0-9a-f-]{36}", packet_id):
            raise ValueError("Identificador de solicitud inválido.")
        with self.connection() as db:
            existing = db.execute("SELECT * FROM packets WHERE id=?", (packet_id,)).fetchone()
            if existing:
                expected = (packet["project_id"], packet["task"], packet["mode"], packet["provider"], packet["prompt"], json.dumps(packet["note_ids"]))
                actual = tuple(existing[k] for k in ("project_id", "task", "mode", "provider", "prompt", "note_ids"))
                if expected != actual:
                    raise ValueError("Este identificador ya corresponde a otra preparación.")
                return packet_id
            db.execute("INSERT INTO packets(id,project_id,task,mode,provider,prompt,note_ids,created_at) VALUES(?,?,?,?,?,?,?,?)",
                       (packet_id, packet["project_id"], packet["task"], packet["mode"], packet["provider"], packet["prompt"], json.dumps(packet["note_ids"]), now()))
        return packet_id

    def history(self, project_id):
        self.project(project_id)
        with self.connection() as db:
            return [dict(r) for r in db.execute("SELECT * FROM packets WHERE project_id=? ORDER BY created_at DESC LIMIT 100", (project_id,))]

    def record_response(self, packet_id, response, rating):
        if rating is not None and (type(rating) is not int or not 1 <= rating <= 5):
            raise ValueError("La valoración debe estar entre 1 y 5.")
        with self.connection() as db:
            result = db.execute("UPDATE packets SET response=?,rating=? WHERE id=?", (response, rating, packet_id))
            if not result.rowcount:
                raise ValueError("La preparación no existe.")

