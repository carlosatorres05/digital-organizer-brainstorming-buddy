"""Who uses this DOBBY and what things are called (0.1.100).

Each person who installs DOBBY chooses their own name, the assistant's name and the name of
the mode where the AIs may change files on the computer. Texts carry the marks the owner,
the assistant and free mode; ``fill`` puts the chosen names in at the edges: what the
server sends to the page or the phone and what goes to an AI. Nothing here is secret: the
names live in the local database, next to everything else of this person.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

DEFAULTS = {"owner": "", "assistant": "DOBBY", "free_mode": "Modo libre", "language": "es"}
# What an install from before 0.1.100 already called its mode, so nothing changes for it.
LEGACY_FREE_MODE = "Modo libre"
LIMITS = {"owner": 40, "assistant": 30, "free_mode": 30}
FALLBACK_OWNER = {"es": "el usuario", "en": "the user"}
TOKENS = ("owner", "assistant", "free_mode")
# The public version's GitHub page (tools/exportar_publico.py fills it): the setup screen offers to say hi there.
AUTHOR_REPO = "https://github.com/carlosatorres05/digital-organizer-brainstorming-buddy"

_lock = threading.Lock()
_names = dict(DEFAULTS)
_setup_done = True  # Until a store says otherwise (tests and tools never see the setup screen).
_active = False  # Names are filled in only once a store was loaded (the server does it; most tests do not).


class IdentityError(ValueError):
    pass


def _ensure(db):
    db.execute("CREATE TABLE IF NOT EXISTS identity (key TEXT PRIMARY KEY, value TEXT NOT NULL)")


def _first_name(folder):
    """The first name in the Empleo profile, for an install that already had one."""
    try:
        profile = json.loads((Path(folder) / "empleo" / "perfil.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return ""
    person = profile.get("person") or profile.get("contact") or {}
    name = str(person.get("preferred_name") or person.get("full_name") or "").strip()
    return name.split()[0][:LIMITS["owner"]] if name else ""


def load(store):
    """Read the names; an install that already has chats keeps working as before without the setup screen."""
    global _setup_done, _active
    with store.connection() as db:
        _ensure(db)
        rows = {row["key"]: row["value"] for row in db.execute("SELECT key,value FROM identity")}
        if not rows:
            used = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_conversations'").fetchone() and \
                db.execute("SELECT 1 FROM chat_conversations LIMIT 1").fetchone()
            if used:
                rows = {"owner": _first_name(Path(store.path).parent), "assistant": DEFAULTS["assistant"],
                        "free_mode": LEGACY_FREE_MODE, "setup_done": "1"}
                db.executemany("INSERT INTO identity(key,value) VALUES(?,?)", rows.items())
    with _lock:
        _names.clear()
        _names.update(DEFAULTS)
        _names.update({key: value for key, value in rows.items() if key in DEFAULTS and value})
        _setup_done = rows.get("setup_done") == "1"
        _active = True
    return view()


def reset():
    """Back to the defaults (tests and tools)."""
    global _setup_done, _active
    with _lock:
        _names.clear()
        _names.update(DEFAULTS)
        _setup_done, _active = True, False


def view():
    with _lock:
        return {**_names, "setup_done": _setup_done, "author_repo": AUTHOR_REPO}


def name(key):
    with _lock:
        value = _names.get(key) or DEFAULTS.get(key, "")
        if key == "owner" and not value:
            return FALLBACK_OWNER.get(_names.get("language"), FALLBACK_OWNER["es"])
        return value


def _clean(key, value):
    text = " ".join(str(value or "").split())
    if not text:
        raise IdentityError({"owner": "Escribe tu nombre.", "assistant": "Escribe un nombre para el asistente.",
                             "free_mode": "Escribe un nombre para el modo libre."}[key])
    if len(text) > LIMITS[key]:
        raise IdentityError(f"Ese nombre es muy largo (máximo {LIMITS[key]} letras).")
    if "{" in text or "}" in text or "<" in text or ">" in text:
        raise IdentityError("El nombre no puede llevar { } < >.")
    return text


def save(store, data, finish=False):
    """Change one or more names. ``finish`` marks the setup screen as done."""
    global _setup_done
    if not isinstance(data, dict):
        raise IdentityError("Datos no válidos.")
    changes = {key: _clean(key, data[key]) for key in TOKENS if key in data}
    if "language" in data:
        if data["language"] not in ("es", "en"):
            raise IdentityError("Idioma no válido.")
        changes["language"] = data["language"]
    if finish and not (changes.get("owner") or view()["owner"]):
        raise IdentityError("Escribe tu nombre para terminar.")
    with store.connection() as db:
        _ensure(db)
        for key, value in changes.items():
            db.execute("INSERT INTO identity(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        if finish:
            db.execute("INSERT INTO identity(key,value) VALUES('setup_done','1') ON CONFLICT(key) DO UPDATE SET value='1'")
    with _lock:
        _names.update(changes)
        if finish:
            _setup_done = True
    return view()


def fill(text):
    """Put the chosen names where the texts say the owner, the assistant or free mode."""
    if not _active or not isinstance(text, str) or "{{" not in text:
        return text
    for key in TOKENS:
        text = text.replace("{{" + key + "}}", name(key))
    return text


def fill_json(text):
    """The same inside a JSON document: the names are escaped as JSON strings."""
    if not _active or "{{" not in text:
        return text
    for key in TOKENS:
        text = text.replace("{{" + key + "}}", json.dumps(name(key), ensure_ascii=False)[1:-1])
    return text


def fill_value(value):
    """Fill every string inside lists and dicts (the history sent to an AI)."""
    if isinstance(value, str):
        return fill(value)
    if isinstance(value, list):
        return [fill_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(fill_value(item) for item in value)
    if isinstance(value, dict):
        return {key: fill_value(item) for key, item in value.items()}
    return value


class Named:
    """An AI connection that receives the texts with the names already filled in.

    Everything else (its tools, its quota, its flags) is the connection's own."""

    def __init__(self, adapter):
        object.__setattr__(self, "adapter", adapter)

    def __getattr__(self, key):
        value = getattr(self.adapter, key)
        if key == "complete_for_account":
            return lambda prompt, history, *args, **kwargs: value(fill(prompt), fill_value(history), *args, **kwargs)
        return value

    def __setattr__(self, key, value):
        setattr(self.adapter, key, value)

    def complete(self, prompt, history, *args, **kwargs):
        return self.adapter.complete(fill(prompt), fill_value(history), *args, **kwargs)
