"""Responsive UI preview with fake memories/provider and a disposable SQLite database."""
from functools import partial
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import Handler
from preview_elf_files import PreviewProvider
from workbench.chat import ChatService
from workbench.core import Store
from workbench.elf import Workshop
from workbench.memory_review import MemoryReview


class PreviewHandler(Handler):
    def do_GET(self):
        if self.path=='/prueba/mes':
            self.server.preview_clock[0]=datetime(2026,11,30,18,tzinfo=timezone.utc)
            self.server.workbench_memory_review.tick()
            return self.redirect('/')
        return super().do_GET()

    def reply(self,status,data,mime='application/json; charset=utf-8'):
        if mime.startswith('text/html') and isinstance(data,bytes):
            data=data.replace(b'<title>',b'<title>PRUEBA LOCAL - ')
            data=data.replace(b'id="breadcrumb">Mesa de trabajo',b'id="breadcrumb">PRUEBA LOCAL')
            data=data.replace(b'<span id="breadcrumb">PRUEBA LOCAL</span>',b'<span id="breadcrumb">PRUEBA LOCAL</span><a class="button-link" href="/prueba/mes">Simular fin de mes</a>')
        return super().reply(status,data,mime)


def main():
    with TemporaryDirectory(prefix='dobby-memory-layout-',dir=Path(__file__).parent) as temporary:
        root=Path(temporary).resolve();folder=root/'Documents';folder.mkdir();(root/'program').mkdir()
        (folder/'assessment.txt').write_text('PRUEBA LOCAL: crea una función de suma.',encoding='utf8')
        (folder/'notes.txt').write_text('Pendiente',encoding='utf8')
        store=Store(root/'preview.sqlite3');store.seed()
        for category,title,body in (
            ('trabajo','Búsqueda de prueba','Busco un puesto de ejemplo en automatización.'),
            ('escuela','Aprender con ejemplos','Prefiero ejemplos cortos para estudiar Python.'),
            ('escuela','Mecatrónica · ejemplo','Estudios de ejemplo en el Tec de Monterrey.'),
            ('escuela','Máster · ejemplo','Estudio de ejemplo en University of Hull.'),
            ('vida_personal','Preferencia ficticia','Prefiero respuestas claras y directas.'),
            ('proyectos','DOBBY · ejemplo','El prototipo de prueba usa Python y una interfaz local.'),
            ('proyectos','Rhythm Runner · ejemplo','El juego ficticio usa carriles y puntuación.'),
            ('otros','Nota de ejemplo','Este contenido es ficticio y solo prueba el diseño.'),
        ):
            store.save_note(None,title,body,True,category=category)
        chat=ChatService(store,providers={'ChatGPT':PreviewProvider(folder)})
        chat.elf=Workshop(root/'program',root/'private')
        clock=[datetime(2026,11,12,12,tzinfo=timezone.utc)]
        review=MemoryReview(store,lambda:clock[0]);clock[0]=datetime(2026,11,30,17,59,tzinfo=timezone.utc)
        conversation=str(uuid.uuid4());request=str(uuid.uuid4());stamp=clock[0].isoformat()
        with store.connection() as db:
            db.execute("INSERT INTO chat_conversations(id,project_id,title,created_at,updated_at) VALUES(?,1,'PRUEBA LOCAL',?,?)",(conversation,stamp,stamp))
            db.execute("INSERT INTO chat_requests(id,conversation_id,project_id,fingerprint,status,created_at,updated_at) VALUES(?,?,1,'ficticio','done',?,?)",(request,conversation,stamp,stamp))
            db.execute("INSERT INTO chat_messages(id,request_id,conversation_id,project_id,role,content,context,model,created_at) VALUES(?,?,?,1,'user','Prefiero ejemplos cortos al estudiar en University of Hull.','','modelo-ficticio',?)",(str(uuid.uuid4()),request,conversation,stamp))
        server=ThreadingHTTPServer(('127.0.0.1',0),partial(PreviewHandler,store=store,csrf='local-test-only',chat=chat))
        server.workbench_memory_review=review;server.preview_clock=clock
        print(f'PRUEBA LOCAL: http://127.0.0.1:{server.server_port}/',flush=True)
        print('Temporal: '+str(root),flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:server.server_close()


if __name__=='__main__':main()
