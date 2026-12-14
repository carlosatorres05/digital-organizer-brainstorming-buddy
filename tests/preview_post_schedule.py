"""Horarios de prueba: no arranca el planificador, no usa LinkedIn ni modelos reales."""
from datetime import datetime, timedelta, timezone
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
from workbench.jobs import JobSearch, london


def main():
    with TemporaryDirectory(prefix="dobby-post-schedule-preview-", dir=Path(__file__).resolve().parent) as folder:
        root = Path(folder)
        store = Store(root / "preview.sqlite3")
        store.seed()
        (root / "empleo").mkdir()
        (root / "empleo" / "perfil.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        chat = ChatService(store, provider=SimulatedQuotaProvider())
        def no_network(*args, **kwargs):
            raise RuntimeError("Prueba local: no se permiten llamadas externas.")
        jobs = JobSearch(store, chat, root / "empleo", fetch=no_network)
        now = datetime.now(timezone.utc)
        with store.connection() as db:
            jobs._set(db, "linkedin_token", "LOCAL-TEST-NOT-A-CREDENTIAL")
            jobs._set(db, "linkedin_person", "urn:li:person:local-test")
            jobs._set(db, "linkedin_name", "PRUEBA LOCAL · sin publicaciones reales")
            jobs._set(db, "linkedin_expires", (now + timedelta(days=60)).isoformat())
            for index, title in enumerate(("Post de prueba A", "Post de prueba B", "Post de prueba C")):
                content = ("LOCAL TEST · Example post " + str(index + 1) + ". No real post or AI call.\n\n"
                           "PRUEBA LOCAL · Publicación de ejemplo. Sin publicación real ni consultas a modelos.")
                db.execute("INSERT INTO job_drafts(id,kind,title,content,provider,model,created_at) VALUES(?,?,?,?,?,?,?)",
                           (str(uuid.uuid4()), "linkedin_post", title, content, "Gemini · PRUEBA", "simulado", (now - timedelta(minutes=index)).isoformat()))
        server = ThreadingHTTPServer(("127.0.0.1", 8766), partial(PreviewHandler, store=store, csrf="local-test-only", chat=chat))
        server.workbench_jobs = jobs
        print("Prueba de programación: http://127.0.0.1:8766/", flush=True)
        print("Primera fecha sugerida (Londres): " + (london(now) + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0).isoformat(timespec="minutes"), flush=True)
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
