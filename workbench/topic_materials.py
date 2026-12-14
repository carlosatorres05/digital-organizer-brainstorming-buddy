"""Material de un tema pendiente de LinkedIn: los archivos que the owner adjuntó al pedirlo.

Se guardan con el tema, porque el borrador todavía no existe. Cuando se escribe el borrador de
ese tema, o si ya hay uno, pasan a su «material de apoyo» (`post_materials.py`): el texto sirve
de referencia para revisarlo y las imágenes que contengan se pueden elegir como fotos del post.
Nada de esto llama a una IA ni publica nada.
"""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path
import uuid

# The same types the post material accepts.
USABLE = (".pdf", ".jpg", ".jpeg", ".png", ".docx", ".txt", ".md")
MAX_PER_TOPIC = 6
NAMESPACE = uuid.UUID("0c4e9f1a-27d3-4b8e-9b6f-5d1a3e7c2f90")


class TopicMaterials:
    def __init__(self, store):
        self.store = store
        with store.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS job_topic_materials (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL, name TEXT NOT NULL, sha256 TEXT NOT NULL,
                size INTEGER NOT NULL, data BLOB NOT NULL, created_at TEXT NOT NULL)""")

    def add_from_chat(self, topic_id, chat_project_id, attachments, prefix, now):
        """Copy the files of a chat message to a topic. A repeated call adds nothing new."""
        added, notes = [], []
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            known = {row["sha256"] for row in db.execute("SELECT sha256 FROM job_topic_materials WHERE project_id=?", (topic_id,))}
            for item in attachments or []:
                name = str(item.get("name") or "archivo") if isinstance(item, dict) else "archivo"
                if Path(name).suffix.lower() not in USABLE:
                    notes.append(f"{name}: los posts solo usan PDF, JPG, PNG, DOCX, TXT o Markdown.")
                    continue
                row = db.execute("SELECT name,data,sha256,size FROM attachments WHERE id=? AND project_id=?",
                                 (item.get("id"), chat_project_id)).fetchone()
                if row is None or hashlib.sha256(row["data"]).hexdigest() != row["sha256"]:
                    notes.append(f"{name}: ya no está guardado en DOBBY; vuelve a adjuntarlo.")
                    continue
                if row["sha256"] in known:
                    continue
                if len(known) >= MAX_PER_TOPIC:
                    notes.append(f"{name}: cada tema guarda hasta {MAX_PER_TOPIC} archivos.")
                    continue
                identity = str(uuid.uuid5(NAMESPACE, f"{prefix}:{row['sha256']}"))
                db.execute("INSERT OR IGNORE INTO job_topic_materials VALUES(?,?,?,?,?,?,?)",
                           (identity, topic_id, row["name"], row["sha256"], row["size"], row["data"], now))
                known.add(row["sha256"])
                added.append({"id": identity, "name": row["name"]})
        return added, notes

    def names(self):
        """File names per topic, for the topic list in LinkedIn."""
        result = {}
        with self.store.connection() as db:
            for row in db.execute("SELECT project_id,name FROM job_topic_materials ORDER BY rowid"):
                result.setdefault(row["project_id"], []).append(row["name"])
        return result

    def copy_to_draft(self, materials, draft_id, topic_id, only=None):
        """Put the topic's files in a draft's material. Returns what could not be added, and why."""
        with self.store.connection() as db:
            rows = [dict(row) for row in db.execute("SELECT id,name,data FROM job_topic_materials WHERE project_id=? ORDER BY rowid", (topic_id,))]
        notes = []
        for row in rows:
            if only is not None and row["id"] not in only:
                continue
            try:
                materials.upload({"draft_id": draft_id, "name": row["name"], "data_base64": base64.b64encode(row["data"]).decode("ascii")})
            except ValueError as error:
                notes.append(f"{row['name']}: {error}")
        return notes

    def remove(self, ids=None, topic_id=None):
        with self.store.connection() as db:
            if topic_id is not None:
                db.execute("DELETE FROM job_topic_materials WHERE project_id=?", (topic_id,))
            for identity in ids or []:
                db.execute("DELETE FROM job_topic_materials WHERE id=?", (identity,))
