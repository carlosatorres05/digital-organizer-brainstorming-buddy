"""Visual QA: fake model, real disposable file tools, no accounts or external requests."""
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from preview_linkedin import PreviewHandler
from test_chat import FakeProvider
from workbench.chat import ChatService
from workbench.core import Store
from workbench.elf import Workshop, Action, COMMAND
from workbench.local_files import LocalFiles


class PreviewProvider(FakeProvider):
    elf_tools=True
    elf_capabilities="files"
    reports_progress=True
    def __init__(self,folder):super().__init__();self.folder=folder
    def complete(self,prompt,history,model,effort,*,tools=None,on_progress=None,image_inputs=None):
        result=super().complete(prompt,history,model,effort,image_inputs=image_inputs)
        if tools is None:
            result['answer']='PRUEBA LOCAL · Normal no tiene acceso a carpetas. Activa {{free_mode}} para consultar la carpeta ficticia.'
            return result
        files=LocalFiles(tools)
        listing=files.call({'callId':'list','tool':'dobby_list_directory','arguments':{'path':str(self.folder)}})
        read=files.call({'callId':'read','tool':'dobby_read_file','arguments':{'path':str(self.folder/'assessment.txt')}})
        edit=files.call({'callId':'edit','tool':'dobby_edit_file','arguments':{'path':str(self.folder/'notes.txt'),'old':'Pendiente','new':'Revisado'}})
        result['answer']='PRUEBA LOCAL · Listé la carpeta ficticia y leí assessment.txt. El ejercicio pide crear una función de suma y comprobarla. Cambié notes.txt de Pendiente a Revisado. Puedes ver Acciones y Deshacer. No se consultó ningún modelo ni se ejecutaron comandos.'
        result['usage']={'inputTokens':100,'outputTokens':50,'totalTokens':150}
        return result


def main():
    with TemporaryDirectory(prefix='dobby-elf-files-preview-',dir=Path(__file__).parent) as temporary:
        root=Path(temporary).resolve();folder=root/'Documents';folder.mkdir();(root/'program').mkdir()
        (folder/'assessment.txt').write_text('PRUEBA LOCAL: crea una función de suma y comprueba el resultado.',encoding='utf-8')
        (folder/'notes.txt').write_text('Pendiente',encoding='utf-8')
        store=Store(root/'preview.sqlite3');store.seed();chat=ChatService(store,providers={'ChatGPT':PreviewProvider(folder)})
        chat.elf=Workshop(root/'program',root/'private')
        server=ThreadingHTTPServer(('127.0.0.1',0),partial(PreviewHandler,store=store,csrf='local-test-only',chat=chat))
        print(f'PRUEBA LOCAL: http://127.0.0.1:{server.server_port}/',flush=True);print('Temporal: '+str(root),flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:server.server_close()


if __name__=='__main__':main()
