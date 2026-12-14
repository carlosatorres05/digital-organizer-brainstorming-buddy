"""Project-scoped chat persistence; provider access is injected for testing."""
from __future__ import annotations

import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
import re
import subprocess
import threading
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from workbench import capabilities as abilities, chat_imports, chat_references, dobby_actions, elf, elf_hands, image_need, memory_context, project_knowledge, self_knowledge, web_need
from workbench.activity import Activity
from workbench.core import AUTOMATIC, PROVIDERS, WEIGHTS, is_large, is_small_talk, now, preferred_provider, resolve_routing, task_weight
from workbench.attachments import AttachmentError, AttachmentStore, MAX_ATTACHMENTS, attachment_id, image_inputs, public_attachment
from workbench.quota import THRESHOLD, QuotaAccountUnverified, QuotaPolicy, minimum_remaining, public_quota_usage, quota_snapshot, quota_usage
from workbench import stats

EXPECTED_AUTH = {"ChatGPT": "chatgpt", "Claude": "claude_subscription", "Gemini": "google_ai_subscription"}
# 0.1.100: any of them may also be connected with an API key that its owner pasted in DOBBY (api_keys.py).
# An official program that fell back to a key by itself ("api_key") is still refused: it would charge without asking.
API_KEY_AUTH = "dobby_api_key"


def auth_ok(name, auth_type):
    return auth_type in (EXPECTED_AUTH.get(name), API_KEY_AUTH)
AUTO_EFFORTS = {"light": "low", "heavy": "high"}  # A normal task keeps the model's default.
WEIGHT_REASONS = {"light": "es una tarea corta y sencilla", "normal": "es una tarea normal", "heavy": "es una tarea exigente"}
# «free mode»: which connection changes DOBBY best. Claude can also run commands and the tests;
# ChatGPT reads and edits files. Gemini works through DOBBY's hands, one query per round.
ELF_ORDER = ("Claude", "ChatGPT")
COMFORT = 25  # Quota left (%) that counts as room to spare for a job of several steps.
# Local rule: words that mean the message asks to change files, code or DOBBY itself.
SELF_WORK = re.compile(r"c[oó]digo|archivo|carpeta|\bedit|modific|arregl|corrig|configur|\bajust|\bcambia|programa|funci[oó]n|\bbug|\berror|"
                       r"interfaz|bot[oó]n|pantalla|dise[nñ]o|\bestilo|\bcss\b|python|javascript|\.(py|js|css|html|md|json)\b|"
                       r"a ti mismo|a s[ií] mismo|tu c[oó]digo|\blee\b|\bleer\b|\brevisa", re.I)
TOKEN_FIELDS = {"total": "totalTokens", "input": "inputTokens", "output": "outputTokens",
                "reasoning": "reasoningOutputTokens", "cached_input": "cachedInputTokens",
                "cache_write_input": "cacheWriteInputTokens"}


def measured_usage(value):
    if not isinstance(value, dict):
        return None
    result = {key: value[key] for key in TOKEN_FIELDS.values() if type(value.get(key)) is int and value[key] >= 0}
    return result or None


def request_identity(request):
    """Authorization may expire; it must never turn a recovered action into new work."""
    return {key: ("local-v1" if key=="elf_access" else value) for key,value in request.items()}


def latest_thought(text):
    """The newest line of a model's thinking summary, short enough for the status line."""
    titles = re.findall(r"\*\*(.+?)\*\*", text)
    lines = [line.strip(" *#-_") for line in text.splitlines() if line.strip(" *#-_")]
    latest = titles[-1] if titles else lines[-1] if lines else ""
    return latest if len(latest) <= 110 else latest[:109].rstrip() + "…"


MAX_THOUGHT = 20000


def add_thought(thought, piece):
    """Keep the start of a long thinking summary; the status line shows the newest part."""
    return thought if len(thought) >= MAX_THOUGHT else (thought + str(piece or ""))[:MAX_THOUGHT]


def thought_status(name, text):
    note = latest_thought(text)
    return f"{name} está pensando: {note}" if note else f"{name} está pensando…"


TIERS = ("light", "normal", "heavy")


def auto_model(configuration, weight):
    """Pick from the live catalog. A connection without tiers keeps its default model.

    When the exact level is missing (Gemini has no light model), the closest one is used,
    the lighter one on a tie, so a light task never jumps to the largest model.
    """
    default = configuration.get("default_model")
    rows = [item for item in configuration.get("models", [])
            if not item.get("needs_credits") and not item.get("hidden") and item.get("tier") in TIERS]
    if weight not in TIERS or not rows:
        return default
    target = TIERS.index(weight)
    return min(rows, key=lambda item: (abs(TIERS.index(item["tier"]) - target), TIERS.index(item["tier"])))["id"]


# What keeps a chat together when another AI answers (0.1.60). Every AI gets the latest messages in full with who
# wrote each answer, the older turns in one line each, and, when the owner answers what the last AI asked, a note.
RECENT_MESSAGES, EARLIER_TURNS, EARLIER_CHARS = 10, 30, 6000
WAITING_CUES = re.compile(r"[¿?]|\b(dime|avísame|confirma|confírmame|decide|elige|prefieres|quieres que|necesito que|apruebes|apruébalo)\b", re.I)


def who_answered(result):
    """«Claude en free mode»: who wrote an answer, for the AI that reads the chat later."""
    return (result.get("provider") or "otra IA") + (" en {{free_mode}}" if result.get("persona") == "elfo" else "")


def waiting_on_carlos(previous):
    """The last answer ended waiting for the owner: a question or a decision in its last paragraph, or an free mode
    libre permission that he declined or did not answer in time."""
    if any(isinstance(item, dict) and item.get("outcome") in ("unanswered", "declined") for item in previous.get("actions") or []):
        return True
    last = str(previous.get("answer") or "").strip().rsplit("\n\n", 1)[-1][-600:]
    return bool(WAITING_CUES.search(last))


def reply_note(previous):
    """Told to whichever AI answers the owner's reply, so «sí, sigue» makes sense even to an AI that was not there."""
    last = " ".join(str(previous.get("answer") or "").strip().rsplit("\n\n", 1)[-1].split())[:600]
    pending = [f"{item.get('tool')} {item.get('target')}" for item in previous.get("actions") or []
               if isinstance(item, dict) and item.get("outcome") in ("unanswered", "declined")][:5]
    note = f"[Contexto de DOBBY: la respuesta anterior de este chat la dio {who_answered(previous)} y terminó esperando a {{{{owner}}}}"
    if last:
        note += f": «{last}»"
    if pending:
        note += ". Pidió permiso para esto y no se hizo: " + "; ".join(pending)
    return note + ". Este mensaje de {{owner}} le responde: sigue desde ahí con lo que dice el historial, aunque seas otra IA.]"


def one_line(text, size):
    text = " ".join(str(text or "").split())
    return text if len(text) <= size else text[:size - 1].rstrip() + "…"


def public_custom_mode(value):
    """The custom mode a message used (0.1.75): its name and icon as they were then, never the rules."""
    if not isinstance(value, dict) or type(value.get("id")) is not int or not isinstance(value.get("name"), str):
        return None
    return {"id": value["id"], "name": value["name"][:40], "icon": value["icon"][:8] if isinstance(value.get("icon"), str) else ""}


def stored_result(value):
    try:
        result = json.loads(value) if isinstance(value, str) else value
    except (ValueError, TypeError):
        return {}
    return result if isinstance(result, dict) else {}


def message_metadata(result, model=None, effort=None):
    """Recover only recorded facts; old request hashes cannot reveal selections."""
    def automatic(name):
        value = result.get(name)
        return value if type(value) is bool else None

    def requested(name, auto_name, resolved_name):
        if isinstance(result.get(name), str):
            return result[name]
        flag = automatic(auto_name)
        if flag is True:
            return AUTOMATIC
        return result.get(resolved_name) if flag is False else None

    seconds = result.get("response_seconds")
    return {"thought": result["thought"] if isinstance(result.get("thought"), str) else None,
            "response_seconds": seconds if type(seconds) is int and seconds >= 0 else None,
            "usage": measured_usage(result.get("usage")), "quota_usage": public_quota_usage(result.get("quota_usage")),
            "memory": result.get("memory") if isinstance(result.get("memory"), dict) else None,
            "persona": result.get("persona") if result.get("persona") in self_knowledge.PERSONAS else None,
            "custom_mode": public_custom_mode(result.get("custom_mode")),
            "actions": public_actions(result.get("actions")), "undo": public_undo(result.get("undo")),
            "dobby_actions": dobby_actions.public(result.get("dobby_actions")),
            "imported_chats": chat_imports.public_sources(result.get("imported_chats")),
            "knowledge": project_knowledge.public_used(result.get("knowledge")),
            "web": public_web(result.get("web")),
            "image": public_image(result.get("image")),
            "images": [public_attachment(item) for item in result.get("images") or [] if isinstance(item, dict) and item.get("id")][:4],
            "routing": {"requested_mode": requested("requested_mode", "auto_mode", "mode"),
                        "mode": result.get("mode"), "auto_mode": automatic("auto_mode"),
                        "requested_provider": requested("requested_provider", "auto_provider", "provider"),
                        "provider": result.get("provider"), "auto_provider": automatic("auto_provider"),
                        "reason": result.get("reason")},
            "configuration": {"requested_model": requested("requested_model", "auto_model", "model"),
                              "model": result.get("model", model), "auto_model": automatic("auto_model"),
                              "requested_effort": requested("requested_effort", "auto_effort", "effort"),
                              "effort": result.get("effort", effort), "auto_effort": automatic("auto_effort"),
                              "catalog_default_model": result.get("catalog_default_model"),
                              "model_default_effort": result.get("model_default_effort"),
                              "reason": result.get("configuration_reason")}}


def public_actions(value):
    """What «free mode» did in an answer: only the recorded fields, as text and flags."""
    rows = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, dict) and all(isinstance(item.get(name), str) for name in ("kind", "tool", "target", "outcome")):
            rows.append({"kind": item["kind"][:20], "tool": item["tool"][:60], "target": item["target"][:500], "outcome": item["outcome"][:20],
                         "ok": item["ok"] if type(item.get("ok")) is bool else None})
    return rows[:elf.MAX_ACTIONS] or None


def public_image(value):
    """Whether this answer made the image it was asked for, or why not."""
    if not isinstance(value, dict):
        return None
    made = value.get("made")
    clean = lambda item, size: item[:size] if isinstance(item, str) else None
    return {"made": made if type(made) is int and made >= 0 else 0, "missing": clean(value.get("missing"), 300), "revised_prompt": clean(value.get("revised_prompt"), 600)}


def public_web(value):
    """The internet search of one answer: why, how many searches and what was searched."""
    if not isinstance(value, dict):
        return None
    clean = lambda item, size: item[:size] if isinstance(item, str) else None
    queries = value.get("queries") if isinstance(value.get("queries"), list) else []
    searches = value.get("searches")
    helper = value.get("helper") if isinstance(value.get("helper"), dict) else None
    return {"reason": clean(value.get("reason"), 200), "missing": clean(value.get("missing"), 300),
            "searches": searches if type(searches) is int and searches >= 0 else 0,
            "queries": [item[:300] for item in queries[:10] if isinstance(item, str)],
            "helper": {"provider": clean(helper.get("provider"), 40), "model": clean(helper.get("model"), 80),
                       "usage": measured_usage(helper.get("usage"))} if helper else None}


def public_undo(value):
    if not isinstance(value, dict):
        return None
    return {"available": value.get("available") is True, "done": value.get("done") is True,
            "restored": value["restored"] if type(value.get("restored")) is int else None,
            "skipped": [str(item)[:400] for item in value.get("skipped", [])][:20] if isinstance(value.get("skipped"), list) else []}


MAX_BUDGET = 30  # The most a single message may be allowed to spend, in points of the plan's window.


class ChatError(Exception):
    """Only deliberately public messages may cross the HTTP boundary."""
    def __init__(self, message, status=503, payload=None):
        super().__init__(message)
        self.status = status
        # kind/provider/task_id (0.1.52): what failed, so the interface can say what to do and the owner can find it in logs/tareas.log.
        self.payload = {key: value for key, value in (payload or {}).items() if key in ("code", "plan", "retry", "kind", "provider", "task_id")}


# Failed tasks (0.1.52): one line per failure in logs/tareas.log, with the task id the interface shows.
# Without start_task_log (tests, scripts) nothing is written anywhere.
TASK_LOG = logging.getLogger("dobby.tareas")
TASK_LOG.addHandler(logging.NullHandler())
# Not failures of a task: the quota question, «ya está en curso» and «vuelve a activar free mode» only ask the owner to wait or decide.
NOT_FAILURES = {"quota_confirmation_required", "chat_pending", "elf_access_expired"}


def start_task_log(folder):
    """Called once by app.py: logs/ is outside data/ and is neither backed up nor uploaded to GitHub."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = str((folder / "tareas.log").resolve())
    if any(getattr(item, "baseFilename", None) == target for item in TASK_LOG.handlers):
        return
    handler = RotatingFileHandler(target, maxBytes=512_000, backupCount=2, encoding="utf-8", delay=True)
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    TASK_LOG.addHandler(handler)
    TASK_LOG.setLevel(logging.INFO)


def error_chain(error):
    """The error and the ones behind it. A `raise ... from None` hides them on screen but keeps them here."""
    chain, current = [], error
    while current is not None and current not in chain and len(chain) < 4:
        chain.append(current)
        current = current.__cause__ or current.__context__
    return chain


def failure_kind(error, stopped=False):
    """Local rule, it reads the error and asks no AI: cancelled, timeout, tool, connection or provider."""
    text, chain = str(error).lower(), error_chain(error)
    if stopped or "detuvo" in text:
        return "cancelled"
    if getattr(error, "status", None) == 504 or "a tiempo" in text or any(isinstance(item, (TimeoutError, subprocess.TimeoutExpired)) for item in chain):
        return "timeout"
    if "herramienta" in text or "hook" in text:
        return "tool"
    lost = any(words in text for words in ("se perdió la conexión", "se cerró la conexión", "cerró el canal", "no se pudo iniciar"))
    if lost or any(isinstance(item, (ConnectionError, OSError)) for item in chain[1:]):
        return "connection"
    return "provider"


def technical_cause(error):
    """Type, text and where it was raised, for each error in the chain; never the prompt or a command line."""
    parts = []
    for item in error_chain(error):
        frames = traceback.extract_tb(item.__traceback__) if item.__traceback__ else []
        where = f" en {Path(frames[-1].filename).name}:{frames[-1].lineno} ({frames[-1].name})" if frames else ""
        if isinstance(item, (subprocess.TimeoutExpired, subprocess.CalledProcessError)):
            text = f"tras {item.timeout} s" if isinstance(item, subprocess.TimeoutExpired) else f"código {item.returncode}"
        else:
            text = " ".join(str(item).split())[:300]
        status = f" [{item.status}]" if isinstance(getattr(item, "status", None), int) else ""
        parts.append(f"{type(item).__name__}{status}" + (f": {text}" if text else "") + where)
    return " ← ".join(parts)


def log_failure(task_id, provider, kind, error, note=""):
    TASK_LOG.warning("tarea=%s proveedor=%s tipo=%s causa=%s%s", task_id, provider or "-", kind, technical_cause(error), f" · {note}" if note else "")


def identifier(value, name):
    if not isinstance(value, str):
        raise ValueError(f"El campo {name} debe ser un UUID.")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError):
        raise ValueError(f"El campo {name} debe ser un UUID.") from None
    if str(parsed) != value.lower():
        raise ValueError(f"El campo {name} debe ser un UUID.")
    return str(parsed)


def corner_permission(permission):
    """The question of free mode, short enough for Dobby in the corner, to answer it there (0.1.56).
    It carries what the owner needs to decide: the command or the file, and the start of a change."""
    return {"id": permission.get("id"), "title": str(permission.get("title") or ""), "provider": permission.get("provider"),
            "kind": permission.get("kind"), "command": (permission.get("command") or "")[:1200] or None,
            "target": (permission.get("target") or "")[:300] or None, "note": (permission.get("note") or "")[:200] or None,
            "warning": permission.get("warning"), "folder": bool(permission.get("folder")), "inside": permission.get("inside"),
            "diff": [{"mark": row.get("mark"), "text": str(row.get("text") or "")[:160]} for row in (permission.get("diff") or [])[:8]],
            "diff_cut": bool(permission.get("diff_cut")) or len(permission.get("diff") or []) > 8}


class ChatService:
    def __init__(self, store, provider=None, clock=None, metadata_wait_seconds=1.0, *, providers=None, classifier=None):
        self.store = store
        self.classifier = classifier
        self._progress = {}  # What each request in flight is doing, for the status line.
        self._progress_lock = threading.Lock()
        self.activity = Activity()  # What the AIs are doing now, for Dobby in the corner (0.1.53); memory only.
        if providers is not None and provider is not None:
            raise ValueError("Usa provider o providers, no ambos.")
        if providers is not None:
            self.providers = dict(providers)
        elif provider is not None:
            self.providers = {"ChatGPT": provider}
        else:
            from workbench.local_model import LocalClassifier
            from workbench import connections
            self.classifier = classifier or LocalClassifier()
            # 0.1.100: each one with its official program (as always), an API key in .env, or off.
            self.providers = connections.build(store, self_knowledge.ROOT / ".env", Path(store.path).parent)
        if any(name not in EXPECTED_AUTH for name in self.providers):
            raise ValueError("El registro contiene una conexión no implementada.")
        # Kept for existing integrations that inject a single ChatGPT adapter.
        self.provider = self.providers.get("ChatGPT")
        self.attachments = AttachmentStore(store)
        # «free mode»: the rules, the questions waiting for the owner and the copies for undoing.
        self.elf = elf.Workshop(self_knowledge.ROOT, Path(store.path).parent)
        self.quota = QuotaPolicy(store, clock)
        self._metadata_lock = threading.Lock()
        self._metadata_workers = {}
        self._metadata_wait_seconds = max(0, min(1, metadata_wait_seconds))
        with store.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS chat_conversations (
                    id TEXT PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
                    title TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chat_requests (
                    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES chat_conversations(id),
                    project_id INTEGER NOT NULL REFERENCES projects(id), fingerprint TEXT NOT NULL,
                    status TEXT NOT NULL, result TEXT, public_error TEXT, error_status INTEGER,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chat_messages (
                    id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES chat_requests(id),
                    conversation_id TEXT NOT NULL REFERENCES chat_conversations(id),
                    project_id INTEGER NOT NULL REFERENCES projects(id), role TEXT NOT NULL,
                    content TEXT NOT NULL, context TEXT NOT NULL, model TEXT NOT NULL,
                    effort TEXT, created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS chat_messages_conversation
                    ON chat_messages(project_id, conversation_id, created_at);
                CREATE TABLE IF NOT EXISTS answer_ratings (
                    message_id TEXT PRIMARY KEY REFERENCES chat_messages(id), project_id INTEGER NOT NULL REFERENCES projects(id),
                    provider TEXT, rating TEXT NOT NULL, should_be TEXT, rated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chat_request_attachments (
                    request_id TEXT NOT NULL REFERENCES chat_requests(id), attachment_id TEXT NOT NULL REFERENCES attachments(id),
                    project_id INTEGER NOT NULL REFERENCES projects(id), ordinal INTEGER NOT NULL, snapshot_metadata TEXT NOT NULL,
                    PRIMARY KEY(request_id,attachment_id)
                );
            """)
            stats.ensure(db)
            stats.backfill(db)
        self.stats_folder = Path(store.path).parent / "estadisticas"
        self._write_stats()

    def _write_stats(self):
        """Weekly figures in data/estadisticas. A failure here never affects a message."""
        try:
            with self.store.connection() as db:
                stats.write_files(db, self.stats_folder)
        except Exception:
            pass

    def weekly_stats(self):
        with self.store.connection() as db:
            return stats.weekly(db)

    def _record_attempt(self, request, packet, provider, outcome, **fields):
        try:
            with self.store.connection() as db:
                stats.record(db, request["id"], now(), provider, outcome, mode=packet.get("mode"), weight=packet.get("task_weight"),
                             auto_provider=request["provider"] == AUTOMATIC, auto_model=request["model"] == AUTOMATIC, **fields)
        except Exception:
            pass

    @staticmethod
    def provider_name(requested=AUTOMATIC):
        if requested not in (AUTOMATIC, *PROVIDERS):
            raise ValueError("El destino no es válido.")
        # The catalog shown for Auto. The destination is chosen per message in _auto_destination.
        return "ChatGPT" if requested == AUTOMATIC else requested

    def _configuration(self, name):
        adapter = self.providers.get(name)
        if adapter is None:
            return {"available": False, "provider": name, "auth_type": None, "models": [], "default_model": None,
                    "message": f"{name} todavía no tiene una conexión disponible en DOBBY."}
        try:
            configuration = dict(adapter.config())
        except Exception:
            return {"available": False, "provider": name, "auth_type": None, "models": [], "default_model": None,
                    "message": f"No se pudo comprobar la conexión oficial de {name}."}
        if configuration.get("available") and (not auth_ok(name, configuration.get("auth_type")) or configuration.get("provider", name) != name):
            configuration.update(available=False, models=[], default_model=None,
                                 message=f"La autenticación disponible no corresponde a la conexión por suscripción de {name}.")
        configuration["provider"] = name
        return configuration

    def config(self, provider=AUTOMATIC):
        name = self.provider_name(provider)
        configuration = self._configuration(name)
        connections = [dict(configuration) if item == name else self._configuration(item) for item in self.providers]
        return {**configuration, "connections": connections}

    def conversations(self, project_id):
        if project_id == 0:
            # Chats: every project together, newest first, each with its project.
            with self.store.connection() as db:
                return [dict(row) for row in db.execute(
                    """SELECT c.id,c.title,c.created_at,c.updated_at,c.project_id,p.name AS project_name,p.kind AS project_kind
                       FROM chat_conversations c JOIN projects p ON p.id=c.project_id ORDER BY c.updated_at DESC LIMIT 200""")]
        self.store.project(project_id)
        with self.store.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT id,title,created_at,updated_at FROM chat_conversations WHERE project_id=? ORDER BY updated_at DESC LIMIT 100",
                (project_id,))]

    def open_conversation(self, conversation_id, project_id, title):
        """Create the conversation if it is not there yet (the phone's topics, 0.1.65); an existing one is left as it is."""
        conversation_id = identifier(conversation_id, "conversation_id")
        self.store.project(project_id)
        stamp = now()
        with self.store.connection() as db:
            db.execute("INSERT OR IGNORE INTO chat_conversations VALUES(?,?,?,?,?)", (conversation_id, project_id, str(title)[:100] or "Chat", stamp, stamp))

    def record_outside(self, request_id, conversation_id, project_id, task, answer, provider, model, at, reason=""):
        """Save a question and its answer that happened outside this PC (Gemini free on the phone, 0.1.65). No AI, no tokens.

        It is stored like any turn, so it shows in Chats and the next message in that conversation sees it. Idempotent by id.
        """
        request_id, conversation_id = identifier(request_id, "id"), identifier(conversation_id, "conversation_id")
        self.store.project(project_id)
        task, answer = str(task or "").strip()[:100000], str(answer or "").strip()[:100000]
        if not task or not answer:
            raise ValueError("Falta la pregunta o la respuesta.")
        stamp = str(at or "") or now()
        result = {"answer": answer, "provider": str(provider)[:80], "model": str(model)[:120], "effort": None, "source": "celular",
                  "reason": str(reason or "")[:300] or None}
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM chat_requests WHERE id=?", (request_id,)).fetchone():
                return False
            db.execute("INSERT OR IGNORE INTO chat_conversations VALUES(?,?,?,?,?)", (conversation_id, project_id, task[:100], stamp, stamp))
            db.execute("INSERT INTO chat_requests(id,conversation_id,project_id,fingerprint,status,result,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                       (request_id, conversation_id, project_id, "fuera:" + request_id, "complete", json.dumps(result, ensure_ascii=False), stamp, stamp))
            for role, content in (("user", task), ("assistant", answer)):
                db.execute("INSERT INTO chat_messages VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (request_id + ":" + role, request_id, conversation_id, project_id, role, content, content, result["model"], None, stamp))
            db.execute("UPDATE chat_conversations SET updated_at=MAX(updated_at,?) WHERE id=?", (stamp, conversation_id))
        return True

    def reference_outline(self, conversation_id):
        """A chat cut in paragraphs, for «Usar otro chat» (0.1.68). Any project; nothing is sent to an AI."""
        with self.store.connection() as db:
            return chat_references.outline(db, conversation_id)

    def move_conversation(self, conversation_id, project_id, draft_attachment_ids=()):
        """Put a chat in another project (0.1.68), with its messages, answers, ratings and files.

        A message still being answered cannot move. Files of the chat used by no other chat move with it; the
        copies of their details saved in each message are updated so their pictures keep opening. Files attached
        to the draft and not sent yet (draft_attachment_ids) can come along too."""
        conversation_id = identifier(conversation_id, "conversation_id")
        if type(project_id) is not int:
            raise ValueError("Elige a qué proyecto mover el chat.")
        target = self.store.project(project_id)
        if not isinstance(draft_attachment_ids, (list, tuple)) or len(draft_attachment_ids) > MAX_ATTACHMENTS:
            raise ValueError("Los archivos del borrador no son válidos.")
        drafts = [attachment_id(value) for value in draft_attachment_ids]
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT project_id, title FROM chat_conversations WHERE id=?", (conversation_id,)).fetchone()
            if row is None:
                raise ChatError("Ese chat todavía no tiene mensajes guardados.", 404)
            source = row["project_id"]
            if source == project_id:
                return {"conversation_id": conversation_id, "project_id": project_id, "moved": False, "attachments": 0}
            if db.execute("SELECT 1 FROM chat_requests WHERE conversation_id=? AND status='pending'", (conversation_id,)).fetchone():
                raise ChatError("Ese chat está esperando una respuesta. Muévelo cuando termine.", 409, {"code": "chat_pending"})
            requests = [r["id"] for r in db.execute("SELECT id FROM chat_requests WHERE conversation_id=?", (conversation_id,))]
            results = {r["id"]: stored_result(r["result"]) for r in db.execute("SELECT id, result FROM chat_requests WHERE conversation_id=?", (conversation_id,))}
            # The chat's files: attached to its messages, or pictures an AI made in it.
            files = {r["attachment_id"] for r in db.execute(
                "SELECT attachment_id FROM chat_request_attachments WHERE request_id IN (SELECT id FROM chat_requests WHERE conversation_id=?)", (conversation_id,))}
            for result in results.values():
                files |= {item["id"] for item in result.get("images") or [] if isinstance(item, dict) and isinstance(item.get("id"), str)}
            shared = {r["attachment_id"] for r in db.execute(
                "SELECT attachment_id FROM chat_request_attachments WHERE request_id NOT IN (SELECT id FROM chat_requests WHERE conversation_id=?)", (conversation_id,))}
            moving = sorted(files - shared)
            for value in drafts:
                used = db.execute("SELECT 1 FROM chat_request_attachments WHERE attachment_id=?", (value,)).fetchone()
                if not used and db.execute("SELECT 1 FROM attachments WHERE id=? AND project_id=?", (value, source)).fetchone():
                    moving.append(value)
            for value in moving:
                db.execute("UPDATE attachments SET project_id=? WHERE id=? AND project_id=?", (project_id, value, source))
            moved = set(moving)

            def retarget(item):
                if isinstance(item, dict) and item.get("id") in moved:
                    return {**item, "project_id": project_id}
                return item
            for request_id, result in results.items():
                if not result:
                    continue
                changed = dict(result)
                for key in ("attachments", "images"):
                    if isinstance(changed.get(key), list):
                        changed[key] = [retarget(item) for item in changed[key]]
                if changed != result:
                    db.execute("UPDATE chat_requests SET result=? WHERE id=?", (json.dumps(changed, ensure_ascii=False), request_id))
            for link in list(db.execute("SELECT request_id, attachment_id, snapshot_metadata FROM chat_request_attachments WHERE request_id IN "
                                        "(SELECT id FROM chat_requests WHERE conversation_id=?)", (conversation_id,))):
                snapshot = stored_result(link["snapshot_metadata"])
                db.execute("UPDATE chat_request_attachments SET project_id=?, snapshot_metadata=? WHERE request_id=? AND attachment_id=?",
                           (project_id, json.dumps(retarget(snapshot), ensure_ascii=False), link["request_id"], link["attachment_id"]))
            db.execute("UPDATE chat_conversations SET project_id=? WHERE id=?", (project_id, conversation_id))
            db.execute("UPDATE chat_requests SET project_id=? WHERE conversation_id=?", (project_id, conversation_id))
            db.execute("UPDATE chat_messages SET project_id=? WHERE conversation_id=?", (project_id, conversation_id))
            db.execute("UPDATE answer_ratings SET project_id=? WHERE message_id IN (SELECT id FROM chat_messages WHERE conversation_id=?)",
                       (project_id, conversation_id))
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_review_candidates'").fetchone():
                db.execute("UPDATE memory_review_candidates SET project_id=? WHERE conversation_id=?", (project_id, conversation_id))
        return {"conversation_id": conversation_id, "project_id": project_id, "from_project_id": source, "moved": True,
                "attachments": len(moved), "project_name": target["name"], "general": target.get("kind") == "general", "requests": len(requests)}

    def history(self, project_id, conversation_id=None):
        self.store.project(project_id)
        if conversation_id is not None:
            conversation_id = identifier(conversation_id, "conversation_id")
        with self.store.connection() as db:
            if conversation_id is None:
                row = db.execute("SELECT id FROM chat_conversations WHERE project_id=? ORDER BY updated_at DESC LIMIT 1", (project_id,)).fetchone()
                conversation_id = row["id"] if row else None
            if conversation_id is None:
                return {"conversation_id": None, "items": []}
            conversation = db.execute("SELECT project_id FROM chat_conversations WHERE id=?", (conversation_id,)).fetchone()
            if conversation is None or conversation["project_id"] != project_id:
                raise ValueError("La conversación no existe en este proyecto.")
            rows = list(db.execute("""SELECT id,role,content,model,effort,created_at,request_id,metadata,rating,should_be FROM (
                SELECT m.rowid AS sequence,m.id,m.role,m.content,m.model,m.effort,m.created_at,m.request_id,r.result AS metadata,a.rating,a.should_be
                FROM chat_messages m LEFT JOIN chat_requests r ON r.id=m.request_id AND r.project_id=m.project_id
                LEFT JOIN answer_ratings a ON a.message_id=m.id AND a.project_id=m.project_id
                WHERE m.project_id=? AND m.conversation_id=? ORDER BY m.rowid DESC LIMIT 200
            ) ORDER BY sequence""", (project_id, conversation_id)))
            items = []
            for row in rows:
                item = dict(row)
                request_id = item.pop("request_id")
                rating, should_be = item.pop("rating"), item.pop("should_be")
                metadata = stored_result(item.pop("metadata"))
                if item["role"] == "assistant":
                    metadata = self._recover_post_metadata(db, request_id, metadata)
                    item.update(message_metadata(metadata, item["model"], item["effort"]))
                    item["rating"] = {"value": rating, "should_be": should_be} if rating else None
                elif item["role"] == "user":
                    item["attachments"] = [public_attachment(value) for value in metadata.get("attachments", []) if isinstance(value, dict)]
                    references = chat_references.public(metadata.get("references"))
                    if references:
                        item["references"] = references
                    if isinstance(metadata.get("original_task"), str):
                        item["original_task"] = metadata["original_task"]
                    if isinstance(metadata.get("handoff"), dict):
                        item["handoff"] = {key: str(metadata["handoff"].get(key) or "")[:300] for key in ("from", "to", "why")}
                items.append(item)
            return {"conversation_id": conversation_id, "items": items}

    def rate(self, data):
        """the owner's one-tap rating of an answer (👍/👎 and, if 👎, where it should have gone).

        Kept for Auto to learn from later; today it is shown in Conexiones and nothing is decided with it.
        """
        project, message, value, should_be = data.get("project_id"), data.get("message_id"), data.get("rating"), data.get("should_be")
        if type(project) is not int or not isinstance(message, str) or value not in ("up", "down", None):
            raise ValueError("La valoración no es válida.")
        if should_be is not None and (value != "down" or should_be not in (*PROVIDERS, "igual")):
            raise ValueError("Solo una respuesta con 👎 puede decir a qué IA debió ir.")
        with self.store.connection() as db:
            row = db.execute("""SELECT m.role, r.result FROM chat_messages m JOIN chat_requests r ON r.id=m.request_id AND r.project_id=m.project_id
                                WHERE m.id=? AND m.project_id=?""", (message, project)).fetchone()
            if row is None or row["role"] != "assistant":
                raise ChatError("Esa respuesta no existe en este proyecto.", 404)
            provider = stored_result(row["result"]).get("provider")
            if value is None:
                db.execute("DELETE FROM answer_ratings WHERE message_id=? AND project_id=?", (message, project))
            else:
                db.execute("""INSERT INTO answer_ratings(message_id,project_id,provider,rating,should_be,rated_at) VALUES(?,?,?,?,?,?)
                              ON CONFLICT(message_id) DO UPDATE SET rating=excluded.rating, should_be=excluded.should_be, rated_at=excluded.rated_at""",
                           (message, project, provider if isinstance(provider, str) else None, value, should_be, now()))
        return {"message_id": message, "rating": {"value": value, "should_be": should_be} if value else None}

    def app_usage(self, at=None):
        """Read DOBBY's recorded usage independently of live account metadata."""
        checked = at or datetime.now(timezone.utc)
        since = checked - timedelta(days=7)
        with self.store.connection() as db:
            rows = list(db.execute("SELECT result FROM chat_requests WHERE status='complete' AND julianday(updated_at)>=julianday(?) AND julianday(updated_at)<=julianday(?)",
                                   (since.isoformat(), checked.isoformat())))
            counts = db.execute("""SELECT COUNT(*) AS messages,
                COALESCE(SUM(CASE WHEN m.role='user' THEN 1 ELSE 0 END),0) AS user_messages,
                COALESCE(SUM(CASE WHEN m.role='assistant' THEN 1 ELSE 0 END),0) AS assistant_messages
                FROM chat_messages m JOIN chat_requests r ON r.id=m.request_id AND r.project_id=m.project_id
                WHERE r.status='complete' AND julianday(r.updated_at)>=julianday(?) AND julianday(r.updated_at)<=julianday(?)""",
                                (since.isoformat(), checked.isoformat())).fetchone()
        sums = {key: 0 for key in TOKEN_FIELDS}
        known = {key: 0 for key in TOKEN_FIELDS}
        by_provider = {}
        for row in rows:
            result = stored_result(row["result"])
            usage = measured_usage(result.get("usage")) or {}
            if isinstance(result.get("provider"), str):
                # Per connection, so a card can show what DOBBY spent there even when the plan's percentage is unknown.
                entry = by_provider.setdefault(result["provider"][:20], {"requests": 0, "total_tokens": 0, "unknown": 0})
                entry["requests"] += 1
                if "totalTokens" in usage:
                    entry["total_tokens"] += usage["totalTokens"]
                else:
                    entry["unknown"] += 1
            for name, source in TOKEN_FIELDS.items():
                if source in usage:
                    sums[name] += usage[source]
                    known[name] += 1
        with self.store.connection() as db:
            for row in db.execute("SELECT provider, rating, should_be FROM answer_ratings WHERE julianday(rated_at)>=julianday(?) AND julianday(rated_at)<=julianday(?)",
                                  (since.isoformat(), checked.isoformat())):
                if not row["provider"]:
                    continue
                entry = by_provider.setdefault(row["provider"][:20], {"requests": 0, "total_tokens": 0, "unknown": 0})
                votes = entry.setdefault("ratings", {"up": 0, "down": 0, "should_be": {}})
                votes[row["rating"]] += 1
                if row["should_be"]:
                    votes["should_be"][row["should_be"]] = votes["should_be"].get(row["should_be"], 0) + 1
        unknown = {key: len(rows) - known[key] for key in TOKEN_FIELDS}
        app = {"period": "rolling_7_days", "scope": "dobby", "source": "dobby_recorded_usage",
               "since": since.isoformat(), "checked_at": checked.isoformat(), "completed_requests": len(rows),
               **dict(counts), "tokens": {key: sums[key] if known[key] and not unknown[key] else None for key in TOKEN_FIELDS},
               "known_tokens": {key: sums[key] if known[key] else None for key in TOKEN_FIELDS}, "unknown": unknown, "by_provider": by_provider}
        return app

    def usage(self, at=None):
        app = self.app_usage(at)
        checked_at = app["checked_at"]
        connections = []
        for provider in PROVIDERS:
            adapter = self.providers.get(provider)
            if adapter is None:
                limits = {"available": False, "connected": False, "provider": provider, "scope": "account", "source": None,
                          "checked_at": checked_at, "buckets": [], "message": "No hay una conexión de cuenta disponible en DOBBY."}
            else:
                try:
                    limits = dict(adapter.usage_limits())
                    limits["provider"] = provider
                except Exception:
                    limits = {"available": False, "connected": False, "provider": provider, "scope": "account", "source": None,
                              "checked_at": checked_at, "buckets": [], "message": f"No se pudo consultar la cuota de la cuenta de {provider}."}
            connections.append({"provider": provider, "connected": bool(limits.get("connected")),
                                "status": "connected" if limits.get("connected") else "unavailable" if adapter is not None else "not_connected", "limits": limits})
        return {"app": app, "connections": connections}

    def _continuity(self, project_id, conversation_id):
        """Replay actual saved context: the ten latest messages in full, each answer with who wrote it, and the
        turns before them in one line each (0.1.60), so any AI can follow what another one was doing here."""
        with self.store.connection() as db:
            rows = list(db.execute("SELECT m.role,m.content,m.context,r.result FROM chat_messages m LEFT JOIN chat_requests r ON r.id=m.request_id "
                                   "WHERE m.project_id=? AND m.conversation_id=? ORDER BY m.rowid DESC LIMIT ?",
                                   (project_id, conversation_id, RECENT_MESSAGES + 2 * EARLIER_TURNS)))
        result, size, kept = [], 0, 0
        for row in rows[:RECENT_MESSAGES]:
            text = row["context"]
            if size + len(text) > 60000:
                break
            item = {"role": row["role"], "content": text}
            if row["role"] == "assistant":
                item["respondió"] = who_answered(stored_result(row["result"]))
            result.append(item)
            size, kept = size + len(text), kept + 1
        lines, size = [], 0
        for row in rows[kept:]:  # Newest first: the oldest are the ones left out when it gets long.
            if row["role"] == "user":
                line = "{{owner}}: " + one_line(row["content"], 220)
            else:
                done = row["context"][len(row["content"]):].strip() if row["context"].startswith(row["content"]) else ""
                line = who_answered(stored_result(row["result"])) + ": " + one_line(row["content"], 280) + (" " + one_line(done, 200) if done else "")
            if size + len(line) > EARLIER_CHARS:
                break
            lines.append(line)
            size += len(line)
        if lines:
            result.append({"role": "resumen", "content": "Antes en este chat (lo más viejo primero, una línea por mensaje):\n" + "\n".join(reversed(lines))})
        return list(reversed(result))

    def _request(self, data):
        if not isinstance(data, dict):
            raise ValueError("La solicitud debe ser un objeto.")
        result = {"id": identifier(data.get("id"), "id"),
                  "conversation_id": identifier(data.get("conversation_id"), "conversation_id")}
        project_id = data.get("project_id")
        if type(project_id) is not int:
            raise ValueError("El campo project_id debe ser un entero.")
        self.store.project(project_id)
        result["project_id"] = project_id
        for name, default in (("task", None), ("details", ""), ("mode", AUTOMATIC),
                              ("provider", AUTOMATIC), ("model", AUTOMATIC), ("effort", AUTOMATIC)):
            value = data.get(name, default)
            if not isinstance(value, str):
                raise ValueError(f"El campo {name} debe ser texto.")
            result[name] = value.strip()
        for name in ("mode", "provider", "model", "effort"):
            result[name] = result[name] or AUTOMATIC
        if "original_task" in data:
            original = data["original_task"]
            if not isinstance(original, str):
                raise ValueError("El campo original_task debe ser texto.")
            if not original.strip() or len(original) > 100000:
                raise ValueError("El mensaje original debe contener texto y ocupar como máximo 100000 caracteres.")
            if original != result["task"]:
                result["original_task"] = original
        if self.provider_name(result["provider"]) not in self.providers and not (result["provider"] == AUTOMATIC and self.providers):
            raise ValueError("Ese destino no tiene una conexión de chat disponible. Elige una conexión disponible o Automático.")
        note_ids = data.get("note_ids", [])
        if not isinstance(note_ids, list) or any(type(item) is not int for item in note_ids):
            raise ValueError("La selección de notas no es válida.")
        result["note_ids"] = sorted(set(note_ids))
        # 0.1.65: search the internet because he asked with a button (the phone's 🌐), not only in words.
        if "web" in data and type(data["web"]) is not bool:
            raise ValueError("El campo web debe ser verdadero o falso.")
        if data.get("web") is True:
            result["web"] = True  # Only recorded when asked, so every earlier request keeps its identity.
        if data.get("memory_mode", "auto") not in ("auto", "manual", "off"):
            raise ValueError("El modo de memoria no es válido.")
        if "memory_mode" in data:
            result["memory_mode"] = data["memory_mode"]
        # 0.1.75: a custom mode (workbench/modes.py), with the owner's rules. Only recorded when chosen, so every
        # earlier request keeps its identity. It talks like Normal: never together with free mode.
        if data.get("custom_mode") is not None:
            if self_knowledge.persona(data.get("persona")) != "normal":
                raise ValueError("Un modo tuyo conversa como Normal: no va junto con {{free_mode}}.")
            self.store.modes.get(data["custom_mode"])
            result["custom_mode"] = data["custom_mode"]
        # Only «free mode» is recorded, so every ordinary request keeps its earlier identity.
        if self_knowledge.persona(data.get("persona")) != "normal":
            result["persona"] = data["persona"]
            if "elf_access" in data:
                if not isinstance(data["elf_access"],str) or not data["elf_access"] or len(data["elf_access"])>200:
                    raise ValueError("El permiso de {{free_mode}} no es válido.")
                result["elf_access"] = data["elf_access"]
        # Quota cap for this message (0.1.37), in points of the plan's window; 0 or absent = no cap and no subagents.
        budget = data.get("budget_percent", 0)
        if type(budget) is not int or not 0 <= budget <= MAX_BUDGET:
            raise ValueError(f"El tope de cuota del mensaje debe ser un entero de 0 a {MAX_BUDGET}.")
        if budget:
            result["budget_percent"] = budget  # Only recorded when set, so earlier requests keep their identity.
        ids = data.get("attachment_ids", [])
        if not isinstance(ids, list) or len(ids) > MAX_ATTACHMENTS:
            raise ValueError("Puedes incluir como máximo 6 adjuntos por mensaje.")
        selected_ids = list(dict.fromkeys(attachment_id(value) for value in ids))
        if selected_ids:
            result["attachment_ids"] = selected_ids
            if not result["task"]:
                result["task"] = "Revisa los archivos adjuntos."
        # 0.1.82: a message another AI handed over from its card («Pasar a otra IA»), with the owner's click. Only recorded
        # when there is one; it goes to the AI the card names and to no other.
        if data.get("handoff") is not None:
            source = dobby_actions.handoff_source(self.store, project_id, result["conversation_id"], data["handoff"], result["id"])
            if result["provider"] != source["to"]:
                raise ValueError(f"Este mensaje es para {source['to']}.")
            result["handoff"] = {"request_id": source["request_id"], "action_id": source["action_id"]}
        # 0.1.68: other chats (or pieces of them) as reference. Only recorded when there are some.
        references = chat_references.parse(data.get("references"))
        if references:
            result["references"] = references
            if not result["task"]:
                result["task"] = "Revisa la referencia de otro chat."
        return result

    def _read_quota(self, name):
        adapter = self.providers[name]
        try:
            reader = getattr(adapter, "quota_state", None)
            return reader() if reader else {"limits": adapter.usage_limits(), "account_binding": None}
        except Exception:
            return {"limits": {}, "account_binding": None}

    def _cannot_answer(self, name, request, needs_image):
        """Say why a connection cannot serve this exact selection, or return None."""
        configuration = self._configuration(name)
        if not configuration.get("available"):
            return f"{name} no está disponible"
        selected = configuration.get("default_model") if request["model"] == AUTOMATIC else request["model"]
        model = next((item for item in configuration.get("models", []) if item.get("id") == selected), None)
        if model is None:
            return f"{name} no tiene ese modelo"
        if request["effort"] != AUTOMATIC and request["effort"] not in model.get("efforts", []):
            return f"{name} no admite ese esfuerzo"
        if needs_image and "image" not in model.get("input_modalities", []):
            return f"{name} no admite imágenes en esta conexión"
        return None

    def _memory_query(self, project_id, conversation_id, task):
        return memory_context.conversation_query(self.store, project_id, conversation_id, task)

    def _last_turn(self, project_id, conversation_id):
        """The task in progress: the latest turn that was not just a greeting or a «gracias»."""
        with self.store.connection() as db:
            rows = db.execute("SELECT r.result,m.content AS task FROM chat_requests r LEFT JOIN chat_messages m ON m.request_id=r.id AND m.role='user' WHERE r.project_id=? AND r.conversation_id=? AND r.status='complete' ORDER BY r.rowid DESC LIMIT 6",
                              (project_id, conversation_id)).fetchall()
        row = next((item for item in rows if not is_small_talk(item["task"] or "")), rows[0] if rows else None)
        return {**stored_result(row["result"]), "task": row["task"] or ""} if row else {}

    def _auto_destination(self, request, first, mode, needs_image, exclude=()):
        """Choose before sending, from what each connection reports right now.

        A connection that cannot report its quota at all (Gemini) is taken as it is. If
        it then fails, _send asks here once more without it; any other failed send is
        never retried on another account.
        """
        candidates = [name for name in self.providers if name not in exclude and getattr(self.providers[name], "auto_destination", True)]
        order = sorted(candidates, key=lambda name: name != first)
        notes, usable = [], None
        if first not in candidates and first not in exclude:
            notes.append(f"{first} no está conectado")
        for name in order:
            problem = self._cannot_answer(name, request, needs_image)
            if problem:
                notes.append(problem)
                continue
            state = self._read_quota(name)
            remaining = minimum_remaining(state.get("limits"), name)
            unreported = remaining is None and getattr(self.providers[name], "quota_reported", True) is False
            if unreported or (remaining is not None and remaining >= THRESHOLD):
                detail = (f" porque {' y '.join(notes)}." if notes else
                          f", la conexión preferida para {mode}." if unreported else f", la conexión preferida para {mode} y con cuota suficiente.")
                if unreported:
                    detail += f" {name} no informa su cuota; si no responde, Auto lo intenta con otra IA."
                return name, state, f" Destino: {name}, elegido por Auto{detail}"
            notes.append(f"a {name} le queda menos del {THRESHOLD} %" if remaining is not None else f"no se pudo comprobar la cuota de {name}")
            usable = usable or (name, state)
        if usable:
            return usable[0], usable[1], f" Destino: {usable[0]}, elegido por Auto aunque {' y '.join(notes)}."
        return (order[0] if order else "ChatGPT"), None, None

    def _able(self, name, ability):
        """The connection has this tool AND the owner left it on in Conexiones (capabilities.py)."""
        adapter = self.providers.get(name)
        if ability in ("web_chat", "image_chat", "elf_tools", "computer") and not getattr(adapter, ability, False):
            return False
        # A tool that has no switch for this connection (Claude's free mode tools are switched one by one) just follows the connection.
        return abilities.feature(name, ability) is None or abilities.switched_on(self.store, name, ability)

    def _web_destination(self, request, why, needs_image, ability="web_chat", job="buscar en internet", what="busca en la web"):
        """A message that needs the internet (or an image) goes to a connection that can do it (today ChatGPT), if it has room.

        Returns (choice or None, why none could). Without one, Auto chooses as always and the
        AI is told that it cannot, so it says so instead of guessing.
        """
        notes = []
        for name in self.providers:
            if not self._able(name, ability):
                if getattr(self.providers[name], ability, False):
                    notes.append(f"apagaste «{abilities.feature(name, ability)['name']}» de {name} en Conexiones")
                continue
            problem = self._cannot_answer(name, request, needs_image)
            if problem:
                notes.append(problem)
                continue
            state = self._read_quota(name)
            remaining = minimum_remaining(state.get("limits"), name)
            if remaining is not None and remaining >= THRESHOLD:
                return (name, state, f" Destino: {name}, elegido por Auto para {job} porque {why}; es la conexión que {what}."), None
            notes.append(f"a {name} le queda menos del {THRESHOLD} %" if remaining is not None else f"no se pudo comprobar la cuota de {name}")
        return None, (f"ninguna conexión conectada {what}" if not notes else " y ".join(notes))

    def _web_helper(self, request, name, coder):
        """First half of a divided message: `name` searches the internet for what `coder` needs to program.

        Like Empleo's search, it is a separate query to that plan (its use is shown under the answer).
        It returns what was found, or why nothing was, and never stops the second half.
        """
        adapter = self.providers[name]
        self._report(request["id"], f"{name} está buscando en internet para {coder}…")
        prompt = web_need.HELPER_PROMPT.format(coder=coder, task=request["task"][:6000])
        stop = {"stop_requested": lambda: self.elf.approvals.stopping(request["id"])} if getattr(adapter, "can_stop", False) else {}
        try:
            found = adapter.complete(prompt, [], auto_model(self._configuration(name), "normal"), AUTOMATIC, web_search=True, web_purpose="chat",
                                     on_progress=lambda text, thought=None: self._report(request["id"], text), **stop)
        except Exception as error:  # The search is help, not the task: the second half still answers.
            log_failure(request["id"], name, failure_kind(error), error, f"búsqueda para {coder}; la tarea sigue con {coder}")
            return {"error": f"la búsqueda con {name} falló ({str(error)[:160]})"}
        text = found.get("answer") if isinstance(found.get("answer"), str) else ""
        if not text.strip():
            return {"error": f"{name} no devolvió resultados de la búsqueda", "usage": found.get("usage")}
        return {**found, "text": f"# Lo que {name} encontró en internet para esta tarea (con fuentes)\n{text.strip()[:web_need.HELPER_LIMIT]}"}

    def _elf_destination(self, ready, previous=None):
        """free mode with Auto, asked to change files or DOBBY itself.

        By capability (Claude, then ChatGPT), the first with at least COMFORT % left; if none has
        that room, the one with the most left above the reserve; if none, the most capable, which
        then asks for the usual quota confirmation. A follow-up keeps the connection already working.
        """
        order = sorted(ready, key=lambda name: (name != previous, ELF_ORDER.index(name) if name in ELF_ORDER else len(ELF_ORDER)))
        states = {name: self._read_quota(name) for name in order}
        left = {name: minimum_remaining(states[name].get("limits"), name) for name in order}
        known = lambda name: f"le queda {left[name]:g} %" if left[name] is not None else "no se pudo comprobar su cuota"
        others = lambda name: "; ".join(f"{other}: {known(other)}" for other in order if other != name)
        roomy = [name for name in order if left[name] is not None and left[name] >= COMFORT]
        if roomy:
            name = roomy[0]
            why = ("sigue con la tarea en curso" if name == previous else
                   "puede además correr comandos y pruebas" if name == "Claude" else "tiene herramientas de archivos")
            detail = f"{why} y {known(name)}" + (f" ({others(name)})" if others(name) else "")
        else:
            enough = [name for name in order if left[name] is not None and left[name] >= THRESHOLD]
            name = max(enough, key=left.get) if enough else order[0]
            detail = (f"es la que tiene más margen: {known(name)}" if enough else f"es la más capaz, aunque {known(name)}") + (f" ({others(name)})" if others(name) else "")
        return name, states[name], f" Destino: {name}, elegido por Auto para cambiar archivos en {{{{free_mode}}}}: {detail}. Gemini haría el mismo trabajo en varias consultas."

    def _report(self, request_id, text, thought=None):
        with self._progress_lock:
            entry = self._progress.setdefault(request_id, {"status": "", "thought": "", "started": time.monotonic()})
            entry["status"] = text
            if thought is not None:
                entry["thought"] = thought

    def _finish_report(self, request_id):
        with self._progress_lock:
            self._progress.pop(request_id, None)
        self.elf.approvals.release(request_id)

    def warm_local_model(self):
        """Called while you type, so the model is ready by the time you send."""
        return bool(self.classifier is not None and getattr(self.classifier, "warm", None) and self.classifier.warm())

    def progress(self, request_id):
        """What a request in flight is doing: its stage, the AI's thinking so far and the time spent."""
        with self._progress_lock:
            entry = self._progress.get(request_id)
            if entry is None:
                return {"status": "", "thought": "", "seconds": 0}
            state = {"status": entry["status"], "thought": entry["thought"], "seconds": round(time.monotonic() - entry["started"])}
        if entry.get("elf"):
            state["elf"] = self.elf.approvals.view(request_id)
        return state

    def _require_elf_access(self, request):
        if "elf_access" in request and not self.elf.check_access(f"{request['project_id']}:{request['conversation_id']}",request["elf_access"]):
            raise ChatError("Vuelve a activar {{free_mode}}: cambió el chat o se reinició DOBBY.",409,{"code":"elf_access_expired"})

    def computer_status(self):
        """Conexiones (0.1.83): is ChatGPT's Computer Use ready in the Codex app? Asks no model."""
        if not abilities.switched_on(self.store, "ChatGPT", "computer"):
            return {"ready": False, "message": "Lo apagaste aquí en Conexiones."}
        adapter = self.providers.get("ChatGPT")
        if adapter is None or not callable(getattr(adapter, "computer_status", None)):
            return {"ready": False, "message": "ChatGPT no está conectado en DOBBY."}
        return adapter.computer_status()

    def elf_activate(self, data):
        project=data.get("project_id")
        if type(project) is not int or data.get("policy")!="local-v1":
            raise ValueError("Revisa el aviso de {{free_mode}} antes de activarlo.")
        self.store.project(project)
        conversation=identifier(data.get("conversation_id"),"conversation_id")
        return {"proof":self.elf.activate(f"{project}:{conversation}"),"policy":"local-v1"}

    def elf_decision(self, data):
        """the owner pressed a button on the question an answer is waiting on."""
        request_id = identifier(data.get("request_id"), "request_id")
        if not isinstance(data.get("permission_id"), str) or not isinstance(data.get("choice"), str):
            raise ValueError("La decisión no es válida.")
        return {"accepted": self.elf.approvals.answer(request_id, data["permission_id"], data["choice"])}

    def elf_stop(self, data):
        """«Detener»: in free mode the pending question is answered «no»; in any answer the connection is interrupted."""
        self.elf.approvals.stop(identifier(data.get("request_id"), "request_id"))
        return {"stopping": True}

    stop = elf_stop  # /api/chat/stop (0.1.53): the same for every answer.

    def elf_undo(self, data):
        """Put back the files one answer changed. Commands cannot be undone from here."""
        request_id = identifier(data.get("request_id"), "request_id")
        with self.store.connection() as db:
            row = db.execute("SELECT result FROM chat_requests WHERE id=? AND status='complete'", (request_id,)).fetchone()
        if row is None:
            raise ValueError("Esa respuesta no existe.")
        report = self.elf.undo(request_id)
        if report["message"] is None:
            with self.store.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                current = db.execute("SELECT result FROM chat_requests WHERE id=?", (request_id,)).fetchone()
                result = stored_result(current["result"])
                result["undo"] = {"available": False, "done": True, "restored": len(report["restored"]),
                                  "skipped": [f"{item['path']}: {item['reason']}" for item in report["skipped"]]}
                db.execute("UPDATE chat_requests SET result=? WHERE id=?", (json.dumps(result, ensure_ascii=False), request_id))
        return report

    def _read_task(self, request, routing, attachments):
        """Ask the local model when something is left on Auto. A greeting needs no reading."""
        nothing_automatic = not routing["auto_mode"] and AUTOMATIC not in (request["provider"], request["model"], request["effort"])
        if self.classifier is None or nothing_automatic or (len(request["task"].split()) <= 2 and not attachments):
            return None
        self._report(request["id"], "Leyendo tu mensaje…")
        return self.classifier.classify(request["task"])

    def _prepare_request(self, request):
        selected = self.attachments.selected(request["project_id"], request.get("attachment_ids", []))
        material = []
        image_index = 0
        for index, item in enumerate(selected, 1):
            if item["kind"] == "text":
                material.append(f"## Archivo {index}: {item['name']}\n{item['extracted_text']}")
            else:
                image_index += 1
                material.append(f"## Imagen {image_index}: {item['name']}\nSu contenido se entrega como imagen nativa junto a este mensaje.")
        details = request["details"]
        if material:
            details = (details + "\n\n# Archivos seleccionados por el usuario\n" + "\n\n".join(material)).strip()
        references = None
        if request.get("references"):
            # Like an attachment: the text goes with this message and stays in the chat's continuity.
            with self.store.connection() as db:
                text, references = chat_references.material(db, request["references"])
            details = (details + "\n\n" + text).strip()
        provider, quota_state, destination = self.provider_name(request["provider"]), None, None
        routing = resolve_routing(request["task"], request["mode"], provider)
        mode, local = routing["mode"], self._read_task(request, routing, len(selected))
        # A clear signal in the words stands; the model settles what the rules could not.
        read_by_model = bool(local and routing["auto_mode"] and mode == "General" and local["mode"] != "General")
        if read_by_model:
            mode = local["mode"]
        weight = task_weight(request["task"], mode, request["details"], len(selected))
        weighed_by_model = bool(local and not is_large(request["task"], request["details"], len(selected)))
        if weighed_by_model:
            weight = local["weight"]
        # A short reply such as "y eso?" continues the task in progress, not a new one.
        previous = self._last_turn(request["project_id"], request["conversation_id"])
        # A greeting or a «gracias» after a demanding task does not inherit its model or effort.
        follow_up = routing["auto_mode"] and mode == "General" and previous and not is_small_talk(request["task"])
        # 0.1.60: answering what the last AI asked (a question, a decision, a permission left unanswered) stays with
        # that AI in Auto, whatever the words look like; any AI that answers is told what it is a reply to.
        replying = bool(previous) and not is_small_talk(request["task"]) and waiting_on_carlos(previous)
        keep = previous.get("provider") if (follow_up or replying) and previous.get("provider") in self.providers else None
        if follow_up and previous.get("task_weight") in WEIGHTS:
            weight = max(weight, previous["task_weight"], key=WEIGHTS.index)
        # Does it need the internet? Asked for, or the local model / the rules saw that it depends on something current.
        # Does it ask for an image? Then ChatGPT draws it, and that message does not also search.
        wants_image = request.get("persona") != "elfo" and abilities.switched_on(self.store, "DOBBY", "auto_image") and image_need.asks(request["task"])
        needs_web, web_why = (False, None) if request.get("persona") == "elfo" or wants_image else web_need.decide(request["task"], mode, local)
        if request.get("web") and not needs_web and request.get("persona") != "elfo" and not wants_image:
            needs_web, web_why = True, "lo pediste"
        if needs_web and web_why != "lo pediste" and not abilities.switched_on(self.store, "DOBBY", "auto_web"):
            needs_web, web_why = False, None  # the owner turned the automatic detection off: only asking in words searches.
        if not needs_web and follow_up and request.get("persona") != "elfo" and isinstance(previous.get("web"), dict) and previous["web"].get("searches"):
            needs_web, web_why = True, "continúa una respuesta que buscó en internet"  # «¿y cuánto cuesta?» after a search keeps searching.
        if needs_web:
            weight = max(weight, "normal", key=WEIGHTS.index)  # Searching and reading sources is not a job for the lightest model.
        web_route, web_missing, web_helper = None, None, None
        if needs_web and request["provider"] == AUTOMATIC:
            web_route, web_missing = self._web_destination(request, web_why, any(item["kind"] != "text" for item in selected))
        image_missing = None
        if wants_image:
            weight = max(weight, "normal", key=WEIGHTS.index)
            if request["provider"] == AUTOMATIC:
                web_route, image_missing = self._web_destination(request, "pediste una imagen", any(item["kind"] != "text" for item in selected),
                                                                 "image_chat", "crear la imagen", "genera imágenes")
        if request["provider"] == AUTOMATIC and web_route and (mode != "Desarrollo" or wants_image):
            provider, quota_state, destination = web_route
        elif request["provider"] == AUTOMATIC:
            needs_image = any(item["kind"] != "text" for item in selected)
            first = keep or preferred_provider(mode)
            self._report(request["id"], "Eligiendo a quién enviarlo…")
            chosen = None
            if request.get("persona") == "elfo" and (mode == "Desarrollo" or SELF_WORK.search(request["task"])):
                # Changing DOBBY itself: the most capable connection with its own tools that has room,
                # because it does the job in one message. Gemini (several queries) only as a last resort.
                ready = [name for name in self.providers if self._able(name, "elf_tools")
                         and self._cannot_answer(name, request, needs_image) is None]
                if ready:
                    chosen = self._elf_destination(ready, keep)
            if chosen is None:
                chosen = self._auto_destination(request, first, mode, needs_image)
            if replying and chosen[0] == keep:
                chosen = (chosen[0], chosen[1], (chosen[2] or f" Destino: {keep}, elegido por Auto.") + f" Sigue {keep} porque le respondes a lo que te preguntó.")
            if web_route and chosen[0] != web_route[0] and self._able(chosen[0], "web_chat"):
                # The connection that programs best can also search (Claude since 0.1.36): one answer does both, no division.
                chosen = (chosen[0], chosen[1], (chosen[2] or f" Destino: {chosen[0]}, elegido por Auto.") + f" {chosen[0]} puede buscar en internet y programar en la misma respuesta.")
            elif web_route and chosen[0] != web_route[0] and abilities.switched_on(self.store, "DOBBY", "auto_split"):
                # Two jobs in one message: search the internet and program. The connection that programs
                # best cannot search, so the one that can searches first and hands it what it found.
                web_helper = web_route[0]
                chosen = (chosen[0], chosen[1], (chosen[2] or f" Destino: {chosen[0]}, elegido por Auto.")
                          + f" Dividido en dos: {web_helper} busca en internet y {chosen[0]} programa con lo que encontró.")
            elif web_route and chosen[0] == web_route[0]:
                # The connection that searches can also program: one message does both.
                chosen = (web_route[0], web_route[1], web_route[2] + f" {web_route[0]} puede buscar y programar en la misma respuesta.")
            provider, quota_state, destination = chosen
        custom = self.store.modes.get(request["custom_mode"]) if request.get("custom_mode") else None
        packet = self.store.prepare(request["project_id"], request["task"], mode if read_by_model else request["mode"], provider, request["note_ids"], details, request.get("memory_mode", "auto"),
                                    self._memory_query(request["project_id"], request["conversation_id"], request["task"]) if request.get("memory_mode", "auto") == "auto" else "",
                                    custom_mode=custom)
        if custom:
            packet["custom_mode"] = {"id": custom["id"], "name": custom["name"], "icon": custom["icon"]}
        if read_by_model:
            packet.update(auto_mode=True, requested_mode=AUTOMATIC, reason=f"Forma de trabajar: {mode}, según el modelo local ({local['model']}).")
        packet["quota_state"], packet["destination_reason"], packet["task_weight"] = quota_state, destination, weight
        packet["weighed_by"] = f"Modelo local ({local['model']})" if weighed_by_model else "Regla local"
        if needs_web:
            searches = self._able(provider, "web_chat")
            if not searches and not web_helper:
                web_missing = web_missing or (f"elegiste {provider} a mano y esa conexión no busca en la web desde DOBBY" if request["provider"] != AUTOMATIC
                                              else f"{provider} no busca en la web desde DOBBY")
            packet["web"] = {"needed": True, "search": searches, "helper": web_helper, "reason": web_why,
                             "missing": None if searches or web_helper else web_missing}
        if wants_image:
            draws = self._able(provider, "image_chat")
            if not draws:
                image_missing = image_missing or (f"elegiste {provider} a mano y esa conexión no genera imágenes desde DOBBY" if request["provider"] != AUTOMATIC
                                                  else f"{provider} no genera imágenes desde DOBBY")
            packet["image"] = {"make": draws, "missing": None if draws else image_missing}
        packet["attachments"] = [public_attachment(item) for item in selected]
        packet["references"] = references
        packet["image_inputs"] = image_inputs(selected)
        if request.get("persona") == "elfo":
            packet["persona"], packet["self_card"] = "elfo", self.self_card(request["project_id"], powers=False)
            if not is_small_talk(request["task"]):
                # Reading and changing files step by step is not a job for the lightest model.
                packet["task_weight"] = max(weight, "normal", key=WEIGHTS.index)
        if replying:
            packet["reply_note"] = reply_note(previous)
        packet["history_context"] = packet["history_prompt"]
        if request.get("handoff"):
            source = dobby_actions.handoff_source(self.store, request["project_id"], request["conversation_id"], request["handoff"], request["id"])
            packet["handoff"] = source
            why = f": «{source['why']}»" if source["why"] else ""
            packet["handoff_note"] = (f"[DOBBY: este mensaje te lo pasa {source['from']} con permiso de {{{{owner}}}}, porque vio que tú lo haces mejor{why}. "
                                      f"Lo de antes está en la conversación. Hazlo tú y contéstale a {{{{owner}}}}; no se lo devuelvas a {source['from']}.]")
            packet["history_context"] = f"[{source['from']} le pasó este mensaje a {source['to']} con permiso de {{{{owner}}}}]\n" + packet["history_context"]
        if packet["image_inputs"]:
            packet["history_context"] += "\n\n[Continuidad: las imágenes de este turno no se reenvían en turnos posteriores. Para volver a analizarlas visualmente, el usuario debe adjuntarlas otra vez.]"
        return packet

    def _recover_post_metadata(self, db, request_id, result):
        info = result.get("quota_usage")
        if not isinstance(info, dict) or info.get("after_pending") is not True:
            return result
        with self._metadata_lock:
            worker = self._metadata_workers.get(request_id)
            active = worker is not None and time.monotonic() - worker["started"] <= 60
        if active:
            return result
        # No surviving worker after restart, or a read exceeded the metadata budget.
        row = db.execute("SELECT result FROM chat_requests WHERE id=?", (request_id,)).fetchone()
        if row is None:
            return result
        latest = stored_result(row["result"])
        current = latest.get("quota_usage")
        if not isinstance(current, dict) or current.get("after_pending") is not True:
            return latest
        latest["quota_usage"] = quota_usage(current.get("before"), requested_at=current.get("after_requested_at"))
        written = db.execute("UPDATE chat_requests SET result=? WHERE id=? AND result=?",
                             (json.dumps(latest, ensure_ascii=False), request_id, row["result"])).rowcount
        if not written:
            return stored_result(db.execute("SELECT result FROM chat_requests WHERE id=?", (request_id,)).fetchone()["result"])
        return latest

    def _store_post_metadata(self, request_id, info, worker):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT result FROM chat_requests WHERE id=? AND status='complete'", (request_id,)).fetchone()
            if row is None:
                return
            result = stored_result(row["result"])
            current = result.get("quota_usage")
            if not isinstance(current, dict) or current.get("after_pending") is not True:
                return
            if time.monotonic() - worker["started"] > 60:
                info = quota_usage(current.get("before"), requested_at=current.get("after_requested_at"))
            result["quota_usage"] = public_quota_usage(info)
            # Token usage time remains the completion time, not the metadata refresh time.
            db.execute("UPDATE chat_requests SET result=? WHERE id=?", (json.dumps(result, ensure_ascii=False), request_id))
            if isinstance(result.get("provider"), str):
                stats.record_quota(db, request_id, result["provider"], result["quota_usage"])
        self._write_stats()

    def _launch_post_metadata(self, request_id, before, before_binding, worker, requested_at, adapter=None):
        adapter = adapter if adapter is not None else self.provider
        def finish(read_account=True):
            try:
                after, after_binding = None, None
                if read_account:
                    reader = getattr(adapter, "quota_state", None)
                    state = reader() if reader else {"limits": adapter.usage_limits(), "account_binding": None}
                    if isinstance(state, dict):
                        after_limits = state.get("limits")
                        if isinstance(after_limits, dict):
                            after_limits = {**after_limits, "provider": before.get("provider") if before else "ChatGPT"}
                        after = quota_snapshot(after_limits, "after_send", limits=True)
                        after_binding = state.get("account_binding")
                info = quota_usage(before, after, before_binding=before_binding, after_binding=after_binding, requested_at=requested_at)
            except Exception:
                info = quota_usage(before, requested_at=requested_at)
            try:
                self._store_post_metadata(request_id, info, worker)
            except Exception:
                # The answer is already durable. History will close stale pending metadata.
                pass
            finally:
                with self._metadata_lock:
                    if self._metadata_workers.get(request_id) is worker:
                        self._metadata_workers.pop(request_id, None)
                worker["done"].set()
        try:
            threading.Thread(target=finish, name="dobby-quota-metadata", daemon=True).start()
        except Exception:
            finish(False)

    def _inspect(self, db, request, fingerprint):
        existing = db.execute("SELECT * FROM chat_requests WHERE id=?", (request["id"],)).fetchone()
        if existing:
            if existing["fingerprint"] != fingerprint:
                raise ValueError("Este identificador ya corresponde a otra solicitud de chat.")
            if existing["status"] == "complete":
                return self._recover_post_metadata(db, request["id"], stored_result(existing["result"]))
            if existing["status"] == "failed":
                # The same failure again, already in logs/tareas.log: it is not logged a second time.
                stored = ChatError(existing["public_error"], existing["error_status"])
                raise ChatError(str(stored), stored.status, {"kind": failure_kind(stored), "task_id": request["id"]})
            raise ChatError("Este mensaje ya está en curso. Espera a que termine antes de reenviarlo.", 409, {"code": "chat_pending"})
        conversation = db.execute("SELECT project_id FROM chat_conversations WHERE id=?", (request["conversation_id"],)).fetchone()
        if conversation and conversation["project_id"] != request["project_id"]:
            raise ValueError("La conversación no existe en este proyecto.")
        if db.execute("SELECT 1 FROM chat_requests WHERE conversation_id=? AND status='pending'", (request["conversation_id"],)).fetchone():
            raise ChatError("Hay un mensaje en curso en esta conversación. Espera a que termine.", 409, {"code": "chat_pending"})
        return None

    def _preflight(self, request, packet):
        provider = packet["provider"]
        if provider not in self.providers:
            raise ChatError(f"No hay una conexión autenticada de {provider} disponible. Actualiza la conexión antes de enviar.", 503, {"code": "chat_unavailable"})
        configuration = self._configuration(provider)
        if not configuration.get("available") or not auth_ok(provider, configuration.get("auth_type")):
            raise ChatError(f"No hay una conexión autenticada de {provider} disponible. Actualiza la conexión antes de enviar.", 503, {"code": "chat_unavailable"})
        weight = packet["task_weight"]
        automatic_model, automatic_effort = request["model"] == AUTOMATIC, request["effort"] == AUTOMATIC
        selected_model = auto_model(configuration, weight) if automatic_model else request["model"]
        model = next((item for item in configuration.get("models", []) if item.get("id") == selected_model), None)
        if not model:
            raise ChatError("El modelo elegido no aparece en el catálogo de la cuenta; no se ha sustituido por otro.", 400, {"code": "invalid_model"})
        effort = request["effort"]
        if automatic_effort:
            wanted = AUTO_EFFORTS.get(weight)
            effort = wanted if wanted in model.get("efforts", []) else model.get("default_effort")
        if effort not in model.get("efforts", []):
            raise ChatError("El esfuerzo elegido no está disponible para ese modelo; no se ha sustituido por otro.", 400, {"code": "invalid_effort"})
        if packet.get("image_inputs") and "image" not in model.get("input_modalities", []):
            raise ChatError("El modelo elegido no tiene soporte de imágenes confirmado. Elige un modelo que admita imágenes.", 400, {"code": "unsupported_attachment_modality"})
        self._report(request["id"], f"Comprobando la cuota de {provider}…")
        state = packet.get("quota_state") or self._read_quota(provider)
        try:
            continuity = self._continuity(request["project_id"], request["conversation_id"])
            context_data = {"prompt": packet["prompt"], "history": continuity}
            if packet["attachments"]:
                context_data["attachments"] = packet["attachments"]
            context = json.dumps(context_data, ensure_ascii=False, sort_keys=True)
            plan, proof = self.quota.assess(request_identity(request), context, {"provider": provider, "model": selected_model, "effort": effort}, state)
            proof["continuity"] = continuity
            # The adapter resolves its own defaults, so only a real Auto choice is passed down.
            proof["send_model"] = selected_model if automatic_model and selected_model != configuration.get("default_model") else request["model"]
            proof["send_effort"] = effort if automatic_effort and effort != model.get("default_effort") else request["effort"]
            if automatic_model or automatic_effort:
                parts = [f"Modelo: {model.get('name', selected_model)}, elegido por Auto." if automatic_model else f"Modelo: {model.get('name', selected_model)}, elegido por ti."]
                parts.append(f"Esfuerzo: {effort}, ajustado por Auto." if automatic_effort else f"Esfuerzo: {effort}, elegido por ti.")
                proof["configuration_reason"] = f"{' '.join(parts)} {packet['weighed_by']}: {WEIGHT_REASONS[weight]}; no mide qué modelo responde mejor."
            return plan, proof
        except QuotaAccountUnverified as error:
            raise ChatError(str(error), 503, {"code": "quota_account_unverified"}) from None

    def _ask(self, request, packet, provider, plan, proof):
        self._require_elf_access(request)
        if self.elf.approvals.stopping(request["id"]):
            raise ChatError("{{owner}} detuvo esta respuesta antes de enviarla. No se ha gastado ninguna consulta.")
        adapter = self.providers[provider]
        checked_complete = getattr(adapter, "complete_for_account", None)
        extra = {"image_inputs": packet["image_inputs"]} if packet["image_inputs"] else {}
        if getattr(adapter, "can_stop", False):
            # «Detener» (0.1.53): the connection checks this while it waits and interrupts the answer.
            extra["stop_requested"] = lambda: self.elf.approvals.stopping(request["id"])
        self._report(request["id"], f"Enviando a {provider}…")
        if getattr(adapter, "reports_progress", False):
            extra["on_progress"] = lambda text, thought=None: self._report(request["id"], text, thought)
        continuity, prompt, session, hands, follow = proof["continuity"], packet["prompt"], None, None, None
        if packet.get("reply_note"):
            prompt = packet["reply_note"] + "\n\n" + prompt
        if packet.get("handoff_note"):
            prompt = packet["handoff_note"] + "\n\n" + prompt
        # «Busca en mis chats…»: the fragments of your imported ChatGPT and Claude chats, found locally, go with the message.
        found = chat_imports.context(self.store, request["task"])
        if found:
            prompt = found["text"] + "\n\n" + prompt
        # Acciones de DOBBY: a short guide, only in free mode or when the message talks about these things.
        web, helped = packet.get("web"), None
        if web and web["search"] and self._able(provider, "web_chat"):
            # The same live web search that Empleo uses, with the instructions for the ordinary chat.
            extra.update(web_search=True, web_purpose="chat")
            self._report(request["id"], f"Enviando a {provider} para buscar en internet…")
        elif web and web.get("helper"):
            # Divided in two: first the connection that searches, then this one programs with what it found.
            helped = self._web_helper(request, web["helper"], provider)
            prompt = (helped["text"] if helped.get("text") else web_need.NO_WEB_NOTE) + "\n\n" + prompt
        elif web:
            prompt = web_need.NO_WEB_NOTE + "\n\n" + prompt
        picture = packet.get("image")
        if picture and picture["make"] and self._able(provider, "image_chat"):
            extra["image_generation"] = True
            self._report(request["id"], f"Enviando a {provider} para crear la imagen…")
        elif picture:
            prompt = image_need.NO_IMAGE_NOTE + "\n\n" + prompt
        guide = dobby_actions.GUIDE if dobby_actions.wants_guide(request["task"], request.get("persona")) else None
        if guide and not packet.get("self_card"):
            prompt = guide + "\n\n" + prompt
        # 0.1.82: what the other AIs do better, and how to hand them the job (only with more than one AI connected).
        team = dobby_actions.team_guide(provider, list(self.providers), request["task"])
        if team and not packet.get("self_card"):
            prompt = team + "\n\n" + prompt
        model = next((item for item in self._configuration(provider).get("models", []) if item.get("id") == plan["model"]), {})
        reason = packet.get("destination_reason") or ""
        chosen = "Lo eligió {{owner}}." if request["provider"] == provider else "Lo eligió Auto." + (reason if f"Destino: {provider}," in reason else "")
        if not packet.get("self_card"):
            # Every ordinary message: a short card with who answers, what DOBBY has and what this message can and cannot do.
            can, cannot = abilities.this_message(provider, web=bool(extra.get("web_search")), image=bool(extra.get("image_generation")), actions=bool(guide), store=self.store)
            local = self.classifier.status() if callable(getattr(self.classifier, "status", None)) else None
            prompt = self_knowledge.short_card(provider, model.get("name", plan["model"]), plan["effort"], chosen, can=can, cannot=cannot,
                                               remaining=(plan.get("quota") or {}).get("remaining_percent"), local=local) + "\n\n" + prompt
        if packet.get("self_card"):
            # «free mode»: DOBBY's own facts and the AI speaking in this turn go before the task.
            # Every connection acts in free mode: with its own tools, or with DOBBY's hands (modo Autónomo).
            session = self.elf.session(request["id"], f"{request['project_id']}:{request['conversation_id']}",
                                       report=lambda text: self._report(request["id"], text), provider=provider, automatic=bool(request.get("elf_access")))
            if self._able(provider, "elf_tools"):
                # Only Claude reads these: its free mode tools minus what the owner switched off, plus subagents when he set a quota cap.
                session.allowed_tools = abilities.claude_tools(self.store, budget=request.get("budget_percent", 0))
                session.budget_percent = request.get("budget_percent") or None
                extra["tools"] = session
                if self._able(provider, "computer"):
                    extra["computer"] = True  # 0.1.83: ChatGPT may use the computer (Computer Use), asking before each app.
            elif provider == "Gemini" and not abilities.switched_on(self.store, "Gemini", "elf_hands"):
                pass  # the owner turned the modo Autónomo off: in free mode Gemini answers with text only.
            else:
                from workbench.local_files import LocalFiles
                hands = LocalFiles(session, images=False)
            with self._progress_lock:
                self._progress.setdefault(request["id"], {"status": "", "thought": "", "started": time.monotonic()})["elf"] = True
            capabilities = "hands" if hands is not None else getattr(adapter, "elf_capabilities", None)
            turn = self_knowledge.powers(provider, hands is not None or "tools" in extra, bool(request.get("elf_access")), capabilities,
                                         getattr(session, "allowed_tools", None) if provider == "Claude" else None, computer=bool(extra.get("computer"))), guide, team, self_knowledge.turn_line(provider, model.get("name", plan["model"]), plan["effort"], chosen), prompt
            if hands is not None:
                # From the second round of the modo Autónomo the full card is not sent again: only what is needed to go on.
                follow = "\n\n".join(part for part in (self_knowledge.follow_card(), *turn) if part)
            prompt = "\n\n".join(part for part in (packet["self_card"], *turn) if part)
        def call(text, first=True):
            # Later rounds of the modo Autónomo carry the results: no images again and only the last
            # two messages of the chat, which the first round already read in full.
            options = extra if first else {key: value for key, value in extra.items() if key != "image_inputs"}
            history = continuity if first else continuity[-2:]
            return (checked_complete(text, history, proof["send_model"], proof["send_effort"], proof["account_binding"], plan["model"], plan["effort"], **options)
                    if checked_complete else adapter.complete(text, history, proof["send_model"], proof["send_effort"], **options))
        try:
            answer = elf_hands.run(call, prompt, hands, report=lambda text: self._report(request["id"], text), follow=follow) if hands is not None else call(prompt)
        except ChatError as error:
            if session is None or not session.acted:
                raise
            # Something was already done on the computer: keep its record instead of losing it with the error.
            answer = {"answer": f"{provider} no terminó esta respuesta: {error} Lo que alcanzó a hacer está en Acciones.",
                      "model": plan["model"], "effort": plan["effort"], "usage": None}
        if not isinstance(answer.get("answer"), str) or not answer["answer"].strip():
            raise ChatError("El proveedor terminó sin una respuesta de texto. El mensaje no se ha repetido automáticamente.")
        # The blocks the AI wrote for DOBBY become cards; the owner reads the rest of the text.
        answer["answer"], requested = dobby_actions.extract(answer["answer"], automatic=request.get("persona") == "elfo" and bool(request.get("elf_access")))
        if requested:
            dobby_actions.check_handoffs(requested, provider, list(self.providers), (packet.get("handoff") or {}).get("from"))
            answer["dobby_actions"] = requested
        if found:
            answer["imported_chats"] = found["sources"]
        if picture:
            answer["images"], failed = [], []
            for index, item in enumerate((answer.get("generated_images") or [])[:4], 1):
                try:
                    answer["images"].append(self.attachments.upload({"project_id": request["project_id"], "name": f"dobby-imagen-{index}{item['suffix']}", "data_base64": item["data"]}))
                except (AttachmentError, KeyError, TypeError) as error:
                    failed.append(str(error)[:160])
            if extra.get("image_generation") and not answer["images"]:
                picture = {**picture, "missing": "ChatGPT no devolvió una imagen que DOBBY pudiera guardar" + (f" ({failed[0]})" if failed else "")}
            answer["image"] = {"made": len(answer["images"]), "missing": picture["missing"],
                               "revised_prompt": next((item.get("revised_prompt") for item in answer.get("generated_images") or [] if item.get("revised_prompt")), None)}
        answer.pop("generated_images", None)
        if web:
            source = helped if helped else answer
            answer["web"] = {"reason": web["reason"], "searches": int(source.get("web_searches") or 0),
                             "queries": [str(item)[:300] for item in (source.get("web_queries") or [])[:10]],
                             "missing": (helped.get("error") if helped else web["missing"]) if not extra.get("web_search") else None}
            if helped:
                answer["web"]["helper"] = {"provider": web["helper"], "model": helped.get("model"), "usage": measured_usage(helped.get("usage"))}
        if session is not None:
            answer.update(actions=session.public_actions(), undo={"available": bool(session.changes.changed())}, actions_note=session.summary())
        return answer

    def _rescue(self, request, packet, failed):
        """the owner asked that a message Auto gave to Gemini, which cannot report its quota,
        is tried once on another AI if Gemini fails. Never when he chose Gemini by hand,
        and only on a connection that needs no quota confirmation."""
        if request["provider"] != AUTOMATIC or getattr(self.providers[failed], "quota_reported", True) is not False:
            return None
        needs_image = bool(packet.get("image_inputs"))
        name, state, _ = self._auto_destination(request, preferred_provider(packet["mode"]), packet["mode"], needs_image, exclude=(failed,))
        if state is None or name == failed:
            return None
        try:
            plan, proof = self._preflight(request, {**packet, "provider": name, "quota_state": state})
        except ChatError:
            return None
        return (name, plan, proof) if plan["decision"] == "ready" else None

    def _suggest(self, request, packet, failed):
        """Gemini chosen by hand is never replaced on its own. When it fails, DOBBY works out
        which AI it would try instead, so the owner can say yes or no to that one message."""
        if request["provider"] != failed or getattr(self.providers.get(failed), "quota_reported", True) is not False:
            return None
        other = {**request, "provider": AUTOMATIC, "model": AUTOMATIC, "effort": AUTOMATIC}
        try:
            name, state, _ = self._auto_destination(other, preferred_provider(packet["mode"]), packet["mode"], bool(packet.get("image_inputs")), exclude=(failed,))
            if state is None or name == failed:
                return None
            plan, _ = self._preflight({**other, "provider": name}, {**packet, "provider": name, "quota_state": state})
        except Exception:
            return None
        model = next((item for item in self._configuration(name).get("models", []) if item.get("id") == plan["model"]), {})
        return {"from": failed, "provider": name, "model": plan["model"], "model_name": model.get("name", plan["model"]),
                "effort": plan["effort"], "remaining_percent": plan["quota"].get("remaining_percent")}

    def _alternatives(self, request, packet, chosen):
        """For the low-quota notice: the other connections that could take this same message.

        A model or effort fixed by hand belongs to the connection Auto chose, so each
        alternative is offered with its own Auto model. Nothing is sent from here.
        """
        other = {**request, "provider": AUTOMATIC, "model": AUTOMATIC, "effort": AUTOMATIC}
        needs_image = bool(packet.get("image_inputs"))
        options, unavailable = [], []
        for name in self.providers:
            if name == chosen:
                continue
            problem = self._cannot_answer(name, other, needs_image)
            if problem is None:
                try:
                    plan, _ = self._preflight({**other, "provider": name}, {**packet, "provider": name, "quota_state": self._read_quota(name)})
                except Exception:
                    problem = f"no se pudo comprobar {name}"
            if problem is None and plan["quota"].get("remaining_percent") is not None and plan["quota"]["remaining_percent"] <= 0:
                problem = f"a {name} no le queda cuota en este periodo"
            if problem:
                unavailable.append({"provider": name, "reason": problem[:1].upper() + problem[1:] + "."})
                continue
            model = next((item for item in self._configuration(name).get("models", []) if item.get("id") == plan["model"]), {})
            options.append({"provider": name, "model": plan["model"], "model_name": model.get("name", plan["model"]), "effort": plan["effort"],
                            "remaining_percent": plan["quota"].get("remaining_percent"),
                            "quota_reported": getattr(self.providers[name], "quota_reported", True) is not False})
        # The connection with the most known room first; one that cannot report its quota goes last.
        options.sort(key=lambda item: -(item["remaining_percent"] if item["remaining_percent"] is not None else -1))
        return {"alternatives": options, "unavailable": unavailable}

    def self_card(self, project_id=None, powers=True):
        """What «free mode» is told about DOBBY itself. Reads no chats and calls no model."""
        notes = None
        if project_id is not None:
            notes = sum(1 for note in self.store.notes(project_id) if note.get("approved"))
        return self_knowledge.self_card([self._configuration(name) for name in self.providers],
                                        projects=[project["name"] for project in self.store.projects()], notes=notes, powers=powers)

    def plan(self, data):
        request = self._request(data)
        fingerprint = hashlib.sha256(json.dumps(request_identity(request), sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with self.store.connection() as db:
            cached = self._inspect(db, request, fingerprint)
        if cached is not None:
            return {"decision": "ready", "cached": True, "provider": cached.get("provider", "ChatGPT"),
                    "model": cached.get("model"), "effort": cached.get("effort"), "reason": "Este mensaje ya se completó. Se recuperará la respuesta guardada sin una consulta nueva.",
                    "quota": {"threshold_percent": THRESHOLD, "remaining_percent": None, "windows": [], "checked_at": now(),
                              "source": "saved_result", "reason_code": "cached_result", "applies": False},
                    "alternatives": [], "quality_note": "Se conserva la respuesta y configuración originales.",
                    "request_fingerprint": cached.get("request_fingerprint", fingerprint)}
        # Choosing the AI is already work: Dobby in the corner starts at the same time as the one in the chat (0.1.54).
        planned = self.activity.start(request["id"], request["task"], provider=None if request["provider"] == AUTOMATIC else request["provider"],
                                      project_id=request["project_id"], conversation_id=request["conversation_id"],
                                      planning=True, status="Eligiendo a quién enviarlo…")
        try:
            self._require_elf_access(request)
            packet = self._prepare_request(request)
            plan, proof = self._preflight(request, packet)
            if plan["decision"] != "confirmation_required":
                return plan
            if planned:
                self.activity.ask(request["id"], "Queda poca cuota: confirma en DOBBY si lo envías.")
            # the owner asked for a second option he can use when the chosen plan is nearly spent.
            return self.quota.issue({**plan, **self._alternatives(request, packet, plan["provider"])}, proof)
        except ChatError as error:
            self._before_the_ai(request, error)
            if planned:
                quiet = error.payload.get("kind") == "cancelled" or error.payload.get("code") in NOT_FAILURES
                self.activity.finish(request["id"], "cancelled" if quiet else "error", provider=error.payload.get("provider"), message=str(error))
            raise
        except Exception:
            if planned:
                self.activity.finish(request["id"], "error", message="No se pudo elegir a quién enviarlo.")
            raise
        finally:
            self._finish_report(request["id"])

    def _before_the_ai(self, request, error):
        """A failure before the provider was asked (no session, model, quota account): same kinds and log as the rest."""
        if "kind" not in error.payload and error.payload.get("code") not in NOT_FAILURES:
            provider = request["provider"] if request["provider"] != AUTOMATIC else None
            error.payload.update(kind=failure_kind(error, self.elf.approvals.stopping(request["id"])), provider=provider, task_id=request["id"])
            log_failure(request["id"], provider, error.payload["kind"], error, "antes de enviar a la IA")

    def send(self, data):
        request = self._request(data)
        owned = self.activity.start(request["id"], request["task"], provider=None if request["provider"] == AUTOMATIC else request["provider"],
                                    project_id=request["project_id"], conversation_id=request["conversation_id"])
        try:
            result = self._send(data, request)
        except ChatError as error:
            self._before_the_ai(request, error)
            if owned:
                # The quota question and «ya está en curso» are not failures: the task leaves the list until it is sent again.
                quiet = error.payload.get("kind") == "cancelled" or error.payload.get("code") in NOT_FAILURES
                self.activity.finish(request["id"], "cancelled" if quiet else "error", provider=error.payload.get("provider"), message=str(error))
            raise
        except Exception:
            if owned:
                self.activity.finish(request["id"], "error", message="No se pudo completar el mensaje.")
            raise
        finally:
            self._finish_report(request["id"])
        if owned:
            self.activity.finish(request["id"], "ok", provider=result.get("provider"), message=result.get("answer"))
        return result

    def activity_view(self):
        """For Dobby in the corner: every task, with what a running answer is doing or the question it is waiting on."""
        def details(task_id):
            with self._progress_lock:
                entry = self._progress.get(task_id)
                status = entry["status"] if entry else ""
            permission = self.elf.approvals.view(task_id).get("permission")
            if permission:
                who = permission.get("provider")
                return {"state": "needs_input", "status": status, "question": (who + " quiere: " if who else "") + str(permission.get("title") or ""),
                        "permission": corner_permission(permission)}
            return {"status": status} if status else None
        return self.activity.view(details)

    def _send(self, data, request):
        fingerprint = hashlib.sha256(json.dumps(request_identity(request), sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with self.store.connection() as db:
            cached = self._inspect(db, request, fingerprint)
        if cached is not None:
            return cached
        self._require_elf_access(request)
        packet = self._prepare_request(request)
        plan, proof = self._preflight(request, packet)
        requires_confirmation = plan["decision"] == "confirmation_required"
        blocked = None
        # A transaction reserves the id across concurrent HTTP handlers and processes.
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            cached = self._inspect(db, request, fingerprint)
            if cached is not None:
                return cached
            if requires_confirmation and not self.quota.consume(db, data.get("confirmation_token"), proof):
                blocked = self.quota.issue(plan, proof, db)
            else:
                stamp = now()
                db.execute("INSERT OR IGNORE INTO chat_conversations VALUES(?,?,?,?,?)", (request["conversation_id"], request["project_id"], request["task"][:100], stamp, stamp))
                db.execute("INSERT INTO chat_requests(id,conversation_id,project_id,fingerprint,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                           (request["id"], request["conversation_id"], request["project_id"], fingerprint, "pending", stamp, stamp))
                for index, item in enumerate(packet["attachments"]):
                    db.execute("INSERT INTO chat_request_attachments VALUES(?,?,?,?,?)", (request["id"], item["id"], request["project_id"], index, json.dumps(item, ensure_ascii=False)))
        if blocked is not None:
            raise ChatError(blocked["reason"], 409, {"code": "quota_confirmation_required", "plan": blocked})
        provider, fallback = packet["provider"], None
        asked_at = time.monotonic()
        try:
            try:
                answer = self._ask(request, packet, provider, plan, proof)
            except Exception as first_error:
                # A stopped answer is not tried again on another AI.
                rescue = None if self.elf.approvals.stopping(request["id"]) else self._rescue(request, packet, provider)
                if rescue is None:
                    raise
                failed = provider
                log_failure(request["id"], failed, failure_kind(first_error), first_error, f"Auto lo intenta con {rescue[0]}")
                error_text = str(first_error) if isinstance(first_error, ChatError) else "error inesperado"
                self._record_attempt(request, packet, failed, "error", error_status=getattr(first_error, "status", None), error=error_text,
                                     seconds=round(time.monotonic() - asked_at))
                provider, plan, proof = rescue
                fallback = {"from": failed, "error": error_text, "error_status": getattr(first_error, "status", None)}
                self._report(request["id"], f"{failed} no respondió; Auto lo intenta con {provider}…")
                answer = self._ask(request, packet, provider, plan, proof)
            adapter = self.providers[provider]
            before = quota_snapshot(plan["quota"], "before_send")
            metadata_requested_at = now()
            auto_provider = request["provider"] == AUTOMATIC
            # Preserve the recorded task mode while naming the actual selected connection.
            mode_reason = packet["reason"].split(" Destino:", 1)[0]
            result = {"id": request["id"], "conversation_id": request["conversation_id"], "provider": provider,
                      "model": answer["model"], "effort": answer["effort"], "mode": packet["mode"],
                      "auto_mode": packet["auto_mode"], "auto_provider": auto_provider,
                      "requested_mode": request["mode"], "requested_provider": request["provider"],
                      "requested_model": request["model"], "requested_effort": request["effort"],
                      "auto_model": request["model"] == AUTOMATIC, "auto_effort": request["effort"] == AUTOMATIC,
                      "configuration_reason": proof.get("configuration_reason") or answer.get("configuration_reason"),
                      "task_weight": packet["task_weight"],
                      "catalog_default_model": answer.get("catalog_default_model"), "model_default_effort": answer.get("model_default_effort"),
                      "quota": plan["quota"], "quota_confirmed": requires_confirmation, "quota_reason": plan["reason"],
                      "request_fingerprint": plan["request_fingerprint"],
                      "attachments": packet["attachments"], "memory": packet["memory"], "persona": packet.get("persona"),
                      **({"custom_mode": packet["custom_mode"]} if packet.get("custom_mode") else {}),
                      **({"references": packet["references"]} if packet.get("references") else {}),
                      **({"knowledge": packet["knowledge"]} if packet.get("knowledge") else {}),
                      "quota_usage": quota_usage(before, pending=True, requested_at=metadata_requested_at),
                      "reason": mode_reason + (f" Destino: {provider}, elegido por Auto porque {fallback['from']} no respondió ({fallback['error']})." if fallback else
                                               packet["destination_reason"] or (f" Destino: {provider}, elegido por Auto." if auto_provider else f" Destino: {provider}, elegido por ti.")),
                      "answer": answer["answer"], "usage": measured_usage(answer.get("usage")),
                      "response_seconds": round(time.monotonic() - asked_at)}
            if answer.get("actions"):
                result["actions"], result["undo"] = answer["actions"], answer.get("undo")
            if answer.get("dobby_actions"):
                result["dobby_actions"] = answer["dobby_actions"]
            if answer.get("imported_chats"):
                result["imported_chats"] = answer["imported_chats"]
            if answer.get("web"):
                result["web"] = answer["web"]
            if answer.get("image"):
                result["image"], result["images"] = answer["image"], answer.get("images") or []
            if isinstance(answer.get("thought"), str) and answer["thought"].strip():
                result["thought"] = answer["thought"][:MAX_THOUGHT]
            if fallback:
                result["fallback"] = fallback
            if "original_task" in request:
                # Local provenance only. The provider prompt and replay context contain the reviewed task.
                result["original_task"] = request["original_task"]
            if packet.get("handoff"):
                result["handoff"] = {key: packet["handoff"][key] for key in ("from", "to", "why", "request_id", "action_id")}
            if requires_confirmation:
                result["reason"] += " Se envió después de tu confirmación para esta cuota."
            result.update(message_metadata(result))
            worker = {"started": time.monotonic(), "done": threading.Event()}
            with self._metadata_lock:
                self._metadata_workers[request["id"]] = worker
            stamp = now()
            with self.store.connection() as db:
                # The next turn is told what was done, so the AI does not repeat or contradict it.
                remembered = result["answer"] + ("\n\n" + answer["actions_note"] if answer.get("actions_note") else "")
                if answer.get("dobby_actions"):
                    remembered += "\n\n" + dobby_actions.summary(answer["dobby_actions"])
                for role, content, context in (("user", request["task"], packet["history_context"]), ("assistant", result["answer"], remembered)):
                    db.execute("INSERT INTO chat_messages VALUES(?,?,?,?,?,?,?,?,?,?)",
                               (request["id"] + ":" + role, request["id"], request["conversation_id"], request["project_id"], role,
                                content, context, result["model"], result["effort"], stamp))
                db.execute("UPDATE chat_requests SET status='complete',result=?,updated_at=? WHERE id=?",
                           (json.dumps(result, ensure_ascii=False), stamp, request["id"]))
                db.execute("UPDATE chat_conversations SET updated_at=? WHERE id=?", (stamp, request["conversation_id"]))
            if packet.get("handoff"):
                try:  # The card that asked for it now says «Mandado»; a failure here never undoes the saved answer.
                    dobby_actions.mark_sent(self.store, packet["handoff"]["request_id"], packet["handoff"]["action_id"], request["id"])
                except Exception:
                    pass
            self._record_attempt(request, packet, provider, "ok", model=result["model"], effort=result["effort"],
                                 fallback_from=fallback["from"] if fallback else None, seconds=result["response_seconds"], usage=result["usage"])
            self._write_stats()
            # Never let a slow/failed account read turn a saved answer into a failed send.
            try:
                self._launch_post_metadata(request["id"], before, proof["account_binding"], worker, metadata_requested_at, adapter)
                worker["done"].wait(self._metadata_wait_seconds)
                with self.store.connection() as db:
                    saved = db.execute("SELECT result FROM chat_requests WHERE id=?", (request["id"],)).fetchone()
                    return self._recover_post_metadata(db, request["id"], stored_result(saved["result"]))
            except Exception:
                return result
        except Exception as error:
            with self._metadata_lock:
                self._metadata_workers.pop(request["id"], None)
            if isinstance(error, ChatError):
                public = error
            elif isinstance(error, ValueError):
                # Only our own validation strings are public; provider errors use ChatError.
                public = ChatError("La selección de modelo o esfuerzo no está disponible. Revisa los selectores.", 400)
            else:
                public = ChatError("No se pudo completar el mensaje. No se ha repetido automáticamente.")
            # What failed goes with the public message; the technical cause stays in logs/tareas.log.
            kind = failure_kind(error, self.elf.approvals.stopping(request["id"]))
            log_failure(request["id"], provider, kind, error)
            public = ChatError(str(public), public.status, {**public.payload, "kind": kind, "provider": provider, "task_id": request["id"]})
            with self.store.connection() as db:
                db.execute("UPDATE chat_requests SET status='failed',public_error=?,error_status=?,updated_at=? WHERE id=?",
                           (str(public), public.status, now(), request["id"]))
            self._record_attempt(request, packet, provider, "error", error_status=public.status, error=str(public),
                                 fallback_from=fallback["from"] if fallback else None, seconds=round(time.monotonic() - asked_at))
            self._write_stats()
            suggestion = None if kind == "cancelled" else self._suggest(request, packet, provider)
            if suggestion:
                public = ChatError(str(public), public.status, {**public.payload, "retry": suggestion})
            raise public from None
