"""135 vacantes y editor conversacional ficticios; sin cuentas, red externa ni programadores."""
from functools import partial
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from preview_linkedin import PreviewHandler
from test_job_matching import Selector, reed_items
from test_jobs import PROFILE
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch


class Editor(Selector):
    def config(self):
        result=super().config()
        for index,item in enumerate(result["models"]):
            item.update(tier="light" if index==0 else "normal",name="Modelo ficticio · sin IA real")
        return result

    def complete(self,prompt,history,model="Automático",effort="Automático",**kwargs):
        if prompt.startswith("Edita únicamente criterios"):
            return {"answer":json.dumps({"changes":{"profile_description":"PRUEBA LOCAL · Ingeniero mecatrónico cursando un máster en IA."}},ensure_ascii=False),
                    "model":model,"effort":effort,"usage":{"inputTokens":180,"outputTokens":35,"totalTokens":215}}
        return super().complete(prompt,history,model,effort,**kwargs)


def main():
    with TemporaryDirectory(prefix="dobby-search-editor-",dir=Path(__file__).resolve().parent) as folder:
        root=Path(folder);store=Store(root/"preview.sqlite3");store.seed()
        (root/"empleo").mkdir();(root/"empleo/perfil.json").write_text(json.dumps({**PROFILE,"person":{"full_name":"PRUEBA LOCAL · perfil ficticio"}}),encoding="utf-8")
        provider=Editor();chat=ChatService(store,providers={"ChatGPT":provider});payload=reed_items(135)
        def fake_network(url,**kwargs):
            if url.startswith("https://www.reed.co.uk/api/1.0/search?"):return 200,{},json.dumps(payload).encode()
            raise RuntimeError("Prueba local: red externa bloqueada.")
        jobs=JobSearch(store,chat,root/"empleo",fetch=fake_network);jobs.save_keys({"reed_key":"FICTICIO-LOCAL"});jobs.run()
        server=ThreadingHTTPServer(("127.0.0.1",8766),partial(PreviewHandler,store=store,csrf="local-test-only",chat=chat));server.workbench_jobs=jobs
        print("PRUEBA LOCAL: http://127.0.0.1:8766/",flush=True);print("Temporal: "+str(root),flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:jobs.stop();server.server_close()


if __name__=="__main__":main()
