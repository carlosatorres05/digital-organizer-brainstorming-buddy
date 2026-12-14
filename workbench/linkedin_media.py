"""Fotos locales de borradores. Ninguna carga aquí contacta a LinkedIn ni a una IA."""
from __future__ import annotations

import base64
import binascii
import io
from pathlib import Path
import re
from urllib.parse import urlsplit
import uuid
import warnings

from workbench.attachments import MAX_FILE_BYTES, MAX_BATCH_BYTES

MAX_PHOTOS = 4
TYPES = {".png": ("PNG", "image/png"), ".jpg": ("JPEG", "image/jpeg"), ".jpeg": ("JPEG", "image/jpeg")}


def ensure_schema(db):
    columns = {row["name"] for row in db.execute("PRAGMA table_info(job_drafts)")}
    for name in ("project_id", "publish_state", "deleted_at"):
        if name not in columns:
            db.execute(f"ALTER TABLE job_drafts ADD COLUMN {name} TEXT")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS job_draft_images (
            id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES job_drafts(id), name TEXT NOT NULL,
            mime_type TEXT NOT NULL, size INTEGER NOT NULL, data BLOB NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS job_draft_images_draft ON job_draft_images(draft_id);
        CREATE TABLE IF NOT EXISTS job_posted_projects (project_id TEXT PRIMARY KEY, archived_at TEXT NOT NULL);
    """)


def profile_url(value):
    if not isinstance(value, str):
        raise ValueError("El enlace del perfil debe ser texto.")
    value = value.strip()
    if not value:
        return ""
    parsed = urlsplit(value)
    if (len(value) > 350 or parsed.scheme != "https" or parsed.netloc not in {"www.linkedin.com", "linkedin.com"}
            or parsed.query or parsed.fragment or not re.fullmatch(r"/in/[\w%.-]+/?", parsed.path)):
        raise ValueError("Pega el enlace público de tu perfil: https://www.linkedin.com/in/tu-nombre/")
    return "https://www.linkedin.com" + parsed.path.rstrip("/") + "/"


def public_photo(row):
    return {**{key: row[key] for key in ("id", "draft_id", "name", "mime_type", "size")},
            "content_url": "/api/jobs/photos/" + row["id"]}


def photos(db, draft_id):
    return [public_photo(row) for row in db.execute(
        "SELECT id,draft_id,name,mime_type,size FROM job_draft_images WHERE draft_id=? ORDER BY rowid", (draft_id,))]


def editable_draft(db, draft_id):
    row = db.execute("SELECT * FROM job_drafts WHERE id=?", (draft_id,)).fetchone()
    if row is None or row["kind"] != "linkedin_post":
        raise ValueError("Solo se pueden añadir fotos a un borrador de post.")
    if row["deleted_at"]:
        raise ValueError("Ese borrador está en Eliminados. Recupéralo antes de cambiar sus fotos.")
    if row["publish_state"] == "scheduled":
        raise ValueError("Cancela la programación antes de cambiar sus fotos.")
    if row["published_at"] or row["publish_state"]:
        raise ValueError("Ese post ya se publicó o tiene una publicación pendiente de comprobar.")
    return row


def decode_photo(payload):
    name, encoded = payload.get("name"), payload.get("data_base64")
    if (not isinstance(name, str) or not name.strip() or len(name) > 180 or re.search(r"[\\/:\x00-\x1f]", name)
            or Path(name.strip()).suffix.lower() not in TYPES):
        raise ValueError("Elige una foto JPG o PNG con un nombre de archivo válido.")
    if not isinstance(encoded, str) or len(encoded) > ((MAX_FILE_BYTES + 2) // 3) * 4:
        raise ValueError("Cada foto puede ocupar como máximo 8 MiB.")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("No se pudo leer el archivo de imagen.") from None
    if not data or len(data) > MAX_FILE_BYTES:
        raise ValueError("La foto está vacía o supera 8 MiB.")
    expected, mime = TYPES[Path(name.strip()).suffix.lower()]
    try:
        from PIL import Image
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                width, height = image.size
                if image.format != expected or width * height > 25000000 or max(width, height) > 16384 or getattr(image, "n_frames", 1) != 1:
                    raise ValueError("Formato o dimensiones no compatibles.")
                image.load()
    except Exception:
        raise ValueError("Usa una imagen JPG/PNG estática, legible y de hasta 25 megapíxeles.") from None
    return name.strip(), mime, data


def add_photo(store, payload, timestamp):
    name, mime, data = decode_photo(payload)
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        editable_draft(db, payload.get("draft_id"))
        count, size = db.execute("SELECT COUNT(*),COALESCE(SUM(size),0) FROM job_draft_images WHERE draft_id=?", (payload.get("draft_id"),)).fetchone()
        if count >= MAX_PHOTOS or size + len(data) > MAX_BATCH_BYTES:
            raise ValueError("Puedes añadir hasta 4 fotos, con un máximo de 16 MiB en conjunto.")
        identity = str(uuid.uuid4())
        db.execute("INSERT INTO job_draft_images VALUES(?,?,?,?,?,?,?)", (identity, payload["draft_id"], name, mime, len(data), data, timestamp))
        return public_photo({"id": identity, "draft_id": payload["draft_id"], "name": name, "mime_type": mime, "size": len(data)})


def remove_photo(store, draft_id, photo_id):
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        editable_draft(db, draft_id)
        if not db.execute("DELETE FROM job_draft_images WHERE id=? AND draft_id=?", (photo_id, draft_id)).rowcount:
            raise ValueError("No encontré esa foto en el borrador.")
    return {"ok": True}


def photo_content(store, photo_id):
    with store.connection() as db:
        row = db.execute("SELECT mime_type,data FROM job_draft_images WHERE id=?", (photo_id,)).fetchone()
    if row is None:
        raise ValueError("No encontré esa foto.")
    return row["mime_type"], row["data"]
