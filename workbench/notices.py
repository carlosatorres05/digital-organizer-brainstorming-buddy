"""Avisos de DOBBY (0.1.71): lo que conviene atender, ordenado por urgencia, al abrir DOBBY.

- Se calculan al momento con lo que DOBBY ya sabe (Empleo, el juego, LinkedIn, el celular), sin IA ni internet.
- Tres niveles: urgente (hoy o mañana), importante (esta semana) e info. Dentro de cada nivel, lo que vence antes.
- Cada aviso tiene un id que cambia cuando cambia lo importante (sube de nivel, otra vacante, otra semana): así,
  si lo ocultas en la página, vuelve solo cuando hay algo nuevo que decir.
- Para Muse y WhatsApp: si el celular está activado (Ajustes → Celular), DOBBY deja «Avisos de DOBBY.txt» en la carpeta
  DOBBY-celular de tu Google Drive. Muse lo lee con su conector de Google Drive y, con una tarea diaria que creas tú en
  Muse, te manda por WhatsApp lo urgente y lo nuevo. DOBBY no se conecta a Muse ni a WhatsApp: solo deja el archivo.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import traceback

from workbench import job_deadline

LEVELS = {"urgente": 0, "importante": 1, "info": 2}
SCHEMA = "CREATE TABLE IF NOT EXISTS notice_state (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);"
SOON_DAYS = 7          # A vacancy you care about that closes within a week.
FOLLOW_UP_DAYS = 10    # A CV sent this long ago without a follow-up.
FOLLOW_UP_UNTIL = 45   # After this, a follow-up no longer makes sense.
STALE_SEARCH_DAYS = 8  # The Monday search did not work for more than a week.
EMPTY_DAYS = 30        # No LinkedIn topics pending for a month.
LINKEDIN_WARN_DAYS = 7
NEW_HOURS = 24         # A notice is «NUEVO» for Muse during its first day.
SEEN_KEPT = timedelta(days=14)
MUSE_FILE = "Avisos de DOBBY.txt"
MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
MUSE_PROMPT = (
    "Todos los días a las 9:00 (hora local), abre en mi Google Drive el archivo «Avisos de DOBBY» "
    "(está en la carpeta DOBBY-celular). Mándame por WhatsApp, en un mensaje corto, los avisos marcados URGENTE "
    "y los marcados NUEVO, del más urgente al menos, con lo que dice cada uno. Si no hay ninguno de esos, no me escribas. "
    "Si la línea «Actualizado» tiene más de 2 días, avísame que DOBBY no ha actualizado (mi PC estuvo apagada)."
)


def day_text(day, today=None):
    if today is not None:
        gap = (day - today).days
        if gap == 0:
            return "hoy"
        if gap == 1:
            return "mañana"
    return f"{WEEKDAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]}"


def days_text(count):
    return "hoy" if count == 0 else "mañana" if count == 1 else f"en {count} días"


def plural(count, one, many):
    return f"{count} {one if count == 1 else many}"


def short_id(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def stars_of(vacancy):
    """The stars the card shows: the AI's if it rated the vacancy, else DOBBY's local estimate."""
    for source in (vacancy.get("insight"), vacancy.get("stars")):
        if isinstance(source, dict) and source.get("stars"):
            return int(source["stars"])
    return 0


def lacking(week):
    """«1 CV y 1 post de LinkedIn»: what the week still needs (the same words the page uses)."""
    cvs = max(0, week["goal"] - week["count"])
    post = bool(week.get("needs_post")) and not week.get("posts")
    parts = [("1 CV" if cvs == 1 else f"{cvs} CVs") if cvs else "", "1 post de LinkedIn" if post else ""]
    words = " y ".join(part for part in parts if part)
    return ("Te faltan " if cvs + post > 1 else "Te falta ") + words, cvs, post


def notice(kind, level, icon, title, text, label, place, key, rank=0):
    return {"id": f"{kind}:{key}", "kind": kind, "level": level, "icon": icon, "title": title, "text": text,
            "action": {"label": label, "place": place}, "rank": rank}


class Notices:
    def __init__(self, store, jobs, mobile=None, clock=None):
        from workbench.region import of
        self.region = of(store)
        self.store, self.jobs, self.mobile = store, jobs, mobile
        self.clock = clock or getattr(jobs, "clock", None) or (lambda: datetime.now(timezone.utc))
        with store.connection() as db:
            db.execute(SCHEMA)

    # Ajustes guardados
    def _get(self, key, default=None):
        with self.store.connection() as db:
            row = db.execute("SELECT value FROM notice_state WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def _set(self, key, value):
        stamp = self.clock().astimezone(timezone.utc).isoformat(timespec="seconds")
        with self.store.connection() as db:
            if value is None:
                db.execute("DELETE FROM notice_state WHERE key=?", (key,))
            else:
                db.execute("INSERT INTO notice_state(key,value,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET "
                           "value=excluded.value, updated_at=excluded.updated_at", (key, json.dumps(value, ensure_ascii=False), stamp))

    def _today(self):
        return self.region.local(self.clock()).date()

    # Lo que se ve
    def state(self):
        """{"items": [...], "counts": {...}, "at": ...}. A failing part never hides the others."""
        items = []
        try:
            jobs = self.jobs.state()
        except Exception:
            traceback.print_exc()
            jobs = None
        today = self._today()
        if jobs is not None:
            for part in (self._posts, self._streak, self._linkedin_rule, self._closing, self._search, self._new, self._follow_up,
                         self._pending_topics, self._linkedin, self._reward):
                try:
                    items += part(jobs, today)
                except Exception:
                    traceback.print_exc()
        for part in (self._phone, self._exports):
            try:
                items += part(today)
            except Exception:
                traceback.print_exc()
        items.sort(key=lambda item: (LEVELS[item["level"]], item["rank"], item["id"]))
        seen = self._remember(items)
        for item in items:
            item["since"] = seen.get(item["id"])
        counts = {level: sum(1 for item in items if item["level"] == level) for level in LEVELS}
        return {"items": items, "counts": counts, "at": self.clock().astimezone(timezone.utc).isoformat(timespec="seconds")}

    def _remember(self, items):
        """When each notice was first seen (for «NUEVO» in Muse's file). Old ones are forgotten after two weeks."""
        now = self.clock().astimezone(timezone.utc)
        stamp = now.isoformat(timespec="seconds")
        seen = self._get("seen", {})
        current = {item["id"] for item in items}
        changed = False
        for identifier in current - set(seen):
            seen[identifier] = {"first": stamp, "last": stamp}
            changed = True
        for identifier in current & set(seen):
            if seen[identifier].get("last", "")[:13] != stamp[:13]:  # Kept fresh once an hour, not on every call.
                seen[identifier]["last"] = stamp
                changed = True
        for identifier in list(seen):
            if identifier not in current and now - datetime.fromisoformat(seen[identifier]["last"]) > SEEN_KEPT:
                del seen[identifier]
                changed = True
        if changed:
            self._set("seen", seen)
        return {key: value["first"] for key, value in seen.items()}

    # Cada aviso
    def _posts(self, jobs, today):
        missed = [draft for draft in jobs.get("drafts") or [] if not draft.get("published_at") and not draft.get("deleted_at")
                  and (draft.get("schedule") or {}).get("status") in ("missed", "needs_review")]
        if not missed:
            return []
        title = "Un post programado no salió" if len(missed) == 1 else f"{len(missed)} posts programados no salieron"
        names = "; ".join(f"«{draft.get('title')}»" for draft in missed[:3])
        return [notice("post", "urgente", "📣", title, f"{names}. Revísalo y publícalo o cámbiale la fecha.",
                       "Revisar", "post-alerts", short_id(sorted(draft["schedule"]["id"] for draft in missed)))]

    def _streak(self, jobs, today):
        game = jobs.get("game")
        if not game:
            return []
        week, streak = game["week"], game["streak"]
        if week.get("met"):
            return []
        words, cvs, post = lacking(week)
        left = week["days_left"]
        if left <= 1 or (streak.get("at_risk") and streak.get("current")):
            level = "urgente"
        elif streak.get("at_risk") or left <= 3:
            level = "importante"
        else:
            level = "info"
        current = streak.get("current") or 0
        if current and level != "info":
            title = f"Tu racha de {plural(current, 'semana', 'semanas')} está en riesgo"
        elif current:
            title = f"Racha de {plural(current, 'semana', 'semanas')}: esta semana va {week['count']} de {week['goal']}"
        else:
            title = "Empieza tu racha esta semana"
        ends = "termina hoy" if left == 0 else "queda 1 día" if left == 1 else f"quedan {left} días"
        text = f"{words} · {ends}."
        if post and not cvs:
            label, place = "Ir a LinkedIn", "jobs-linkedin"
        else:
            label, place = "Ver vacantes", "jobs"
        return [notice("racha", level, "🔥", title, text, label, place,
                       f"{week['start']}:{level}:{'cv' if cvs else ''}{'post' if post else ''}", rank=left)]

    def _linkedin_rule(self, jobs, today):
        """Before the post rule starts (the Monday after DOBBY first saw it), say once that it is coming."""
        start = self.jobs.game.linkedin_start() if hasattr(self.jobs, "game") else None
        pending = len((jobs.get("profile") or {}).get("projects") or [])
        if not start or not pending or today.isoformat() >= start:
            return []
        when = date.fromisoformat(start)
        return [notice("regla-linkedin", "info", "💼", "Nueva regla de racha: 1 post de LinkedIn",
                       f"Desde el {day_text(when)}, las semanas en que tengas temas pendientes para LinkedIn ({pending}) "
                       "piden también 1 post para cumplirse. Publicarlo desde DOBBY o pulsar «Ya lo publiqué» cuenta.",
                       "Ver pendientes", "jobs-linkedin", start, rank=50)]

    def _closing(self, jobs, today):
        soon = []
        for item in jobs.get("vacancies") or []:
            state = item.get("state")
            if state not in ("nueva", "interesa", "preparada"):
                continue
            stars = stars_of(item)
            if state == "nueva" and stars < 4:
                continue
            deadline, _ = job_deadline.effective(item)
            if not deadline:
                continue
            left = (deadline - today).days
            if 0 <= left <= SOON_DAYS:
                soon.append((left, item, stars))
        if not soon:
            return []
        soon.sort(key=lambda entry: (entry[0], -entry[2], entry[1].get("title") or ""))
        first = soon[0][0]
        level = "urgente" if first <= 2 else "importante"

        def line(entry):
            left, item, stars = entry
            why = "preparada" if item["state"] == "preparada" else "te interesa" if item["state"] == "interesa" else f"{stars}★"
            return f"«{item.get('title')}»" + (f" ({item['employer']})" if item.get("employer") else "") + f" · {why} · cierra {days_text(left)}"

        if len(soon) == 1:
            _, item, stars = soon[0]
            title = f"«{item.get('title')}» cierra {days_text(first)}"
            why = "La tienes preparada" if item["state"] == "preparada" else "Te interesa" if item["state"] == "interesa" else f"Tiene {stars} estrellas"
            text = (f"{item['employer']} · " if item.get("employer") else "") + why + ". Manda tu CV antes de que cierre."
        else:
            marked = all(entry[1]["state"] in ("interesa", "preparada") for entry in soon)
            title = f"{len(soon)} vacantes {'que te interesan' if marked else 'importantes'} cierran pronto"
            text = "; ".join(line(entry) for entry in soon[:3]) + (f"; y {len(soon) - 3} más." if len(soon) > 3 else ".")
        return [notice("vence", level, "⏳", title, text, "Ver vacantes", "jobs",
                       short_id([[entry[1]["id"], entry[0] <= 2] for entry in soon]), rank=first)]

    def _search(self, jobs, today):
        if jobs.get("running"):
            return []
        runs = [run for run in jobs.get("runs") or [] if run.get("status") == "done"]
        last = runs[0] if runs else None
        moment = datetime.fromisoformat(last["started_at"]) if last else None
        age = (self.clock() - moment).days if moment else None
        open_ones = [item for item in jobs.get("vacancies") or [] if item.get("state") in ("nueva", "interesa", "preparada")]
        week = (jobs.get("game") or {}).get("week") or {}
        if last is None:
            return [notice("buscar", "importante", "🔎", "Ya toca buscar empleos", "Todavía no hay ninguna búsqueda terminada. "
                           "Pulsa Buscar ahora en Empleo.", "Ir a Empleo", "jobs", "nunca", rank=10)]
        if age is not None and age >= STALE_SEARCH_DAYS:
            return [notice("buscar", "importante", "🔎", "Ya toca buscar empleos nuevos",
                           f"La última búsqueda que funcionó fue hace {age} días. La del lunes no salió: búscalas tú en Empleo.",
                           "Ir a Empleo", "jobs", last["id"], rank=10)]
        if not open_ones and week and not week.get("met") and week.get("count", 0) < week.get("goal", 1):
            return [notice("buscar", "importante", "🔎", "Ya toca buscar empleos nuevos",
                           "No te quedan vacantes abiertas para mandar el CV de esta semana.", "Ir a Empleo", "jobs",
                           f"vacio:{week.get('start')}", rank=11)]
        return []

    def _new(self, jobs, today):
        runs = [run for run in jobs.get("runs") or [] if run.get("status") == "done"]
        if not runs:
            return []
        last = runs[0]
        fresh = [item for item in jobs.get("vacancies") or [] if item.get("state") == "nueva" and item.get("first_run") == last["id"]]
        if not fresh:
            return []
        good = sum(1 for item in fresh if stars_of(item) >= 4)
        moment = datetime.fromisoformat(last["started_at"])
        when = day_text(self.region.local(moment).date(), today)
        text = f"De la búsqueda del {when}." if when not in ("hoy", "mañana") else "De la búsqueda de hoy."
        if good:
            text += f" {good} {'tiene' if good == 1 else 'tienen'} 4 o 5 estrellas."
        return [notice("nuevas", "importante" if good else "info", "✨",
                       f"{plural(len(fresh), 'vacante nueva', 'vacantes nuevas')} por revisar", text, "Revisar", "jobs", last["id"], rank=20)]

    def _follow_up(self, jobs, today):
        waiting = []
        for item in jobs.get("vacancies") or []:
            if item.get("state") != "enviada":
                continue
            sent = [event for event in item.get("history") or [] if event.get("state") == "enviada" and event.get("at")]
            if not sent:
                continue
            age = (today - self.region.local(datetime.fromisoformat(sent[-1]["at"])).date()).days
            if FOLLOW_UP_DAYS <= age <= FOLLOW_UP_UNTIL:
                waiting.append((age, item))
        if not waiting:
            return []
        waiting.sort(key=lambda entry: -entry[0])
        names = "; ".join(f"«{item.get('title')}»" + (f" ({item['employer']})" if item.get("employer") else "") + f" hace {age} días"
                          for age, item in waiting[:3])
        title = "Haz seguimiento a 1 candidatura" if len(waiting) == 1 else f"Haz seguimiento a {len(waiting)} candidaturas"
        return [notice("seguimiento", "info", "📬", title, f"Enviaste: {names}. Un correo corto puede ayudar (y da monedas).",
                       "Ver vacantes", "jobs", short_id(sorted(item["id"] for _, item in waiting)), rank=30)]

    def _pending_topics(self, jobs, today):
        profile = jobs.get("profile") or {}
        if not profile.get("available"):
            return []
        if profile.get("projects"):
            if self._get("empty_since") is not None:
                self._set("empty_since", None)
            return []
        since = self._get("empty_since")
        if since is None:
            with self.store.connection() as db:
                row = db.execute("SELECT MAX(archived_at) last FROM job_posted_projects").fetchone()
            since = (row["last"] if row and row["last"] else None) or self.clock().astimezone(timezone.utc).isoformat(timespec="seconds")
            self._set("empty_since", since)
        days = (self.clock() - datetime.fromisoformat(since)).days
        if days < EMPTY_DAYS:
            return []
        return [notice("pendientes", "importante", "📝", "Actualiza tus pendientes de LinkedIn",
                       f"Hace {days} días que no tienes temas pendientes para posts. Añade lo nuevo que hiciste "
                       "(Empleo → LinkedIn → Añadir proyecto).", "Ir a pendientes", "jobs-linkedin", since[:10], rank=40)]

    def _linkedin(self, jobs, today):
        linkedin = jobs.get("linkedin") or {}
        if not linkedin.get("connected") or not linkedin.get("expires"):
            return []
        try:
            expires = datetime.fromisoformat(linkedin["expires"])
        except ValueError:
            return []
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        left = (expires - self.clock()).days
        if left > LINKEDIN_WARN_DAYS:
            return []
        scheduled = any((draft.get("schedule") or {}).get("status") == "scheduled" for draft in jobs.get("drafts") or [])
        if left < 0 or expires <= self.clock():
            return [notice("linkedin", "urgente" if scheduled else "importante", "🔑", "El permiso de LinkedIn venció",
                           "Vuelve a conectar LinkedIn en Empleo para publicar" + (" tus posts programados." if scheduled else "."),
                           "Ir a LinkedIn", "jobs-linkedin", "vencido:" + linkedin["expires"][:10], rank=0)]
        return [notice("linkedin", "importante", "🔑", f"El permiso de LinkedIn vence {days_text(left)}",
                       "Vuelve a conectar LinkedIn en Empleo antes de que venza (el inicio de sesión lo haces tú).",
                       "Ir a LinkedIn", "jobs-linkedin", "vence:" + linkedin["expires"][:10], rank=left)]

    def _reward(self, jobs, today):
        game = jobs.get("game")
        if not game:
            return []
        affordable = [reward for reward in game.get("rewards") or [] if reward["price"] <= game["balance"]]
        if not affordable:
            return []
        best = max(affordable, key=lambda reward: reward["price"])
        return [notice("premio", "info", "🎁", f"Ya te alcanza para «{best['name']}»",
                       f"Tienes {game['balance']:,} monedas y cuesta {best['price']:,}.", "Abrir tienda", "game",
                       best["id"], rank=60)]

    def _phone(self, today):
        mobile = self.mobile
        if mobile is None or mobile.folder() is None or not mobile.last_error:
            return []
        return [notice("celular", "info", "📱", "El celular no se está sincronizando", f"{mobile.last_error}",
                       "Ver Celular", "settings", short_id(mobile.last_error), rank=70)]

    def _exports(self, today):
        imports = getattr(self.jobs, "imports", None)
        reminder = imports.reminder() if imports is not None else None
        if not reminder:
            return []
        names = " y ".join(item["name"] for item in reminder["providers"])
        return [notice("exportar", "info", "📦", f"Toca exportar tus chats de {names}",
                       "Pide la exportación; DOBBY encuentra el ZIP solo en Descargas.", "Ver cómo", "imports",
                       f"{today.year}-{today.month:02d}", rank=80)]

    # Las apps de la Mesa (0.1.72)
    def apps(self):
        """One short line per app for its tile: what matters there now. Missing data only leaves a line out."""
        lines = {}
        try:
            jobs = self.jobs.state()
        except Exception:
            traceback.print_exc()
            return {"lines": lines}
        today = self._today()
        game = jobs.get("game")
        if game:
            week, streak, days = game["week"], game["streak"], game.get("days") or {}
            lines["racha"] = f"🔥 {plural(streak['current'], 'semana', 'semanas')} · 🪙 {game['balance']:,}"
            tasks = game.get("tasks") or []
            daily = [task for task in tasks if task.get("today", task["every"] == "dia")]  # 0.1.80: today's, days of the week too.
            if daily:
                lines["tareas"] = f"{sum(task['done'] for task in daily)} de {len(daily)} de hoy · ⚡ {plural(days.get('current', 0), 'día', 'días')}"
            elif tasks:
                lines["tareas"] = f"{sum(task['done'] for task in tasks)} de {len(tasks)} hechas · ⚡ {plural(days.get('current', 0), 'día', 'días')}"
            else:
                lines["tareas"] = "Crea tus tareas y gana monedas"
            empleo = "Esta semana " + ("✓ cumplida" if week.get("met") else f"{week['count']} de {week['goal']} CV" + ("s" if week["goal"] != 1 else ""))
        else:
            empleo = "Vacantes, LinkedIn y tu CV"
        try:
            soon = self._closing(jobs, today)
        except Exception:
            soon = []
        fresh = sum(1 for item in jobs.get("vacancies") or [] if item.get("state") == "nueva")
        if soon:
            title = soon[0]["title"]
            empleo += " · ⏳ " + (title if len(title) <= 40 else "vacantes que te interesan cierran pronto")
        elif fresh:
            empleo += f" · {plural(fresh, 'nueva', 'nuevas')}"
        lines["empleo"] = empleo
        return {"lines": lines}

    # El archivo para Muse
    def muse_text(self, state=None):
        """The text of «Avisos de DOBBY.txt»: notices in order and a short summary, plain enough for any AI to read."""
        state = state or self.state()
        now = self.region.local(self.clock())
        lines = ["AVISOS DE DOBBY",
                 f"Actualizado: {WEEKDAYS[now.weekday()]} {now.day} {MONTHS[now.month - 1]} {now.year}, {now:%H:%M} ({self.region.zone})",
                 "Lo escribe DOBBY en la PC de {{owner}}. NUEVO = apareció en las últimas 24 horas.", ""]
        if not state["items"]:
            lines.append("No hay avisos.")
        for number, item in enumerate(state["items"], 1):
            new = item.get("since") and self.clock() - datetime.fromisoformat(item["since"]) < timedelta(hours=NEW_HOURS)
            tags = f"[{item['level'].upper()}]" + (" [NUEVO]" if new else "")
            lines += [f"{number}. {tags} {item['title']}", f"   {item['text']}", ""]
        lines += ["RESUMEN"] + self._summary()
        return "\n".join(lines).rstrip() + "\n"

    def _summary(self):
        try:
            jobs = self.jobs.state()
        except Exception:
            return ["- (no se pudo leer Empleo)"]
        result = []
        game = jobs.get("game")
        if game:
            week, streak = game["week"], game["streak"]
            post = (" · post de LinkedIn: " + ("hecho" if week.get("posts") else "falta")) if week.get("needs_post") else ""
            result.append(f"- Racha: {plural(streak['current'], 'semana', 'semanas')} (mejor: {streak['best']}). "
                          f"Esta semana: {week['count']} de {week['goal']} CV{'s' if week['goal'] != 1 else ''}{post}.")
            value = float(game["pounds"])
            prefs = self.region.prefs
            money = f"MX${value * prefs['rate']:.2f}" if prefs["currency"] == "MXN" else f"£{value:.2f}"
            result.append(f"- Monedas: {game['balance']:,} (≈ {money}).")
        states = {}
        for item in jobs.get("vacancies") or []:
            states[item.get("state")] = states.get(item.get("state"), 0) + 1
        result.append(f"- Vacantes abiertas: {states.get('nueva', 0) + states.get('interesa', 0) + states.get('preparada', 0)} "
                      f"({states.get('interesa', 0)} {'me interesa' if states.get('interesa', 0) == 1 else 'me interesan'}, "
                      f"{plural(states.get('preparada', 0), 'preparada', 'preparadas')}); enviadas: {states.get('enviada', 0) + states.get('seguimiento', 0)}.")
        projects = (jobs.get("profile") or {}).get("projects")
        if projects is not None:
            result.append(f"- Temas pendientes para LinkedIn: {len(projects)}.")
        if jobs.get("next_run"):
            moment = self.region.local(datetime.fromisoformat(jobs["next_run"]))
            result.append(f"- Próxima búsqueda automática: {WEEKDAYS[moment.weekday()]} {moment.day} {MONTHS[moment.month - 1]}, {moment:%H:%M}.")
        return result
