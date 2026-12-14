"""Cambiar un borrador de Empleo (0.1.76): a mano, o pidiéndole un cambio a una IA con tus palabras.

- **A mano:** el cuadro del borrador se puede escribir y borrar; «Guardar cambios» lo deja así.
- **Con IA:** the owner escribe qué quiere cambiar («hazlo más corto», «menciona a mi equipo») y una IA reescribe el
  post completo con esa indicación, sin inventar logros. Va por la misma ruta que redactar (Gemini, ChatGPT, Claude).
  Desde 0.1.77 también lee el texto de su material de apoyo (su presentación, notas, certificados), recortado como en
  la revisión del material, para pedidos como «menciona los temas que aprendí en la presentación».
- **Deshacer:** cada cambio guarda el texto de antes (`job_draft_versions`), así que siempre se puede volver atrás.

Nada de esto publica: publicar o programar sigue pidiendo confirmación. Un borrador programado, publicado o en
Eliminados no se cambia aquí.
"""
from __future__ import annotations

import json
import re
import time
import uuid

from workbench import stats
from workbench.chat import ChatError
from workbench.core import AUTOMATIC
from workbench.writing_style import draft_voice

LIMITS = {"linkedin_post": 3000}  # LinkedIn's limit for a post.
DEFAULT_LIMIT = 20000
MAX_INSTRUCTION = 1500
KEEP = 20  # Earlier versions kept per draft.
WRITERS = ("Gemini", "ChatGPT", "Claude")  # The same order as writing the draft.

SCHEMA = """
CREATE TABLE IF NOT EXISTS job_draft_versions (
    id INTEGER PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES job_drafts(id), content TEXT NOT NULL, change TEXT NOT NULL,
    provider TEXT, model TEXT, instruction TEXT, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS job_draft_versions_draft ON job_draft_versions(draft_id, id);
"""


class DraftEditError(ValueError):
    pass


def ensure_schema(db):
    db.executescript(SCHEMA)


def limit_of(kind):
    return LIMITS.get(kind, DEFAULT_LIMIT)


def clean_text(kind, text):
    if not isinstance(text, str):
        raise DraftEditError("Falta el texto del borrador.")
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise DraftEditError("El borrador no puede quedar vacío. Si ya no lo quieres, elimínalo con la ×.")
    limit = limit_of(kind)
    if len(text) > limit:
        raise DraftEditError(f"El texto tiene {len(text):,} caracteres y el máximo es {limit:,}".replace(",", ".")
                             + (" (el límite de LinkedIn)." if kind == "linkedin_post" else "."))
    return text


def editable(db, draft_id):
    row = db.execute("SELECT * FROM job_drafts WHERE id=?", (draft_id,)).fetchone() if isinstance(draft_id, str) else None
    if row is None:
        raise DraftEditError("No encontré ese borrador.")
    if row["deleted_at"]:
        raise DraftEditError("Ese borrador está en Eliminados. Recupéralo antes de cambiarlo.")
    if row["published_at"]:
        raise DraftEditError("Ese post ya se publicó: cambiarlo aquí no lo cambia en LinkedIn.")
    if row["publish_state"] == "scheduled":
        raise DraftEditError("Cancela la programación antes de cambiar el texto.")
    if row["publish_state"]:
        raise DraftEditError("La publicación está en curso o pendiente de comprobar. Revisa tu perfil antes de cambiarlo.")
    return row


def strip_fences(text):
    return re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text.strip()).strip()


class DraftEdits:
    def __init__(self, jobs):
        self.jobs = jobs
        self.store = jobs.store

    def last(self, db, draft_id):
        """The latest change (for «Último cambio… · Deshacer»), or None."""
        row = db.execute("SELECT change,provider,model,instruction,created_at,content FROM job_draft_versions WHERE draft_id=? ORDER BY id DESC LIMIT 1",
                         (draft_id,)).fetchone()
        if row is None:
            return None
        # 0.1.78: «before» is the text before that change, so the screen can underline what is new and strike what went.
        return {"change": row["change"], "provider": row["provider"], "model": row["model"], "instruction": row["instruction"], "at": row["created_at"],
                "before": row["content"]}

    def _keep(self, db, row, change, provider=None, model=None, instruction=None):
        db.execute("INSERT INTO job_draft_versions(draft_id,content,change,provider,model,instruction,created_at) VALUES(?,?,?,?,?,?,?)",
                   (row["id"], row["content"], change, provider, model, instruction, self.jobs._now()))
        db.execute("DELETE FROM job_draft_versions WHERE draft_id=? AND id NOT IN (SELECT id FROM job_draft_versions WHERE draft_id=? ORDER BY id DESC LIMIT ?)",
                   (row["id"], row["id"], KEEP))

    def _result(self, db, draft_id, **extra):
        content = db.execute("SELECT content FROM job_drafts WHERE id=?", (draft_id,)).fetchone()["content"]
        return {"id": draft_id, "content": content, "last_change": self.last(db, draft_id), **extra}

    # A mano
    def save(self, draft_id, text):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = editable(db, draft_id)
            text = clean_text(row["kind"], text)
            if text == row["content"]:
                return self._result(db, draft_id, changed=False)
            self._keep(db, row, "manual")
            db.execute("UPDATE job_drafts SET content=? WHERE id=?", (text, draft_id))
            return self._result(db, draft_id, changed=True)

    def undo(self, draft_id):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            editable(db, draft_id)
            last = db.execute("SELECT id,content FROM job_draft_versions WHERE draft_id=? ORDER BY id DESC LIMIT 1", (draft_id,)).fetchone()
            if last is None:
                raise DraftEditError("No hay un cambio que deshacer.")
            db.execute("UPDATE job_drafts SET content=? WHERE id=?", (last["content"], draft_id))
            db.execute("DELETE FROM job_draft_versions WHERE id=?", (last["id"],))
            return self._result(db, draft_id, undone=True)

    # Con IA
    def ask(self, draft_id, instruction, text=None, fresh=False):
        """Rewrite the whole draft following the owner's words. The box's text (with unsaved edits) is saved first.
        fresh=True (0.1.78, «Rehacer el post con todo el material»): a new post with everything important in his
        material; his words, if any, are extra wishes."""
        if fresh is not True and fresh is not False:
            raise DraftEditError("La forma de cambio no es válida.")
        if instruction is None and fresh:
            instruction = ""
        if not isinstance(instruction, str) or (not instruction.strip() and not fresh):
            raise DraftEditError("Escribe qué quieres que cambie.")
        instruction = instruction.strip()
        if len(instruction) > MAX_INSTRUCTION:
            raise DraftEditError(f"La indicación admite {MAX_INSTRUCTION:,} caracteres.".replace(",", "."))
        if text is not None:
            self.save(draft_id, text)
        with self.store.connection() as db:
            row = dict(editable(db, draft_id))
            # 0.1.77: the support material (his presentation, notes, certificates) goes too, cut like the material review.
            try:
                material, unreadable = self.jobs.materials.texts(db, draft_id)
                seen = self.jobs.materials.review_notes(db, draft_id)  # 0.1.78: what the image review found.
            except Exception:
                material, unreadable, seen = [], [], None
        if fresh and not material and not seen:
            raise DraftEditError("Para rehacer el post con todo el material, primero añade material con texto (tu presentación, notas…) "
                                 "o usa «Revisar material e imágenes».")
        base, limit = row["content"], limit_of(row["kind"])
        prompt = self._prompt(row, instruction, limit, material, seen, fresh)
        answer, provider, failures, started = None, None, [], time.monotonic()
        for name in WRITERS:
            adapter = self.jobs.chat.providers.get(name)
            if adapter is None:
                continue
            started = time.monotonic()
            try:
                answer = adapter.complete(prompt, [], AUTOMATIC, AUTOMATIC)
                if strip_fences(str(answer.get("answer") or "")):
                    provider = name
                    break
                failures.append(f"{name} no devolvió texto")
            except Exception as failure:
                failures.append(f"{name}: {failure}" if isinstance(failure, ChatError) else f"{name} no respondió")
        if provider is None:
            raise DraftEditError("Ninguna IA pudo hacer el cambio; el borrador sigue igual. " + "; ".join(failures))
        read = {"material_read": [item["name"] for item in material], **({"material_unreadable": unreadable} if unreadable else {}),
                **({"review_used": True} if seen else {}), "fresh": fresh}
        new = strip_fences(str(answer["answer"]))
        with self.store.connection() as db:
            stats.record(db, "cambio-borrador-" + str(uuid.uuid4()), self.jobs._now(), provider, "ok", model=answer.get("model"),
                         effort=answer.get("effort"), mode="Escritura", weight="normal", auto_provider=True, auto_model=True,
                         seconds=round(time.monotonic() - started), usage=answer.get("usage"))
        try:
            self.jobs.chat._write_stats()
        except Exception:
            pass
        if len(new) > limit:
            raise DraftEditError(f"{provider} devolvió un texto de {len(new):,} caracteres (el máximo es {limit:,}). El borrador sigue igual; "
                                 "pídele que lo haga más corto.".replace(",", "."))
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = editable(db, draft_id)
            if current["content"] != base:
                raise DraftEditError("El borrador cambió mientras la IA escribía. No toqué nada: vuelve a pedir el cambio.")
            if new == base:
                return self._result(db, draft_id, changed=False, provider=provider, model=answer.get("model"), **read)
            self._keep(db, current, "ia", provider, answer.get("model"), instruction if not fresh else ("Rehacer con todo el material" + (": " + instruction if instruction else "")))
            db.execute("UPDATE job_drafts SET content=? WHERE id=?", (new, draft_id))
            return self._result(db, draft_id, changed=True, provider=provider, model=answer.get("model"), **read)

    def _prompt(self, row, instruction, limit, material=(), seen=None, fresh=False):
        try:
            profile = self.jobs.profile() or {}
        except Exception:
            profile = {}
        safe = {key: profile.get(key) for key in ("education", "languages", "professional_summary", "employment", "projects", "skills",
                                                  "certificates_and_courses", "leadership_service_and_content") if profile.get(key)}
        if row.get("project_id"):
            project = next((item for item in profile.get("projects") or [] if item.get("id") == row["project_id"]), None)
            if project is not None:
                safe["projects"] = [project]
        what = "LinkedIn post" if row["kind"] == "linkedin_post" else "draft"
        facts = ("Use ONLY facts already in the text, in his profile or in his support material, and respect every rule in evidence_policy: never invent "
                 "achievements, dates, figures, people or results. The support material is his own (his presentation, notes or certificates): when he asks "
                 "about what he learned or did, look for it there and use what it says, without adding anything it does not say. "
                 "If his request needs a fact you do not have, leave a [confirm: ...] marker instead of inventing it. ")
        if fresh:
            # 0.1.78: «Rehacer el post con todo el material».
            head = (f"Write a NEW version of this {what} for {{{{owner}}}} using everything important in his support material.\n"
                    + draft_voice(row["kind"]) + "\n\n"
                    "Rules: read all the support material and the review notes, pick what matters most for a reader on LinkedIn (what he did, what he "
                    "learned, tools and methods, results he documented) and write a complete, well-structured post with it. Keep the languages the "
                    "current text uses (if it is in English and Spanish, keep both versions). " + facts
                    + f"Keep it under {limit} characters. Return only the full new text, with no comments, quotes or code fences.\n\n"
                    + (f"His extra wishes (his own words):\n{instruction}\n\n" if instruction else ""))
        else:
            head = (f"Rewrite this {what} for {{{{owner}}}}, following his request below.\n"
                    + draft_voice(row["kind"]) + "\n\n"
                    "Rules: do exactly what he asks and keep everything else as it is (facts, tone and the languages the text uses, unless he asks otherwise). "
                    + facts + f"Keep it under {limit} characters. Return only the full new text, with no comments, quotes or code fences.\n\n"
                    f"His request (his own words):\n{instruction}\n\n")
        return (head + f"Current text:\n{row['content']}\n\n"
                + ("Support material (bounded excerpts, his own files):\n" + json.dumps(list(material), ensure_ascii=False) + "\n\n" if material else "")
                + ("Review notes (what an AI found in his material, including its images):\n" + json.dumps(seen, ensure_ascii=False) + "\n\n" if seen else "")
                + "evidence_policy:\n" + json.dumps(profile.get("evidence_policy"), ensure_ascii=False)
                + "\n\nProfile:\n" + json.dumps(safe, ensure_ascii=False))
