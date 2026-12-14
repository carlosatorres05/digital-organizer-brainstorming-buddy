"""Vista de prueba local: free mode con herramientas, su pregunta en el chat y Deshacer.

Ejecutar: ``python tests/preview_elfo.py`` y abrir http://127.0.0.1:8767/
Todo es simulado: «Claude» es una conexión ficticia que pide leer un archivo, cambiarlo
y ejecutar un comando sobre una carpeta de ejemplo temporal. Ningún comando se ejecuta
de verdad, no se consulta ningún modelo ni cuenta, y nada toca ``data/``.
"""
from __future__ import annotations

from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))

from preview_formato import Simulated, providers  # noqa: E402
from preview_quota import PreviewHandler  # noqa: E402
from workbench import elf  # noqa: E402
from workbench.chat import ChatService  # noqa: E402
from workbench.core import Store  # noqa: E402


class SimulatedHands(Simulated):
    """A fictitious connection with tools: it asks DOBBY before each step, like the real program."""
    elf_tools, reports_progress = True, True

    def __init__(self, *args, folder, **kwargs):
        super().__init__(*args, **kwargs)
        self.folder = Path(folder)

    def complete_for_account(self, prompt, history, model, effort, binding, expected_model, expected_effort, *, image_inputs=None, on_progress=None, tools=None):
        if tools is None:
            return super().complete_for_account(prompt, history, model, effort, binding, expected_model, expected_effort, image_inputs=image_inputs)
        target, done = self.folder / "saludo.py", []
        on_progress("Claude · leyendo AGENTS.md")
        tools.authorize(elf.Action(elf.READ, "Read", path=str(REPOSITORY / "AGENTS.md"), key="s1")); tools.finished("s1", True)
        tools.authorize(elf.Action(elf.READ, "Read", path=str(REPOSITORY / "data" / "workbench.sqlite3"), key="s2"))
        if tools.authorize(elf.Action(elf.READ, "Read", path=str(target), key="s3")).allowed:
            tools.finished("s3", True)
            done.append("Leí `saludo.py`.")
        edit = elf.Action(elf.WRITE, "Edit", path=str(target), old='print("hola")', new='print("hola, {{owner}}")', note="Personalizar el saludo", key="s4")
        if tools.authorize(edit).allowed:
            target.write_text(target.read_text(encoding="utf-8").replace('print("hola")', 'print("hola, {{owner}}")'), encoding="utf-8")
            tools.finished("s4", True)
            done.append("Cambié el saludo en `saludo.py`.")
        else:
            done.append("No cambié `saludo.py` porque no lo aprobaste.")
        command = elf.Action(elf.COMMAND, "PowerShell", command='python -m unittest discover -s tests -p "test_*.py" -q', note="Correr las pruebas", key="s5")
        if tools.authorize(command).allowed:
            tools.finished("s5", True)
            done.append("Corrí las pruebas (simulado: en esta vista ningún comando se ejecuta).")
        else:
            done.append("No corrí las pruebas porque no lo aprobaste.")
        text = "### Lo que hice\n" + "\n".join("- " + line for line in done) + "\n\n*Respuesta y acciones simuladas de esta vista de prueba.*"
        return {"answer": text, "model": expected_model, "effort": expected_effort, "usage": {"totalTokens": 900, "inputTokens": 700, "outputTokens": 200}}


def main(port=8767):
    # The base lives in its own «data» folder and the example outside DOBBY's folder,
    # so the view shows the three cases: free, refused and asked.
    with TemporaryDirectory(prefix="dobby-elfo-preview-", dir=Path(__file__).resolve().parent) as temporary, TemporaryDirectory(prefix="dobby-elfo-ejemplo-") as outside:
        sample = Path(outside).resolve()
        (sample / "saludo.py").write_text('# Archivo de ejemplo de la vista de prueba\nprint("hola")\nprint("fin")\n', encoding="utf-8")
        (Path(temporary) / "data").mkdir()
        store = Store(Path(temporary) / "data" / "preview.sqlite3")
        store.seed()
        fakes = providers()
        fakes["Claude"] = SimulatedHands("Claude", "claude_subscription", [("claude-sonnet-5-5", "Sonnet 5.5", "normal"), ("claude-haiku-5-5", "Haiku 5.5", "light")], 62, folder=sample)
        chat = ChatService(store, providers=fakes)
        server = ThreadingHTTPServer(("127.0.0.1", port), partial(PreviewHandler, store=store, csrf=secrets.token_urlsafe(32), chat=chat))
        print(f"Prueba local de {{{{free_mode}}}} con acciones simuladas en http://127.0.0.1:{port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 8767)
