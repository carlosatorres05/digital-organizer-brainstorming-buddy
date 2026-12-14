"""Racha y monedas de Empleo (0.1.62; listo para el celular en 0.1.63): un juego para empezar a mandar candidaturas.

- Monedas: cada CV enviado (con su prueba, como siempre) da 100; preparar una candidatura y hacer un
  seguimiento dan menos. Cumplir la meta de la semana y cada 4 semanas seguidas dan un bono.
- Racha semanal, de lunes a domingo en la zona elegida. La meta empieza en 1 CV y sube 1 cada 4 semanas
  seguidas, hasta 5. Si una semana no se cumple, la racha vuelve a 0 y la meta a 1, salvo que tengas un
  protector de racha: se gasta solo y la semana queda protegida.
- Tienda: premios que the owner define y canje a libras. DOBBY no mueve dinero: lleva la cuenta de lo que se
  ganó para gastar, y the owner se lo gasta.

Dos dispositivos (0.1.63): solo se guardan los hechos, cada uno en un registro que nunca se modifica (id UUID,
fecha UTC y dispositivo): monedas ganadas por una vacante, compras, canjes y deshacer. Los bonos, los protectores
usados, la racha y el saldo se calculan de esos hechos con `compute()`, igual en la PC y en el celular
(static/movil/juego.js hace la misma cuenta). Así, juntar las dos copias es unir sus registros y nada se cuenta dos
veces: si los dos marcaron la misma vacante, cuenta una. Los bonos que la 0.1.62 guardaba se ignoran y se calculan.

Posts de LinkedIn (0.1.71): si una semana tienes temas pendientes para LinkedIn (Empleo → LinkedIn), esa semana
pide también 1 post para cumplirse. La PC deja una marca «linkedin_due» en la semana la primera vez que la ve con
pendientes (sin marca no se pide nada; una semana ya cumplida no se marca). Publicar desde DOBBY o pulsar «Ya lo
publiqué» deja un hecho «linkedin_post» con sus monedas. Empieza la semana siguiente a la primera vez que DOBBY lo ve.

Tareas y racha de días (0.1.72): el juego es de todo DOBBY, no solo de Empleo. the owner crea tareas propias (cada día,
cada semana o una vez) que dan monedas; marcarla deja un hecho «task» con ref «<tarea>|<periodo>» (el día, el lunes de
la semana o «una»), así cuenta una vez por periodo aunque la marquen la PC y el celular. La racha de días cuenta los días
seguidos (hora local) con al menos una cosa hecha: una tarea, un CV, una candidatura, un seguimiento o un post.
Las tareas se guardan como los premios (game_tasks) y viajan al celular igual.

Secciones, veces y días (0.1.80): las tareas se agrupan en secciones que the owner crea (empiezan Salud, Trabajo y
Emocional; game_sections viaja como las tareas). Una tarea puede pedirse N veces por día o por semana («times», la meta
de su racha) y, si «extra», cada vez de más también da monedas (hasta 20 por periodo). «dias» es una tarea de días
fijos (misa los domingos: days «6», lunes = 0): solo se marca esos días y su racha salta los demás. La primera vez de
un periodo deja el ref de siempre «<tarea>|<periodo>»; las siguientes, «<tarea>|<periodo>|<n>»: lo de antes no cambia
y, como antes, la misma vez marcada en la PC y en el celular cuenta una.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
import json
import uuid

from workbench import region
from workbench.game_album import collection, daily_tasks

SCHEMA = """
CREATE TABLE IF NOT EXISTS game_events (
    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, device TEXT NOT NULL, kind TEXT NOT NULL, reason TEXT NOT NULL,
    coins INTEGER NOT NULL, ref TEXT, week TEXT, detail TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS game_events_ref ON game_events(ref);
CREATE TABLE IF NOT EXISTS game_rewards (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, price INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT
);
CREATE TABLE IF NOT EXISTS game_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS game_tasks (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, coins INTEGER NOT NULL, every TEXT NOT NULL, created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL, deleted_at TEXT, section TEXT NOT NULL DEFAULT '', times INTEGER NOT NULL DEFAULT 1,
    extra INTEGER NOT NULL DEFAULT 0, days TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS game_sections (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, icon TEXT NOT NULL DEFAULT '', position INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT
);
"""
TASK_COLUMNS = {"section": "TEXT NOT NULL DEFAULT ''", "times": "INTEGER NOT NULL DEFAULT 1", "extra": "INTEGER NOT NULL DEFAULT 0",
                "days": "TEXT NOT NULL DEFAULT ''"}  # 0.1.80, added to the tasks of 0.1.72.
DEFAULTS = {"cv_sent": 100, "prepared": 20, "follow_up": 30, "weekly_goal": 50, "streak_bonus": 200,
            "coins_per_pound": 100, "shield_price": 300, "goal_start": 1, "goal_step_weeks": 4, "goal_max": 5,
            "linkedin_post": 50, "linkedin_weekly": 1}
LIMITS = {"cv_sent": (0, 10000), "prepared": (0, 10000), "follow_up": (0, 10000), "weekly_goal": (0, 10000),
          "streak_bonus": (0, 100000), "coins_per_pound": (1, 100000), "shield_price": (0, 100000),
          "goal_start": (1, 20), "goal_step_weeks": (1, 52), "goal_max": (1, 50), "linkedin_post": (0, 10000), "linkedin_weekly": (0, 1)}
LABELS = {"cv_sent": "CV enviado", "prepared": "Candidatura preparada", "follow_up": "Seguimiento", "weekly_goal": "Meta de la semana",
          "streak_bonus": "Racha", "reward": "Premio", "cash": "Dinero para gastar", "shield": "Protector de racha",
          "shield_used": "Protector usado", "linkedin_post": "Post de LinkedIn", "linkedin_due": "Semana con temas pendientes", "task": "Tarea"}
# A vacancy in this state earns that reason once. Going back to an earlier state undoes it: it was a slip.
STATE_REASON = {"enviada": "cv_sent", "preparada": "prepared", "seguimiento": "follow_up"}
BACK = {"cv_sent": {"nueva", "interesa", "preparada"}, "prepared": {"nueva", "interesa"},
        "follow_up": {"nueva", "interesa", "preparada", "enviada"}}
BONUSES = ("weekly_goal", "streak_bonus")
FACT_KINDS = ("earn", "spend", "undo", "mark")
REASONS = ("pack_open", "card_sale", "cv_sent", "prepared", "follow_up", "reward", "cash", "shield", "linkedin_post", "linkedin_due", "task")
SHOWN_UNDO = ("cv_sent", "prepared", "follow_up", "linkedin_post", "task")  # Undone earnings that the history shows.
ACTIVE = ("cv_sent", "prepared", "follow_up", "linkedin_post", "task")  # What keeps the streak of days going.
EVERY = ("dia", "dias", "semana", "una")  # Each day, on some days of the week (0.1.80), each week, or once.
MAX_TIMES = 20  # Times a task counts in one day or week, extra ones included.
MAX_SECTIONS = 20
STARTERS = (("salud", "Salud", "💪"), ("trabajo", "Trabajo", "💼"), ("emocional", "Emocional", "💛"))  # 0.1.80, once.
DAY_NAMES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábados", "domingos")
HISTORY = 40


class GameError(ValueError):
    pass


def london(moment):
    from workbench.jobs import london as to_london  # One rule for British summer time in all DOBBY.
    return to_london(moment)


def monday(day):
    return day - timedelta(days=day.weekday())


MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def day_text(value):
    day = date.fromisoformat(str(value)[:10])
    return f"{day.day} {MONTHS[day.month - 1]}"


def week_of(stamp):
    """The Monday (London time) of the week a UTC moment falls in."""
    moment = datetime.fromisoformat(str(stamp))
    return monday(london(moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).date())


def london_day(stamp):
    moment = datetime.fromisoformat(str(stamp))
    return london(moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).date().isoformat()


def period_of(every, today):
    """The period a task done today counts for: the day, the Monday of the week, or «una» for once."""
    return today.isoformat() if every in ("dia", "dias") else monday(today).isoformat() if every == "semana" else "una"


def parse_days(value):
    """Days of the week of a task, Monday 0 … Sunday 6, from «0,2,4» or a list: sorted, once each."""
    items = value if isinstance(value, (list, tuple)) else str(value or "").split(",")
    found = set()
    for item in items:
        text = str(item).strip()
        if text.isdigit() and int(text) <= 6:
            found.add(int(text))
    return sorted(found)


def days_text(days):
    """«los domingos», «los lunes, miércoles y viernes», «de lunes a viernes»…"""
    days = parse_days(days)
    if len(days) == 7:
        return "todos los días"
    if days == [0, 1, 2, 3, 4]:
        return "de lunes a viernes"
    if days == [5, 6]:
        return "los fines de semana"
    names = [DAY_NAMES[day] for day in days]
    return "los " + (", ".join(names[:-1]) + " y " + names[-1] if len(names) > 1 else "".join(names))


def when_text(every, times, days):
    """How often, in words: «cada día», «3 veces al día», «2 veces por semana», «los domingos»…"""
    if every == "una":
        return "una vez"
    if every == "dias":
        return (f"{times} veces " if times > 1 else "") + days_text(days)
    if times > 1:
        return f"{times} veces " + ("al día" if every == "dia" else "por semana")
    return "cada día" if every == "dia" else "cada semana"


def task_marks(counted):
    """{task: {period: [fact ids, oldest first]}} from refs «<task>|<period>» (the first time) and «…|<n>»."""
    marks = {}
    for event in counted:
        parts = str(event["ref"] or "").split("|") if event["reason"] == "task" else []
        if len(parts) in (2, 3):
            marks.setdefault(parts[0], {}).setdefault(parts[1], []).append(event["id"])
    return marks


def next_ref(task_id, period, done):
    """The ref of one more time: the first free of «<task>|<period>», «…|2», «…|3»…"""
    number = 1
    while (f"{task_id}|{period}" if number == 1 else f"{task_id}|{period}|{number}") in done:
        number += 1
    return (f"{task_id}|{period}" if number == 1 else f"{task_id}|{period}|{number}"), number


def near_day(day, days, step):
    """The closest day before (step -1) or after (step 1) that is one of the task's days."""
    for offset in range(1, 8):
        candidate = day + timedelta(days=offset * step)
        if candidate.weekday() in days:
            return candidate
    return None


def london_start(day, zone=region.LEGACY):
    return region.at_wall(datetime.combine(day, datetime.min.time()), zone)


def earned_day(event):
    # Previous releases assigned days in London. A trip cannot move an earned pack.
    day = event["detail"].get("local_day")
    return day or london_day(event["created_at"])


def rules_for(versions, week):
    values = dict(DEFAULTS)
    for version in sorted(versions or [], key=lambda item: item["from_week"]):
        if version["from_week"] <= week.isoformat():
            values.update(version["values"])
    return values


def is_derived(event):
    """0.1.62 stored bonuses and used protectors; since 0.1.63 they are calculated, so those copies are skipped."""
    return event["kind"] == "shield_used" or (event["reason"] in BONUSES and event["kind"] in ("earn", "undo"))


def compute(events, versions, started, today, goals=None, zone=region.LEGACY):
    """Everything the game shows, from the stored facts alone. static/movil/juego.js does the same count."""
    facts = sorted((event for event in events if not is_derived(event)), key=lambda event: (event["created_at"], event["id"]))
    undone = {event["ref"] for event in facts if event["kind"] == "undo"}
    counted = {}
    for event in facts:  # The same vacancy marked on two devices counts once: the first.
        if event["kind"] == "earn" and event["id"] not in undone:
            counted.setdefault((event["reason"], event["ref"]), event)
    sent, posts = {}, {}
    for event in counted.values():
        if event["reason"] in ("cv_sent", "linkedin_post"):
            (sent if event["reason"] == "cv_sent" else posts).setdefault(event["week"], []).append(event["created_at"])
    for times in [*sent.values(), *posts.values()]:
        times.sort()
    # Weeks that had LinkedIn topics pending: they ask for a post too (unless that mark was undone).
    due = {event["week"] for event in facts if event["kind"] == "mark" and event["reason"] == "linkedin_due" and event["id"] not in undone}
    spends = [event for event in facts if event["kind"] == "spend" and event["id"] not in undone]
    shields = [event for event in spends if event["reason"] == "shield"]
    current = monday(today)
    known = [date.fromisoformat(event["week"]) for event in facts if event.get("week")]
    week = min([started, *known, current])
    weeks, derived, used, streak, best = [], [], {}, 0, 0
    while week <= current:
        rules, key = rules_for(versions, week), week.isoformat()
        goal = min(rules["goal_max"], rules["goal_start"] + streak // rules["goal_step_weeks"])
        times, posted = sent.get(key, []), posts.get(key, [])
        needs_post = bool(rules["linkedin_weekly"]) and key in due
        item = {"start": key, "count": len(times), "goal": goal, "needs_post": needs_post, "posts": len(posted)}
        if len(times) >= goal and (posted or not needs_post):
            streak += 1
            # The bonus arrives with the CV that met the goal, or with the post if that came later.
            moment = max(times[goal - 1], posted[0]) if needs_post else times[goal - 1]
            item["status"] = "cumplida"
            if rules["weekly_goal"]:
                derived.append({"id": f"weekly_goal:{key}", "created_at": moment, "kind": "earn", "reason": "weekly_goal",
                                "coins": rules["weekly_goal"], "ref": key, "week": key,
                                "detail": {"label": f"semana del {day_text(key)} · meta de {goal}"}})
            if streak % rules["goal_step_weeks"] == 0 and rules["streak_bonus"]:
                derived.append({"id": f"streak_bonus:{key}", "created_at": moment, "kind": "earn", "reason": "streak_bonus",
                                "coins": rules["streak_bonus"], "ref": key, "week": key, "detail": {"label": f"{streak} semanas seguidas"}})
        elif week == current:
            item["status"] = "en_curso"
        else:
            # A protector bought that week or before, not used yet, saves it.
            spare = next((shield for shield in shields if shield["id"] not in used and shield["week"] <= key), None)
            if spare:
                used[spare["id"]] = key
                item["status"] = "protegida"
                derived.append({"id": f"shield_used:{key}", "created_at": london_start(week + timedelta(days=7), zone).isoformat(timespec="seconds"),
                                "kind": "shield_used", "reason": "shield_used", "coins": 0, "ref": key, "week": key, "detail": {"shield": spare["id"]}})
            else:
                item["status"] = "fallida"
                streak = 0
        item["streak"] = streak
        best = max(best, streak)
        weeks.append(item)
        week += timedelta(days=7)
    daily = daily_tasks(counted.values(), goals or {}, earned_day)
    album, sales = collection(facts, daily, today.isoformat())
    derived.extend(sales)
    balance = sum(event["coins"] for event in counted.values()) + sum(event["coins"] for event in spends) + sum(item["coins"] for item in derived)
    days = sorted({earned_day(event) for event in counted.values() if event["reason"] in ACTIVE})
    done = {event["ref"]: event["id"] for event in counted.values() if event["reason"] == "task"}
    return {"album": album, "facts": facts, "undone": undone, "counted": {event["id"] for event in counted.values()}, "weeks": weeks, "best": best,
            "derived": derived, "used": used, "balance": balance, "days": days, "done": done, "marks": task_marks(counted.values())}


def day_streak(days, today):
    """Days in a row with something done. Today still counts as alive while it is not over."""
    active, step = set(days), timedelta(days=1)
    cursor = today if today.isoformat() in active else today - step
    current = 0
    while cursor.isoformat() in active:
        current, cursor = current + 1, cursor - step
    best, run, last = 0, 0, None
    for text in days:
        day = date.fromisoformat(text)
        run = run + 1 if last is not None and day - last == step else 1
        best, last = max(best, run), day
    start = monday(today)  # 0.1.73: this week, Monday to Sunday, for the calendar of flames.
    week = [(start + timedelta(days=offset)).isoformat() in active for offset in range(7)]
    return {"current": current, "best": best, "today": today.isoformat() in active, "week": week}


def task_view(task, marks, today, sections=None):
    """A task as the page shows it: how many times in this period, whether it can count once more, and its streak:
    periods in a row with its times met (a task of some days skips the others)."""
    every, days = task["every"], parse_days(task.get("days"))
    goal = 1 if every == "una" else max(1, min(MAX_TIMES, int(task.get("times") or 1)))
    extra = bool(task.get("extra")) and every != "una"
    mine = marks.get(task["id"], {})
    period = period_of(every, today)
    facts = mine.get(period, [])
    scheduled = every != "dias" or today.weekday() in days

    def met(day):
        return len(mine.get(day.isoformat(), [])) >= goal

    streak = 0
    if every in ("dia", "semana"):
        step = timedelta(days=1 if every == "dia" else 7)
        cursor = date.fromisoformat(period) if len(facts) >= goal else date.fromisoformat(period) - step
        while met(cursor):
            streak, cursor = streak + 1, cursor - step
    elif every == "dias" and days:
        cursor = today if scheduled and len(facts) >= goal else near_day(today, days, -1)
        while met(cursor):
            streak, cursor = streak + 1, near_day(cursor, days, -1)
    section = str(task.get("section") or "")
    if sections is not None and section not in sections:
        section = ""  # Its section was taken off: it shows in «Sin sección».
    upcoming = near_day(today, days, 1) if every == "dias" and days and not scheduled else None
    return {"id": task["id"], "name": task["name"], "coins": task["coins"], "every": every, "section": section, "times": goal,
            "extra": extra, "days": days, "when": when_text(every, goal, days), "count": len(facts), "done": len(facts) >= goal,
            "fact": facts[-1] if facts else None, "can": scheduled and len(facts) < (1 if every == "una" else MAX_TIMES if extra else goal),
            "today": every == "dia" or (every == "dias" and scheduled), "next": upcoming.isoformat() if upcoming else None, "streak": streak}


def refusal(view):
    """Why a task cannot count once more right now, in words."""
    when = "esta semana" if view["every"] == "semana" else "hoy"
    if view["every"] == "una":
        return "Ya la marcaste como hecha."
    if view["every"] == "dias" and not view["today"]:
        return f"«{view['name']}» toca {days_text(view['days'])}; hoy no cuenta."
    if view["extra"]:
        return f"Ya la marcaste {MAX_TIMES} veces {when}: es el máximo."
    return f"Ya la marcaste {when}." if view["times"] == 1 else f"Ya la hiciste las {view['times']} veces de {when}."


def sort_tasks(tasks):
    return sorted(tasks, key=lambda task: (EVERY.index(task["every"]) if task["every"] in EVERY else 9, task["name"], task["id"]))


def sort_sections(sections):
    return sorted(sections, key=lambda item: (int(item.get("position") or 0), item["name"], item["id"]))


def section_views(sections, views):
    """Each section with how many of its tasks are today's and how many of those are done."""
    result = []
    for section in sort_sections(sections or []):
        mine = [view for view in views if view["section"] == section["id"]]
        today = [view for view in mine if view["today"]]
        result.append({"id": section["id"], "name": section["name"], "icon": section.get("icon") or "", "tasks": len(mine),
                       "today": len(today), "done": sum(1 for view in today if view["done"])})
    return result
class JobGame:
    def __init__(self, store, clock=None):
        self.store, self.clock = store, clock or (lambda: datetime.now(timezone.utc))
        with store.connection() as db:
            db.executescript(SCHEMA)
            have = {row["name"] for row in db.execute("PRAGMA table_info(game_tasks)")}
            for column, kind in TASK_COLUMNS.items():
                if column not in have:
                    db.execute(f"ALTER TABLE game_tasks ADD COLUMN {column} {kind}")
            if not self._setting(db, "sections_seeded"):  # The three first sections, once: deleted ones do not come back.
                stamp = self._now()
                for position, (identifier, name, icon) in enumerate(STARTERS):
                    db.execute("INSERT OR IGNORE INTO game_sections(id,name,icon,position,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                               (identifier, name, icon, position, stamp, stamp))
                self._put(db, "sections_seeded", True)

    # Registros
    def _now(self):
        return self.clock().astimezone(timezone.utc).isoformat(timespec="seconds")

    def _today(self):
        return region.of(self.store).local(self.clock()).date()

    def _setting(self, db, key):
        row = db.execute("SELECT value FROM game_settings WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else None

    def _put(self, db, key, value):
        db.execute("INSERT INTO game_settings(key,value,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET "
                   "value=excluded.value, updated_at=excluded.updated_at", (key, json.dumps(value, ensure_ascii=False), self._now()))

    def _device(self, db):
        device = self._setting(db, "device")
        if not device:
            device = "pc-" + uuid.uuid4().hex[:8]
            self._put(db, "device", device)
        return device

    def _started(self, db):
        """The week the game started: earlier weeks are not failed weeks, they did not exist."""
        started = self._setting(db, "started_week")
        if not started:
            started = monday(self._today()).isoformat()
            self._put(db, "started_week", started)
        return date.fromisoformat(started)

    def _rules(self, db):
        """Rule versions, each valid from its week on: changing the rules never rewrites past weeks."""
        return sorted(self._setting(db, "rules") or [], key=lambda item: item["from_week"])

    def _add(self, db, kind, reason, coins, ref=None, detail=None):
        stamp = self._now()
        day = region.of(self.store).local(datetime.fromisoformat(stamp)).date()
        detail = {**(detail or {}), "local_day": day.isoformat()}
        event = {"id": str(uuid.uuid4()), "created_at": stamp, "device": self._device(db), "kind": kind, "reason": reason,
                 "coins": int(coins), "ref": ref, "week": monday(day).isoformat(), "detail": json.dumps(detail or {}, ensure_ascii=False)}
        db.execute("INSERT OR IGNORE INTO game_events(id,created_at,device,kind,reason,coins,ref,week,detail) "
                   "VALUES(:id,:created_at,:device,:kind,:reason,:coins,:ref,:week,:detail)", event)
        return {**event, "detail": detail or {}}

    def _events(self, db):
        rows = [dict(row) for row in db.execute("SELECT * FROM game_events ORDER BY created_at, rowid")]
        for row in rows:
            row["detail"] = json.loads(row["detail"] or "{}")
        return rows

    def _compute(self, db):
        goals = dict(db.execute("SELECT id,times FROM game_tasks"))
        return compute(self._events(db), self._rules(db), self._started(db), self._today(), goals, region.of(self.store).zone)

    def _undo(self, db, event, why):
        return self._add(db, "undo", event["reason"], -event["coins"], event["id"], {"why": why, **event["detail"]})

    # Lo que hace the owner
    def on_state(self, vacancy, previous, state):
        """A vacancy changed state in Empleo. Returns what it moved (coins and bonuses), to show it."""
        added = []
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            before = self._compute(db)
            rules = rules_for(self._rules(db), monday(self._today()))
            active = {}
            for event in before["facts"]:
                if event["kind"] == "earn" and event["ref"] == vacancy["id"] and event["id"] not in before["undone"]:
                    active.setdefault(event["reason"], []).append(event)
            for reason, states in BACK.items():
                if state in states:
                    added += [self._undo(db, event, "Volvió a otro estado") for event in active.pop(reason, [])]
            reason = STATE_REASON.get(state)
            # A follow-up counts once a CV went out: a follow-up of nothing is not one.
            if reason and reason not in active and (reason != "follow_up" or "cv_sent" in active) and rules[reason]:
                added.append(self._add(db, "earn", reason, rules[reason], vacancy["id"],
                                       {"title": vacancy.get("title"), "employer": vacancy.get("employer")}))
            after = self._compute(db)
        return self._moved(before, after, added)

    def _moved(self, before, after, added):
        """What a change moved: its own facts plus the bonuses it won or lost, to show them."""
        changes = [self._public(event) for event in added]
        old, new = {item["id"]: item for item in before["derived"]}, {item["id"]: item for item in after["derived"]}
        changes += [self._public(item) for key, item in new.items() if key not in old and item["coins"]]
        changes += [self._public({**item, "kind": "undo", "coins": -item["coins"]}) for key, item in old.items() if key not in new and item["coins"]]
        return {"changes": changes, "balance": after["balance"]}

    # Posts de LinkedIn (0.1.71)
    def on_post(self, ref, title=""):
        """A LinkedIn post went out (published from DOBBY, or the owner pressed «Ya lo publiqué»). Counts once per ref.

        The fact is kept even if the rule gives 0 coins: the week still needs to know there was a post."""
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            before = self._compute(db)
            if any(event["kind"] == "earn" and event["reason"] == "linkedin_post" and event["ref"] == ref and event["id"] not in before["undone"]
                   for event in before["facts"]):
                return {"changes": [], "balance": before["balance"]}
            rules = rules_for(self._rules(db), monday(self._today()))
            added = [self._add(db, "earn", "linkedin_post", rules["linkedin_post"], ref, {"title": str(title or "")[:160]})]
            after = self._compute(db)
        return self._moved(before, after, added)

    def undo_post(self, ref, why="Volvió a pendientes"):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            before = self._compute(db)
            added = [self._undo(db, event, why) for event in before["facts"] if event["kind"] == "earn" and event["reason"] == "linkedin_post"
                     and event["ref"] == ref and event["id"] not in before["undone"]]
            after = self._compute(db)
        return self._moved(before, after, added)

    def sync_linkedin(self, pending):
        """Mark this week as one that asks for a post when there are LinkedIn topics pending (Empleo calls it).

        Starts the week after DOBBY first sees this rule, so a week in course does not change by surprise. A week
        already met is not marked. If the topics run out before any post, the mark is undone: nothing left to post."""
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            today = monday(self._today())
            start = self._setting(db, "linkedin_from")
            if not start:
                start = (today + timedelta(days=7)).isoformat()
                self._put(db, "linkedin_from", start)
            if today.isoformat() < start:
                return False
            result = self._compute(db)
            key, current = today.isoformat(), result["weeks"][-1]
            marks = [event for event in result["facts"] if event["kind"] == "mark" and event["reason"] == "linkedin_due"
                     and event["week"] == key and event["id"] not in result["undone"]]
            if pending and not marks and current["status"] != "cumplida":
                self._add(db, "mark", "linkedin_due", 0, key, {"pending": int(pending)})
                return True
            if not pending and marks and not current["posts"]:
                for event in marks:
                    self._undo(db, event, "Ya no hay temas pendientes")
                return True
            return False

    def linkedin_start(self):
        with self.store.connection() as db:
            return self._setting(db, "linkedin_from")

    def balance(self):
        with self.store.connection() as db:
            return self._compute(db)["balance"]

    def save_reward(self, data):
        name = " ".join(str(data.get("name") or "").split())[:80]
        try:
            price = int(data.get("price"))
        except (TypeError, ValueError):
            raise GameError("El precio tiene que ser un número de monedas.")
        if not name:
            raise GameError("Ponle nombre al premio.")
        if not 1 <= price <= 1000000:
            raise GameError("El precio va de 1 a 1.000.000 monedas.")
        with self.store.connection() as db:
            stamp, identifier = self._now(), str(data.get("id") or "")
            if identifier and db.execute("SELECT 1 FROM game_rewards WHERE id=? AND deleted_at IS NULL", (identifier,)).fetchone():
                db.execute("UPDATE game_rewards SET name=?, price=?, updated_at=? WHERE id=?", (name, price, stamp, identifier))
            else:
                db.execute("INSERT INTO game_rewards(id,name,price,created_at,updated_at) VALUES(?,?,?,?,?)",
                           (str(uuid.uuid4()), name, price, stamp, stamp))
        return self.state()

    # Tareas (0.1.72) con secciones, veces y días (0.1.80)
    def _tasks(self, db):
        return sort_tasks([dict(row) for row in db.execute(
            "SELECT id,name,coins,every,section,times,extra,days FROM game_tasks WHERE deleted_at IS NULL")])

    def _sections(self, db):
        return sort_sections([dict(row) for row in db.execute("SELECT id,name,icon,position FROM game_sections WHERE deleted_at IS NULL")])

    def save_task(self, data):
        name = " ".join(str(data.get("name") or "").split())[:80]
        every = str(data.get("every") or "dia")
        coins = whole(data.get("coins"), "Las monedas de la tarea son un número entero, sin decimales.")
        times = whole(data.get("times") if data.get("times") not in (None, "") else 1, "Las veces son un número entero.")
        if not name:
            raise GameError("Ponle nombre a la tarea.")
        if every not in EVERY:
            raise GameError("Elige si la tarea es de cada día, de algunos días, de cada semana o de una vez.")
        if not 1 <= coins <= 10000:
            raise GameError("Una tarea da de 1 a 10,000 monedas.")
        if not 1 <= times <= MAX_TIMES:
            raise GameError(f"Las veces van de 1 a {MAX_TIMES}.")
        days = parse_days(data.get("days")) if every == "dias" else []
        if every == "dias" and not days:
            raise GameError("Elige qué días toca la tarea.")
        if every == "una":
            times = 1
        extra = 1 if data.get("extra") and every != "una" else 0
        section = str(data.get("section") or "")
        with self.store.connection() as db:
            if section and not db.execute("SELECT 1 FROM game_sections WHERE id=? AND deleted_at IS NULL", (section,)).fetchone():
                raise GameError("Esa sección ya no existe: elige otra.")
            stamp, identifier = self._now(), str(data.get("id") or "")
            values = (name, coins, every, section, times, extra, ",".join(map(str, days)))
            if identifier and db.execute("SELECT 1 FROM game_tasks WHERE id=? AND deleted_at IS NULL", (identifier,)).fetchone():
                db.execute("UPDATE game_tasks SET name=?, coins=?, every=?, section=?, times=?, extra=?, days=?, updated_at=? WHERE id=?",
                           (*values, stamp, identifier))
            else:
                db.execute("INSERT INTO game_tasks(id,name,coins,every,section,times,extra,days,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (str(uuid.uuid4()), *values, stamp, stamp))
        return self.state()

    def save_section(self, data):
        """Create or rename a section (Salud, Trabajo, Emocional… or one of the owner's own)."""
        name = " ".join(str(data.get("name") or "").split())[:30]
        icon = "".join(str(data.get("icon") or "").split())[:8]
        if not name:
            raise GameError("Ponle nombre a la sección.")
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            stamp, identifier, live = self._now(), str(data.get("id") or ""), self._sections(db)
            if any(item["name"].casefold() == name.casefold() and item["id"] != identifier for item in live):
                raise GameError(f"Ya tienes una sección «{name}».")
            if identifier and any(item["id"] == identifier for item in live):
                db.execute("UPDATE game_sections SET name=?, icon=?, updated_at=? WHERE id=?", (name, icon, stamp, identifier))
            else:
                if len(live) >= MAX_SECTIONS:
                    raise GameError(f"Ya tienes {MAX_SECTIONS} secciones: junta o quita alguna antes.")
                position = max([int(item["position"]) for item in live] + [-1]) + 1
                db.execute("INSERT INTO game_sections(id,name,icon,position,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                           (str(uuid.uuid4()), name, icon, position, stamp, stamp))
        return self.state()

    def delete_section(self, identifier):
        """Takes a section off; its tasks stay, in «Sin sección», with what they earned."""
        with self.store.connection() as db:
            stamp = self._now()
            db.execute("UPDATE game_sections SET deleted_at=?, updated_at=? WHERE id=? AND deleted_at IS NULL", (stamp, stamp, str(identifier)))
            db.execute("UPDATE game_tasks SET section='', updated_at=? WHERE section=? AND deleted_at IS NULL", (stamp, str(identifier)))
        return self.state()

    def delete_task(self, identifier):
        """Takes it off the list. What it already earned stays: it was done."""
        with self.store.connection() as db:
            stamp = self._now()
            db.execute("UPDATE game_tasks SET deleted_at=?, updated_at=? WHERE id=? AND deleted_at IS NULL", (stamp, stamp, str(identifier)))
        return self.state()

    def do_task(self, identifier):
        """the owner did a task: its coins each time it counts (its times per day or week, or more if it gives extra),
        only on its days if it has some, and once ever if it is of once."""
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT * FROM game_tasks WHERE id=? AND deleted_at IS NULL", (str(identifier),)).fetchone()
            if task is None:
                raise GameError("Esa tarea ya no está en tu lista.")
            before, today = self._compute(db), self._today()
            view = task_view(dict(task), before["marks"], today)
            if not view["can"]:
                raise GameError(refusal(view))
            period = period_of(task["every"], today)
            ref, number = next_ref(task["id"], period, before["done"])
            detail = {"name": task["name"], "task": task["id"], "period": period, "goal": view["times"], **({"time": number} if number > 1 else {})}
            added = [self._add(db, "earn", "task", task["coins"], ref, detail)]
            after = self._compute(db)
        return {**self._moved(before, after, added), "state": self.state()}

    def album_action(self, action, ref):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            album = self._compute(db)["album"]
            if action == "open":
                if ref not in album["opened"]:
                    if ref not in album["ready"]:
                        raise GameError("Ese sobre todavía no está disponible.")
                    self._add(db, "mark", "pack_open", 0, ref, {"edition": 2})
            elif action == "sell":
                if not ref or not any(card["sell"] == ref for card in album["cards"]):
                    raise GameError("Esa copia ya se vendió o es la última de tu álbum.")
                self._add(db, "mark", "card_sale", 0, ref)
            else:
                raise GameError("Acción de álbum desconocida.")
        return self.state()

    def delete_reward(self, identifier):
        with self.store.connection() as db:
            stamp = self._now()
            db.execute("UPDATE game_rewards SET deleted_at=?, updated_at=? WHERE id=? AND deleted_at IS NULL", (stamp, stamp, str(identifier)))
        return self.state()

    def redeem(self, data):
        """Spend coins on a reward, a streak protector or pounds. Never more than the balance."""
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rules = rules_for(self._rules(db), monday(self._today()))
            balance = self._compute(db)["balance"]
            if data.get("shield"):
                reason, price, detail, ref = "shield", rules["shield_price"], {"name": "Protector de racha"}, None
            elif data.get("reward_id"):
                reward = db.execute("SELECT * FROM game_rewards WHERE id=? AND deleted_at IS NULL", (str(data["reward_id"]),)).fetchone()
                if reward is None:
                    raise GameError("Ese premio ya no está en la tienda.")
                reason, price, detail, ref = "reward", reward["price"], {"name": reward["name"]}, reward["id"]
            else:
                try:
                    pounds = Decimal(str(data.get("pounds")).replace(",", ".").strip().lstrip("£")).quantize(Decimal("0.01"))
                    if not pounds.is_finite():
                        raise InvalidOperation
                except (InvalidOperation, ValueError):
                    raise GameError("Escribe cuántas libras quieres canjear, por ejemplo 5 o 2.50.")
                if not Decimal("0.01") <= pounds <= Decimal("10000"):
                    raise GameError("Se canjea de £0.01 a £10,000.")
                price = int((pounds * rules["coins_per_pound"]).to_integral_value(ROUND_CEILING))
                reason, detail, ref = "cash", {"pounds": f"{pounds:.2f}"}, None
            if price > balance:
                raise GameError(f"Te faltan {price - balance} monedas: tienes {balance} y cuesta {price}.")
            event = self._add(db, "spend", reason, -price, ref, detail)
        return {"event": self._public(event), **self.state()}

    def undo(self, identifier):
        """Undo a purchase, a cash-out or a task marked by mistake. Coins of vacancies follow their states instead."""
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            result = self._compute(db)
            event = next((item for item in result["facts"] if item["id"] == str(identifier)), None)
            if event is None or not (event["kind"] == "spend" or (event["kind"] == "earn" and event["reason"] == "task")):
                raise GameError("Solo se deshacen canjes, compras y tareas.")
            if event["id"] in result["undone"]:
                raise GameError("Ese canje ya estaba deshecho.")
            if event["id"] in result["used"]:
                raise GameError("Ese protector ya cuidó una semana de tu racha.")
            self._undo(db, event, "Deshecho por {{owner}}")
        return self.state()

    def save_rules(self, data):
        values = {}
        for key, (low, high) in LIMITS.items():
            if key not in data:
                continue
            try:
                value = int(data[key])
            except (TypeError, ValueError):
                raise GameError("Los valores de las reglas son números enteros.")
            if not low <= value <= high:
                raise GameError(f"«{key}» va de {low} a {high}.")
            values[key] = value
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            week = monday(self._today()).isoformat()
            versions = [item for item in self._rules(db) if item["from_week"] != week]
            merged = {**rules_for(versions, date.fromisoformat(week)), **values}
            if merged["goal_max"] < merged["goal_start"]:
                raise GameError("La meta máxima no puede ser menor que la inicial.")
            versions.append({"from_week": week, "values": merged, "updated_at": self._now()})
            self._put(db, "rules", versions)
        return self.state()

    # Dos copias del juego (PC y celular)
    def export(self):
        with self.store.connection() as db:
            events = [dict(row) for row in db.execute("SELECT * FROM game_events ORDER BY created_at, rowid")]
            return {"format": "dobby-juego-1", "device": self._device(db), "started_week": self._started(db).isoformat(),
                    "events": [event for event in events if not is_derived(event)],
                    "rewards": [dict(row) for row in db.execute("SELECT * FROM game_rewards")], "rules": self._rules(db),
                    "tasks": [dict(row) for row in db.execute("SELECT * FROM game_tasks")],
                    "sections": [dict(row) for row in db.execute("SELECT * FROM game_sections")]}

    def merge(self, payload):
        """Join another copy (the phone's). Facts are only added; rewards and rules keep the newest."""
        if not isinstance(payload, dict) or payload.get("format") != "dobby-juego-1":
            raise GameError("Ese archivo no es una copia del juego de DOBBY.")
        events = [clean_event(event) for event in payload.get("events") or []]
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            for event in events:
                if not is_derived(event):
                    db.execute("INSERT OR IGNORE INTO game_events(id,created_at,device,kind,reason,coins,ref,week,detail) "
                               "VALUES(:id,:created_at,:device,:kind,:reason,:coins,:ref,:week,:detail)", event)
            for reward in payload.get("rewards") or []:
                reward = clean_reward(reward)
                db.execute("INSERT INTO game_rewards(id,name,price,created_at,updated_at,deleted_at) VALUES(:id,:name,:price,:created_at,:updated_at,:deleted_at) "
                           "ON CONFLICT(id) DO UPDATE SET name=excluded.name, price=excluded.price, updated_at=excluded.updated_at, "
                           "deleted_at=excluded.deleted_at WHERE excluded.updated_at > game_rewards.updated_at", reward)
            for section in payload.get("sections") or []:
                section = clean_section(section)
                db.execute("INSERT INTO game_sections(id,name,icon,position,created_at,updated_at,deleted_at) "
                           "VALUES(:id,:name,:icon,:position,:created_at,:updated_at,:deleted_at) ON CONFLICT(id) DO UPDATE SET name=excluded.name, "
                           "icon=excluded.icon, position=excluded.position, updated_at=excluded.updated_at, deleted_at=excluded.deleted_at "
                           "WHERE excluded.updated_at > game_sections.updated_at", section)
            for task in payload.get("tasks") or []:
                task = clean_task(task)
                # A copy from an older DOBBY has no section, times or days: what this one knows stays.
                known = db.execute("SELECT section,times,extra,days FROM game_tasks WHERE id=?", (task["id"],)).fetchone()
                for key, default in (("section", ""), ("times", 1), ("extra", 0), ("days", "")):
                    if task[key] is None:
                        task[key] = known[key] if known else default
                db.execute("INSERT INTO game_tasks(id,name,coins,every,section,times,extra,days,created_at,updated_at,deleted_at) "
                           "VALUES(:id,:name,:coins,:every,:section,:times,:extra,:days,:created_at,:updated_at,:deleted_at) "
                           "ON CONFLICT(id) DO UPDATE SET name=excluded.name, coins=excluded.coins, every=excluded.every, section=excluded.section, "
                           "times=excluded.times, extra=excluded.extra, days=excluded.days, updated_at=excluded.updated_at, "
                           "deleted_at=excluded.deleted_at WHERE excluded.updated_at > game_tasks.updated_at", task)
            mine = {item["from_week"]: item for item in self._rules(db)}
            for item in payload.get("rules") or []:
                item = clean_rules(item)
                if item["from_week"] not in mine or item.get("updated_at", "") > mine[item["from_week"]].get("updated_at", ""):
                    mine[item["from_week"]] = item
            self._put(db, "rules", sorted(mine.values(), key=lambda item: item["from_week"]))
            started = self._started(db)
            if payload.get("started_week") and date.fromisoformat(str(payload["started_week"])[:10]) < started:
                self._put(db, "started_week", str(payload["started_week"])[:10])
        return self.state()

    # Lo que se ve
    def _public(self, event):
        return public_event(event)

    def state(self):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._device(db)
            result = self._compute(db)
            rules = rules_for(self._rules(db), monday(self._today()))
            rewards = [dict(row) for row in db.execute("SELECT id,name,price FROM game_rewards WHERE deleted_at IS NULL ORDER BY price, name")]
            tasks, sections = self._tasks(db), self._sections(db)
        return present(result, rules, rewards, self._today(), self._public, tasks, sections)


def public_event(event):
    detail = event["detail"] if isinstance(event["detail"], dict) else json.loads(event["detail"] or "{}")
    label = "Venta de carta repetida" if event["reason"] == "card_sale" else LABELS.get(event["reason"], event["reason"])
    if event["reason"] in ("cv_sent", "prepared", "follow_up", "linkedin_post") and detail.get("title"):
        label += " · " + str(detail["title"]) + (" · " + str(detail["employer"]) if detail.get("employer") else "")
    elif event["reason"] in BONUSES and detail.get("label"):
        label = LABELS[event["reason"]] + " · " + detail["label"]
    elif event["reason"] in ("reward", "task"):
        label += " · " + str(detail.get("name") or "")
        if event["reason"] == "task" and str(detail.get("time") or "").isdigit() and int(detail["time"]) > 1:
            label += f" · {int(detail['time'])}.ª vez"
    elif event["reason"] == "cash":
        label += " · £" + str(detail.get("pounds") or "")
    elif event["reason"] == "shield_used":
        label += " · semana del " + day_text(event["ref"])
    if event["kind"] == "undo":
        label = "Deshecho · " + label
    return {"id": event["id"], "at": event["created_at"], "kind": event["kind"], "reason": event["reason"],
            "coins": event["coins"], "label": label, "undone": bool(event.get("undone"))}


def present(result, rules, rewards, today, public=None, tasks=None, sections=None):
    """The JSON the page draws (static/movil/juego.js builds the same one on the phone)."""
    public = public or public_event
    weeks, undone, counted = result["weeks"], result["undone"], result["counted"]
    current = weeks[-1]
    previous = weeks[-2] if len(weeks) > 1 else None
    alive = current["status"] == "cumplida" or (previous is not None and previous["status"] in ("cumplida", "protegida"))
    streak = current["streak"] if current["status"] == "cumplida" else (previous["streak"] if previous else 0)
    # The goal rises for the week whose starting streak reaches the next multiple of the step.
    step, entering = rules["goal_step_weeks"], previous["streak"] if previous else 0
    rises_in = None if current["goal"] >= rules["goal_max"] else step - entering % step
    spends = [event for event in result["facts"] if event["kind"] == "spend" and event["id"] not in undone]
    cash = sum(Decimal(event["detail"].get("pounds") or "0") for event in spends if event["reason"] == "cash")
    shown = []
    for event in result["facts"]:
        if event["kind"] == "earn" and (event["id"] in counted or event["id"] in undone):
            shown.append((event["created_at"], 0, {**event, "undone": event["id"] in undone}))
        elif event["kind"] == "spend":
            shown.append((event["created_at"], 0, {**event, "undone": event["id"] in undone}))
        elif event["kind"] == "undo" and event["reason"] in SHOWN_UNDO:
            shown.append((event["created_at"], 0, event))
    shown += [(item["created_at"], 1, item) for item in result["derived"]]
    shown = [item for _, _, item in sorted(shown, key=lambda entry: (entry[0], entry[1]))]
    earned = sum(event["coins"] for event in result["facts"] if event["id"] in counted) + sum(item["coins"] for item in result["derived"])
    live = {item["id"] for item in sections or []}
    views = [task_view(task, result["marks"], today, live) for task in sort_tasks(tasks or [])]
    return {
        "album": result["album"], "balance": result["balance"], "pounds": f"{Decimal(result['balance']) / Decimal(rules['coins_per_pound']):.2f}", "cash_total": f"{cash:.2f}",
        "earned": earned, "cvs": sum(1 for event in result["facts"] if event["id"] in counted and event["reason"] == "cv_sent"),
        "streak": {"current": streak if alive else 0, "best": result["best"], "alive": alive,
                   "at_risk": current["status"] == "en_curso" and today.weekday() >= 4},
        "week": {**{key: current[key] for key in ("start", "status", "count", "goal", "needs_post", "posts")}, "end": (monday(today) + timedelta(days=6)).isoformat(),
                 "days_left": 6 - today.weekday(), "met": current["status"] == "cumplida", "goal_rises_in": rises_in,
                 "next_goal": None if rises_in is None else current["goal"] + 1},
        "weeks": [{key: item[key] for key in ("start", "status", "count", "goal", "streak")} for item in weeks[-12:]],
        "shields": sum(1 for event in spends if event["reason"] == "shield" and event["id"] not in result["used"]),
        "rewards": rewards, "rules": rules,
        "history": [public(event) for event in reversed(shown)][:HISTORY],
        "days": day_streak(result["days"], today),
        "tasks": views,
        "sections": section_views(sections, views),
    }


def _stamp(value):
    text = str(value or "")
    moment = datetime.fromisoformat(text)
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds") if moment.tzinfo else text


def clean_event(event):
    """A fact from another device, checked before it goes into the base."""
    if not isinstance(event, dict):
        raise GameError("La copia tiene un movimiento que no se entiende.")
    try:
        kind, reason, coins = str(event["kind"]), str(event["reason"]), int(event["coins"])
        created = _stamp(event["created_at"])
        detail = event.get("detail") or {}
        detail = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)
        meta = json.loads(detail)
        if not isinstance(meta, dict) or len(detail) > 2000:
            raise ValueError("Detalle de movimiento inválido.")
        day = date.fromisoformat(meta["local_day"] if "local_day" in meta else london_day(created))
        if abs((day - datetime.fromisoformat(created).date()).days) > 1:
            raise ValueError("Fecha local fuera de rango.")
    except (KeyError, TypeError, ValueError):
        raise GameError("La copia tiene un movimiento incompleto.")
    if kind not in (*FACT_KINDS, "shield_used") or (reason not in REASONS and reason not in BONUSES and reason != "shield_used"):
        raise GameError("La copia tiene un movimiento de un tipo desconocido.")
    if reason in ("pack_open", "card_sale") and (kind != "mark" or coins != 0):
        raise GameError("El movimiento del álbum no es válido.")
    if abs(coins) > 10_000_000 or not str(event.get("id") or "").strip():
        raise GameError("La copia tiene un movimiento con datos imposibles.")
    return {"id": str(event["id"])[:80], "created_at": created, "device": str(event.get("device") or "otro")[:40], "kind": kind,
            "reason": reason, "coins": coins, "ref": None if event.get("ref") is None else str(event["ref"])[:120],
            "week": monday(day).isoformat(), "detail": detail}


def clean_reward(reward):
    try:
        return {"id": str(reward["id"])[:80], "name": " ".join(str(reward["name"]).split())[:80], "price": max(1, min(1000000, int(reward["price"]))),
                "created_at": _stamp(reward.get("created_at") or reward["updated_at"]), "updated_at": _stamp(reward["updated_at"]),
                "deleted_at": _stamp(reward["deleted_at"]) if reward.get("deleted_at") else None}
    except (KeyError, TypeError, ValueError):
        raise GameError("La copia tiene un premio incompleto.")


def clean_task(task):
    """A task from another copy. Section, times, extra and days are None when that copy did not have them (before 0.1.80)."""
    try:
        every = str(task["every"])
        if every not in EVERY:
            raise ValueError(every)
        return {"id": str(task["id"])[:80], "name": " ".join(str(task["name"]).split())[:80], "coins": max(1, min(10000, int(task["coins"]))),
                "every": every, "created_at": _stamp(task.get("created_at") or task["updated_at"]), "updated_at": _stamp(task["updated_at"]),
                "deleted_at": _stamp(task["deleted_at"]) if task.get("deleted_at") else None,
                "section": None if task.get("section") is None else str(task["section"])[:80],
                "times": None if task.get("times") is None else max(1, min(MAX_TIMES, int(task["times"]))),
                "extra": None if task.get("extra") is None else (1 if task["extra"] else 0),
                "days": None if task.get("days") is None else ",".join(map(str, parse_days(task["days"])))}
    except (KeyError, TypeError, ValueError):
        raise GameError("La copia tiene una tarea incompleta.")


def clean_section(section):
    try:
        name = " ".join(str(section["name"]).split())[:30]
        if not name or not str(section["id"]).strip():
            raise ValueError(name)
        return {"id": str(section["id"])[:80], "name": name, "icon": "".join(str(section.get("icon") or "").split())[:8],
                "position": max(0, min(1000, int(section.get("position") or 0))),
                "created_at": _stamp(section.get("created_at") or section["updated_at"]), "updated_at": _stamp(section["updated_at"]),
                "deleted_at": _stamp(section["deleted_at"]) if section.get("deleted_at") else None}
    except (KeyError, TypeError, ValueError):
        raise GameError("La copia tiene una sección incompleta.")


def whole(value, message):
    """A whole number from the page: 3 or «3», never 3.3 (that would be cut to 3 without saying)."""
    if isinstance(value, bool):
        raise GameError(message)
    if isinstance(value, float):
        if not value.is_integer():
            raise GameError(message)
        return int(value)
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        raise GameError(message)


def clean_rules(item):
    try:
        week = date.fromisoformat(str(item["from_week"])[:10])
        values = {key: int(value) for key, value in dict(item["values"]).items() if key in LIMITS and LIMITS[key][0] <= int(value) <= LIMITS[key][1]}
        return {"from_week": monday(week).isoformat(), "values": values, "updated_at": _stamp(item.get("updated_at") or "1970-01-01T00:00:00+00:00")}
    except (KeyError, TypeError, ValueError):
        raise GameError("La copia tiene reglas que no se entienden.")
