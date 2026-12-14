"""How each AI is connected (0.1.100): with the official program and your account, with an API key, or off.

The choice lives in the local database (table ``identity``, keys ``connection_<name>``); the
keys themselves only in ``.env``. Changing it here swaps the connection of the running chat at
once, so the page does not need DOBBY to restart.
"""
from __future__ import annotations

from pathlib import Path

from workbench import api_keys, identity

NAMES = ("ChatGPT", "Claude", "Gemini")
METHODS = ("login", "api_key", "off")
LOGIN = {
    "ChatGPT": {"program": "Codex", "how": "Instala la app de Codex de OpenAI y entra con tu cuenta de ChatGPT. DOBBY la encuentra sola.",
                "url": "https://openai.com/codex/", "script": ""},
    "Claude": {"program": "Claude Code", "how": "Abre instalar-claude.cmd en la carpeta de DOBBY: instala Claude Code y te pide entrar con tu plan de Claude.",
               "url": "https://code.claude.com/docs/en/setup", "script": "instalar-claude.cmd"},
    "Gemini": {"program": "Antigravity CLI", "how": "Abre instalar-gemini.cmd en la carpeta de DOBBY: instala Antigravity CLI y te pide entrar con tu cuenta de Google.",
               "url": "https://antigravity.google/docs/cli/acp", "script": "instalar-gemini.cmd"},
}


class ConnectionError_(ValueError):
    pass


def method(store, name):
    with store.connection() as db:
        db.execute("CREATE TABLE IF NOT EXISTS identity (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        row = db.execute("SELECT value FROM identity WHERE key=?", (f"connection_{name}",)).fetchone()
    return row["value"] if row and row["value"] in METHODS else "login"


def _set_method(store, name, value):
    with store.connection() as db:
        db.execute("CREATE TABLE IF NOT EXISTS identity (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT INTO identity(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (f"connection_{name}", value))


def login_adapter(name, folder):
    """The official program, as DOBBY has always used it."""
    folder = Path(folder)
    if name == "ChatGPT":
        from workbench.codex_client import CodexClient
        return CodexClient(folder / "chat-runtime")
    if name == "Claude":
        from workbench.claude_client import ClaudeClient
        return ClaudeClient(folder / "claude-runtime")
    from workbench.gemini_client import GeminiClient
    return GeminiClient(folder / "gemini-runtime")


def adapter(store, name, env_path, folder):
    """The connection for this name as it is set now, or None if it is off."""
    chosen = method(store, name)
    if chosen == "off":
        return None
    if chosen == "api_key":
        return identity.Named(api_keys.ApiKeyClient(name, env_path))
    return identity.Named(login_adapter(name, folder))


def build(store, env_path, folder):
    return {name: item for name in NAMES if (item := adapter(store, name, env_path, folder)) is not None}


class Connections:
    """What the setup screen and Ajustes → Conexiones read and change."""

    def __init__(self, store, chat, env_path):
        self.store, self.chat, self.env_path = store, chat, Path(env_path)
        self.folder = Path(store.path).parent

    def _apply(self, name):
        fresh = adapter(self.store, name, self.env_path, self.folder)
        if fresh is None:
            self.chat.providers.pop(name, None)
        else:
            self.chat.providers[name] = fresh
        if name == "ChatGPT":
            self.chat.provider = self.chat.providers.get("ChatGPT")

    def view(self):
        keys = api_keys.read_env(self.env_path)
        items = []
        for name in NAMES:
            service = api_keys.SERVICES[name]
            key = keys.get(service["variable"], "")
            items.append({"provider": name, "method": method(self.store, name), "key_saved": bool(key), "key_hint": api_keys.masked(key) if key else None,
                          "company": service["company"], "paid": service["paid"], "get_key": service["get_key"],
                          "login": LOGIN[name], "connected": name in self.chat.providers})
        return {"connections": items, "env_file": ".env"}

    def test(self, data):
        provider = data.get("provider")
        if provider not in NAMES:
            raise ConnectionError_("Esa IA no existe en DOBBY.")
        key = data.get("key")
        if not key:  # «Probar» with the key already saved.
            key = api_keys.read_env(self.env_path).get(api_keys.SERVICES[provider]["variable"], "")
            if not key:
                raise ConnectionError_("Todavía no hay una clave guardada para esta IA.")
        return api_keys.test_key(provider, key)

    def save_key(self, data):
        """Test the key first; only a key that works is saved, and the connection starts using it."""
        provider = data.get("provider")
        if provider not in NAMES:
            raise ConnectionError_("Esa IA no existe en DOBBY.")
        result = api_keys.test_key(provider, data.get("key"))
        api_keys.write_env(self.env_path, api_keys.SERVICES[provider]["variable"], api_keys.clean_key(provider, data.get("key")))
        _set_method(self.store, provider, "api_key")
        self._apply(provider)
        return {**self.view(), "tested": result}

    def remove_key(self, data):
        provider = data.get("provider")
        if provider not in NAMES:
            raise ConnectionError_("Esa IA no existe en DOBBY.")
        api_keys.write_env(self.env_path, api_keys.SERVICES[provider]["variable"], None)
        if method(self.store, provider) == "api_key":
            _set_method(self.store, provider, "login")
            self._apply(provider)
        return self.view()

    def set_method(self, data):
        provider, chosen = data.get("provider"), data.get("method")
        if provider not in NAMES or chosen not in METHODS:
            raise ConnectionError_("Elige cómo conectar esta IA.")
        if chosen == "api_key" and not api_keys.read_env(self.env_path).get(api_keys.SERVICES[provider]["variable"]):
            raise ConnectionError_("Primero pega y prueba una clave de API.")
        _set_method(self.store, provider, chosen)
        self._apply(provider)
        return self.view()
