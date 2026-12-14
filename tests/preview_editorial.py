"""Vista editorial ficticia; sin planificadores, red externa ni consultas reales."""
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from preview_linkedin import PreviewHandler
from test_editorial import CheapProvider
from test_jobs import PROFILE
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch


class PreviewProvider(CheapProvider):
    writing = False

    def complete(self, *args, **kwargs):
        result = super().complete(*args, **kwargs)
        if self.writing:
            result["answer"] = ("LOCAL TEST · Building a robot cell helped our team connect PLC control with a physical prototype. "
                                "I applied the sensor checks I had practiced in an earlier project.\n\n"
                                "PRUEBA LOCAL · Construir una celda robótica nos ayudó a conectar el control PLC con un prototipo físico. "
                                "Apliqué las comprobaciones de sensores que había practicado en un proyecto anterior.")
        else:
            result["answer"] = "PRUEBA LOCAL · La integración del prototipo podría ser un tema útil. Confirmar el resultado y la aportación individual antes de redactar."
        return result


def main():
    with TemporaryDirectory(prefix="dobby-editorial-preview-", dir=Path(__file__).resolve().parent) as folder:
        root = Path(folder)
        store = Store(root / "preview.sqlite3")
        store.seed()
        (root / "empleo").mkdir()
        (root / "empleo" / "perfil.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        providers = {name: PreviewProvider(name) for name in ("ChatGPT", "Claude", "Gemini")}
        chat = ChatService(store, providers=providers)
        def no_network(*args, **kwargs):
            raise RuntimeError("PRUEBA LOCAL: red externa bloqueada.")
        jobs = JobSearch(store, chat, root / "empleo", fetch=no_network)
        now = datetime.now(timezone.utc)
        previous = jobs.editorial.add_project("Sensores · ejemplo ficticio", "Práctica de comprobación y calibración de sensores de proximidad.")["id"]
        jobs.editorial.save_context({"project_id": "plc", "event_date": (now - timedelta(days=2)).date().isoformat(),
                                     "previous_id": previous, "learning": "Apliqué las comprobaciones de sensores antes de integrar el prototipo."})
        providers["Gemini"].writing = True
        jobs.draft("linkedin_post", project_id="plc")
        providers["Gemini"].writing = False
        jobs.monthly.save({"enabled": True, "notes": "PRUEBA LOCAL: construimos un prototipo en equipo. Pendiente confirmar aportación individual."})
        jobs.monthly.run()
        with store.connection() as db:
            jobs._set(db, "linkedin_token", "LOCAL-TEST-NOT-A-CREDENTIAL")
            jobs._set(db, "linkedin_person", "urn:li:person:local-test")
            jobs._set(db, "linkedin_name", "PRUEBA LOCAL · red desactivada")
            jobs._set(db, "linkedin_expires", (now + timedelta(days=60)).isoformat())
        server = ThreadingHTTPServer(("127.0.0.1", 8766), partial(PreviewHandler, store=store, csrf="local-test-only", chat=chat))
        server.workbench_jobs = jobs
        print("Prueba editorial: http://127.0.0.1:8766/", flush=True)
        print("Carpeta temporal: " + str(root), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            jobs.stop()
            server.server_close()


if __name__ == "__main__":
    main()
