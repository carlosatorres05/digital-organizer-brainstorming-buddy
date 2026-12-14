"""Borradores compactos y recuperación: solo ejemplos locales, sin IA ni LinkedIn real."""
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from preview_linkedin import PreviewHandler
from preview_quota import SimulatedQuotaProvider
from test_jobs import PROFILE
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch


def main():
    with TemporaryDirectory(prefix="dobby-drafts-preview-", dir=Path(__file__).resolve().parent) as folder:
        root = Path(folder)
        store = Store(root / "preview.sqlite3")
        store.seed()
        (root / "empleo").mkdir()
        (root / "empleo" / "perfil.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        chat = ChatService(store, provider=SimulatedQuotaProvider())
        def no_network(*args, **kwargs):
            raise RuntimeError("Prueba local: no se permiten llamadas externas.")
        jobs = JobSearch(store, chat, root / "empleo", fetch=no_network)
        samples = [
            ("linkedin_post", "Post de LinkedIn · Proyecto de prueba A", True),
            ("linkedin_post", "Post de LinkedIn · Proyecto de prueba B", False),
            ("linkedin_profile", "Titular y Acerca de · PRUEBA LOCAL", False),
            ("linkedin_projects", "Proyectos · PRUEBA LOCAL", False),
        ]
        with store.connection() as db:
            for index, (kind, title, published) in enumerate(samples):
                text = ("LOCAL TEST · This is an example draft. No real post was created and no AI was called.\n\n"
                        "PRUEBA LOCAL · Este es un borrador de ejemplo. No se creó ninguna publicación real ni se consultó a una IA.")
                db.execute("INSERT INTO job_drafts(id,kind,title,content,provider,model,created_at,published_at,publish_ref,project_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (str(uuid.uuid4()), kind, title, text, "Gemini · PRUEBA", "simulado", f"2026-11-08T21:{50-index:02d}:00Z",
                            "2026-11-08T22:00Z" if published else None, "LOCAL-TEST-NOT-A-POST" if published else None,
                            "plc" if kind == "linkedin_post" else None))
        server = ThreadingHTTPServer(("127.0.0.1", 8766), partial(PreviewHandler, store=store, csrf="local-test-only", chat=chat))
        server.workbench_jobs = jobs
        print("Prueba de borradores: http://127.0.0.1:8766/", flush=True)
        print("Carpeta temporal: " + str(root), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
