"""Vista de prueba local: formato de las respuestas, segunda opción y free mode.

Ejecutar: ``python tests/preview_formato.py`` y abrir http://127.0.0.1:8766/
Todo es simulado: tres conexiones ficticias, ChatGPT con poca cuota y respuestas
escritas en este archivo. No consulta ningún modelo ni cuenta, y usa una base
temporal que se borra al cerrar; no toca ``data/``.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))

from preview_quota import PreviewHandler  # noqa: E402
from workbench.chat import ChatService  # noqa: E402
from workbench.core import Store  # noqa: E402

ANSWER = """Claro, **{{owner}}**. En la imagen veo que tus mods están en un archivo **ZIP** y que también tienes *shaders*. Así se instalan en **Minecraft Java para Windows**:

### 1. Revisa qué cargador necesitan

Los mods requieren **Forge, NeoForge, Fabric o Quilt**, y deben coincidir con tu versión, por ejemplo `1.20.1`.

> **No instales Java todavía:** la versión depende de Minecraft y del cargador.

### 2. Copia los archivos

1. Pulsa `Win + R` y escribe `%appdata%\\.minecraft`.
2. Abre la carpeta `mods` (créala si no existe).
   - Los `.jar` van en `mods`.
   - Los *shaders* van en `shaderpacks`.
3. Abre el **Launcher** y elige el perfil del cargador.

| Carpeta | Qué va dentro |
|:--|:--|
| `mods` | Archivos `.jar` |
| `resourcepacks` | Paquetes de recursos |
| `shaderpacks` | Shaders |

```powershell
explorer "$env:APPDATA\\.minecraft\\mods"
```

Más detalle en la [guía de Fabric](https://fabricmc.net/use/). *Respuesta simulada de esta vista de prueba.*"""


class Simulated:
    """A fictitious connection: fixed catalog, fixed quota and a written answer."""
    reports_progress = False

    def __init__(self, name, auth, models, remaining, images=True, reported=True):
        self.name, self.auth, self.models, self.remaining, self.images = name, auth, models, remaining, images
        self.quota_reported = reported
        self.resets_at = int((datetime.now(timezone.utc) + timedelta(days=3)).timestamp())

    def config(self):
        rows = [{"id": model, "name": label, "default_effort": "low", "efforts": ["low", "high"], "tier": tier,
                 "input_modalities": ["text", "image"] if self.images else ["text"]} for model, label, tier in self.models]
        return {"available": True, "provider": self.name, "auth_type": self.auth, "message": "Prueba local: conexión simulada.",
                "models": rows, "default_model": rows[0]["id"]}

    def usage_limits(self):
        window = {"used_percent": 100 - self.remaining, "remaining_percent": self.remaining, "window_minutes": 10080, "resets_at": self.resets_at}
        source = {"ChatGPT": "codex", "Claude": "claude_code"}.get(self.name, "antigravity_acp")
        return {"available": self.quota_reported, "connected": True, "provider": self.name, "scope": "account", "source": source,
                "checked_at": datetime.now(timezone.utc).isoformat(), "message": "Prueba local: cuota simulada.", "reported": self.quota_reported,
                "buckets": [{"id": "codex" if self.name == "ChatGPT" else self.name.lower(), "primary": window, "secondary": None}] if self.quota_reported else []}

    def quota_state(self):
        return {"limits": self.usage_limits(), "account_binding": "prueba-" + self.name if self.quota_reported else None}

    def complete_for_account(self, prompt, history, model, effort, binding, expected_model, expected_effort, *, image_inputs=None):
        text = ANSWER
        if "Quién eres (modo {{free_mode}}" in prompt:
            version = prompt.split("- Versión: ", 1)[1].split(".\n", 1)[0]
            text = (f"Soy **DOBBY**, versión **{version}**, y en este turno respondo a través de **{self.name}**.\n\n"
                    "### Lo que sé de mí\n- Dónde vivo y cómo están organizados mis archivos.\n- Qué conexiones tengo y cómo decide **Auto**.\n\n"
                    "### Lo que todavía no puedo\n- Leer archivos ni ver carpetas.\n- Cambiar mi propio código.\n\n*Respuesta simulada de esta vista de prueba.*")
        if image_inputs:
            text += f"\n\nRecibí {len(image_inputs)} imagen(es) en esta prueba."
        return {"answer": text, "model": expected_model, "effort": expected_effort, "usage": {"totalTokens": 640, "inputTokens": 500, "outputTokens": 140}}


def providers():
    return {"ChatGPT": Simulated("ChatGPT", "chatgpt", [("gpt-6.1-sol", "GPT-6.1 Sol", "normal"), ("gpt-6.1-terra", "GPT-6.1 Terra", "light")], 3),
            "Claude": Simulated("Claude", "claude_subscription", [("claude-sonnet-5-5", "Sonnet 5.5", "normal"), ("claude-haiku-5-5", "Haiku 5.5", "light")], 62),
            "Gemini": Simulated("Gemini", "google_ai_subscription", [("gemini-3.8-flash", "Gemini 3.8 Flash", "normal")], 0, reported=False)}


def main(port=8766):
    with TemporaryDirectory(prefix="dobby-formato-preview-", dir=Path(__file__).resolve().parent) as temporary:
        store = Store(Path(temporary) / "preview.sqlite3")
        store.seed()
        chat = ChatService(store, providers=providers())
        server = ThreadingHTTPServer(("127.0.0.1", port), partial(PreviewHandler, store=store, csrf=secrets.token_urlsafe(32), chat=chat))
        print(f"Prueba local con conexiones y respuestas simuladas en http://127.0.0.1:{port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 8766)
