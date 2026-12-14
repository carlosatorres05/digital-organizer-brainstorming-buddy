"""Acciones de DOBBY: lo que la IA que responde puede pedirle a la propia app.

Sirven con cualquier conexión, también con las que no tienen herramientas (Gemini). La IA
no toca nada: escribe al final de su respuesta un bloque como este

    ```dobby-accion
    {"accion": "pendiente_linkedin", "titulo": "...", "resumen": "..."}
    ```

y DOBBY (código local, sin consultar otro modelo) lo lee, lo valida, lo quita del texto que
ve the owner y lo convierte en una tarjeta bajo la respuesta. Al ejecutarse usa las mismas
funciones que los botones de la pantalla. No hay acciones para publicar, borrar datos,
enviar candidaturas ni cambiar el código.

Qué espera a the owner:
- «pendiente_linkedin» se hace sola en free mode aceptado (es reversible: Deshacer);
  en el modo normal espera un clic.
- «memoria» espera siempre su clic: lo que se guarda como memoria entra en respuestas
  futuras, y un texto escrito por una IA no se guarda como hecho sin que él lo confirme.
- «avance» (una línea en los avances del mes de Empleo) y «nota_proyecto» (una memoria de un
  proyecto de DOBBY) llegan desde la revisión de tus chats de ChatGPT y Claude (chat_imports.py)
  y también esperan su clic.
- «pasar_a» (0.1.82): la IA que contesta ve que otra de las IA de the owner lo haría mejor (fotos para
  Gemini, buscar o crear imágenes para ChatGPT, programar para Claude…) y le deja el encargo. Espera
  siempre su clic: entonces la pantalla lo manda como un mensaje nuevo de este chat a esa IA (con los
  archivos del mensaje de the owner), y chat.py marca la tarjeta como mandada cuando la respuesta llega.
  Si hace falta algo de fuera de DOBBY (el modo agente de ChatGPT que usa la computadora), «donde: app»
  le da a the owner el mensaje para copiar y la dirección de esa app. Nunca se manda solo.
"""
from __future__ import annotations

import json
import re
import unicodedata
import uuid

from workbench.core import is_small_talk
from workbench.memory_context import CATEGORIES

MAX_ACTIONS = 3
FENCE = "dobby-accion"
BLOCK = re.compile(r"```[ \t]*dobby[-_ ]acci[oó]n[ \t]*\r?\n(.*?)\r?\n?```[ \t]*", re.S | re.I)
NAMESPACE = uuid.UUID("5f2d7c1e-8a43-4f0e-9a51-6b2f0d3c9e17")
STATES = ("proposed", "done", "declined", "undone", "failed", "invalid")
AUTO_KINDS = ("pendiente_linkedin",)
LABELS = {"pendiente_linkedin": "Pendientes de posts de LinkedIn", "memoria": "Memoria", "avance": "Avances del mes", "nota_proyecto": "Nota de proyecto",
          "pasar_a": "Pasar a otra IA"}
# Pasar a otra IA (0.1.82): the three AIs of DOBBY, how an answer may name them, and their own apps outside DOBBY.
PROVIDERS = ("ChatGPT", "Claude", "Gemini")
PROVIDER_WORDS = {"chatgpt": "ChatGPT", "chat gpt": "ChatGPT", "chat": "ChatGPT", "gpt": "ChatGPT", "openai": "ChatGPT", "codex": "ChatGPT",
                  "claude": "Claude", "anthropic": "Claude", "claude code": "Claude",
                  "gemini": "Gemini", "google": "Gemini", "antigravity": "Gemini", "google gemini": "Gemini"}
APPS = {"ChatGPT": "https://chatgpt.com/", "Claude": "https://claude.ai/new", "Gemini": "https://gemini.google.com/app"}
MAX_HANDOFF = 6000
HANDOFF_WAITING = ("proposed", "failed", "declined")
CATEGORY_NAMES = {"trabajo": "trabajo", "escuela": "escuela", "vida personal": "vida_personal", "vida_personal": "vida_personal",
                  "personal": "vida_personal", "proyectos": "proyectos", "proyecto": "proyectos", "otros": "otros", "otro": "otros"}
# Words that make the guide worth its tokens in the normal mode. free mode always carries it.
TRIGGER = re.compile(r"link\w*d\s*[il]n|linkedin|pendiente|memoria|recuerd|\banota|\bapunta|\bposts?\b", re.I)

GUIDE = "\n".join((
    "## Acciones de DOBBY (sirven con cualquier conexión, también sin herramientas)",
    "Puedes pedirle a DOBBY, la app, que haga estas cosas por {{owner}}. Úsalas solo si él lo pide o lo aprueba claramente; si falta un dato, pregúntalo antes.",
    f"Escribe al final de tu respuesta un bloque por acción (máximo {MAX_ACTIONS}), exactamente con este formato:",
    "```dobby-accion",
    '{"accion": "pendiente_linkedin", "titulo": "Certificado Lean Six Sigma Green Belt", "resumen": "Qué hizo {{owner}}, cuándo y qué demuestra, solo con hechos del mensaje o los adjuntos."}',
    "```",
    "- pendiente_linkedin: añade un tema a sus pendientes de posts (Empleo → LinkedIn → Proyecto para el post). titulo hasta 140 caracteres; "
    "resumen de 10 a 3000 con toda la información importante y extra que {{owner}} dio (mensajes y adjuntos), comprobable y sin datos de contacto "
    "ni números de credencial. DOBBY guarda solo con el tema los archivos de su mensaje (PDF, imágenes, documentos) y los pasa al material del borrador. "
    "Si el tema ya existe, usa el mismo título: DOBBY le añade la información y los archivos sin repetirlo. No escribe ni publica el post.",
    '- memoria: {"accion": "memoria", "titulo": "...", "contenido": "...", "ambito": "proyecto" o "general", "categoria": "trabajo", "escuela", '
    '"vida personal", "proyectos" u "otros"}. Solo hechos que {{owner}} dijo. Siempre espera su confirmación.',
    "DOBBY quita el bloque de tu texto y muestra una tarjeta con el resultado. No afirmes que ya está hecho: di qué le pediste a DOBBY.",
    "No existen acciones para publicar, borrar ni enviar candidaturas. Para cambiar código o archivos hace falta {{free_mode}}: con tus herramientas o con las Manos de DOBBY.",
))

# The other AIs (0.1.82, pedido de the owner): each answer knows what the others do better and can hand them the job.
STRENGTHS = {
    "ChatGPT": "buscar en internet y comparar fuentes, crear imágenes, investigar opciones; en {{free_mode}} usa la computadora de {{owner}} "
               "con Computer Use (abrir apps y páginas, hacer clic y escribir, con su permiso por cada app)",
    "Claude": "programar y cambiar archivos o el código de DOBBY (en {{free_mode}} corre comandos y pruebas), textos largos y razonamiento con "
              "cuidado; también busca en internet",
    "Gemini": "ver y describir fotos, capturas y PDF con imágenes; una segunda opinión con su propia cuota, aparte de las otras dos",
}


def team_guide(provider, connected, task=""):
    """What the other AIs of the owner do better and how to hand them a job. None with one AI or for a greeting."""
    others = [name for name in PROVIDERS if name != provider and name in connected]
    if not others or is_small_talk(task or ""):
        return None
    lines = ["## Las otras IA de {{owner}} en DOBBY (pásales lo que hagan mejor que tú)",
             f"Ahora contestas tú ({provider}). Cada IA tiene su plan y su cuota. Para qué conviene cada una:"]
    lines += [f"- {name}: {STRENGTHS[name]}." for name in PROVIDERS if name in connected or name == provider]
    lines += [
        "Si otra lo haría claramente mejor (o tú no puedes hacerlo aquí), no lo hagas a medias: dile a {{owner}} en una línea a quién y por qué, "
        "y deja al final de tu respuesta este bloque (uno por respuesta como máximo):",
        "```dobby-accion",
        '{"accion": "pasar_a", "ia": "Gemini", "por_que": "Una línea para {{owner}}.", "mensaje": "El encargo completo para esa IA: qué hacer, '
        'con qué datos y qué entregar. Las fotos y archivos del mensaje de {{owner}} van solos."}',
        "```",
        "- DOBBY le pregunta a {{owner}}. Si dice que sí, se lo manda en este mismo chat (esa IA ve la conversación) y su respuesta sale aquí.",
        '- Si hace falta algo de fuera de DOBBY, añade "donde": "app": {{owner}} copia el mensaje y lo pega en esa app. '
        "Para usar la computadora, pásaselo a ChatGPT dentro de DOBBY y dile a {{owner}} que lo mande en {{free_mode}}.",
        "- No lo uses para lo que tú haces bien, nunca para ti misma y no se lo devuelvas a quien te lo pasó.",
    ]
    return "\n".join(lines)


def provider_named(value):
    plain = " ".join(_key(value or "").replace("-", " ").replace("_", " ").split())
    return PROVIDER_WORDS.get(plain) or next((name for name in PROVIDERS if plain == name.casefold()), None)


class ActionError(ValueError):
    """A public, fixed reason why an action could not be done."""


def wants_guide(task, persona):
    """Local rule: free mode always; the normal mode only when the message talks about these things."""
    if persona == "elfo":
        return True
    plain = unicodedata.normalize("NFKD", task or "").encode("ascii", "ignore").decode()
    return bool(TRIGGER.search(plain))


def _key(name):
    return unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().strip().casefold()


def _text(fields, *names):
    for name in names:
        value = fields.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _validate(raw):
    """One requested action, checked with fixed rules. Returns (action fields, problem)."""
    if not isinstance(raw, dict):
        return None, "El bloque no contiene un objeto JSON."
    fields = {_key(name): value for name, value in raw.items()}
    action, problem = _kind(fields)
    if action is not None and _text(fields, "fuente", "source"):
        action["source"] = _text(fields, "fuente", "source")[:200]  # Where it came from, e.g. «ChatGPT · chat · fecha».
    return action, problem


def _kind(fields):
    kind = _key(fields.get("accion") or fields.get("action") or fields.get("tipo") or "").replace(" ", "_").replace("-", "_")
    if kind in ("pendiente", "pendientes", "pendiente_linkedin", "linkedin", "post_pendiente"):
        title, summary = _text(fields, "titulo", "title", "tema"), _text(fields, "resumen", "summary", "descripcion", "contenido")
        if not 1 <= len(title) <= 140:
            return None, "El tema necesita un título de 1 a 140 caracteres."
        if not 10 <= len(summary) <= 3000:
            return None, "El tema necesita un resumen de 10 a 3000 caracteres."
        return {"kind": "pendiente_linkedin", "title": title, "body": summary}, None
    if kind in ("memoria", "memory", "recuerda", "nota"):
        title, body = _text(fields, "titulo", "title"), _text(fields, "contenido", "body", "texto", "resumen")
        if not 1 <= len(title) <= 160 or not 1 <= len(body) <= 4000:
            return None, "La memoria necesita un título (hasta 160 caracteres) y un contenido (hasta 4000)."
        scope = "global" if _key(fields.get("ambito") or "proyecto") in ("general", "global", "todas") else "project"
        category = CATEGORY_NAMES.get(_key(fields.get("categoria") or "otros").replace("_", " "), "otros")
        return {"kind": "memoria", "title": title, "body": body, "scope": scope, "category": category if category in CATEGORIES else "otros"}, None
    if kind in ("avance", "avances", "avance_del_mes", "avance_mes"):
        title, body = _text(fields, "titulo", "title", "proyecto"), _text(fields, "contenido", "resumen", "texto", "body")
        if not 1 <= len(title) <= 120 or len(body) > 400:
            return None, "El avance necesita un título (hasta 120 caracteres) y una línea de hasta 400."
        return {"kind": "avance", "title": title, "body": body}, None
    if kind in ("pasar_a", "pasar", "pasarle", "pasar_a_otra_ia", "mandar_a", "delegar", "handoff"):
        target = provider_named(_text(fields, "ia", "a", "para", "destino", "to", "modelo"))
        message, why = _text(fields, "mensaje", "message", "encargo", "texto", "tarea"), _text(fields, "por_que", "porque", "razon", "motivo", "why")
        outside = _key(fields.get("donde") or fields.get("where") or "dobby") in ("app", "fuera", "afuera", "su app", "aplicacion", "fuera de dobby")
        if target is None:
            return None, "Para pasarlo a otra IA hace falta «ia»: ChatGPT, Claude o Gemini."
        if not 10 <= len(message) <= MAX_HANDOFF:
            return None, f"El mensaje para {target} debe tener de 10 a {MAX_HANDOFF} caracteres."
        return {"kind": "pasar_a", "to": target, "title": f"Para {target}", "body": message, "why": why[:300], "where": "app" if outside else "dobby"}, None
    if kind in ("nota_proyecto", "nota_de_proyecto", "proyecto_nota", "decision", "idea_proyecto"):
        title, body, project = _text(fields, "titulo", "title"), _text(fields, "contenido", "body", "texto", "resumen"), _text(fields, "proyecto", "project")
        if not 1 <= len(title) <= 160 or not 1 <= len(body) <= 4000 or not 1 <= len(project) <= 80:
            return None, "La nota de proyecto necesita proyecto, título (hasta 160 caracteres) y contenido (hasta 4000)."
        return {"kind": "nota_proyecto", "title": title, "body": body, "project": project}, None
    return None, "DOBBY no tiene esa acción." if kind else "Falta el campo «accion»."


def extract(answer, *, automatic=False):
    """Split an answer into the text the owner reads and the actions it asks DOBBY for.

    Pure and local: no model, no database. Invalid blocks are kept as cards that say why,
    so nothing the AI asked for disappears silently.
    """
    if not isinstance(answer, str) or "```" not in answer:
        return answer, []
    actions = []
    for match in BLOCK.finditer(answer):
        body, problem = match.group(1).strip(), "El bloque no contiene un objeto JSON."
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed, problem = None, "El bloque no es JSON válido."
        items = parsed if isinstance(parsed, list) else [parsed] if parsed is not None else [None]
        for item in items:
            if len(actions) >= MAX_ACTIONS:
                break
            action, reason = _validate(item) if item is not None else (None, problem)
            identity = str(len(actions) + 1)
            if action is not None and action["kind"] == "pasar_a" and any(item.get("kind") == "pasar_a" for item in actions):
                action, reason = None, "Solo se puede pasar a otra IA una vez por respuesta."
            if action is None:
                actions.append({"id": identity, "kind": "invalida", "status": "invalid", "message": reason, "auto": False})
                continue
            action.update(id=identity, status="proposed", attempt=0, auto=automatic and action["kind"] in AUTO_KINDS)
            actions.append(action)
    if not actions:
        return answer, []
    text = BLOCK.sub("", answer)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text or "Le pedí a DOBBY lo que aparece abajo.", actions


def check_handoffs(actions, provider, connected, came_from=None):
    """The handoffs of an answer, checked against who answered and which AIs DOBBY has connected.

    Never to itself; never back to the AI that just handed the job over; to an AI that is not
    connected, it becomes a message to copy into that AI's own app."""
    for item in actions or []:
        if item.get("kind") != "pasar_a" or item.get("status") != "proposed" or item.get("where") != "dobby":
            continue
        if item["to"] == provider:
            item.update(status="invalid", message=f"Ya está contestando {provider}: no se pasa a sí misma.")
        elif came_from and item["to"] == came_from:
            item.update(status="invalid", message=f"{came_from} te lo acaba de pasar: no se le devuelve sin que {{{{owner}}}} lo pida.")
        elif item["to"] not in connected:
            item.update(where="app", note=f"{item['to']} no está conectada en DOBBY: copia el mensaje y pégalo en su app.")
    return actions


def handoff_source(store, project_id, conversation_id, handoff, request_id=None):
    """The card a handoff message answers: same project and chat, a «pasar_a» inside DOBBY still waiting
    (or already sent by this same request). Returns from, to, why and the ids; raises ValueError in words."""
    if not isinstance(handoff, dict) or not isinstance(handoff.get("action_id"), str) or not 1 <= len(handoff["action_id"]) <= 8:
        raise ValueError("El pase a otra IA no es válido.")
    try:
        source_id = str(uuid.UUID(str(handoff.get("request_id"))))
    except ValueError:
        raise ValueError("El pase a otra IA no es válido.") from None
    with store.connection() as db:
        row = db.execute("SELECT project_id,conversation_id,status,result FROM chat_requests WHERE id=?", (source_id,)).fetchone()
    if row is None or row["status"] != "complete" or row["project_id"] != project_id or row["conversation_id"] != conversation_id:
        raise ValueError("La respuesta que pedía pasarlo ya no está en este chat.")
    try:
        result = json.loads(row["result"] or "{}")
    except ValueError:
        result = {}
    action = next((item for item in result.get("dobby_actions") or [] if item.get("id") == handoff["action_id"]), None)
    if action is None or action.get("kind") != "pasar_a" or action.get("where") != "dobby":
        raise ValueError("Esa tarjeta no pide pasar el mensaje a otra IA de DOBBY.")
    if action.get("status") not in HANDOFF_WAITING and not (action.get("status") == "done" and request_id and action.get("sent") == request_id):
        raise ValueError(f"Ese mensaje ya se le mandó a {action.get('to')}.")
    return {"request_id": source_id, "action_id": action["id"], "from": result.get("provider"), "to": action["to"], "why": action.get("why") or ""}


def mark_sent(store, request_id, action_id, sent_id):
    """The handoff card says «Mandado» once the other AI's answer is saved."""
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT result FROM chat_requests WHERE id=?", (request_id,)).fetchone()
        result = json.loads(row["result"] or "{}") if row else {}
        for item in result.get("dobby_actions") or []:
            if item.get("id") == action_id and item.get("kind") == "pasar_a":
                item.update(status="done", sent=sent_id, message=None)
        if row:
            db.execute("UPDATE chat_requests SET result=? WHERE id=?", (json.dumps(result, ensure_ascii=False), request_id))


def summary(actions):
    """One line for the next turn, so the AI neither repeats nor contradicts what it asked."""
    asked = [f"{LABELS.get(item['kind'], item['kind'])} «{item.get('title', '')}»" for item in actions or [] if item.get("kind") in LABELS]
    if not asked:
        return ""
    return "[Acciones de DOBBY pedidas en esta respuesta: " + "; ".join(asked) + ". Su estado está en la tarjeta bajo la respuesta; no las repitas salvo que {{owner}} lo pida.]"


def public(actions, limit=MAX_ACTIONS):
    """Only recorded fields, as text and flags, for the screen."""
    rows = []
    for item in actions if isinstance(actions, list) else []:
        if not isinstance(item, dict) or item.get("status") not in STATES or not isinstance(item.get("id"), str):
            continue
        row = {"id": item["id"][:8], "kind": str(item.get("kind", ""))[:30], "label": LABELS.get(item.get("kind"), "Acción no válida"),
               "status": item["status"], "auto": item.get("auto") is True,
               "message": str(item["message"])[:300] if isinstance(item.get("message"), str) else None}
        for name, limit in (("title", 160), ("body", 4000)):
            if isinstance(item.get(name), str):
                row[name] = item[name][:limit]
        if item.get("kind") == "memoria":
            row["scope"], row["category"] = item.get("scope"), item.get("category")
        if isinstance(item.get("source"), str):
            row["source"] = item["source"][:200]
        if item.get("kind") == "nota_proyecto":
            row["project"] = str(item.get("project") or "")[:80]
        if item.get("kind") == "pasar_a":
            row.update(to=item.get("to"), why=str(item.get("why") or "")[:300], where=item.get("where"),
                       note=str(item["note"])[:300] if isinstance(item.get("note"), str) else None,
                       sent=item.get("sent") if isinstance(item.get("sent"), str) else None)
            row["body"] = str(item.get("body") or "")[:MAX_HANDOFF]
            if item.get("where") == "app":
                row["app"] = APPS.get(item.get("to"))
        if item.get("kind") == "pendiente_linkedin":
            row["existing"] = item.get("created") is False
            row["files"] = [str(name)[:180] for name in item.get("files") or []][:6]
            row["notes"] = [str(note)[:300] for note in item.get("notes") or []][:6]
        rows.append(row)
    return rows[:limit] or None


class DobbyActions:
    """Does what an answer asked, only when the owner (or free mode's acceptance) allows it."""

    def __init__(self, store, jobs, memory):
        # Factories, so the Empleo and memory services are only built when an action needs them.
        self.store, self.jobs, self.memory = store, jobs, memory

    def _load(self, request_id):
        with self.store.connection() as db:
            row = db.execute("SELECT project_id,result FROM chat_requests WHERE id=? AND status='complete'", (request_id,)).fetchone()
        if row is None:
            raise ActionError("Esa respuesta no existe.")
        try:
            result = json.loads(row["result"] or "{}")
        except ValueError:
            result = {}
        return row["project_id"], result

    def _save(self, request_id, action_id, change):
        """Write one action's new state inside a transaction, re-reading the latest result."""
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT result FROM chat_requests WHERE id=?", (request_id,)).fetchone()
            result = json.loads(row["result"] or "{}")
            for item in result.get("dobby_actions") or []:
                if item.get("id") == action_id:
                    item.update(change)
            db.execute("UPDATE chat_requests SET result=? WHERE id=?", (json.dumps(result, ensure_ascii=False), request_id))
        return public(result.get("dobby_actions"))

    def act(self, data):
        request_id, action_id, choice = data.get("request_id"), data.get("action_id"), data.get("choice")
        try:
            request_id = str(uuid.UUID(request_id)) if isinstance(request_id, str) else None
        except ValueError:
            request_id = None
        if request_id is None or not isinstance(action_id, str) or choice not in ("do", "no", "undo"):
            raise ActionError("La acción no es válida.")
        project_id, result = self._load(request_id)
        action = next((item for item in result.get("dobby_actions") or [] if item.get("id") == action_id), None)
        change = self.decide(request_id, project_id, action, choice, result)
        if change is None:
            return {"actions": public(result.get("dobby_actions"))}
        return {"actions": self._save(request_id, action_id, change)}

    def decide(self, request_id, project_id, action, choice, result):
        """What one answer (yes, no, undo) changes in an action: the fields to store, or None.

        Shared by the cards under chat answers and those of the review of imported chats."""
        if action is None or action.get("status") == "invalid":
            raise ActionError("Esa acción no existe.")
        status = action.get("status")
        if choice == "no":
            if status not in ("proposed", "failed"):
                raise ActionError("Esa acción ya no está esperando respuesta.")
            return {"status": "declined", "message": None}
        if choice == "do":
            if status == "done":
                return None
            if action.get("kind") == "pasar_a" and action.get("where") != "app":
                raise ActionError("Esto se manda con el botón de la tarjeta: DOBBY lo envía como un mensaje nuevo de este chat.")
            try:
                done = self._do(request_id, project_id, action, result)
            except ActionError as error:
                return {"status": "failed", "message": str(error)}
            except ValueError as error:
                # The same validation the screen buttons use; its messages are public.
                return {"status": "failed", "message": str(error)[:300]}
            return {"status": "done", "message": None, **done}
        if status != "done":
            raise ActionError("Solo se puede deshacer una acción hecha.")
        self._undo(action)
        return {"status": "undone", "message": None, "attempt": int(action.get("attempt") or 0) + 1}

    def automatic(self, result):
        """After a send: do the actions free mode's acceptance already allows. Never raises."""
        if not isinstance(result, dict) or not result.get("dobby_actions"):
            return result
        changed = None
        for item in result["dobby_actions"]:
            if item.get("auto") and item.get("status") == "proposed":
                try:
                    changed = self.act({"request_id": result.get("id"), "action_id": item.get("id"), "choice": "do"})["actions"]
                except Exception:
                    continue
        if changed is not None:
            result = {**result, "dobby_actions": changed}
        return result

    def _identity(self, request_id, action):
        return uuid.uuid5(NAMESPACE, f"{request_id}:{action['id']}:{int(action.get('attempt') or 0)}")

    @staticmethod
    def _same_title(value):
        plain = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().casefold()
        return " ".join(re.sub(r"[«»\"'“”.:]", " ", plain).split())

    def _topic(self, jobs, title):
        """A pending topic with the same title, so a second request adds to it instead of repeating it."""
        with self.store.connection() as db:
            archived = {row["project_id"] for row in db.execute("SELECT project_id FROM job_posted_projects")}
        wanted = self._same_title(title)
        return next((item for item in (jobs.profile() or {}).get("projects") or []
                     if item.get("id") not in archived and self._same_title(item.get("title")) == wanted), None)

    def _do(self, request_id, project_id, action, result):
        if action["kind"] == "pasar_a":
            return {"copied": True}  # Only «donde: app» gets here: the owner copied it for that AI's own app.
        if action["kind"] == "pendiente_linkedin":
            jobs = self.jobs()
            existing = self._topic(jobs, action["title"])
            done = {"created": existing is None, "previous_summary": None}
            if existing is None:
                topic = "user-" + str(self._identity(request_id, action))
                jobs.editorial.add_project(action["title"], action["body"], identity=topic)
            else:
                topic = existing["id"]
                # New facts go into a topic DOBBY created (its summary); a profile project is never rewritten.
                with self.store.connection() as db:
                    db.execute("BEGIN IMMEDIATE")
                    row = db.execute("SELECT summary FROM job_portfolio_projects WHERE id=?", (topic,)).fetchone()
                    if row is not None and action["body"].strip() not in row["summary"]:
                        merged = row["summary"].rstrip() + "\n\nInformación extra: " + action["body"].strip()
                        if len(merged) <= 3000:
                            db.execute("UPDATE job_portfolio_projects SET summary=? WHERE id=?", (merged, topic))
                            done["previous_summary"] = row["summary"]
            # Every file of the message that asked goes with the topic, and into its open drafts.
            added, notes = jobs.topic_materials.add_from_chat(topic, project_id, result.get("attachments"),
                                                              f"{request_id}:{action['id']}:{int(action.get('attempt') or 0)}", jobs._now())
            if added:
                with self.store.connection() as db:
                    drafts = [row["id"] for row in db.execute("SELECT id FROM job_drafts WHERE project_id=? AND deleted_at IS NULL AND published_at IS NULL", (topic,))]
                for draft in drafts:
                    notes += jobs.topic_materials.copy_to_draft(jobs.materials, draft, topic, only={item["id"] for item in added})
            done.update(target=topic, files=[item["name"] for item in added], material_ids=[item["id"] for item in added], notes=notes[:6])
            return done
        if action["kind"] == "memoria":
            # The review of imported chats may name the DOBBY project a memory belongs to.
            project = action["project_id"] if type(action.get("project_id")) is int else project_id
            saved = self.memory().save({"id": str(self._identity(request_id, action)), "project_id": project, "scope": action.get("scope", "project"),
                                        "title": action["title"], "body": action["body"], "category": action.get("category", "otros")})
            return {"target": saved["id"]}
        if action["kind"] == "nota_proyecto":
            match = self.project_named(action.get("project"))
            title = action["title"] if match else f"{action.get('project')}: {action['title']}"[:160]
            saved = self.memory().save({"id": str(self._identity(request_id, action)), "project_id": match["id"] if match else project_id,
                                        "scope": "project" if match else "global", "title": title, "body": action["body"], "category": "proyectos"})
            return {"target": saved["id"], "project": match["name"] if match else action.get("project")}
        if action["kind"] == "avance":
            # One line in this month's «avances» of Empleo → Revisión de proyectos (up to 1500 characters).
            jobs = self.jobs()
            month, line = jobs.monthly.month(), ("- " + action["title"] + (": " + action["body"] if action.get("body") else ""))[:540]
            with self.store.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT body FROM job_monthly_notes WHERE month=?", (month,)).fetchone()
                body = row["body"] if row else ""
                if line not in body:
                    merged = (body.rstrip() + "\n" + line).strip()
                    if len(merged) > 1500:
                        raise ActionError("Los avances de este mes ya llegan a 1500 caracteres; edítalos en Empleo → Revisión de proyectos.")
                    db.execute("INSERT INTO job_monthly_notes VALUES(?,?,?) ON CONFLICT(month) DO UPDATE SET body=excluded.body,updated_at=excluded.updated_at",
                               (month, merged, jobs._now()))
            return {"target": month, "line": line}
        raise ActionError("DOBBY no tiene esa acción.")

    def project_named(self, name):
        """The DOBBY project (DOBBY, Rhythm Runner, History City…) with that name, ignoring accents and capitals."""
        wanted = self._same_title(name)
        return next((item for item in self.store.projects() if wanted and self._same_title(item["name"]) == wanted), None)

    def _undo(self, action):
        target = action.get("target")
        if action["kind"] == "pendiente_linkedin" and isinstance(target, str):
            jobs = self.jobs()  # Ensures the Empleo tables exist.
            if action.get("created") is False:
                # Added to a topic that already existed: only what this action added goes away.
                with self.store.connection() as db:
                    db.execute("BEGIN IMMEDIATE")
                    if action.get("previous_summary"):
                        db.execute("UPDATE job_portfolio_projects SET summary=? WHERE id=?", (action["previous_summary"], target))
                jobs.topic_materials.remove(ids=action.get("material_ids") or [])
                return
            with self.store.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM job_drafts WHERE project_id=?", (target,)).fetchone():
                    raise ActionError("Ya hay un borrador de este tema (también cuenta Eliminados); quítalo desde LinkedIn.")
                db.execute("DELETE FROM job_portfolio_projects WHERE id=?", (target,))
                db.execute("DELETE FROM job_project_context WHERE project_id=?", (target,))
                db.execute("DELETE FROM job_posted_projects WHERE project_id=?", (target,))
            jobs.topic_materials.remove(topic_id=target)
            return
        if action["kind"] in ("memoria", "nota_proyecto") and type(target) is int:
            self.store.delete_note(target)
            return
        if action["kind"] == "avance" and isinstance(target, str) and isinstance(action.get("line"), str):
            jobs = self.jobs()
            with self.store.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT body FROM job_monthly_notes WHERE month=?", (target,)).fetchone()
                lines = (row["body"] if row else "").split("\n")
                if action["line"] not in lines:
                    raise ActionError("Ese avance ya no está tal cual; quítalo a mano en Empleo → Revisión de proyectos.")
                lines.remove(action["line"])
                db.execute("UPDATE job_monthly_notes SET body=?,updated_at=? WHERE month=?", ("\n".join(lines).strip(), jobs._now(), target))
            return
        raise ActionError("Esta acción no se puede deshacer.")
