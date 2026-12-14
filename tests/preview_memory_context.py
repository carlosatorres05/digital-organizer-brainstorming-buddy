"""Vista aislada de Memoria Auto; perfil ficticio y ningún proveedor real."""
from functools import partial
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from preview_linkedin import PreviewHandler
from test_chat import FakeProvider
from test_jobs import PROFILE
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch


class MemoryPreviewProvider(FakeProvider):
    def complete(self, *args, **kwargs):
        result = super().complete(*args, **kwargs)
        result["answer"] = (
            "PRUEBA LOCAL · Sin llamadas a modelos.\n\n"
            "La memoria de este ejemplo identifica a Alex, con Hull como base declarada "
            "de estudios. No es una ubicación en tiempo real.\n\n"
            "Abre la ficha del modelo y Memoria usada para revisar las notas incluidas."
        )
        return result


def main():
    with TemporaryDirectory(prefix="dobby-memory-preview-", dir=Path(__file__).resolve().parent) as folder:
        root = Path(folder)
        store = Store(root / "preview.sqlite3"); store.seed()
        store.save_note(None, "Identidad · ejemplo ficticio", "Me llamo Alex. Este perfil es ficticio y solo se usa para comprobar la interfaz.", True, always_use=True, source="Fixture local revisado · sin datos reales")
        store.save_note(None, "Ubicación · contexto declarado", "Mi base de estudios declarada es Hull, Reino Unido. No es geolocalización en tiempo real.", True, always_use=True, source="Fixture local revisado · sin datos reales")
        store.save_note(None, "Preferencias de aprendizaje", "Prefiero pistas graduales para Python y pandas, sin dar la solución completa salvo que la pida.", True, source="Fixture local revisado · sin datos reales")
        (root / "empleo").mkdir()
        (root / "empleo" / "perfil.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        chat = ChatService(store, providers={"ChatGPT": MemoryPreviewProvider()})
        def no_network(*args, **kwargs):
            raise RuntimeError("Prueba local: red externa bloqueada.")
        jobs = JobSearch(store, chat, root / "empleo", fetch=no_network)
        server = ThreadingHTTPServer(("127.0.0.1", 8766), partial(PreviewHandler, store=store, csrf="local-test-only", chat=chat))
        server.workbench_jobs = jobs
        print("PRUEBA LOCAL: http://127.0.0.1:8766/", flush=True)
        print("Carpeta temporal: " + str(root), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
