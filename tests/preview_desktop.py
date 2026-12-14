"""Native-window proof using fictitious posts and an isolated database. No schedulers or network."""
from datetime import datetime,timedelta,timezone
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from preview_linkedin import PreviewHandler
from test_editorial import CheapProvider
from test_jobs import PROFILE
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch


class PreviewProvider(CheapProvider):
    def config(self):
        config=super().config()
        config["models"][0]["name"]="Modelo simulado"
        return config


def main():
    with TemporaryDirectory(prefix="dobby-desktop-preview-",dir=Path(__file__).resolve().parent) as folder:
        root=Path(folder)
        store=Store(root/"preview.sqlite3");store.seed()
        (root/"empleo").mkdir()
        (root/"empleo"/"perfil.json").write_text(json.dumps(PROFILE),encoding="utf-8")
        chat=ChatService(store,providers={name:PreviewProvider(name) for name in ("ChatGPT","Claude","Gemini")})
        def no_network(*args,**kwargs):raise RuntimeError("Prueba local: red externa bloqueada.")
        jobs=JobSearch(store,chat,root/"empleo",fetch=no_network)
        now=datetime.now(timezone.utc)
        with store.connection() as db:
            for key,value in {"linkedin_token":"LOCAL-TEST-NOT-A-CREDENTIAL","linkedin_person":"urn:li:person:local-test",
                              "linkedin_name":"PRUEBA LOCAL","linkedin_expires":(now+timedelta(days=60)).isoformat()}.items():
                jobs._set(db,key,value)
            for index,title in enumerate(("Prototipo · PRUEBA LOCAL","Aprendizaje de sensores · PRUEBA LOCAL","Próximo post · PRUEBA LOCAL")):
                identity=str(uuid.uuid4())
                status="missed" if index<2 else "scheduled"
                content="LOCAL TEST · Our team built a small robot prototype.\n\nPRUEBA LOCAL · Nuestro equipo construyó un prototipo robótico. No se publicará nada real."
                db.execute("INSERT INTO job_drafts(id,kind,title,content,provider,model,created_at,publish_state) VALUES(?,?,?,?,?,?,?,?)",
                           (identity,"linkedin_post",title,content,"Gemini · PRUEBA","simulado",now.isoformat(),"scheduled" if index==2 else None))
                at=now+timedelta(days=1) if index==2 else now-timedelta(days=1,hours=index)
                db.execute("INSERT INTO job_post_schedules(id,draft_id,scheduled_at,text,image_ids,owner,owner_name,status,error,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (str(uuid.uuid4()),identity,at.isoformat(),content,"[]","urn:li:person:local-test","PRUEBA LOCAL",status,
                            "El equipo estaba cerrado a esa hora. No se publicó este post." if index<2 else None,now.isoformat()))
        server=ThreadingHTTPServer(("127.0.0.1",8766),partial(PreviewHandler,store=store,csrf="local-test-only",chat=chat))
        server.workbench_jobs=jobs
        print("PRUEBA LOCAL · http://127.0.0.1:8766/",flush=True)
        print("Temporal: "+str(root),flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:jobs.stop();server.server_close()


if __name__=="__main__":main()
