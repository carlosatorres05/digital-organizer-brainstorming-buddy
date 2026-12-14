"""Expiry preview with a fake clock, fake provider, disposable files and no external network."""
from datetime import datetime, timezone
from functools import partial
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import Handler
from test_chat import FakeProvider
from test_jobs import PROFILE
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch


class PreviewHandler(Handler):
    def do_GET(self):
        if self.path=='/prueba/14':
            self.server.preview_clock[0]=datetime(2026,12,14,tzinfo=timezone.utc)
            return self.redirect('/')
        return super().do_GET()

    def reply(self,status,data,mime='application/json; charset=utf-8'):
        if mime.startswith('text/html') and isinstance(data,bytes):
            data=data.replace(b'<title>',b'<title>PRUEBA LOCAL - ')
            data=data.replace(b'<span id="breadcrumb">Mesa de trabajo</span>',
                              b'<span id="breadcrumb">PRUEBA LOCAL</span><a id="preview-next-day" class="button-link" href="/prueba/14">Simular 14 dic</a>')
        return super().reply(status,data,mime)


def main():
    with TemporaryDirectory(prefix='dobby-job-expiry-',dir=Path(__file__).parent) as folder:
        root=Path(folder);store=Store(root/'preview.sqlite3');store.seed()
        profile=root/'empleo';profile.mkdir()
        (profile/'perfil.json').write_text(json.dumps({**PROFILE,'person':{'full_name':'PRUEBA LOCAL · ofertas ficticias'}}),encoding='utf8')
        clock=[datetime(2026,12,13,12,tzinfo=timezone.utc)]
        provider=FakeProvider();chat=ChatService(store,providers={'ChatGPT':provider})
        def no_network(*args,**kwargs):raise AssertionError('Prueba local: red externa bloqueada')
        jobs=JobSearch(store,chat,profile,fetch=no_network,clock=lambda:clock[0])
        items=[{'title':name,'url':'https://example.org/jobs/'+str(i),'source':'Prueba local','closing':closing,
                'employer':'Empresa ficticia','location':'Hull','description':'Part time PLC engineer, 15 hours per week.'}
               for i,(name,closing) in enumerate([('CIERRA HOY · Automatización','2026-12-13'),('FUTURA · PLC','2026-12-20'),('ENVIADA · Robótica','2026-12-13')])]
        ids,_=jobs._store_found('fixture',items,jobs.criteria(),clock[0].date())
        jobs.update_vacancy(ids[2],'enviada','Candidatura ficticia enviada para comprobar conservación.')
        with store.connection() as db:
            db.execute("INSERT INTO job_drafts(id,kind,title,content,vacancy_id,created_at) VALUES('saved-draft','cover_letter','Borrador de prueba conservado','PRUEBA LOCAL · El borrador se conserva tras vencer la vacante.',?,?)",(ids[0],clock[0].isoformat()))
        server=ThreadingHTTPServer(('127.0.0.1',0),partial(PreviewHandler,store=store,csrf='local-test-only',chat=chat))
        server.workbench_jobs=jobs;server.preview_clock=clock
        print(f'PRUEBA LOCAL: http://127.0.0.1:{server.server_port}/',flush=True)
        print('Temporal: '+str(root.resolve()),flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:jobs.stop();server.server_close()


if __name__=='__main__':main()
