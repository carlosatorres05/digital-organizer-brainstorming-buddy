"""Versiones de código local; nunca consulta cuentas, modelos, data ni la red."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re


def fingerprint(root, files, contents=None):
    digest = hashlib.sha256()
    for path in sorted(files):
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Una fuente queda fuera de la carpeta de DOBBY.")
        name = path.relative_to(root).as_posix().encode()
        content = contents[path] if contents and path in contents else path.read_bytes()
        digest.update(len(name).to_bytes(4, "big") + name)
        digest.update(len(content).to_bytes(8, "big") + content)
    return digest.hexdigest()


def snapshot(root, ui_content=None):
    root = Path(root)
    manifest = root / "VERSION.json"
    manifest_bytes = manifest.read_bytes()
    metadata = json.loads(manifest_bytes.decode("utf-8-sig"))
    contents = {**(ui_content or {}), manifest: manifest_bytes}
    version = metadata.get("version")
    releases = metadata.get("releases")
    if (not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version)
            or not isinstance(releases, list) or not releases or releases[0].get("version") != version):
        raise ValueError("VERSION.json no tiene una versión válida.")
    python = [root / "app.py", *sorted((root / "workbench").glob("*.py"))]
    launchers = [*root.glob("*.cmd"), *root.glob("*.ps1")]
    interface = [root / "static" / name for name in ("index.html", "app.js", "style.css", "dobby.ico")]
    # Themes (0.1.30): a change of colours also asks to reload the page.
    interface += [path for path in (root / "static" / "themes.css", root / "static" / "theme.js") if path.exists()]
    # The mascot's component (0.1.52) and Dobby in the corner (0.1.53); images change only with a new release.
    interface += [path for path in (root / "static" / name for name in ("dobby-mascota.js", "esquina.html", "esquina.js", "esquina.css")) if path.exists()]
    # Racha y monedas con estilo de juego (0.1.73).
    interface += [path for path in (root / "static" / "racha.css", root / "static" / "arte-racha.css", root / "static" / "album.js", root / "static" / "region.js") if path.exists()]
    # The release metadata belongs to both sides: a new release must be loaded explicitly.
    backend_build = fingerprint(root, [manifest, *python, *launchers], contents)
    ui_build = fingerprint(root, [manifest, *interface], contents)
    return {"version": version, "backend_build": backend_build, "ui_build": ui_build,
            "releases": releases}


def public_build(value):
    return {key: value[key] for key in ("version", "backend_build", "ui_build")}


class VersionTracker:
    def __init__(self, root):
        self.root = Path(root)
        # Capture the code that this Python process started with, once, before serving requests.
        self.running = public_build(snapshot(self.root))

    def status(self):
        installed = snapshot(self.root)
        return {"scope": "local", "running": dict(self.running), "installed": public_build(installed),
                "server_current": self.running["backend_build"] == installed["backend_build"],
                "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "releases": installed["releases"]}

    def page_metadata(self, ui_content=None):
        current = snapshot(self.root, ui_content)
        return {"__DOBBY_VERSION__": current["version"], "__DOBBY_UI_BUILD__": current["ui_build"]}

    def inject(self, text, *, source=None, source_bytes=None):
        # Stamp the actual bytes being served, even if that source changed during this request.
        contents = {Path(source): source_bytes} if source is not None else None
        for placeholder, value in self.page_metadata(contents).items():
            text = text.replace(placeholder, value)
        return text
