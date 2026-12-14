"""AI connections with an API key (0.1.100).

Besides signing in with the official programs (Codex, Claude Code, Antigravity CLI), each
person can paste an API key of OpenAI, Anthropic or Google. The keys live only in the file
``.env`` in DOBBY's folder: it never goes to GitHub (.gitignore) and DOBBY never sends a key
back to the page; the page only sees the last four characters.

Google gives a free key for Gemini (with daily limits). OpenAI and Anthropic charge each
message to the owner of the key, so the screen says so before saving one.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from workbench.core import AUTOMATIC

AUTH_TYPE = "dobby_api_key"  # Not "api_key": a CLI that silently fell back to a paid key is still refused.
CATALOG_SECONDS = 600
TIMEOUT = 120
TEXT_INSTRUCTIONS = ("Responde en texto. Si el historial trae un resumen de lo anterior, úsalo como contexto; "
                     "contesta solo el mensaje actual.")

# One entry per connection of DOBBY. «paid» is shown before saving a key.
SERVICES = {
    "ChatGPT": {"variable": "OPENAI_API_KEY", "company": "OpenAI", "paid": True,
                "get_key": "https://platform.openai.com/api-keys", "pattern": r"sk-[A-Za-z0-9_\-]{20,}"},
    "Claude": {"variable": "ANTHROPIC_API_KEY", "company": "Anthropic", "paid": True,
               "get_key": "https://console.anthropic.com/settings/keys", "pattern": r"sk-ant-[A-Za-z0-9_\-]{20,}"},
    "Gemini": {"variable": "GEMINI_API_KEY", "company": "Google", "paid": False,
               "get_key": "https://aistudio.google.com/apikey", "pattern": r"[A-Za-z0-9_\-]{30,}"},
}
VARIABLES = tuple(item["variable"] for item in SERVICES.values())
LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


class KeyError_(ValueError):
    """A key that cannot be saved or used; the message is safe to show (it never contains the key)."""


# --- .env -------------------------------------------------------------------------------------

def read_env(path):
    """The variables of .env. A missing file is an empty one."""
    values = {}
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return values
    for line in lines:
        if line.lstrip().startswith("#"):
            continue
        match = LINE.match(line)
        if match:
            value = match.group(2)
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[match.group(1)] = value
    return values


def write_env(path, name, value):
    """Set or remove (value None) one variable and keep every other line of the file as it was."""
    path = Path(path)
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        lines = ["# Claves de DOBBY. Este archivo se queda en tu computadora: nunca se sube a GitHub."]
    out, done = [], False
    for line in lines:
        match = LINE.match(line) if not line.lstrip().startswith("#") else None
        if match and match.group(1) == name:
            if value is not None and not done:
                out.append(f"{name}={value}")
                done = True
            continue
        out.append(line)
    if value is not None and not done:
        out.append(f"{name}={value}")
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.replace(temporary, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def masked(key):
    return f"…{key[-4:]}" if key and len(key) > 8 else "…"


def clean_key(provider, value):
    if provider not in SERVICES:
        raise KeyError_("Esa conexión no acepta clave de API.")
    key = str(value or "").strip()
    if not key:
        raise KeyError_("Pega la clave.")
    if any(ch.isspace() for ch in key) or len(key) > 300:
        raise KeyError_("La clave no puede llevar espacios. Cópiala otra vez completa.")
    if not re.fullmatch(SERVICES[provider]["pattern"], key):
        raise KeyError_(f"Eso no parece una clave de {SERVICES[provider]['company']}. Cópiala otra vez desde su página.")
    return key


# --- HTTP ---------------------------------------------------------------------------------------

def _http(method, url, headers, body=None, opener=None, timeout=TIMEOUT):
    opener = opener or urlopen  # Read at call time, so tests can put a fake web in its place.
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = Request(url, data=data, method=method, headers={**headers, **({"Content-Type": "application/json"} if data else {})})
    try:
        with opener(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8") or "{}")
    except HTTPError as error:
        try:
            detail = json.loads(error.read().decode("utf-8", "replace") or "{}")
        except ValueError:
            detail = {}
        raise _http_error(error.code, detail) from None
    except (URLError, TimeoutError, OSError):
        raise KeyError_("No hay conexión con el servicio. Revisa tu internet e inténtalo otra vez.") from None
    except ValueError:
        raise KeyError_("El servicio respondió algo que DOBBY no entiende.") from None


def _http_error(code, detail):
    error = detail.get("error") if isinstance(detail, dict) else None
    text = (error.get("message") if isinstance(error, dict) else error if isinstance(error, str) else "") or ""
    text = re.sub(r"(sk-[A-Za-z0-9_\-]{4})[A-Za-z0-9_\-]+", r"\1…", str(text))[:200]  # Never echo a key.
    if code in (401, 403):
        return KeyError_("La clave no es válida o no tiene permiso. Revisa que la copiaste completa.")
    if code == 429:
        return KeyError_("El servicio dice que se acabó tu límite o tu saldo por ahora. " + text)
    if code == 404:
        return KeyError_("Ese modelo no está disponible con esta clave.")
    return KeyError_(f"El servicio respondió con un error ({code}). {text}".strip())


# --- Each service ---------------------------------------------------------------------------------

def _headers(provider, key):
    if provider == "ChatGPT":
        return {"Authorization": f"Bearer {key}"}
    if provider == "Claude":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    return {"x-goog-api-key": key}


SKIP_OPENAI = re.compile(r"audio|realtime|tts|transcribe|image|search|embedding|moderation|instruct|codex|dall|whisper|davinci|babbage|-\d{4}-\d{2}-\d{2}$")


def list_models(provider, key, opener=None):
    """The models this key can use. Listing them is free: no message is sent."""
    headers = _headers(provider, key)
    if provider == "ChatGPT":
        data = _http("GET", "https://api.openai.com/v1/models", headers, opener=opener, timeout=20)
        ids = sorted({item.get("id", "") for item in data.get("data") or [] if str(item.get("id", "")).startswith(("gpt-", "o"))
                      and not SKIP_OPENAI.search(str(item.get("id", "")))}, reverse=True)
        models = [{"id": item, "name": item} for item in ids]
        prefer = ("mini",)
    elif provider == "Claude":
        data = _http("GET", "https://api.anthropic.com/v1/models?limit=50", headers, opener=opener, timeout=20)
        models = [{"id": item["id"], "name": item.get("display_name") or item["id"]} for item in data.get("data") or [] if item.get("id")]
        prefer = ("sonnet", "haiku")
    else:
        data = _http("GET", "https://generativelanguage.googleapis.com/v1beta/models?pageSize=100", headers, opener=opener, timeout=20)
        models = [{"id": item["name"].split("/", 1)[-1], "name": item.get("displayName") or item["name"]}
                  for item in data.get("models") or [] if "generateContent" in (item.get("supportedGenerationMethods") or [])
                  and "gemini" in str(item.get("name", "")) and not re.search(r"embedding|tts|image|live|audio", str(item.get("name", "")))]
        prefer = ("flash",)
    if not models:
        raise KeyError_("La clave funciona, pero no trae ningún modelo de chat.")
    default = next((item["id"] for word in prefer for item in models if word in item["id"].lower()), models[0]["id"])
    for item in models:
        light = any(word in item["id"].lower() for word in ("mini", "flash", "haiku", "lite", "nano"))
        item.update(efforts=["medium"], default_effort="medium", input_modalities=["text"], tier="light" if light else "normal")
    return models, default


def _history_text(history):
    if not history:
        return ""
    return "# Historial previo real\n" + json.dumps(history, ensure_ascii=False) + "\n\n# Mensaje actual\n"


def ask(provider, key, model, prompt, history, opener=None):
    """One answer. Returns (text, usage)."""
    text = _history_text(history) + prompt
    headers = _headers(provider, key)
    if provider == "ChatGPT":
        data = _http("POST", "https://api.openai.com/v1/chat/completions", headers,
                     {"model": model, "messages": [{"role": "system", "content": TEXT_INSTRUCTIONS}, {"role": "user", "content": text}]}, opener)
        choice = (data.get("choices") or [{}])[0].get("message") or {}
        usage = data.get("usage") or {}
        return str(choice.get("content") or ""), {"input_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens")}
    if provider == "Claude":
        data = _http("POST", "https://api.anthropic.com/v1/messages", headers,
                     {"model": model, "max_tokens": 8000, "system": TEXT_INSTRUCTIONS, "messages": [{"role": "user", "content": text}]}, opener)
        parts = [item.get("text", "") for item in data.get("content") or [] if item.get("type") == "text"]
        usage = data.get("usage") or {}
        return "".join(parts), {"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens")}
    data = _http("POST", f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", headers,
                 {"systemInstruction": {"parts": [{"text": TEXT_INSTRUCTIONS}]}, "contents": [{"role": "user", "parts": [{"text": text}]}]}, opener)
    candidate = (data.get("candidates") or [{}])[0]
    parts = [item.get("text", "") for item in (candidate.get("content") or {}).get("parts") or [] if not item.get("thought")]
    usage = data.get("usageMetadata") or {}
    return "".join(parts), {"input_tokens": usage.get("promptTokenCount"), "output_tokens": usage.get("candidatesTokenCount")}


class ApiKeyClient:
    """A connection of DOBBY (ChatGPT, Claude or Gemini) through an API key in .env.

    It answers with text only: no web search, images or computer tools (those come with the
    official programs). Services do not tell DOBBY how much is left, like Gemini's program."""

    auto_destination = True
    quota_reported = False
    reports_progress = False

    def __init__(self, provider, env_path, opener=None):
        if provider not in SERVICES:
            raise ValueError("Conexión sin clave de API.")
        self.provider, self.env_path, self.opener = provider, Path(env_path), opener
        self._lock = threading.Lock()
        self._catalog = None

    def key(self):
        return os.environ.get(SERVICES[self.provider]["variable"]) or read_env(self.env_path).get(SERVICES[self.provider]["variable"], "")

    def forget(self):
        with self._lock:
            self._catalog = None

    def _unavailable(self, message):
        service = SERVICES[self.provider]
        return {"available": False, "connected": False, "provider": self.provider, "auth_type": None, "installed": True, "needs_login": False,
                "needs_key": True, "models": [], "default_model": None, "message": message, "setup_url": service["get_key"], "method": "api_key"}

    def config(self):
        key = self.key()
        if not key:
            return self._unavailable(f"Falta la clave de API de {SERVICES[self.provider]['company']}.")
        with self._lock:
            if self._catalog and self._catalog[0] == key[-6:] and time.monotonic() < self._catalog[1]:
                return json.loads(json.dumps(self._catalog[2]))
        try:
            models, default = list_models(self.provider, key, self.opener)
        except KeyError_ as error:
            return self._unavailable(str(error))
        service = SERVICES[self.provider]
        configuration = {"available": True, "connected": True, "provider": self.provider, "auth_type": AUTH_TYPE, "installed": True,
                         "needs_login": False, "models": models, "default_model": default, "method": "api_key", "key_hint": masked(key),
                         "paid": service["paid"], "setup_url": service["get_key"],
                         "message": f"Conectado con tu clave de API de {service['company']} ({masked(key)})."
                         + (" Cada mensaje se cobra a tu cuenta de " + service["company"] + "." if service["paid"] else " Usa el nivel gratis de Google, con límites por día.")}
        with self._lock:
            self._catalog = (key[-6:], time.monotonic() + CATALOG_SECONDS, configuration)
        return json.loads(json.dumps(configuration))

    def quota_state(self):
        return {"account_binding": None, "limits": {"available": False, "connected": bool(self.key()), "provider": self.provider,
                                                    "source": "api_key", "scope": "account", "checked_at": None, "buckets": [], "reported": False,
                                                    "message": f"{SERVICES[self.provider]['company']} no le dice a DOBBY cuánto te queda; míralo en su página."}}

    def usage_limits(self):
        return self.quota_state()["limits"]

    def complete_for_account(self, prompt, history, model, effort, account_binding, expected_model, expected_effort, **options):
        return self.complete(prompt, history, model, effort, **options)

    def complete(self, prompt, history, model=AUTOMATIC, effort=AUTOMATIC, **_options):
        from workbench.chat import ChatError
        key = self.key()
        if not key:
            raise ChatError(f"Falta la clave de API de {SERVICES[self.provider]['company']}. Ponla en Ajustes → Conexiones.", 503, {"code": "api_key_missing"})
        configuration = self.config()
        if not configuration.get("available"):
            raise ChatError(configuration.get("message") or "La clave no funciona.", 503, {"code": "api_key_invalid"})
        chosen = configuration["default_model"] if model in (None, AUTOMATIC) else model
        if chosen not in {item["id"] for item in configuration["models"]}:
            raise ChatError("Ese modelo no está en tu clave; no se cambió por otro.", 400, {"code": "invalid_model"})
        try:
            text, usage = ask(self.provider, key, chosen, prompt, history, self.opener)
        except KeyError_ as error:
            raise ChatError(str(error), 503, {"code": "api_key_failed"}) from None
        if not text.strip():
            raise ChatError(f"{SERVICES[self.provider]['company']} no devolvió texto.", 503, {"code": "api_key_empty"})
        return {"answer": text, "model": chosen, "effort": "medium", "usage": usage}


def test_key(provider, key, opener=None):
    """«Probar conexión»: lists the models with this key (free, sends no message)."""
    key = clean_key(provider, key)
    models, default = list_models(provider, key, opener)
    return {"ok": True, "models": len(models), "default_model": default, "key_hint": masked(key),
            "message": f"Funciona: {len(models)} modelos disponibles; DOBBY usará {default} si no eliges otro."}
