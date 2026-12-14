"""Vista local de versiones; estados simulables, sin cuentas, red externa ni data."""
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import VERSION_TRACKER
from preview_linkedin import PreviewHandler
from preview_quota import SimulatedQuotaProvider
from workbench.chat import ChatService
from workbench.core import Store


class VersionPreview(PreviewHandler):
    def do_GET(self):
        if urlsplit(self.path).path == "/api/version":
            if not self.valid_host():
                return self.reply(403, {"error": "Host no permitido."})
            mode = self.server.mode_file.read_text().strip()
            if mode == "unavailable":
                return self.reply(503, {"error": "Fallo simulado."})
            result = VERSION_TRACKER.status()
            if mode == "restart":
                result["server_current"] = False
                result["installed"]["backend_build"] = "f" * 64
            if mode == "reload":
                result["installed"]["ui_build"] = "f" * 64
            return self.reply(200, result)
        return super().do_GET()


def main():
    with TemporaryDirectory(prefix="dobby-version-preview-", dir=Path(__file__).resolve().parent) as folder:
        root = Path(folder)
        store = Store(root / "preview.sqlite3")
        store.seed()
        chat = ChatService(store, provider=SimulatedQuotaProvider())
        server = ThreadingHTTPServer(("127.0.0.1", 8766), partial(VersionPreview, store=store, csrf="local-test-only", chat=chat))
        server.mode_file = root / "mode.txt"
        server.mode_file.write_text("ready")
        print("Prueba de versión: http://127.0.0.1:8766/", flush=True)
        print("Estado de prueba (ready/restart/reload/unavailable): " + str(server.mode_file), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
