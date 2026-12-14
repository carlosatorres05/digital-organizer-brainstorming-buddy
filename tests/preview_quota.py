"""Manual QA server: simulated quota only; all model inference is forbidden.

Run from the repository with ``python tests/preview_quota.py`` and open the
printed localhost URL. Use this preview to inspect the warning and cancel it.
Its SQLite database is temporary and is removed when the server stops.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
import re
import secrets
import sys
from tempfile import TemporaryDirectory


REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))

from app import Handler
from workbench.chat import ChatService
from workbench.core import Store


class SimulatedQuotaProvider:
    """Explicit local fixture; never starts Codex or reads account credentials."""

    def __init__(self):
        self.resets_at = int((datetime.now(timezone.utc) + timedelta(days=7)).timestamp())

    def config(self):
        return {
            "available": True,
            "provider": "ChatGPT",
            "auth_type": "chatgpt",
            "message": "Prueba local: cuota simulada; sin consultas a modelos.",
            "models": [{
                "id": "gpt-6.1-sol", "name": "GPT-6.1 Sol",
                "default_effort": "low", "efforts": ["low", "max"],
            }],
            "default_model": "gpt-6.1-sol",
        }

    def usage_limits(self):
        return {
            "available": True,
            "connected": True,
            "provider": "ChatGPT",
            "scope": "account",
            "source": "codex",
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "message": "Prueba local: cuota simulada; sin consultas a modelos.",
            "buckets": [{
                "id": "codex", "name": "Codex · prueba local",
                "primary": {
                    "used_percent": 91,
                    "remaining_percent": 9,
                    "window_minutes": 10080,
                    "resets_at": self.resets_at,
                },
                "secondary": None,
            }],
        }

    def quota_state(self):
        return {"limits": self.usage_limits(), "account_binding": "qa-only-account"}

    def complete(self, *args, **kwargs):
        raise AssertionError("Esta prueba prohíbe inferencia: usa No enviar o Escape.")

    def complete_for_account(self, *args, **kwargs):
        raise AssertionError("Esta prueba prohíbe inferencia: usa No enviar o Escape.")


class PreviewHandler(Handler):
    def reply(self, status, data, mime="application/json; charset=utf-8"):
        if mime.startswith("text/html"):
            html = data.decode("utf-8") if isinstance(data, bytes) else str(data)
            html = re.sub(r"<title>.*?</title>", "<title>Prueba local</title>", html, count=1)
            html = html.replace(
                '<span id="breadcrumb">Mesa de trabajo</span>',
                '<span id="breadcrumb">Prueba local · cuota simulada</span>',
                1,
            )
            data = html.encode("utf-8")
        return super().reply(status, data, mime)


def main():
    parser = argparse.ArgumentParser(description="DOBBY: vista local de cuota simulada sin inferencia")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="dobby-quota-preview-", dir=Path(__file__).resolve().parent) as temporary:
        store = Store(Path(temporary) / "preview.sqlite3")
        store.seed()
        chat = ChatService(store, provider=SimulatedQuotaProvider())
        server = ThreadingHTTPServer(
            ("127.0.0.1", args.port),
            partial(PreviewHandler, store=store, csrf=secrets.token_urlsafe(32), chat=chat),
        )
        print(f"Prueba local · cuota simulada: http://127.0.0.1:{server.server_address[1]}/", flush=True)
        print("Sin consultas a modelos. Prueba No enviar o Escape. Ctrl+C para detener y borrar la base temporal.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
