"""Local-only visual fixture for per-answer quota; no model or account access.

Run ``python tests/preview_usage.py``. All answers, tokens and percentages in
this temporary app are explicit test data, separate from the real DOBBY store.
"""
from __future__ import annotations

from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

from preview_quota import PreviewHandler, SimulatedQuotaProvider
from workbench.chat import ChatService
from workbench.core import Store


class SimulatedUsageProvider(SimulatedQuotaProvider):
    def __init__(self):
        super().__init__()
        self.answers = 0

    def config(self):
        result = super().config()
        result["models"][0]["input_modalities"] = ["text", "image"]
        return result

    def usage_limits(self):
        limits = super().usage_limits()
        window = limits["buckets"][0]["primary"]
        window["used_percent"] = 32 + self.answers
        window["remaining_percent"] = 100 - window["used_percent"]
        return limits

    def complete(self, prompt, history, model, effort, *, image_inputs=None):
        self.answers += 1
        images = image_inputs or []
        assert all(item.get("type") == "image" and item.get("url", "").startswith("data:image/") for item in images)
        answer = "Esta es una respuesta de prueba local. Los tokens y el porcentaje son simulados; no se consultó a ningún modelo."
        if images:
            answer += " Recibí " + str(len(images)) + " imagen en el transporte nativo de esta prueba."
        return {"answer": answer,
                "model": "gpt-6.1-sol", "effort": "low",
                "usage": {"totalTokens": 120, "inputTokens": 100, "outputTokens": 20}}

    def complete_for_account(self, prompt, history, model, effort, *args, **kwargs):
        return self.complete(prompt, history, model, effort, **kwargs)


def main():
    with TemporaryDirectory(prefix="dobby-usage-preview-", dir=Path(__file__).resolve().parent) as temporary:
        store = Store(Path(temporary) / "preview.sqlite3")
        store.seed()
        chat = ChatService(store, provider=SimulatedUsageProvider())
        server = ThreadingHTTPServer(("127.0.0.1", 8766), partial(PreviewHandler, store=store, csrf=secrets.token_urlsafe(32), chat=chat))
        print("Prueba local: tokens y cuota simulados en http://127.0.0.1:8766/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
