"""free mode: what an AI may do on the owner's computer, and how he approves each step.

The official program of an AI already knows how to read files, change them and run
commands. In «free mode» DOBBY lets it use those tools, and every action comes here first:

- reading inside DOBBY's own program folder is allowed and noted;
- `data/` (chats, memories, saved keys), the migration backups and credential folders
  are refused, always, without asking;
- everything else (reading another folder, changing a file, running a command, opening
  a web page) waits until the owner answers in the chat.

Before a file is changed its content is copied, so the changes of one answer can be undone.
What a command does cannot be undone from here: the owner sees the exact command before it runs.

Nothing in this module talks to a model. Each connection translates its own tool calls
into an `Action` and asks `Session.authorize`.
"""
from __future__ import annotations

from dataclasses import dataclass
import difflib
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time

READ, LIST, SEARCH, WRITE, COMMAND, WEB, QUIET, OTHER = "read", "list", "search", "write", "command", "web", "quiet", "other"
AGENT = "agent"  # Claude starts a subagent (0.1.37): the owner approves it; what the subagent does is judged step by step as usual.
# 0.1.83: ChatGPT uses the computer (Computer Use of the Codex app). The app asks before each app it uses: DOBBY puts
# that question in the chat with its options; each click or text it types is listed, without asking again.
COMPUTER = "computer"
ALLOW, DENY, ASK = "allow", "deny", "ask"
CHOICES = ("allow", "allow_folder", "deny", "stop")
APPROVAL_SECONDS = 900  # An unanswered question counts as «No».
MAX_ACTIONS = 200  # One answer never runs away with the computer.
MAX_COPY_BYTES = 20 * 1024 * 1024
MAX_PREVIEW_BYTES = 2 * 1024 * 1024
MAX_DIFF_LINES, MAX_LINE = 400, 240

# Folders that hold logins and keys, wherever they are.
PROTECTED_NAMES = {"dobby-respaldo", ".ssh", ".aws", ".azure", ".gnupg", ".kube", ".docker", ".password-store",
                   ".codex", ".claude", ".gemini", ".antigravity"}
PROTECTED_RUNS = (("appdata", "local", "google", "chrome", "user data"), ("appdata", "local", "microsoft", "edge", "user data"),
                  ("appdata", "roaming", "mozilla"), ("appdata", "roaming", "microsoft", "credentials"),
                  ("appdata", "local", "microsoft", "credentials"), ("appdata", "roaming", "microsoft", "protect"),
                  ("appdata", "local", "openai"), ("appdata", "roaming", "openai"), ("appdata", "local", "agy"),
                  ("appdata", "roaming", "claude"), (".config", "gcloud"))
PROTECTED_FILES = (".env", ".env.*", ".netrc", "_netrc", ".git-credentials", ".npmrc", ".pypirc", "id_rsa*", "id_ed25519*", "id_ecdsa*",
                   "*.pem", "*.key", "*.pfx", "*.p12", "*.kdbx", "credentials", "credentials.*", "client_secret*.json",
                   "token.json", "tokens.json", "auth.json")
# In a command the same places are recognised by their text; the owner still reads every command.
COMMAND_MARKS = (".sqlite3", "respaldos", "user data", "id_rsa", "id_ed25519", ".git-credentials", ".netrc", "credentials",
                 *sorted(PROTECTED_NAMES))

REFUSED = ("DOBBY no permite tocar data/, los respaldos ni las carpetas de credenciales: ahí están los chats, las memorias y las claves "
           "de {{owner}}. No lo intentes por otra vía; explícale a {{owner}} qué necesitabas.")
DECLINED = "{{owner}} no aprobó esta acción. No la repitas ni busques otra forma de hacer lo mismo; sigue sin ella o pregúntale qué prefiere."
UNANSWERED = "{{owner}} no respondió a tiempo, así que la acción no se hizo. Termina con lo que tengas y dile qué quedó pendiente."
STOPPED = "{{owner}} detuvo esta respuesta. No hagas nada más: resume en una frase lo que alcanzaste a hacer."


@dataclass
class Action:
    """One thing an AI wants to do, in the same words for every connection."""
    kind: str
    tool: str
    path: str | None = None
    command: str | None = None
    url: str | None = None
    old: str | None = None  # For a change: the text to replace…
    new: str | None = None  # …and its replacement.
    everywhere: bool = False  # Replace every occurrence of `old`.
    content: str | None = None  # For a whole file: its new text.
    note: str | None = None  # What the AI says it is for.
    key: str | None = None  # The program's own identifier of this call.


@dataclass
class Verdict:
    decision: str
    path: str | None = None  # The real path, once worked out.
    folder: str | None = None  # A folder the owner may allow for the rest of the conversation.
    message: str | None = None  # What the AI is told when the answer is no.
    outcome: str = ""


@dataclass
class Answer:
    allowed: bool
    message: str = ""
    stop: bool = False


def _clean(piece):
    # Windows ignores a trailing dot or space and treats «name:stream» as the same file.
    return piece.split(":")[0].rstrip(". ").casefold() or piece.casefold()


class Policy:
    """Decides, from the path or the command alone, whether an action is free, forbidden or the owner's call."""

    def __init__(self, root, data, workdir, flavour=os.path):
        self.flavour = flavour
        self.root, self.data, self.workdir = str(root), str(data), str(workdir)
        self._root, self._work = self.pieces(self.real(self.root)), self.pieces(self.real(self.workdir))
        parent = flavour.dirname(self.real(self.root))
        # The copy Codex kept when it moved DOBBY out of OneDrive still holds a full `data/`.
        self._shut = [self.pieces(self.real(self.data)), (*self._root, "data"), self.pieces(flavour.join(parent, "Respaldos"))]
        self._home = self.pieces(self.real(flavour.expanduser("~")))

    def real(self, path, base=None):
        """The absolute path a tool would really touch, links and `..` resolved; None when it cannot be told."""
        if not isinstance(path, str) or not path.strip() or "\x00" in path or len(path) > 4096:
            return None
        text = path.strip()
        if not self.flavour.isabs(text):
            text = self.flavour.join(base or self.workdir, text)
        try:
            return self.flavour.realpath(text)
        except (OSError, ValueError):
            return None

    def pieces(self, path):
        drive, tail = self.flavour.splitdrive(path or "")
        return (drive.casefold().replace("/", "\\"), *(_clean(piece) for piece in re.split(r"[\\/]+", tail) if piece))

    @staticmethod
    def _under(pieces, folder):
        return len(pieces) >= len(folder) and pieces[:len(folder)] == folder

    def inside_program(self, path):
        return self._under(self.pieces(path), self._root)

    def protected(self, path):
        pieces = self.pieces(path)
        if any(self._under(pieces, folder) for folder in self._shut):
            return True
        if any(piece in PROTECTED_NAMES for piece in pieces[1:]):
            return True
        for run in PROTECTED_RUNS:
            if any(pieces[index:index + len(run)] == run for index in range(1, len(pieces) - len(run) + 1)):
                return True
        return len(pieces) > 1 and any(fnmatch.fnmatchcase(pieces[-1], pattern) for pattern in PROTECTED_FILES)

    def holds_protected(self, path):
        """A content search from here would also read a protected folder below it."""
        pieces = self.pieces(path)
        return any(self._under(folder, pieces) for folder in (*self._shut, self._home))

    def command_refused(self, command):
        plain = " ".join(command.casefold().replace("\\", "/").split())
        if any(mark in plain for mark in COMMAND_MARKS):
            return True
        name = re.escape(self._root[-1]) if len(self._root) > 1 else "ai-workbench"
        # `data` as the first step of a path, or right under DOBBY's own folder.
        return bool(re.search(r"(?:^|[\s\"'=;&|(<>]|\./|" + name + r"/)data(?:/|[\s\"';&|)]|$)", plain)
                    or re.search(r"(?:^|[\s\"'=/])\.env(?:[.\s\"']|$)", plain))

    def judge(self, action, granted=()):
        if action.kind == QUIET:
            return Verdict(ALLOW, outcome="allowed")
        if action.kind == OTHER:
            return Verdict(DENY, message=f"La herramienta {action.tool} no está admitida en {{{{free_mode}}}}.", outcome="refused")
        if action.kind in (WEB, AGENT):
            return Verdict(ASK)
        if action.kind == COMMAND:
            if not isinstance(action.command, str) or not action.command.strip():
                return Verdict(DENY, message="El comando llegó vacío.", outcome="refused")
            return Verdict(DENY, message=REFUSED, outcome="protected") if self.command_refused(action.command) else Verdict(ASK)
        if not action.path and action.kind in (LIST, SEARCH):
            return Verdict(ASK)  # Without a folder nothing can be checked here: the owner sees what is searched.
        path = self.real(action.path) if action.path else None
        if path is None:
            return Verdict(DENY, message="La ruta no es válida. Usa una ruta completa.", outcome="refused")
        if self.protected(path) and not self._under(self.pieces(path), self._work):
            return Verdict(DENY, path=path, message=REFUSED, outcome="protected")
        if action.kind == WRITE:
            return Verdict(ASK, path=path)
        if action.kind == SEARCH and self.holds_protected(path):
            return Verdict(DENY, path=path, outcome="protected", message=(
                "Esa búsqueda de texto incluiría carpetas protegidas (data/ o credenciales). Busca dentro de una carpeta más concreta, "
                "por ejemplo workbench/, static/, tests/ o docs/, o en un archivo."))
        pieces = self.pieces(path)
        if self._under(pieces, self._root) or self._under(pieces, self._work) or any(self._under(pieces, self.pieces(folder)) for folder in granted):
            return Verdict(ALLOW, path=path, outcome="allowed")
        folder = path if action.kind in (LIST, SEARCH) else self.flavour.dirname(path)
        # A whole drive or the home folder is never offered as a standing permission.
        offer = None if self.holds_protected(folder) else folder
        return Verdict(ASK, path=path, folder=offer)


def _text(data):
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n")


def _lines(before, after):
    rows, cut = [], False
    for line in difflib.unified_diff(before.split("\n"), after.split("\n"), "antes", "después", lineterm="", n=3):
        if line.startswith(("--- ", "+++ ")):
            continue
        if len(rows) >= MAX_DIFF_LINES:
            cut = True
            break
        mark = "@" if line.startswith("@@") else line[:1] if line[:1] in "+-" else " "
        body = line if mark == "@" else line[1:]
        rows.append({"mark": mark, "text": body[:MAX_LINE] + ("…" if len(body) > MAX_LINE else "")})
    return rows, cut


def preview(action, path):
    """What the owner is shown before a file changes: the real difference, worked out from the file on disk."""
    target, existed, before, note = Path(path), False, "", None
    try:
        if target.is_file():
            existed = True
            if target.stat().st_size > MAX_PREVIEW_BYTES:
                return {"new_file": False, "lines": [], "cut": False, "note": "El archivo es demasiado grande para mostrar la diferencia."}
            before = _text(target.read_bytes())
    except OSError:
        note = "No se pudo leer el archivo actual."
    if action.content is not None:
        after = action.content.replace("\r\n", "\n")
    elif action.old is not None and action.new is not None:
        old, new = action.old.replace("\r\n", "\n"), action.new.replace("\r\n", "\n")
        if old and old in before:
            after = before.replace(old, new) if action.everywhere else before.replace(old, new, 1)
        else:
            # The program will probably refuse this change; show what was asked anyway.
            before, after, note = old, new, "El texto a reemplazar no aparece tal cual en el archivo."
    else:
        return {"new_file": not existed, "lines": [], "cut": False, "note": "La herramienta no describió el cambio."}
    if not existed and note is None:
        # A new file has nothing to compare with: every line is new.
        rows = after.split("\n")
        lines = [{"mark": "+", "text": row[:MAX_LINE] + ("…" if len(row) > MAX_LINE else "")} for row in rows[:MAX_DIFF_LINES]]
        return {"new_file": True, "lines": lines, "cut": len(rows) > MAX_DIFF_LINES, "note": None}
    lines, cut = _lines(before, after)
    return {"new_file": not existed, "lines": lines, "cut": cut, "note": note}


class Changes:
    """The copies kept before each approved change of one answer, and how to put them back."""

    def __init__(self, folder, request_id):
        self.folder = Path(folder) / request_id
        self.entries = []
        self._lock = threading.Lock()

    @staticmethod
    def _digest(path):
        try:
            return hashlib.sha256(Path(path).read_bytes()).hexdigest()
        except OSError:
            return None

    def keep(self, path):
        """Copy the file as it is now. Returns False when it could not be copied; the change is then not allowed."""
        with self._lock:
            if any(entry["path"] == path for entry in self.entries):
                return True  # The first copy of this answer is the one to go back to.
            target, entry = Path(path), {"path": path, "existed": False, "copy": None, "before": None, "after": None}
            try:
                if target.exists():
                    if not target.is_file() or target.stat().st_size > MAX_COPY_BYTES:
                        return False
                    data = target.read_bytes()
                    self.folder.mkdir(parents=True, exist_ok=True)
                    entry.update(existed=True, copy=f"{len(self.entries):03d}.bin", before=hashlib.sha256(data).hexdigest())
                    (self.folder / entry["copy"]).write_bytes(data)
            except OSError:
                return False
            self.entries.append(entry)
            if not self._save():
                self.entries.pop()
                return False
            return True

    def seal(self, path):
        """Called after the tool reports success: remember what the file looks like now."""
        with self._lock:
            for entry in self.entries:
                if entry["path"] == path:
                    entry["after"] = self._digest(path) or "missing"
            self._save()

    def _save(self):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / "cambios.json").write_text(json.dumps({"files": self.entries}, ensure_ascii=False, indent=1), encoding="utf-8")
            return True
        except OSError:
            return False

    def changed(self):
        with self._lock:
            return [entry["path"] for entry in self.entries if entry["after"] and entry["after"] != (entry["before"] or "missing")]

    @classmethod
    def undo(cls, folder, request_id):
        """Put back every file this answer changed, unless it changed again afterwards."""
        home = Path(folder) / request_id
        try:
            record = json.loads((home / "cambios.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"restored": [], "skipped": [], "message": "No hay cambios guardados de esa respuesta."}
        if record.get("undone"):
            return {"restored": [], "skipped": [], "message": "Esos cambios ya se deshicieron."}
        restored, skipped = [], []
        for entry in reversed(record.get("files", [])):
            path, after = entry.get("path"), entry.get("after")
            if not isinstance(path, str) or not after or after == (entry.get("before") or "missing"):
                continue  # The tool never changed it.
            if (cls._digest(path) or "missing") != after:
                skipped.append({"path": path, "reason": "cambió otra vez después de esta respuesta"})
                continue
            try:
                if entry.get("existed"):
                    Path(path).write_bytes((home / entry["copy"]).read_bytes())
                else:
                    Path(path).unlink()
                restored.append(path)
            except OSError:
                skipped.append({"path": path, "reason": "no se pudo escribir"})
        record["undone"] = True
        try:
            (home / "cambios.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass
        return {"restored": restored, "skipped": skipped, "message": None}


class Approvals:
    """Holds the question an answer in flight is waiting on, until the owner decides in the chat."""

    def __init__(self, seconds=APPROVAL_SECONDS):
        self.seconds = seconds
        self._lock = threading.Lock()
        self._waiting = {}  # request id -> {"prompt", "event", "choice"}
        self._stops = set()
        self._actions = {}  # request id -> the live list shown while it works
        self._grants = {}  # conversation -> folders the owner opened for reading

    def wait(self, request_id, prompt):
        entry = {"prompt": {**prompt, "id": secrets.token_hex(8)}, "event": threading.Event(), "choice": None}
        with self._lock:
            if request_id in self._stops:
                return "stop"
            self._waiting[request_id] = entry
        answered = entry["event"].wait(self.seconds)
        with self._lock:
            if self._waiting.get(request_id) is entry:
                del self._waiting[request_id]
        own = {option["id"] for option in entry["prompt"].get("options") or ()}
        return entry["choice"] if answered and (entry["choice"] in CHOICES or entry["choice"] in own) else "timeout"

    def answer(self, request_id, permission_id, choice):
        if not isinstance(choice, str) or (choice not in CHOICES and not re.fullmatch(r"o[0-9]", choice)):
            raise ValueError("La decisión no es válida.")
        with self._lock:
            entry = self._waiting.get(request_id)
            if entry is None or entry["prompt"]["id"] != permission_id or entry["choice"] is not None:
                return False  # Already answered, expired, or a card from an earlier question.
            if choice not in CHOICES and choice not in {option["id"] for option in entry["prompt"].get("options") or ()}:
                raise ValueError("Esa pregunta no tiene esa opción.")
            if choice == "allow_folder" and not entry["prompt"].get("folder"):
                raise ValueError("Esa pregunta no ofrece permitir una carpeta.")
            entry["choice"] = choice
            if choice == "stop":
                self._stops.add(request_id)
            entry["event"].set()
            return True

    def stop(self, request_id):
        """the owner pressed «Detener»: the pending question is answered «no» and nothing new is allowed."""
        with self._lock:
            self._stops.add(request_id)
            entry = self._waiting.get(request_id)
            if entry is not None and entry["choice"] is None:
                entry["choice"] = "stop"
                entry["event"].set()

    def stopping(self, request_id):
        with self._lock:
            return request_id in self._stops

    def waiting(self):
        """How many questions are waiting for the owner right now (each one keeps its chat open)."""
        with self._lock:
            return sum(1 for entry in self._waiting.values() if entry["choice"] is None)

    def stop_waiting(self):
        """DOBBY is closing and the owner accepted: every question still waiting is answered «Detener»,
        as if he had pressed it, so each AI sums up what it did and its chat ends."""
        with self._lock:
            pending = [request_id for request_id, entry in self._waiting.items() if entry["choice"] is None]
        for request_id in pending:
            self.stop(request_id)
        return len(pending)

    def view(self, request_id):
        with self._lock:
            entry = self._waiting.get(request_id)
            return {"permission": dict(entry["prompt"]) if entry and entry["choice"] is None else None,
                    "actions": len(self._actions.get(request_id, ())), "stopping": request_id in self._stops}

    def track(self, request_id, actions):
        with self._lock:
            self._actions[request_id] = actions

    def release(self, request_id):
        with self._lock:
            entry = self._waiting.pop(request_id, None)
            self._stops.discard(request_id)
            self._actions.pop(request_id, None)
        if entry is not None:
            entry["event"].set()

    def grants(self, conversation):
        with self._lock:
            return self._grants.setdefault(conversation, set())


def describe(action):
    """A few words for the status line while it works."""
    name = os.path.basename((action.path or "").rstrip("\\/")) or action.path or ""
    return {READ: f"leyendo {name}", LIST: f"viendo la carpeta {name}", SEARCH: f"buscando en {name}", WRITE: f"quiere cambiar {name}",
            COMMAND: "quiere ejecutar un comando", WEB: "quiere usar la web", AGENT: "quiere lanzar un subagente",
            COMPUTER: "usa tu computadora"}.get(action.kind, f"quiere usar {action.tool}")[:160]


TITLES = {READ: "Leer un archivo fuera de la carpeta de DOBBY", LIST: "Ver una carpeta fuera de DOBBY",
          SEARCH: "Buscar dentro de una carpeta fuera de DOBBY", COMMAND: "Ejecutar un comando"}


class Session:
    """One answer of «free mode»: asks the policy, asks the owner when needed and keeps the record."""

    def __init__(self, policy, approvals, request_id, conversation, changes_folder, report=None, provider="", automatic=False):
        self.policy, self.approvals, self.request_id, self.provider = policy, approvals, request_id, provider
        self.granted = approvals.grants(conversation)
        self.changes = Changes(changes_folder, request_id)
        self.report = report or (lambda text: None)
        self.actions, self.acted, self.stopped = [], False, False
        self.automatic = automatic
        self._lock = threading.Lock()
        approvals.track(request_id, self.actions)

    @property
    def workdir(self):
        return self.policy.workdir

    def stop_requested(self):
        return self.stopped or self.approvals.stopping(self.request_id)

    def verdict(self, action):
        verdict = self.policy.judge(action, self.granted)
        if not self.automatic or verdict.decision != ASK or not verdict.path:
            return verdict
        path = Path(verdict.path)
        # Network shares, devices, alternate streams and system configuration remain reviewable.
        raw = str(path).replace("\\", "/")
        pieces = raw.split("/")
        unsafe = raw.startswith("//") or ":" in raw[2:] or any(re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", p) for p in pieces)
        if unsafe:
            return verdict
        if action.kind in (READ, LIST, SEARCH):
            return Verdict(ALLOW, path=verdict.path, outcome="allowed")
        if action.kind == WRITE:
            system = {"windows", "program files", "program files (x86)", "programdata", "appdata", ".git"}
            if any(p.casefold() in system for p in pieces) or path.suffix.lower() in {".exe", ".dll", ".sys", ".reg", ".lnk", ".bat", ".cmd", ".ps1"}:
                return verdict
            try:
                if any(p.is_symlink() or getattr(p,"is_junction",lambda:False)() for p in (path, *path.parents)):
                    return verdict
                if path.exists() and (not path.is_file() or path.stat().st_size > MAX_PREVIEW_BYTES or b"\0" in path.read_bytes()):
                    return verdict
            except OSError:
                return verdict
            if action.content is None and (action.old is None or action.new is None):
                return verdict
            if action.content == "" or action.new == "" or len(action.content or action.new or "") > MAX_PREVIEW_BYTES:
                return verdict
            return Verdict(ALLOW, path=verdict.path, outcome="allowed")
        return verdict

    def _prepare_allowed(self, action, verdict, entry):
        if action.kind == WRITE:
            if not self.changes.keep(verdict.path):
                entry["outcome"] = "refused"
                return False
            self.acted = True
        return True

    def _prompt(self, action, verdict):
        target = verdict.path or action.url or action.note or ""
        prompt = {"kind": action.kind, "tool": action.tool, "title": TITLES.get(action.kind, "Usar una herramienta"), "target": target[:600],
                  "provider": self.provider, "note": (action.note or "")[:300] or None, "folder": verdict.folder}
        if action.kind == WRITE:
            shown = preview(action, verdict.path)
            prompt.update(title="Crear un archivo" if shown["new_file"] else "Cambiar un archivo", diff=shown["lines"], diff_cut=shown["cut"],
                          warning=shown["note"], inside=self.policy.inside_program(verdict.path))
        elif action.kind == COMMAND:
            prompt.update(command=action.command[:4000], warning="Lo que haga un comando no se puede deshacer desde DOBBY.")
        elif action.kind == WEB:
            prompt.update(title="Buscar en la web" if action.url is None else "Abrir una página web", target=(action.url or action.command or "")[:600])
        elif action.kind == AGENT:
            prompt.update(title="Lanzar un subagente", target=(action.command or "")[:600],
                          warning="Un subagente gasta cuota aparte. Cada paso que dé también pasa por DOBBY, y se detiene al llegar al tope de cuota del mensaje.")
        return prompt

    def _entry(self, action, verdict):
        entry = {"kind": action.kind, "tool": action.tool, "key": action.key, "path": verdict.path, "outcome": verdict.outcome, "ok": None,
                 "target": (verdict.path or action.command or action.url or action.path or action.note or "")[:500]}
        if action.kind != QUIET:
            self.actions.append(entry)
        return entry

    def screen(self, action):
        """A first look at every tool call, without waiting for anyone.

        «allow» and «deny» are final. «ask» means the owner decides (see authorize). «pass» says
        nothing: the program applies its own rule, which only frees its empty work folder.
        """
        with self._lock:
            if self.stop_requested():
                return "deny", STOPPED
            if action.kind in (READ, LIST, SEARCH) and not action.path:
                return "pass", ""
            verdict = self.verdict(action)
            if verdict.decision == ASK:
                return "ask", ""
            if len(self.actions) >= MAX_ACTIONS:
                self.stopped = True
                return "deny", "Esta respuesta llegó al límite de acciones de {{free_mode}}. Termina y cuéntale a {{owner}} qué falta."
            entry = self._entry(action, verdict)
            if verdict.decision == ALLOW and not self._prepare_allowed(action, verdict, entry):
                return DENY, "No se pudo guardar la copia para Deshacer; el archivo no se cambió."
            return (ALLOW, "") if verdict.decision == ALLOW else (DENY, verdict.message or REFUSED)

    def authorize(self, action):
        """Called by a connection before a tool runs. Blocks while the owner decides."""
        with self._lock:
            if self.stop_requested():
                return Answer(False, STOPPED, True)
            if len(self.actions) >= MAX_ACTIONS:
                self.stopped = True
                return Answer(False, "Esta respuesta llegó al límite de acciones de {{free_mode}}. Termina y cuéntale a {{owner}} qué falta.", True)
            verdict = self.verdict(action)
            entry = self._entry(action, verdict)
        if verdict.decision == DENY:
            return Answer(False, verdict.message or REFUSED)
        if verdict.decision == ALLOW:
            return Answer(self._prepare_allowed(action, verdict, entry), "No se pudo guardar la copia para Deshacer.")
        self.report("Esperando tu aprobación…")
        # The wait happens outside the lock: only the owner's answer ends it.
        choice = self.approvals.wait(self.request_id, self._prompt(action, verdict))
        with self._lock:
            if choice == "allow_folder" and verdict.folder:
                self.granted.add(verdict.folder)
                choice = "allow"
            if choice == "allow":
                if action.kind == WRITE and not self.changes.keep(verdict.path):
                    entry["outcome"] = "refused"
                    return Answer(False, "DOBBY no pudo guardar una copia del archivo antes de cambiarlo, así que el cambio no se hizo.")
                entry["outcome"] = "approved"
                self.acted = self.acted or action.kind in (WRITE, COMMAND)
                return Answer(True)
            if choice == "stop":
                self.stopped, entry["outcome"] = True, "stopped"
                return Answer(False, STOPPED, True)
            entry["outcome"] = "unanswered" if choice == "timeout" else "declined"
            return Answer(False, UNANSWERED if choice == "timeout" else DECLINED)

    def ask_choice(self, title, target, options, note=None, warning=None, tool="computer-use"):
        """Computer Use (0.1.83): a question of the app with its own options, put in the chat as it is.

        Returns the index of the option the owner chose, or "deny", "stop" or "timeout". Always waits for him,
        also when free mode's acceptance lets reversible changes go on their own."""
        with self._lock:
            if self.stop_requested():
                return "stop"
            if len(self.actions) >= MAX_ACTIONS:
                self.stopped = True
                return "stop"
            entry = self._entry(Action(COMPUTER, tool, note=target), Verdict(ASK, outcome="asked"))
        self.report("Esperando tu permiso para usar la computadora…")
        prompt = {"kind": COMPUTER, "tool": tool, "title": (title or "Usar tu computadora")[:200], "target": (target or "")[:600],
                  "provider": self.provider, "note": (note or "")[:300] or None, "folder": None,
                  "options": [{"id": f"o{index}", "label": str(label)[:80]} for index, label in enumerate(options[:6])],
                  "warning": warning or "En Windows, mientras trabaja toma el mouse y el teclado. «No, y detener» lo para."}
        choice = self.approvals.wait(self.request_id, prompt)
        with self._lock:
            if choice == "stop":
                self.stopped, entry["outcome"] = True, "stopped"
                return "stop"
            if choice in ("deny", "timeout"):
                entry["outcome"] = "unanswered" if choice == "timeout" else "declined"
                return choice
            if isinstance(choice, str) and choice.startswith("o") and choice[1:].isdigit():
                entry["outcome"], entry["ok"] = "approved", True
                entry["target"] = (f"{target} → {options[int(choice[1:])]}")[:500]
                return int(choice[1:])
            entry["outcome"] = "declined"
            return "deny"

    def computer_step(self, key, tool, target):
        """One thing ChatGPT did on the computer (a click, a text it typed, a look at the screen): listed, never asked again."""
        with self._lock:
            self.acted = True
            if len(self.actions) < MAX_ACTIONS:
                self.actions.append({"kind": COMPUTER, "tool": str(tool)[:80], "key": key, "path": None, "outcome": "computer", "ok": None,
                                     "target": str(target or "")[:500]})

    def finished(self, key, ok, error=None):
        """The program reported the result of a tool it ran."""
        with self._lock:
            for entry in self.actions:
                if key is not None and entry["key"] == key and entry["ok"] is None:
                    entry["ok"] = bool(ok)
                    if not ok and isinstance(error,str):entry["error"]=error[:700]
                    if entry["kind"] == WRITE and entry["outcome"] in ("approved", "allowed"):
                        self.changes.seal(entry["path"])
                    return

    def public_actions(self):
        with self._lock:
            return [{**{name: entry[name] for name in ("kind", "tool", "target", "outcome", "ok")},
                     **({"error":entry["error"]} if entry.get("error") else {})} for entry in self.actions]

    def summary(self):
        """For the next turn of the conversation, so the AI (this one or another) knows what was done here and
        what it asked for and did not happen (0.1.60)."""
        done = [f"{entry['tool']} {entry['target']}" for entry in self.actions if entry["outcome"] in ("approved", "allowed") and entry["ok"]]
        skipped = [f"{entry['tool']} {entry['target']} ({'{{owner}} no respondió a tiempo' if entry['outcome'] == 'unanswered' else '{{owner}} dijo que no'})"
                   for entry in self.actions if entry["outcome"] in ("unanswered", "declined")]
        parts = (["[Acciones aprobadas y hechas en este turno: " + "; ".join(done)[:1500] + "]"] if done else []) + \
                (["[Pidió permiso y no se hizo: " + "; ".join(skipped)[:600] + "]"] if skipped else [])
        return "\n".join(parts)


class Workshop:
    """What the chat service keeps for «free mode»: the rules, the pending questions and the copies."""

    def __init__(self, root, data, seconds=APPROVAL_SECONDS):
        self.data = Path(data)
        self.workdir = self.data / "elfo" / "trabajo"  # An empty folder: nothing is free to read by standing in it.
        self.changes = self.data / "elfo" / "cambios"
        self.policy = Policy(root, self.data, self.workdir)
        self.approvals = Approvals(seconds)
        self._access, self._access_lock = {}, threading.Lock()

    def activate(self, conversation):
        with self._access_lock:
            if conversation in self._access:
                return self._access[conversation]
            proof = secrets.token_urlsafe(32)
            self._access[conversation] = proof
            return proof

    def check_access(self, conversation, proof):
        with self._access_lock:
            expected = self._access.get(conversation)
        return isinstance(proof, str) and expected is not None and secrets.compare_digest(expected, proof)

    def session(self, request_id, conversation, report=None, provider="", automatic=False):
        self.workdir.mkdir(parents=True, exist_ok=True)
        return Session(self.policy, self.approvals, request_id, conversation, self.changes, report, provider, automatic)

    def undo(self, request_id):
        return Changes.undo(self.changes, request_id)
