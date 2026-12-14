"""UI rehearsal with a fake model; optional PDF is read locally into a disposable database."""
import argparse
import base64
from functools import partial
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PIL import Image
from app import Handler
from test_jobs import PROFILE
from test_search_assistant import Proposer
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch


class LocalReview(Proposer):
    def complete(self,prompt,*args,**kwargs):
        sources=json.loads(prompt.split("Material de referencia (extractos acotados):\n",1)[1].split("\nImágenes enviadas, en orden:\n",1)[0])
        pictures=json.loads(prompt.split("\nImágenes enviadas, en orden:\n",1)[1])
        source=next((source for source in sources if source["sections"]),None)
        self.response=json.dumps({"summary":"PRUEBA LOCAL: esta respuesta es simulada; sirve para comprobar la revisión sin gastar ningún plan.",
            "findings":[{"source":source["id"],"page":source["sections"][-1]["page"],"detail":"Ejemplo simulado de aportación con referencia al documento."}] if source else [],
            "questions":["Ejemplo: confirmar qué pruebas físicas se realizaron."],
            "images":[{"id":image["id"],"reason":"PRUEBA: selección visual simulada, sin evaluación de un modelo real."} for image in pictures if image["page"]==4][:2],
            "selected_image_ids":[image["id"] for image in pictures if image["page"]==4][:2],
            "post":"LOCAL TEST · We explored an academic design. This is a fake review, with no real model call or publication.\n\nPRUEBA LOCAL · Exploramos un diseño académico. Esta revisión es ficticia, sin consulta real ni publicación."})
        return super().complete(prompt,*args,**kwargs)


class PreviewHandler(Handler):
    def reply(self,status,data,mime="application/json; charset=utf-8"):
        if isinstance(data,bytes) and mime.startswith("text/html"):
            data=data.replace(b"<title>",b"<title>PRUEBA LOCAL - ").replace(b"Mesa de trabajo",b"PRUEBA LOCAL")
        return super().reply(status,data,mime)


def main():
    parser=argparse.ArgumentParser();parser.add_argument("--pdf",type=Path);args=parser.parse_args()
    with TemporaryDirectory(prefix="dobby-materials-preview-",dir=Path(__file__).parent) as folder:
        root=Path(folder);store=Store(root/"preview.sqlite3");store.seed();(root/"empleo").mkdir()
        (root/"empleo/perfil.json").write_text(json.dumps(PROFILE),encoding="utf-8")
        provider=LocalReview();chat=ChatService(store,providers={"ChatGPT":provider})
        def no_network(*args,**kwargs):raise RuntimeError("PRUEBA LOCAL: red externa desactivada.")
        jobs=JobSearch(store,chat,root/"empleo",fetch=no_network)
        draft=str(uuid.uuid4())
        with store.connection() as db:
            db.execute("INSERT INTO job_drafts(id,kind,title,content,provider,created_at) VALUES(?,?,?,?,?,?)",(draft,"linkedin_post","PRUEBA LOCAL · Exoesqueleto","LOCAL TEST · Academic design draft.\n\nPRUEBA LOCAL · Borrador de diseño académico.","Modelo ficticio",jobs._now()))
        if args.pdf:
            name,data=args.pdf.name,args.pdf.read_bytes()
        else:
            buffer=io.BytesIO();Image.new("RGB",(600,400),"#a4c3ad").save(buffer,"PDF");name,data="ejemplo.pdf",buffer.getvalue()
        jobs.materials.upload({"draft_id":draft,"name":name,"data_base64":base64.b64encode(data).decode()})
        server=ThreadingHTTPServer(("127.0.0.1",0),partial(PreviewHandler,store=store,csrf="local-test-only",chat=chat))
        server.workbench_jobs=jobs
        state=jobs.materials.state(draft)
        print("PRUEBA LOCAL: http://127.0.0.1:"+str(server.server_port)+"/",flush=True)
        print("Temporal: "+str(root),flush=True)
        print("Páginas: "+str(len(state["items"][0]["pages"]))+"; imágenes extraídas: "+str(len(state["items"][0]["images"])),flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:server.server_close()


if __name__=="__main__":main()
