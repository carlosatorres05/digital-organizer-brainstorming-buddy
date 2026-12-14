"""Vista aislada: 135 ofertas ficticias, selección simulada y red externa bloqueada."""
from functools import partial
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from preview_linkedin import PreviewHandler
from test_job_matching import Selector, reed_items
from test_jobs import PROFILE
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch


def main():
    with TemporaryDirectory(prefix="dobby-matching-preview-", dir=Path(__file__).resolve().parent) as folder:
        root = Path(folder)
        store = Store(root / "preview.sqlite3"); store.seed()
        (root / "empleo").mkdir()
        profile = {**PROFILE, "person": {"full_name": "PRUEBA · perfil ficticio"}}
        (root / "empleo" / "perfil.json").write_text(json.dumps(profile), encoding="utf-8")
        provider = Selector()
        chat = ChatService(store, providers={"ChatGPT": provider})
        payload = reed_items(135)
        for index, item in enumerate(payload["results"]):
            item["jobDescription"] = "12 hours per week. Basic knowledge of TIA Portal required. Intermediate Python knowledge essential. UK driving licence desirable."
            item["jobTitle"] = "PLC Technician · ejemplo " + str(index + 1)
        def fake_network(url, **kwargs):
            if url.startswith("https://www.reed.co.uk/api/1.0/search?"):
                return 200, {}, json.dumps(payload).encode()
            raise RuntimeError("Vista ficticia: red externa bloqueada.")
        jobs = JobSearch(store, chat, root / "empleo", fetch=fake_network)
        jobs.save_keys({"reed_key": "FICTICIO-LOCAL"})
        jobs.run()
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
