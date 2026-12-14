"""A copy of DOBBY for Google Drive (or any folder): the program to read, the data to restore.

    python -m workbench.backup            uses the remembered folder, or looks for Google Drive
    python -m workbench.backup "G:\\Mi unidad"   copies there and remembers it

Inside the chosen folder it only ever touches `DOBBY-respaldo`:

- `programa/` mirrors the program files, so another AI (or the owner) can read the current code.
- `datos/AAAA-MM-DD_HHMMSS/` holds a consistent copy of the SQLite base, taken with SQLite's own
  backup while DOBBY may be running, plus the weekly figures. The newest ten are kept.

The copy of the base goes to the cloud, so the saved keys (Reed, Adzuna, LinkedIn) are removed
from it; after restoring, they are typed again. The live `data/` folder is never synchronised.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import string
import subprocess
import sys
import tempfile
import uuid
from workbench.publish_check import FILE_NAMES

ROOT = Path(__file__).resolve().parent.parent
NAME, MARK, KEEP = "DOBBY-respaldo", "RESPALDO-DE-DOBBY.txt", 10
SKIP_FOLDERS = {"data", "logs", "__pycache__", "runtime-for-test", ".git", ".venv", "dist", ".claude", ".codex", ".ssh"}
SKIP_ENDINGS = (".pyc", ".pyo", ".log", ".sqlite3", ".sqlite3-wal", ".sqlite3-shm")
DRIVE_NAMES = ("Mi unidad", "My Drive")


def find_drive(home=None, letters=string.ascii_uppercase[3:]):
    """Where Google Drive for desktop shows «Mi unidad», if it is installed."""
    places = [Path(f"{letter}:\\") / name for letter in letters for name in DRIVE_NAMES] if os.name == "nt" else []
    home = Path(home or Path.home())
    places += [home / name for name in (*DRIVE_NAMES, "Google Drive")]
    return next((place for place in places if place.is_dir()), None)


def program_files(root=ROOT):
    for path in sorted(Path(root).rglob("*")):
        relative = path.relative_to(root)
        if path.is_file() and not SKIP_FOLDERS.intersection(relative.parts) and not path.name.lower().endswith(SKIP_ENDINGS) \
                and not FILE_NAMES.search(relative.as_posix()) and path.name.lower() not in {"auth.json", "cookies.sqlite", "session.json"} \
                and not path.name.startswith(".env") and not any(part.startswith(("dobby-", "tmp")) for part in relative.parts[:-1] if relative.parts[0] == "tests"):
            yield relative


def write_finished(source, target):
    """Flush streamed bytes before renaming files on cloud-backed Windows volumes."""
    with Path(source).open("rb") as src, Path(target).open("xb") as dst:
        shutil.copyfileobj(src, dst, 2**20)
        dst.flush()
        os.fsync(dst.fileno())
    return target


def mirror_program(root, target, signatures=None):
    """Copy what changed and remove what no longer exists, only inside `programa/`."""
    wanted, copied = set(), 0
    for relative in program_files(root):
        wanted.add(relative)
        source, copy = Path(root) / relative, target / relative
        if signatures is not None:
            if not copy.resolve().is_relative_to(target.resolve()) or target.is_symlink() or target.is_junction():
                raise ValueError("Ruta inesperada dentro de la copia del programa")
            with source.open("rb") as stream:
                digest = hashlib.file_digest(stream, "md5").hexdigest()
            signatures[relative.as_posix()] = {"bytes": source.stat().st_size, "md5": digest}
            if copy.is_file():
                with copy.open("rb") as stream:
                    if hashlib.file_digest(stream, "md5").hexdigest() == digest:
                        continue
            copy.parent.mkdir(parents=True, exist_ok=True)
            pending = copy.with_name(".dobby-" + uuid.uuid4().hex + ".part")
            try:
                write_finished(source, pending)
                with pending.open("rb") as stream:
                    if hashlib.file_digest(stream, "md5").hexdigest() != digest:
                        raise RuntimeError("El archivo cambió durante el respaldo: " + str(relative))
                pending.replace(copy)
            finally:
                pending.unlink(missing_ok=True)
            copied += 1
            continue
        if not copy.exists() or copy.stat().st_size != source.stat().st_size or int(copy.stat().st_mtime) != int(source.stat().st_mtime):
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, copy)
            copied += 1
    if signatures is not None:
        return len(wanted), copied, 0
    removed = 0
    for path in sorted(target.rglob("*"), reverse=True):
        if path.is_file() and path.relative_to(target) not in wanted:
            path.unlink(); removed += 1
        elif path.is_dir() and not any(path.iterdir()):
            path.rmdir()
    return len(wanted), copied, removed


def copy_database(source, target):
    """Clean the consistent snapshot beside the live local database before publishing any bytes."""
    source, target = Path(source), Path(target)
    with tempfile.TemporaryDirectory(prefix=".respaldo-local-", dir=source.parent) as stage:
        clean = Path(stage) / "workbench.sqlite3"
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as live, closing(sqlite3.connect(clean)) as copy:
            live.backup(copy)
            removed = 0
            if copy.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='job_settings'").fetchone():
                from workbench.jobs import SECRETS
                marks = ",".join("?" * len(SECRETS))
                removed = copy.execute(f"DELETE FROM job_settings WHERE key IN ({marks}) OR key LIKE '%token%' OR key LIKE '%secret%' OR key IN ('linkedin_state', 'linkedin_expires')", SECRETS).rowcount
            if copy.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_quota_confirmations'").fetchone():
                copy.execute("DELETE FROM chat_quota_confirmations")
            copy.commit()
            copy.execute("VACUUM")
            if copy.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise sqlite3.DatabaseError("La copia local no pasó la comprobación de SQLite.")
        pending = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
        try:
            shutil.copyfile(clean, pending)
            pending.replace(target)
        finally:
            pending.unlink(missing_ok=True)
    return removed


def private_snapshot(data, snapshot, config):
    """Only the finished encrypted archive leaves the local working directory."""
    settings = json.loads(config.read_text(encoding="utf-8"))
    binary = Path(settings["seven_zip"])
    with binary.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != settings["sha256"]:
            raise ValueError("Cambió 7-Zip. Verifica su instalación antes de actualizar el respaldo.")
    password = Path(settings["key_file"]).read_text(encoding="utf-8-sig").splitlines()[-1]
    if len(password) < 32 or not password.isascii():
        raise ValueError("La clave de recuperación de DOBBY está incompleta.")
    with tempfile.TemporaryDirectory(prefix=".respaldo-local-", dir=data) as folder:
        staging = Path(folder)
        members, removed = [], 0
        if (data / "workbench.sqlite3").is_file():
            members.append("workbench.sqlite3")
            removed = copy_database(data / members[0], staging / members[0])
        for relative in ("empleo/dossier.md", "empleo/perfil.json"):
            if (data / relative).is_file():
                destination = staging / relative
                destination.parent.mkdir(exist_ok=True)
                shutil.copyfile(data / relative, destination)
                members.append(relative)
        if not members:
            return removed
        archive = staging / "Datos privados.7z"
        for args, repeats in ((["a", "-t7z", "-mhe=on", "-p", str(archive), *members], 2),
                              (["t", str(archive)], 1)):
            result = subprocess.run([str(binary), *args], cwd=staging, capture_output=True,
                                    input=((password + "\n") * repeats).encode("ascii"), timeout=900,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                raise RuntimeError("7-Zip no pudo crear o verificar la copia privada de DOBBY.")
        pending = snapshot / (".respaldo-" + uuid.uuid4().hex + ".part")
        try:
            write_finished(archive, pending)
            pending.replace(snapshot / archive.name)
        finally:
            pending.unlink(missing_ok=True)
    return removed


def run(destination=None, root=ROOT, data=None, now=None, home=None, require_private=False):
    root, data = Path(root), Path(data or Path(root) / "data")
    remembered = data / "respaldo-destino.txt"
    if destination is None and remembered.is_file():
        destination = remembered.read_text(encoding="utf-8").strip() or None
    place = Path(destination) if destination else find_drive(home)
    if place is None or not place.is_dir():
        raise SystemExit("No encontré la carpeta de Google Drive. Instala «Google Drive para ordenadores» con tu cuenta personal, "
                         "o indica la carpeta: respaldar-dobby.cmd \"G:\\Mi unidad\"")
    if root.resolve() in (place.resolve(), *place.resolve().parents):
        raise SystemExit("El respaldo no puede vivir dentro de la carpeta de DOBBY.")
    home_folder = place / NAME
    if home_folder.exists() and not (home_folder / MARK).is_file():
        raise SystemExit(f"Ya existe {home_folder} y no es un respaldo de DOBBY. No se tocó nada.")
    private_config = data / "respaldo-privado.json"
    if not private_config.is_file() and (require_private or any((home_folder / "datos").glob("*/Datos privados.7z"))):
        raise SystemExit("Falta la configuración privada local. Recupera el archivo respaldo-privado.json antes de respaldar.")
    home_folder.mkdir(exist_ok=True)
    (home_folder / MARK).write_text("Copia de DOBBY hecha por respaldar-dobby.cmd. La carpeta activa sigue en la computadora de {{owner}}.\n", encoding="utf-8")
    protected = require_private or private_config.is_file()
    signatures = {} if protected else None
    files, copied, removed = mirror_program(root, home_folder / "programa", signatures)
    stamp = (now or datetime.now()).strftime("%Y-%m-%d_%H%M%S")
    snapshot, keys = home_folder / "datos" / stamp, 0
    if protected and (not snapshot.resolve().is_relative_to(home_folder.resolve()) or home_folder.is_junction() or home_folder.is_symlink()):
        raise ValueError("Ruta inesperada para la instantánea")
    snapshot.mkdir(parents=True, exist_ok=not protected)
    base = data / "workbench.sqlite3"
    if private_config.is_file():
        keys = private_snapshot(data, snapshot, private_config)
    elif base.is_file():
        keys = copy_database(base, snapshot / "workbench.sqlite3")
    if (data / "estadisticas").is_dir():
        shutil.copytree(data / "estadisticas", snapshot / "estadisticas", dirs_exist_ok=True,
                        copy_function=write_finished if protected else shutil.copy2)
    if protected:
        (snapshot / "huellas-del-programa.json").write_text(json.dumps(signatures, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    parent = (home_folder / "datos").resolve()
    snapshots = sorted(path for path in parent.iterdir() if path.is_dir() and re.fullmatch(r"\d{4}-\d\d-\d\d_\d{6}", path.name))
    if not protected and parent.parent == home_folder.resolve():
        for old in snapshots[:-KEEP]:
            if old.resolve().parent == parent and not any(p.is_junction() or p.is_symlink() for p in (old, *old.rglob("*"))):
                shutil.rmtree(old)
    data.mkdir(parents=True, exist_ok=True)
    remembered.write_text(str(place), encoding="utf-8")
    return {"folder": str(home_folder), "files": files, "copied": copied, "removed": removed, "database": base.is_file(), "keys_removed": keys,
            "snapshots": len(snapshots) if protected else min(len(snapshots), KEEP)}


def main(arguments=None):
    arguments = sys.argv[1:] if arguments is None else arguments
    require_private = arguments[:1] == ["--privado"]
    if require_private:
        arguments = arguments[1:]
    if len(arguments) > 1:
        raise SystemExit("Uso: python -m workbench.backup [--privado] [carpeta]")
    report = run(arguments[0] if arguments else None, require_private=require_private)
    print(f"Respaldo listo en {report['folder']}")
    print(f"  Programa: {report['files']} archivos ({report['copied']} copiados, {report['removed']} quitados).")
    print("  Datos: " + (f"copia de la base guardada; {report['keys_removed']} claves quitadas de la copia." if report["database"] else "todavía no hay base de datos."))
    print(f"  Copias de datos conservadas: {report['snapshots']}.")


if __name__ == "__main__":
    main()
