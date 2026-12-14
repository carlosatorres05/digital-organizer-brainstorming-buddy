"""Vista de prueba local: la mascota y los mensajes de error (0.1.52).

Ejecutar: ``python tests/preview_mascota.py`` y abrir http://127.0.0.1:8768/
Todo es simulado: ChatGPT, Claude y Gemini son conexiones ficticias que tardan unos segundos y
responden o fallan según lo que escribas. No se consulta ningún modelo ni cuenta, no se gasta
cuota y la base es temporal (se borra al cerrar); no toca ``data/``.

Qué escribir en el chat (con destino Auto o eligiendo la conexión a mano):
- cualquier cosa ................. responde en 4 s (mascota trabajando y luego celebra una vez)
- «lento» ........................ responde en 15 s
- «falla» ........................ el proveedor falla
- «tiempo» ....................... se agota el tiempo de espera
- «conexion» ..................... se pierde la conexión con el programa de la IA
- «herramienta» .................. falla una herramienta
- «Detener» en cualquier respuesta (en el chat o en Dobby de la esquina) ... la tarea queda cancelada
Dobby en la esquina: en Ajustes elige «En la esquina» y abre http://127.0.0.1:8768/esquina en otra pestaña angosta
(en Windows es su propia ventanita). Mientras esa pestaña está abierta, el Dobby del chat no sale: es el mismo.
«Volver al chat de DOBBY» (clic derecho en Dobby) lo regresa. Lo que elijas se guarda en la carpeta temporal.
Las causas técnicas se escriben en esta ventana, como en logs/tareas.log de DOBBY.
"""
from __future__ import annotations

from functools import partial
from http.server import ThreadingHTTPServer
import logging
import os
from pathlib import Path
import secrets
import sys
import time
from tempfile import TemporaryDirectory

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))

from preview_formato import Simulated  # noqa: E402
from preview_quota import PreviewHandler  # noqa: E402
from workbench import chat as chat_module, corner  # noqa: E402
from workbench.chat import ChatError, ChatService  # noqa: E402
from workbench.core import Store  # noqa: E402

FAILURES = {
    "falla": lambda name: ChatError(f"{name} no completó la respuesta (simulado). No se ha repetido la consulta."),
    "tiempo": lambda name: ChatError(f"{name} no respondió a tiempo (simulado). La consulta no se repite automáticamente.", 504),
    "conexion": lambda name: ChatError(f"Se perdió la conexión con el programa de {name} (simulado)."),
    "herramienta": lambda name: ChatError(f"{name} intentó usar una herramienta no permitida (simulado). La conexión se ha cerrado."),
}


class Slow(Simulated):
    """A fictitious connection that takes a few seconds and fails on purpose with certain words."""
    reports_progress, elf_tools, can_stop = True, True, True

    def complete_for_account(self, prompt, history, model, effort, binding, expected_model, expected_effort, *, image_inputs=None, on_progress=None, tools=None,
                             stop_requested=None, **ignored):
        # Only what the owner wrote decides: it comes last, after DOBBY's «# Tarea» heading.
        words = prompt.rsplit("# Tarea\n", 1)[-1].lower().replace("ó", "o")
        if tools is not None:
            # free mode: works until «Detener» (at most one minute), like a real program that is told to stop.
            for second in range(60):
                if tools.stop_requested():
                    raise ChatError("{{owner}} detuvo esta respuesta de {{free_mode}}.")
                on_progress and on_progress(f"{self.name} trabaja en {{{{free_mode}}}} (simulado) · {second} s · pulsa Detener")
                time.sleep(1)
        wait = 15 if "lento" in words else 2 if any(word in words for word in FAILURES) else 4
        for second in range(wait):
            if stop_requested and stop_requested():
                raise ChatError("{{owner}} detuvo esta respuesta. No se ha repetido la consulta.")
            on_progress and on_progress(f"{self.name} está pensando (simulado) · {second + 1} de {wait} s")
            time.sleep(1)
        for word, failure in FAILURES.items():
            if word in words:
                raise failure(self.name)
        return {"answer": f"Respuesta simulada de **{self.name}** después de {wait} s. La mascota debería celebrar una vez y volver a esperar.",
                "model": expected_model, "effort": expected_effort, "usage": {"totalTokens": 320, "inputTokens": 250, "outputTokens": 70}}


def pretend_corner(root, port, **ignored):
    # Outside its little window of Windows, «En la esquina» is the page /esquina in another tab.
    corner._launched[0] = time.monotonic()
    print(f"Dobby en la esquina: abre http://127.0.0.1:{port}/esquina en otra pestaña angosta.", flush=True)
    return {"opened": True}


def main(port=8768):
    with TemporaryDirectory(prefix="dobby-mascota-preview-", dir=Path(__file__).resolve().parent) as temporary:
        # Where Dobby lives is kept in this temporary folder, not in the real DOBBY of %LOCALAPPDATA%.
        os.environ["LOCALAPPDATA"] = temporary
        corner.launch = pretend_corner
        (Path(temporary) / "data").mkdir()
        store = Store(Path(temporary) / "data" / "preview.sqlite3")
        store.seed()
        fakes = {"ChatGPT": Slow("ChatGPT", "chatgpt", [("gpt-6.1-sol", "GPT-6.1 Sol", "normal")], 70),
                 "Claude": Slow("Claude", "claude_subscription", [("claude-sonnet-5-5", "Sonnet 5.5", "normal")], 62),
                 "Gemini": Slow("Gemini", "google_ai_subscription", [("gemini-3.8-flash", "Gemini 3.8 Flash", "normal")], 50)}
        chat = ChatService(store, providers=fakes)
        # The task log goes to this window instead of logs/tareas.log.
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
        chat_module.TASK_LOG.addHandler(console)
        chat_module.TASK_LOG.setLevel(logging.INFO)
        server = ThreadingHTTPServer(("127.0.0.1", port), partial(PreviewHandler, store=store, csrf=secrets.token_urlsafe(32), chat=chat))
        print(f"Prueba local de la mascota con conexiones simuladas en http://127.0.0.1:{port}/", flush=True)
        print("Escribe «falla», «tiempo», «conexion», «herramienta» o «lento» para ver cada caso. Ctrl+C para cerrar.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 8768)
