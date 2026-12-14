"""Local-only memory QA: temporary database, no connection to any model."""
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

from preview_quota import PreviewHandler
from workbench.chat import ChatService
from workbench.core import Store


class OfflineProvider:
    def config(self):
        return {"available":False,"models":[],"default_model":None,"message":"Prueba local: memoria sin conexión al modelo."}

    def usage_limits(self):
        return {"available":False,"connected":False,"provider":"ChatGPT","scope":"account","buckets":[]}

    def quota_state(self):
        raise AssertionError("Memory QA must not consult a model account")

    def complete(self, *args, **kwargs):
        raise AssertionError("Memory QA forbids model inference")


class MemoryPreviewHandler(PreviewHandler):
    def reply(self, status, data, mime="application/json; charset=utf-8"):
        if mime.startswith("text/html"):
            data=data.decode("utf-8") if isinstance(data,bytes) else data
            data=data.replace("Mesa de trabajo</span>","Prueba local · memoria sin modelo</span>",1).encode("utf-8")
        return super().reply(status,data,mime)


def main():
    with TemporaryDirectory(prefix="dobby-memory-preview-",dir=Path(__file__).resolve().parent) as temporary:
        store=Store(Path(temporary)/"preview.sqlite3"); store.seed()
        server=ThreadingHTTPServer(("127.0.0.1",8766),partial(MemoryPreviewHandler,store=store,csrf=secrets.token_urlsafe(32),chat=ChatService(store,OfflineProvider())))
        print("Prueba de memoria sin modelo: http://127.0.0.1:8766/",flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__=="__main__":
    main()
