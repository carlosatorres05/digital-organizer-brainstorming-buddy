"""Contraste entre claves actuales e informe antiguo, con datos ficticios y sin red."""
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from preview_linkedin import PreviewHandler
from preview_quota import SimulatedQuotaProvider
from test_jobs import PROFILE
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch


def main():
    with TemporaryDirectory(prefix="dobby-jobs-status-preview-", dir=Path(__file__).resolve().parent) as folder:
        root = Path(folder)
        store = Store(root / "preview.sqlite3")
        store.seed()
        (root / "empleo").mkdir()
        (root / "empleo" / "perfil.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        chat = ChatService(store, provider=SimulatedQuotaProvider())
        def no_network(*args, **kwargs):
            raise RuntimeError("Prueba local: red desactivada.")
        jobs = JobSearch(store, chat, root / "empleo", fetch=no_network)
        jobs.save_keys({"reed_key": "FAKE-LOCAL-TEST", "linkedin_client_id": "FAKE-ID", "linkedin_client_secret": "FAKE-SECRET"})
        sources = [
            {"name": "Adzuna", "ok": False, "count": 0, "error": "Sin usar: su API cuesta £8 al mes."},
            {"name": "Reed", "ok": False, "count": 0, "error": "Falta tu clave."},
            {"name": "ChatGPT (búsqueda web)", "ok": True, "count": 0},
        ]
        report = {"summary": "PRUEBA LOCAL: informe anterior, sin búsquedas reales.",
                  "ai_summary": "Este aviso es de una ejecución ficticia anterior: herramienta web no disponible."}
        with store.connection() as db:
            db.execute("INSERT INTO job_runs(id,trigger,started_at,finished_at,status,sources,found,new,report) VALUES(?,?,?,?,?,?,?,?,?)",
                       ("simulated-old-run", "manual", "2026-11-08T20:28:00Z", "2026-11-08T20:29:00Z", "done",
                        json.dumps(sources), 0, 0, json.dumps(report)))
        server = ThreadingHTTPServer(("127.0.0.1", 8766), partial(PreviewHandler, store=store, csrf="local-test-only", chat=chat))
        server.workbench_jobs = jobs
        print("Prueba de estados: http://127.0.0.1:8766/", flush=True)
        print("Carpeta temporal: " + str(root), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
