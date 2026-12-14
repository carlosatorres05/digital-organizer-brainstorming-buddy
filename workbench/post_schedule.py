"""Programaciones locales de posts revisados. No redacta ni inicia conexiones al crear una cola."""
from datetime import datetime, timedelta, timezone
import json
import re
import secrets
import threading
import uuid

from workbench import region


class ScheduleError(ValueError):
    pass


def stamp(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result.astimezone(timezone.utc) if result.tzinfo else None
    except (ValueError, TypeError):
        return None


class PostScheduler:
    def __init__(self, jobs, local_time):
        self.jobs, self.store, self.local_time = jobs, jobs.store, local_time
        self.approvals, self.lock, self.tick_lock = {}, threading.Lock(), threading.Lock()
        self.started = False
        with self.store.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS job_post_schedules (
                    id TEXT PRIMARY KEY, draft_id TEXT NOT NULL UNIQUE REFERENCES job_drafts(id),
                    scheduled_at TEXT NOT NULL, text TEXT NOT NULL, image_ids TEXT NOT NULL,
                    owner TEXT NOT NULL, owner_name TEXT, status TEXT NOT NULL, error TEXT,
                    created_at TEXT NOT NULL, finished_at TEXT
                );
                CREATE INDEX IF NOT EXISTS job_post_schedules_due ON job_post_schedules(status,scheduled_at);
            """)

    def local_to_utc(self, value):
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d", value):
            raise ScheduleError("Elige fecha y hora local.")
        try:
            local = datetime.fromisoformat(value)
        except ValueError:
            raise ScheduleError("La fecha o la hora no es válida.") from None
        try:
            candidates = region.candidates(local, self.jobs.region.zone)
        except OverflowError:
            raise ScheduleError("Elige una fecha dentro del próximo año.") from None
        if len(candidates) != 1:
            raise ScheduleError("Esa hora local se repite o no existe por el cambio de horario. Elige otra hora.")
        return candidates[0]

    def _connection(self, settings):
        if not settings.get("linkedin_token") or not settings.get("linkedin_person"):
            raise ScheduleError("Conecta LinkedIn antes de programar.")
        expires = stamp(settings.get("linkedin_expires"))
        if expires and expires <= self.jobs.clock():
            raise ScheduleError("El permiso de LinkedIn venció. Vuelve a conectar.")
        return expires

    def _draft(self, db, item):
        if not isinstance(item, dict) or not isinstance(item.get("draft_id"), str):
            raise ScheduleError("La selección de borradores no es válida.")
        draft = db.execute("SELECT * FROM job_drafts WHERE id=?", (item["draft_id"],)).fetchone()
        if draft is None or draft["kind"] != "linkedin_post" or draft["deleted_at"] or draft["published_at"] or draft["publish_state"]:
            raise ScheduleError("Uno de los posts ya no está disponible para programar. Actualiza la lista.")
        text = item.get("text")
        if not isinstance(text, str) or not text.strip() or len(text.strip()) > 3000:
            raise ScheduleError("Cada post debe tener entre 1 y 3000 caracteres.")
        images = [row["id"] for row in db.execute("SELECT id FROM job_draft_images WHERE draft_id=? ORDER BY rowid", (draft["id"],))]
        if item.get("image_ids") != images:
            raise ScheduleError("Las fotos cambiaron. Vuelve a revisar la programación.")
        return draft

    def preview(self, request):
        items = request.get("items")
        if not isinstance(items, list) or not 1 <= len(items) <= 30:
            raise ScheduleError("Elige entre 1 y 30 posts distintos para la cola.")
        if any(not isinstance(item, dict) for item in items) or len({item.get("draft_id") for item in items if isinstance(item.get("draft_id"), str)}) != len(items):
            raise ScheduleError("Elige posts distintos para cada horario.")
        first = self.local_to_utc(request.get("start_local"))
        interval, unit = request.get("interval", 1), request.get("unit", "days")
        if type(interval) is not int or not 1 <= interval <= 365 or unit not in {"hours", "days", "weeks"}:
            raise ScheduleError("El intervalo debe ser de 1 a 365 horas, días o semanas.")
        now = self.jobs.clock().astimezone(timezone.utc)
        planned = []
        with self.store.connection() as db:
            settings = self.jobs._settings(db)
            expires = self._connection(settings)
            for index, item in enumerate(items):
                draft = self._draft(db, item)
                if unit == "hours":
                    when = first + timedelta(hours=interval * index)
                else:
                    civil = self.local_time(first) + timedelta(days=interval * index * (7 if unit == "weeks" else 1))
                    when = self.local_to_utc(civil.isoformat(timespec="minutes"))
                if when < now + timedelta(seconds=30) or when > now + timedelta(days=366):
                    raise ScheduleError("Elige horarios al menos 30 segundos en el futuro y dentro del próximo año.")
                advice = self.jobs.editorial.review(db, draft, item["text"], self.local_time(when).date(), len(item["image_ids"]))
                planned.append({"draft_id": draft["id"], "title": draft["title"], "text": item["text"].strip(),
                                "image_ids": item["image_ids"], "at": when.isoformat(timespec="seconds"), "advice": advice})
        plan = {"items": planned, "owner": settings["linkedin_person"], "owner_name": settings.get("linkedin_name") or "tu cuenta conectada",
                "timezone": self.jobs.region.zone, "missed_policy": "hold", "expires_at": (now + timedelta(minutes=10)).isoformat(timespec="seconds"),
                "warnings": ["El permiso actual de LinkedIn vence antes de algún horario. Reconecta la misma cuenta antes de esa fecha."]
                if expires and any(stamp(item["at"]) >= expires for item in planned) else []}
        approval = secrets.token_urlsafe(32)
        with self.lock:
            self.approvals = {key: value for key, value in self.approvals.items() if stamp(value["expires_at"]) > now}
            if len(self.approvals) >= 50:
                self.approvals.pop(next(iter(self.approvals)))
            self.approvals[approval] = plan
        # JSON round-trip: clients cannot mutate the stored approval object in direct callers/tests.
        return {"plan": json.loads(json.dumps(plan)), "approval": approval}

    def confirm(self, request):
        if request.get("confirmed") is not True:
            raise ScheduleError("Confirma los textos, las fotos y los horarios antes de programar.")
        approval = request.get("approval")
        with self.lock:
            plan = self.approvals.get(approval) if isinstance(approval, str) else None
            if plan is None or plan != request.get("plan") or stamp(plan["expires_at"]) <= self.jobs.clock():
                raise ScheduleError("La revisión cambió o venció. Vuelve a revisar los horarios.")
            with self.store.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                settings = self.jobs._settings(db)
                self._connection(settings)
                if settings["linkedin_person"] != plan["owner"]:
                    raise ScheduleError("Cambió la cuenta de LinkedIn. Vuelve a revisar la programación.")
                for item in plan["items"]:
                    if any(issue["blocking"] for issue in item["advice"]["timeline"]):
                        raise ScheduleError("Revisa las referencias temporales del texto para las fechas elegidas antes de confirmar.")
                    self._draft(db, item)
                    if stamp(item["at"]) < self.jobs.clock() + timedelta(seconds=30):
                        raise ScheduleError("Uno de los horarios ya está demasiado cerca. Elige otro.")
                for item in plan["items"]:
                    db.execute("""INSERT INTO job_post_schedules(id,draft_id,scheduled_at,text,image_ids,owner,owner_name,status,created_at)
                                  VALUES(?,?,?,?,?,?,?,'scheduled',?) ON CONFLICT(draft_id) DO UPDATE SET
                                  id=excluded.id,scheduled_at=excluded.scheduled_at,text=excluded.text,image_ids=excluded.image_ids,
                                  owner=excluded.owner,owner_name=excluded.owner_name,status='scheduled',error=NULL,
                                  created_at=excluded.created_at,finished_at=NULL""",
                               (str(uuid.uuid4()), item["draft_id"], item["at"], item["text"], json.dumps(item["image_ids"]),
                                plan["owner"], plan["owner_name"], self.jobs._now()))
                    db.execute("UPDATE job_drafts SET content=?,publish_state='scheduled' WHERE id=?", (item["text"], item["draft_id"]))
            del self.approvals[approval]
        return {"scheduled": len(plan["items"])}

    def calendar(self, schedule_id):
        from workbench.calendar_reminders import calendar
        with self.store.connection() as db:
            row = db.execute("SELECT s.*,d.title,d.deleted_at FROM job_post_schedules s JOIN job_drafts d ON d.id=s.draft_id WHERE s.id=?", (schedule_id,)).fetchone()
            if row is None or row["deleted_at"]:
                raise ScheduleError("No encontré esa programación activa.")
            return calendar(row, row["title"], self.jobs.clock())

    def cancel(self, schedule_id):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT s.*,d.publish_state FROM job_post_schedules s JOIN job_drafts d ON d.id=s.draft_id WHERE s.id=?", (schedule_id,)).fetchone()
            if row is None:
                raise ScheduleError("No encontré esa programación.")
            if row["status"] == "publishing" or row["publish_state"] == "publishing":
                raise ScheduleError("La publicación ya empezó; espera a que termine.")
            if row["status"] == "published":
                raise ScheduleError("Ese post ya se publicó. Cancelar aquí no lo elimina de LinkedIn.")
            db.execute("UPDATE job_post_schedules SET status='cancelled',finished_at=? WHERE id=?", (self.jobs._now(), schedule_id))
            db.execute("UPDATE job_drafts SET publish_state=NULL WHERE id=? AND publish_state='scheduled'", (row["draft_id"],))
        return {"cancelled": True}

    def claim(self, db, schedule_id, draft, settings, text, image_ids):
        row = db.execute("SELECT * FROM job_post_schedules WHERE id=? AND draft_id=?", (schedule_id, draft["id"])).fetchone()
        if row is None or row["status"] != "scheduled" or draft["publish_state"] != "scheduled":
            raise ScheduleError("Esta programación ya se atendió, se canceló o está en curso.")
        delay = self.jobs.clock() - stamp(row["scheduled_at"])
        if delay < timedelta(0) or delay > timedelta(seconds=60):
            raise ScheduleError("Ese horario no está vigente. Elige uno nuevo.")
        if settings.get("linkedin_person") != row["owner"]:
            raise ScheduleError("Cambió la cuenta de LinkedIn. Revisa la programación antes de publicar.")
        if row["text"] != text or draft["content"] != text or json.loads(row["image_ids"]) != image_ids:
            raise ScheduleError("Cambió el contenido aprobado. Vuelve a revisar el post.")
        db.execute("UPDATE job_post_schedules SET status='publishing' WHERE id=?", (schedule_id,))

    def _finish(self, schedule_id, message=None):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT s.*,d.published_at,d.publish_state FROM job_post_schedules s JOIN job_drafts d ON d.id=s.draft_id WHERE s.id=?", (schedule_id,)).fetchone()
            if row is None:
                return
            if row["published_at"]:
                db.execute("UPDATE job_post_schedules SET status='published',finished_at=?,error=NULL WHERE id=?", (row["published_at"], schedule_id))
            elif row["status"] in {"scheduled", "publishing"} and row["publish_state"] != "publishing":
                db.execute("UPDATE job_post_schedules SET status='needs_review',finished_at=?,error=? WHERE id=?", (self.jobs._now(), message, schedule_id))
                db.execute("UPDATE job_drafts SET publish_state=NULL WHERE id=? AND publish_state='scheduled'", (row["draft_id"],))

    def recover(self):
        with self.store.connection() as db:
            rows = list(db.execute("SELECT s.*,d.published_at FROM job_post_schedules s JOIN job_drafts d ON d.id=s.draft_id WHERE s.status IN ('scheduled','publishing')"))
            for row in rows:
                if row["published_at"]:
                    db.execute("UPDATE job_post_schedules SET status='published',finished_at=?,error=NULL WHERE id=?", (row["published_at"], row["id"]))
                elif row["status"] == "publishing":
                    db.execute("UPDATE job_post_schedules SET status='needs_review',error=? WHERE id=?", ("Se interrumpió el envío. Comprueba tu perfil antes de preparar otro post.", row["id"]))
                    db.execute("UPDATE job_drafts SET publish_state='uncertain' WHERE id=?", (row["draft_id"],))
                elif stamp(row["scheduled_at"]) <= self.jobs.clock():
                    db.execute("UPDATE job_post_schedules SET status='missed',error=? WHERE id=?", ("DOBBY estaba cerrado a esa hora. Elige otro horario; no se publicó tarde.", row["id"]))
                    db.execute("UPDATE job_drafts SET publish_state=NULL WHERE id=? AND publish_state='scheduled'", (row["draft_id"],))

    def tick(self):
        if not self.tick_lock.acquire(blocking=False):
            return
        try:
            with self.store.connection() as db:
                rows = list(db.execute("SELECT * FROM job_post_schedules WHERE status='scheduled' AND scheduled_at<=? ORDER BY scheduled_at LIMIT 30", (self.jobs._now(),)))
            for row in rows:
                if self.jobs._stop.is_set():
                    break
                if self.jobs.clock() - stamp(row["scheduled_at"]) > timedelta(seconds=60):
                    self._finish(row["id"], "Pasó la hora prevista. Elige otro horario; no se publicó tarde.")
                    continue
                try:
                    self.jobs.linkedin_publish(row["draft_id"], row["text"], True, json.loads(row["image_ids"]), _schedule_id=row["id"])
                except Exception as failure:
                    message = str(failure) if isinstance(failure, ValueError) else "No se pudo completar el envío. Comprueba tu perfil antes de volver a programar."
                    self._finish(row["id"], message)
        finally:
            self.tick_lock.release()

    def start(self):
        with self.lock:
            if self.started:
                return
            self.started = True
        self.recover()
        def loop():
            while not self.jobs._stop.is_set():
                try:
                    self.tick()
                except Exception:
                    pass  # A pending/in-flight row is never cleared or retried blindly.
                if self.jobs._stop.wait(15):
                    return
        threading.Thread(target=loop, name="dobby-post-scheduler", daemon=True).start()
