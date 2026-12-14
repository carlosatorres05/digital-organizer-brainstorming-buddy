"""Vista de prueba local: la configuración inicial de una instalación nueva (0.1.100).

Ejecutar: ``python tests/preview_setup.py`` y abrir http://127.0.0.1:8768/
Usa una base y un .env temporales: no toca ``data/`` ni el .env de DOBBY. Las IA no están
instaladas aquí, así que «Con tu cuenta» dirá que falta el programa; una clave de prueba no funciona.
"""
from __future__ import annotations

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))

import app  # noqa: E402
from workbench.connections import Connections  # noqa: E402

PORT = 8768

if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        server = app.make_server(PORT, Path(folder) / "workbench.sqlite3")
        server.workbench_connections = Connections(server.chat.store, server.chat, Path(folder) / ".env")
        print(f"Configuración inicial de prueba: http://127.0.0.1:{PORT}/  (Ctrl+C para salir)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
