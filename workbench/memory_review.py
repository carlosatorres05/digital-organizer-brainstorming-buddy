"""Bounded local memory proposals from DOBBY user messages; never calls a model."""
from __future__ import annotations

from workbench import region

import calendar
from datetime import datetime, timedelta, timezone
import re

from workbench.memory import MemoryRequestError, mask_references, memory_suggestion
from workbench.memory_context import category_for, subgroup_for

FREQUENCIES = ("monthly", "off")
LIMIT = 200
MAX_PENDING = 20


def monthly_slot(moment, *, upcoming=False, zone=region.LEGACY):
    local=region.to_local(moment, zone)
    slot=local.replace(day=calendar.monthrange(local.year,local.month)[1],hour=18,minute=0,second=0,microsecond=0)
    if upcoming and slot<=local:
        next_month=(slot.replace(day=1)+timedelta(days=32)).replace(day=1)
        slot=next_month.replace(day=calendar.monthrange(next_month.year,next_month.month)[1])
    elif not upcoming and slot>local:
        slot=(slot.replace(day=1)-timedelta(days=1)).replace(hour=18)
    return region.at_wall(slot, zone)


def candidate(project, text):
    """Keep the user's literal words, including uncertainty; no inferred facts."""
    text = text.strip()
    if not text or len(text) > 4000 or mask_references(text) != text or "?" in text or "¿" in text:
        return None
    explicit = memory_suggestion(project, text)
    body = explicit["body"] if explicit["suggested"] else text
    if not body or not explicit["suggested"] and not re.match(
        r"(?i)^(?:(?:actualmente|ahora)\s+)?(?:soy\b|me llamo\b|vivo en\b|prefiero\b|"
        r"estudio\b|estoy estudiando\b|trabajo en\b|mi proyecto\b|"
        r"i am\b|i live in\b|i prefer\b|i study\b|my project\b)", text
    ):
        return None
    return body


class MemoryReview:
    def __init__(self, store, clock=None):
        self.store = store
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        with store.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS memory_review_settings (
                    project_id INTEGER PRIMARY KEY REFERENCES projects(id),
                    frequency TEXT NOT NULL DEFAULT 'monthly', cursor INTEGER NOT NULL DEFAULT 0,
                    last_run TEXT, more INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS memory_review_candidates (
                    id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
                    message_id TEXT NOT NULL, conversation_id TEXT NOT NULL, body TEXT NOT NULL,
                    source_date TEXT NOT NULL, model TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL DEFAULT 'pending', note_id INTEGER REFERENCES notes(id) ON DELETE SET NULL,
                    UNIQUE(project_id,message_id)
                );
            """)
            columns={row["name"] for row in db.execute("PRAGMA table_info(memory_review_settings)")}
            for name in ("enabled_at","scheduled_slot"):
                if name not in columns:
                    db.execute(f"ALTER TABLE memory_review_settings ADD COLUMN {name} TEXT")
            stamp=self.clock().astimezone(timezone.utc).isoformat()
            db.execute("INSERT OR IGNORE INTO memory_review_settings(project_id,enabled_at) SELECT id,? FROM projects",(stamp,))
            db.execute("UPDATE memory_review_settings SET enabled_at=? WHERE enabled_at IS NULL",(stamp,))
            db.execute("UPDATE memory_review_settings SET frequency='monthly' WHERE frequency='weekly'")

    def review(self, data):
        project, force = data.get("project_id"), data.get("force", False)
        if type(project) is not int or type(force) is not bool:
            raise MemoryRequestError("La revisión necesita un proyecto válido.")
        self.store.project(project)
        stamp = self.clock().astimezone(timezone.utc)
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO memory_review_settings(project_id,enabled_at) VALUES(?,?)", (project,stamp.isoformat()))
            settings = dict(db.execute("SELECT * FROM memory_review_settings WHERE project_id=?", (project,)).fetchone())
            slot=monthly_slot(stamp, zone=region.of(self.store).zone)
            enabled=datetime.fromisoformat(settings["enabled_at"])
            completed=datetime.fromisoformat(settings["scheduled_slot"]) if settings["scheduled_slot"] else None
            scheduled_due=settings["frequency"]=="monthly" and slot>=enabled and (completed is None or completed < slot - timedelta(days=2))
            pending=db.execute("SELECT COUNT(*) FROM memory_review_candidates WHERE project_id=? AND state='pending'",(project,)).fetchone()[0]
            due = (force or scheduled_due) and pending<MAX_PENDING
            scanned, more = 0, bool(settings["more"])
            if due:
                rows = []
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_messages'").fetchone():
                    rows = db.execute("SELECT rowid AS position,id,conversation_id,content,created_at,model FROM chat_messages WHERE project_id=? AND role='user' AND rowid>? ORDER BY rowid LIMIT ?", (project,settings["cursor"],LIMIT+1)).fetchall()
                known = {row[0].strip().casefold() for row in db.execute("SELECT body FROM notes WHERE project_id=? OR project_id IS NULL", (project,))}
                known.update(row[0].strip().casefold() for row in db.execute("SELECT body FROM memory_review_candidates WHERE project_id=?", (project,)))
                pending = db.execute("SELECT COUNT(*) FROM memory_review_candidates WHERE project_id=? AND state='pending'", (project,)).fetchone()[0]
                cursor = settings["cursor"]
                more = len(rows) > LIMIT
                for row in rows[:LIMIT]:
                    body = candidate(project,row["content"])
                    previous = db.execute("SELECT 1 FROM memory_review_candidates WHERE project_id=? AND message_id=?", (project,row["id"])).fetchone()
                    if body and body.casefold() not in known and not previous:
                        if pending >= MAX_PENDING:
                            more = True
                            break
                        db.execute("INSERT INTO memory_review_candidates(project_id,message_id,conversation_id,body,source_date,model) VALUES(?,?,?,?,?,?)", (project,row["id"],row["conversation_id"],body,row["created_at"],row["model"]))
                        pending += 1
                        known.add(body.casefold())
                    cursor = row["position"]
                    scanned += 1
                db.execute("UPDATE memory_review_settings SET cursor=?,last_run=?,more=? WHERE project_id=?", (cursor,stamp.isoformat(),int(more),project))
                settings.update(cursor=cursor,last_run=stamp.isoformat(),more=int(more))
                if scheduled_due and not more:
                    db.execute("UPDATE memory_review_settings SET scheduled_slot=? WHERE project_id=?",(slot.isoformat(),project))
                    settings["scheduled_slot"]=slot.isoformat()
                    scheduled_due=False
            items = [dict(row) for row in db.execute("SELECT * FROM memory_review_candidates WHERE project_id=? AND state='pending' ORDER BY id LIMIT ?", (project,MAX_PENDING))]
        projects=self.store.projects()
        for item in items:
            item["category"]=category_for("",item["body"],project)
            item["subgroup"]=subgroup_for(item["category"],"",item["body"],projects,project)
        return {"frequency":settings["frequency"],"last_run":settings["last_run"],"more":more,"scanned":scanned,"items":items,
                "next_run":monthly_slot(stamp, upcoming=True, zone=region.of(self.store).zone).isoformat() if settings["frequency"]=="monthly" else None,
                "due_at":slot.isoformat() if scheduled_due else None,"paused":bool(scheduled_due and len(items)>=MAX_PENDING),
                "schedule":"Último día de cada mes a las 18:00 local", "timezone":region.of(self.store).zone,
                "source":"DOBBY · solo tus mensajes locales; otras apps no conectadas", "model_calls":0}

    def tick(self):
        """One bounded pass per project; the caller provides the lifecycle lock."""
        return [self.review({"project_id":project["id"]}) for project in self.store.projects()]

    def register_project(self, project):
        self.store.project(project)
        stamp=self.clock().astimezone(timezone.utc).isoformat()
        with self.store.connection() as db:
            db.execute("INSERT OR IGNORE INTO memory_review_settings(project_id,enabled_at) VALUES(?,?)",(project,stamp))

    def settings(self, data):
        project, frequency = data.get("project_id"), data.get("frequency")
        if frequency=="weekly":
            frequency="monthly"  # Old clients migrate to the owner's calendar preference.
        if type(project) is not int or frequency not in FREQUENCIES:
            raise MemoryRequestError("Elige revisión mensual con horario o solo manual.")
        self.store.project(project)
        stamp=self.clock().astimezone(timezone.utc).isoformat()
        with self.store.connection() as db:
            db.execute("INSERT INTO memory_review_settings(project_id,frequency,enabled_at) VALUES(?,?,?) ON CONFLICT(project_id) DO UPDATE SET enabled_at=CASE WHEN frequency='off' AND excluded.frequency='monthly' THEN excluded.enabled_at ELSE enabled_at END,frequency=excluded.frequency", (project,frequency,stamp))
        return {"frequency":frequency}

    def dismiss(self, data):
        project, identifier = data.get("project_id"), data.get("id")
        if type(project) is not int or type(identifier) is not int:
            raise MemoryRequestError("La propuesta de memoria no es válida.")
        with self.store.connection() as db:
            result = db.execute("UPDATE memory_review_candidates SET state='dismissed' WHERE id=? AND project_id=? AND state IN ('pending','dismissed')", (identifier,project))
            if not result.rowcount:
                raise MemoryRequestError("La propuesta ya no está pendiente.",409)
        return {"dismissed":identifier}
