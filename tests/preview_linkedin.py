"""Vista de prueba de posts y fotos. Sin cuentas, modelos ni publicaciones reales."""
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageDraw
from app import Handler
from preview_quota import SimulatedQuotaProvider
from test_jobs import PROFILE, Writer
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch


class PreviewWriter(Writer):
    def complete(self, *args, **kwargs):
        result = super().complete(*args, **kwargs)
        result["answer"] = (
            "LOCAL TEST · This is a preview of a bilingual post with photos. "
            "No model was called and nothing will be published to LinkedIn.\n\n"
            "PRUEBA LOCAL · Esta es una vista previa de un post bilingüe con fotos. "
            "No se consultó a ninguna IA ni se publicará nada en LinkedIn."
        )
        return result


class PreviewHandler(Handler):
    def reply(self, status, data, mime="application/json; charset=utf-8"):
        if mime.startswith("text/html") and isinstance(data, bytes):
            data = data.replace(b"<title>", b"<title>PRUEBA LOCAL - ")
        return super().reply(status, data, mime)


def main():
    with TemporaryDirectory(prefix="dobby-linkedin-preview-", dir=Path(__file__).resolve().parent) as folder:
        root = Path(folder)
        store = Store(root / "preview.sqlite3")
        store.seed()
        profile_folder = root / "empleo"
        profile_folder.mkdir()
        (profile_folder / "perfil.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        chat = ChatService(store, providers={"ChatGPT": SimulatedQuotaProvider(), "Gemini": PreviewWriter("Gemini · PRUEBA LOCAL")})
        def no_network(*args, **kwargs):
            raise RuntimeError("Prueba local: la red está desactivada.")
        jobs = JobSearch(store, chat, profile_folder, fetch=no_network)
        jobs.draft("linkedin_post", project_id="plc")
        jobs.save_linkedin_profile("https://www.linkedin.com/in/perfil-de-prueba/")
        with store.connection() as db:
            jobs._set(db, "linkedin_token", "LOCAL-TEST-NOT-A-CREDENTIAL")
            jobs._set(db, "linkedin_person", "urn:li:person:local-test")
            jobs._set(db, "linkedin_name", "PRUEBA LOCAL · red desactivada")
        image = Image.new("RGB", (720, 480), "#111111")
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((50, 70, 670, 410), radius=24, outline="#a4c3ad", width=5)
        draw.text((115, 210), "FOTO DE PRUEBA LOCAL - SIN PUBLICAR", fill="#eeeeee")
        image.save(root / "foto-de-prueba.png")
        server = ThreadingHTTPServer(("127.0.0.1", 8766), partial(PreviewHandler, store=store, csrf="local-test-only", chat=chat))
        server.workbench_jobs = jobs
        print("Prueba local: http://127.0.0.1:8766/", flush=True)
        print("Foto temporal: " + str(root / "foto-de-prueba.png"), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
