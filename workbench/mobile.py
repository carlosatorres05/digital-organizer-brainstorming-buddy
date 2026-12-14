"""DOBBY en el celular (0.1.63), por una carpeta de Google Drive. Funciona con la PC apagada.

- La PC escribe en la carpeta «DOBBY-celular», dentro de Google Drive para ordenadores (por omisión, junto al
  respaldo: G:\\Mi unidad\\Proyectos\\DOBBY-celular):
    app/index.html   la app del celular, hecha con static/movil/ y la versión de DOBBY. Se reescribe cuando cambia,
                     así el celular siempre abre la misma versión que la PC.
    datos/pc.json    lo que la PC sabe: vacantes, el juego, el estilo y qué cambios del celular ya aplicó.
- El celular abre una app web de Google Apps Script (static/movil/Code.gs; guía en docs/celular.md) que corre en
  Google con tu cuenta: muestra la app que dejó la PC y guarda lo que haces en datos/celular.json.
- La PC lee datos/celular.json cada minuto y aplica lo nuevo: los hechos del juego, los estados de las vacantes, los
  CV registrados en el celular, los premios, las reglas y el estilo. Todo tiene id: nada se aplica dos veces.
- Solo la PC escribe pc.json y solo el celular escribe celular.json, así nunca se pisan.
- Recados (0.1.64): lo que en el chat del celular es pesado (o eliges «Mi PC») llega como recado. La PC lo contesta con
  el chat normal de DOBBY y tus planes, en modo Normal (sin tocar archivos), en «Sin proyecto», una conversación por
  tema del celular, y deja la respuesta en pc.json. datos/pc-vivo.json dice cada dos minutos que la PC está prendida.
  Lo sencillo lo contesta Gemini gratis en el celular, sin pasar por aquí.
- Chats en los dos lados (0.1.65): lo que Gemini contestó en el celular se guarda aquí como turnos de la conversación de
  ese tema (título con 📱), sin IA ni tokens, así lo ves en Chats y la IA de la PC lo lee si sigues ese tema. Y la PC
  deja en pc.json sus chats recientes (de todos los proyectos), para verlos y seguirlos desde el celular; seguir uno
  manda un recado a esa misma conversación. Se apaga en Ajustes → Celular. Un recado puede pedir buscar en internet (🌐).
- Avisos para Muse (0.1.71): «Avisos de DOBBY.txt», en la carpeta, con los avisos de DOBBY (notices.py) por urgencia.
  Muse (de Meta) lo lee con su conector de Google Drive y te los manda por WhatsApp con una tarea diaria que creas en Muse.
La PC no se conecta a internet para esto: Google Drive para ordenadores sube y baja los archivos.
Lo que va a Drive: vacantes (anuncios públicos), estados con tus notas de envío, el juego, el estilo, los mensajes del
chat del celular y, si no lo apagas, tus chats recientes de la PC. Nada de claves ni memorias.
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
import traceback
import uuid

from workbench.backup import find_drive
from workbench.chat import ChatError
from workbench import identity, region
from workbench.jobs import JobError

ROOT = Path(__file__).resolve().parent.parent
NAME = "DOBBY-celular"
PHONE_FORMAT, PC_FORMAT = "dobby-celular-1", "dobby-pc-1"
SCHEMA = "CREATE TABLE IF NOT EXISTS sync_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);"
SHOWN = ("nueva", "interesa", "preparada", "enviada", "seguimiento")
VACANCY_FIELDS = ("id", "title", "employer", "location", "mode", "hours", "contract", "salary", "posted", "closing", "closing_from_ad",
                  "url", "state", "stars", "score", "notes", "sources", "link_status")
RESTART_AFTER = timedelta(hours=2)  # 0.1.98: a saved new version restarts DOBBY by itself after 2 h, when nothing is running.
JOB_KINDS = ("rate", "cv", "cv_add")  # 0.1.92: what the phone asks the PC to do in Empleo (it needs the PC's AIs).
# 0.1.104: LinkedIn from the phone. A new post (AI), saving a text, publishing, scheduling and cancelling, always done by the PC.
LINKEDIN_KINDS = ("li_post", "li_save", "li_publish", "li_schedule", "li_cancel")
LINKEDIN_FRESH = timedelta(days=2)  # A «Publicar» or «Programar» older than this is not done: the owner confirms again.
POSTS_SHOWN, PUBLISHED_SHOWN = 25, 15
JOB_ANSWERS_KEPT = 40
CV_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
HEARTBEAT = timedelta(minutes=30)  # Even with nothing new, pc.json says now and then that the PC is alive.
ALIVE = timedelta(minutes=2)  # datos/pc-vivo.json: the phone knows the PC is on and a recado will be answered soon.
ANSWERS_KEPT = 200
MESSAGES_KEPT = 600  # Messages of the phone's chat kept here (recados and what Gemini answered).
CHATS_SHOWN, CHAT_MESSAGES, CHAT_TEXT = 15, 20, 2500  # Chats of the PC left for the phone: the newest, their last messages, cut long ones.
GEMINI_PHONE = "Gemini gratis (celular)"
MUSE_EVERY = timedelta(minutes=5)   # How often the notices are looked at for Muse's file.
MUSE_REFRESH = timedelta(hours=6)   # Even with no change, «Actualizado» is renewed now and then.
APP_PARTS = {"/*REGION*/": "region.js", "/*ALBUM*/": "album.js", "/*TEMAS*/": "themes.css", "/*ESTILO*/": "movil/movil.css", "/*ARTE_RACHA*/": "arte-racha.css", "/*JUEGO*/": "movil/juego.js", "/*APP*/": "movil/movil.js"}
WEB_APP = re.compile(r"^https://script\.google\.com/(?:a/[^/\s]+/)?macros/s/[A-Za-z0-9_-]+/exec$")
# Tu propia app (0.1.73): the same phone app as a page of its own (GitHub Pages), with the Dobby icon, the top strip in
# the app's colour and updates that do not need the PC. It talks to the Google code (version 3) with a key.
OWN_APP = re.compile(r"^https://[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?:/[A-Za-z0-9._~%-]+)*/$")
ICONS = (180, 192, 512)
APP_COLOR = "#141516"  # The dark background of DOBBY (themes.css): the phone's top strip and the splash screen.
WEB_HEAD = (f'<link rel="manifest" href="manifest.webmanifest">\n<link rel="icon" type="image/png" href="iconos/dobby-192.png">\n'
            f'<link rel="apple-touch-icon" href="iconos/dobby-180.png">\n<meta name="theme-color" content="{APP_COLOR}">\n'
            '<meta name="mobile-web-app-capable" content="yes">\n<meta name="apple-mobile-web-app-capable" content="yes">\n'
            '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">\n<meta name="apple-mobile-web-app-title" content="DOBBY">')
SERVICE_WORKER = """// DOBBY en el celular · tu propia app (__VERSION__). Primero internet (así cada versión nueva llega sola);
// sin señal, la última copia. Lo que viene de Google (tus datos) nunca se guarda aquí.
var CACHE = "dobby-__VERSION__";
var SHELL = ["./", "index.html", "manifest.webmanifest", "iconos/dobby-180.png", "iconos/dobby-192.png", "iconos/dobby-512.png"];
self.addEventListener("install", function (event) {
  event.waitUntil(caches.open(CACHE).then(function (cache) { return cache.addAll(SHELL); }).then(function () { return self.skipWaiting(); }));
});
self.addEventListener("activate", function (event) {
  event.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (key) { return key !== CACHE; }).map(function (key) { return caches.delete(key); }));
  }).then(function () { return self.clients.claim(); }));
});
self.addEventListener("fetch", function (event) {
  var request = event.request;
  if (request.method !== "GET" || new URL(request.url).origin !== self.location.origin) return;
  event.respondWith(fetch(request).then(function (response) {
    if (response.ok) { var copy = response.clone(); caches.open(CACHE).then(function (cache) { cache.put(request, copy); }); }
    return response;
  }).catch(function () {
    return caches.match(request).then(function (hit) { return hit || caches.match("index.html"); });
  }));
});
"""


def app_version(root=ROOT):
    try:
        return json.loads((Path(root) / "VERSION.json").read_text(encoding="utf-8-sig"))["version"]
    except (OSError, ValueError, KeyError):
        return "?"


def build_page(root=ROOT, version=None, web=False):
    """The phone app in one page. web=True is your own app (icons and manifest next to it); else Google's page in Drive."""
    root = Path(root)
    html = (root / "static" / "movil" / "movil.html").read_text(encoding="utf-8")
    for mark, name in APP_PARTS.items():
        part = (root / "static" / name).read_text(encoding="utf-8")
        if "</script" in part.lower() or "</style" in part.lower():
            raise MobileError(f"{name} no puede contener una etiqueta de cierre.")
        html = html.replace(mark, part)
    # Drive serves a single HTML file. The Pages copy also carries the artwork for offline use.
    for filename in ("racha-poses.webp", "callejon-movil.webp"):
        relative = "ilustraciones/" + filename
        encoded = base64.b64encode((root / "static" / relative).read_bytes()).decode("ascii")
        html = html.replace(f'url("{relative}")', f'url("data:image/webp;base64,{encoded}")')
    # Both phone editions carry the card fronts, including when reopened offline.
    for art in sorted((root / "static" / "ilustraciones" / "cartas").glob("*.webp")):
        relative = art.relative_to(root / "static").as_posix()
        encoded = base64.b64encode(art.read_bytes()).decode("ascii")
        html = html.replace(json.dumps(relative), json.dumps("data:image/webp;base64," + encoded))
    if web:
        logo = "iconos/dobby-192.png"
    else:  # Google's page cannot have files next to it: the logo goes inside.
        logo = "data:image/png;base64," + base64.b64encode((root / "static" / "movil" / "iconos" / "dobby-180.png").read_bytes()).decode("ascii")
    html = html.replace("<!--WEB-->", WEB_HEAD if web else f'<meta name="theme-color" content="{APP_COLOR}">').replace("__LOGO__", logo)
    # 0.1.100: the names this person chose (identity.py), as in the PC's pages.
    return identity.fill(html.replace("__VERSION__", version or app_version(root)))


def build_web(dest, root=ROOT, version=None, data=None):
    """Write your own app into a folder, ready for GitHub Pages: index.html, manifest, service worker, icons, version."""
    root, dest = Path(root), Path(dest)
    version = version or app_version(root)
    places = (dest.resolve(), *dest.resolve().parents)
    if dest.resolve() == root.resolve() or dest.resolve() in root.resolve().parents or any(
            Path(folder).resolve() in places for folder in (root / "data", data or root / "data")):
        raise MobileError("Elige una carpeta aparte para los archivos de tu app (nunca dentro de data/).")
    (dest / "iconos").mkdir(parents=True, exist_ok=True)
    write_atomic(dest / "index.html", build_page(root, version, web=True))
    manifest = {"name": "DOBBY", "short_name": "DOBBY", "id": "./", "start_url": "./", "scope": "./", "display": "standalone",
                "background_color": APP_COLOR, "theme_color": APP_COLOR, "lang": "es", "description": "Tu DOBBY en el celular: chat, racha, tareas y vacantes.",
                "icons": [{"src": f"iconos/dobby-{size}.png", "sizes": f"{size}x{size}", "type": "image/png", "purpose": "any"} for size in ICONS]
                + [{"src": "iconos/dobby-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}],
                "shortcuts": [{"name": name, "url": f"./?app={key}", "icons": [{"src": "iconos/dobby-192.png", "sizes": "192x192"}]}
                              for key, name in (("racha", "Racha y monedas"), ("tareas", "Tareas"), ("empleo", "Vacantes"))]}
    write_atomic(dest / "manifest.webmanifest", json.dumps(manifest, ensure_ascii=False, indent=1))
    write_atomic(dest / "sw.js", SERVICE_WORKER.replace("__VERSION__", version))
    write_atomic(dest / "version.json", json.dumps({"version": version}, ensure_ascii=False))
    write_atomic(dest / ".nojekyll", "")  # GitHub Pages serves the files as they are.
    for size in ICONS:
        (dest / "iconos" / f"dobby-{size}.png").write_bytes((root / "static" / "movil" / "iconos" / f"dobby-{size}.png").read_bytes())
    return sorted(str(path.relative_to(dest)).replace("\\", "/") for path in dest.rglob("*") if path.is_file())


class MobileError(ValueError):
    pass


def write_atomic(target, text):
    """Write next to the target and then replace it, so Drive never uploads half a file."""
    target = Path(target)
    pending = target.parent / f".{target.name}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with pending.open("wb") as handle:
            handle.write(text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)


ELFO_NOTE = ("{{owner}} te escribe desde DOBBY en su celular, en modo {{free_mode}}: puedes usar tus herramientas en su PC, pero cada acción "
             "le llega como pregunta al celular por Google Drive y tarda 1–3 minutos en volver. Agrupa lo que puedas para preguntar pocas veces, "
             "explica en una línea qué vas a hacer y contesta breve, para una pantalla chica. Si no contesta a tiempo, cuenta como «No».")
ELFO_CHOICES = ("allow", "deny", "stop")  # From the phone: never «allow this folder» for the rest of the chat.
PHONE_NOTE = ("{{owner}} te escribe desde el chat de DOBBY en su celular. Ahí solo puede mandar texto (no puede adjuntar archivos ni "
              "imágenes) y lee en una pantalla chica: contesta directo y breve, con negritas o listas cortas si ayudan, sin tablas. "
              "Esta respuesta va en modo Normal: no cambies archivos ni ejecutes nada en la PC; si hace falta, dile que lo pida en la PC con {{free_mode}}.")


def phone_message(message):
    """One message of the phone's chat, cleaned: what it says, where it goes and, if Gemini answered it, the answer."""
    if not isinstance(message, dict) or not message.get("id") or not str(message.get("text") or "").strip():
        return None
    if message.get("route") not in ("pc", "gemini"):
        return None
    conversation = str(message.get("conversation") or "")
    try:
        conversation = str(uuid.UUID(conversation)) if conversation else None
    except ValueError:
        conversation = None
    answer = message.get("answer") if isinstance(message.get("answer"), dict) else {}
    at = str(message.get("at") or "")[:40]
    return {"id": str(message["id"])[:80], "thread": str(message.get("thread") or "general")[:80], "conversation": conversation,
            "text": str(message["text"])[:8000], "route": message["route"], "web": message.get("web") is True,
            "elfo": message["route"] == "pc" and message.get("elfo") is True,  # 0.1.96: free mode from the phone.
            "reason": str(message.get("reason") or "")[:200], "at": at, "updated_at": str(message.get("updated_at") or at)[:40],
            "answer": {"text": str(answer["text"])[:20000], "model": str(answer.get("model") or "")[:80], "status": str(answer.get("status") or "ok")[:20]}
            if message["route"] == "gemini" and isinstance(answer.get("text"), str) and answer["text"].strip() else None}


def answer_label(message):
    """Who answered a message of the PC's history, in a few words for the phone."""
    model = str(message.get("model") or "")
    if model.startswith("Gemini gratis"):
        return model
    provider = (message.get("routing") or {}).get("provider") or ""
    label = " · ".join(part for part in (provider, model) if part) or "DOBBY"
    return label + (" · {{free_mode}}" if message.get("persona") == "elfo" else "")


def phone_rating(item):
    """Stars, sí / tal vez / no and the why of a vacancy, small enough for the phone (0.1.92)."""
    ai, local = item.get("insight") or {}, item.get("stars") if isinstance(item.get("stars"), dict) else {}
    source = ai if ai.get("stars") else local
    if not source.get("stars"):
        return None
    stars = int(source["stars"])
    verdict = ai.get("verdict") if ai.get("stars") else None
    return {"stars": stars, "verdict": verdict or ("si" if stars >= 4 else "tal_vez" if stars == 3 else "no"), "why": source.get("why"),
            "who": ("según " + (ai.get("provider") or "la IA")) if ai.get("stars") else "estimación de DOBBY, sin IA",
            "pros": (ai.get("pros") or [])[:3], "cons": (ai.get("cons") or [])[:3], "check": (ai.get("check") or [])[:3], "role": ai.get("role")}


def phone_cv(cv):
    return {key: cv.get(key) for key in ("id", "title", "focus", "language", "pages", "pdf", "source", "vacancy_title", "created_at")} | {
        "used": len(cv.get("used") or [])}


def text_rev(text):
    """A short fingerprint of a post's text: the phone sends it back, so a text changed on the PC is never overwritten."""
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()[:16]


def phone_linkedin(state):
    """LinkedIn for the phone (0.1.104): the account, the posts (drafts, scheduled, published) and the topics for a new one."""
    account, posts = state.get("linkedin") or {}, []
    for draft in state.get("drafts") or []:
        if draft.get("kind") != "linkedin_post":
            continue
        schedule = draft.get("schedule") or {}
        status = ("published" if draft.get("published_at") else "scheduled" if schedule.get("status") == "scheduled" and draft.get("publish_state") == "scheduled"
                  else "busy" if draft.get("publish_state") else "draft")
        timeline = ((draft.get("editorial") or {}).get("timeline") or [])
        posts.append({"id": draft["id"], "title": draft.get("title") or "Post de LinkedIn", "text": str(draft.get("content") or "")[:3000],
                      "rev": text_rev(draft.get("content")), "status": status, "photos": len(draft.get("images") or []),
                      "created_at": draft.get("created_at"), "published_at": draft.get("published_at"), "project": draft.get("project_id"),
                      "scheduled_at": schedule.get("scheduled_at") if status == "scheduled" else None,
                      "schedule": schedule.get("id") if status == "scheduled" else None, "provider": draft.get("provider"),
                      "warnings": [str(issue.get("message") or "")[:200] for issue in timeline if issue.get("blocking")][:2]})
    published = sorted((post for post in posts if post["status"] == "published"), key=lambda post: str(post["published_at"]), reverse=True)
    waiting = [post for post in posts if post["status"] != "published"]
    topics = [{"id": item.get("id"), "title": item.get("title")} for item in ((state.get("profile") or {}).get("projects") or []) if item.get("id")]
    return {"connected": bool(account.get("connected")), "name": account.get("name"), "profile_url": account.get("profile_url") or "",
            "posts": waiting[:POSTS_SHOWN] + published[:PUBLISHED_SHOWN], "topics": topics[:30]}


def task_id(value):
    """The phone makes UUIDs; anything else gets a fixed one, so a recado sent twice is still the same task."""
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, "dobby-celular:" + str(value)))


class MobileSync:
    def __init__(self, store, jobs, root=ROOT, data=None, clock=None, find=find_drive, chat=None):
        self.store, self.jobs, self.root = store, jobs, Path(root)
        self.chat = chat or getattr(jobs, "chat", None)
        self._answering = threading.Lock()
        self.data = Path(data) if data else self.root / "data"
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.find, self.lock, self._stop, self._thread, self.last_error = find, threading.Lock(), threading.Event(), None, None
        self.notices, self._muse_checked = None, None  # Avisos de DOBBY (notices.py); app.py connects it.
        with store.connection() as db:
            db.execute(SCHEMA)
        # The version this Python process started with (0.1.66). A newer one saved on disk is not running until DOBBY is
        # restarted, so the phone keeps the app that matches this code and is told to restart DOBBY on the PC.
        self.running = self.version()

    # Ajustes guardados
    def _now(self):
        return self.clock().astimezone(timezone.utc).isoformat(timespec="seconds")

    def _get(self, key, default=None):
        with self.store.connection() as db:
            row = db.execute("SELECT value FROM sync_settings WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def _set(self, key, value):
        with self.store.connection() as db:
            db.execute("INSERT INTO sync_settings(key,value,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET "
                       "value=excluded.value, updated_at=excluded.updated_at", (key, json.dumps(value, ensure_ascii=False), self._now()))

    def folder(self):
        saved = self._get("folder")
        return Path(saved) if saved else None

    def suggested(self):
        """Next to the backup if there is one (data/respaldo-destino.txt), otherwise Google Drive's «Mi unidad»."""
        remembered = self.data / "respaldo-destino.txt"
        place = None
        if remembered.is_file():
            text = remembered.read_text(encoding="utf-8").strip()
            place = Path(text) if text else None
        place = place if place and place.is_dir() else self.find()
        return place / NAME if place else None

    def version(self):
        return app_version(self.root)

    # Reiniciar DOBBY (0.1.98): desde el celular («Reiniciar DOBBY») o solo, 2 h después de guardar una versión nueva.
    reopen = None  # app.py sets it to «Reabrir ahora» (window.reopen); without it nothing restarts.

    def restart_at(self):
        """When DOBBY restarts by itself for the saved version (ISO), or None."""
        saved = self.waiting_restart()
        if not saved:
            return None
        since = self._get("restart_since") or {}
        if since.get("version") != saved:
            since = {"version": saved, "at": self._now()}
            self._set("restart_since", since)
        return (datetime.fromisoformat(since["at"]) + RESTART_AFTER).isoformat(timespec="seconds")

    def _busy(self):
        """Something that a restart would cut: a phone answer, an free mode question, or a task in the chat or Empleo."""
        if self._answering.locked() or self.elf_questions():
            return True
        activity = getattr(self.chat, "activity", None)
        try:
            return any(task.get("state") in ("running", "needs_input") for task in (activity.view().get("tasks") or [])) if activity else False
        except Exception:
            return True

    def restart_check(self):
        """Restart now if the phone asked or the 2 h passed, and nothing is running. Returns why it restarted, or None."""
        due = self.restart_at()
        if not due or not callable(self.reopen):
            return None
        asked = [item for item in self._get("restart_asked", []) if item not in self._get("restart_applied", [])]
        reason = "celular" if asked else "solo" if self.clock() >= datetime.fromisoformat(due) else None
        tried = self._get("restart_tried")
        if not reason or self._busy() or (tried and self.clock() - datetime.fromisoformat(tried) < timedelta(minutes=10)):
            return None  # If «Reabrir ahora» did not close this DOBBY, it waits 10 min before trying again.
        self._set("restart_applied", (self._get("restart_applied", []) + asked)[-50:])
        self._set("restart_tried", self._now())
        try:
            self.reopen()
        except (OSError, ValueError):
            return None
        return reason

    def waiting_restart(self):
        """The version saved on disk when it is not the one running (DOBBY must be restarted to use it), else None."""
        saved = self.version()
        return saved if saved not in ("?", self.running) else None

    def script(self):
        """The Google code to paste, with the address of your own app (0.1.73) when you saved it."""
        return (self.root / "static" / "movil" / "Code.gs").read_text(encoding="utf-8").replace("__APP_WEB__", self._get("own_app") or "")

    def status(self):
        folder = self.folder()
        phone = self._get("phone_seen")
        answers = self._get("answers", {})
        return {"share_chats": bool(self._get("share_chats", True)),
                "recados": {"pending": len(self.pending()), "answered": len(answers),
                            "last": max((item.get("at") or "" for item in answers.values()), default=None)},
                "active": folder is not None, "folder": str(folder) if folder else None, "found": bool(folder and folder.is_dir()),
                "suggested": str(self.suggested() or "") or None, "url": self._get("url"), "own_app": self._get("own_app"), "version": self.running, "restart": self.waiting_restart(),
                "last_export": self._get("last_export"), "last_import": self._get("last_import"), "phone_seen": phone,
                "applied": len(self._get("applied", [])), "error": self.last_error, "script": self.script(), "muse": self.muse_status(folder)}

    # Avisos para Muse (0.1.71)
    def muse_status(self, folder=None):
        from workbench.notices import MUSE_FILE, MUSE_PROMPT
        folder = folder if folder is not None else self.folder()
        return {"on": bool(self._get("muse", True)), "available": self.notices is not None,
                "file": str(folder / MUSE_FILE) if folder else None, "written": self._get("muse_written"), "prompt": MUSE_PROMPT}

    def muse(self, on):
        if type(on) is not bool:
            raise MobileError("Elige sí o no.")
        self._set("muse", on)
        self._muse_checked = None
        return self.sync(force=True)

    def _write_muse(self, folder, force=False):
        from workbench.notices import MUSE_FILE
        if self.notices is None:
            return False
        target = folder / MUSE_FILE
        if not self._get("muse", True):
            if target.is_file() and self._get("muse_digest") != "off":
                write_atomic(target, "AVISOS DE DOBBY\nLos avisos para Muse están apagados en DOBBY (Ajustes → Celular).\n")
                self._set("muse_digest", "off")
            return False
        now = self.clock()
        if not force and self._muse_checked and now - self._muse_checked < MUSE_EVERY:
            return False
        self._muse_checked = now
        text = self.notices.muse_text()
        # «Actualizado» changes every time: the comparison leaves it out, so Drive only uploads real changes.
        digest = hashlib.sha256("\n".join(line for line in text.splitlines() if not line.startswith("Actualizado:")).encode("utf-8")).hexdigest()
        written = self._get("muse_written")
        stale = not written or now - datetime.fromisoformat(written) >= MUSE_REFRESH
        if not force and digest == self._get("muse_digest") and not stale and target.is_file():
            return False
        write_atomic(target, identity.fill(text))
        self._set("muse_digest", digest)
        self._set("muse_written", self._now())
        return True

    # Encender, apagar y la dirección de la app web
    def activate(self, folder=None):
        place = Path(str(folder).strip().strip('"')) if folder and str(folder).strip() else self.suggested()
        if place is None:
            raise MobileError("No encontré Google Drive en esta PC. Instala «Google Drive para ordenadores» o escribe la carpeta.")
        target = place if place.name == NAME else place / NAME
        if not target.parent.is_dir():
            raise MobileError(f"No existe la carpeta {target.parent}.")
        if self.root.resolve() in (target.resolve(), *target.resolve().parents) or target.resolve() in self.root.resolve().parents:
            raise MobileError("La carpeta del celular no puede estar dentro de la de DOBBY.")
        for part in ("app", "datos"):
            (target / part).mkdir(parents=True, exist_ok=True)
        write_atomic(target / "LEEME.txt", "Carpeta de DOBBY para el celular. La escribe DOBBY en tu PC (app/ y datos/pc.json) y\n"
                     "la app web de Google Apps Script (datos/celular.json). No la muevas ni cambies de nombre.\n")
        self._set("folder", str(target))
        self.sync(force=True)
        return self.status()

    def deactivate(self):
        self._set("folder", None)
        return self.status()

    def save_url(self, url):
        url = str(url or "").strip()
        if url and not WEB_APP.match(url):
            raise MobileError("Pega la dirección de la app web tal como la da Apps Script: https://script.google.com/macros/s/…/exec")
        self._set("url", url or None)
        return self.status()

    def save_own_app(self, url):
        """Tu propia app (0.1.73): the address where GitHub Pages shows it, e.g. https://usuario.github.io/dobby-celular/."""
        url = str(url or "").strip()
        if url and not url.endswith("/"):
            url += "/"
        if url and (not OWN_APP.match(url) or "script.google.com" in url):
            raise MobileError("Pega la dirección de tu app tal como la da GitHub Pages: https://tu-usuario.github.io/dobby-celular/")
        self._set("own_app", url or None)
        return self.status()

    def build_own_app(self, folder=None):
        """The files of your own app, in a folder of this PC (by default «dobby-celular-web», next to DOBBY's folder), to upload to GitHub."""
        target = Path(str(folder).strip().strip('"')) if folder and str(folder).strip() else self.root.parent / "dobby-celular-web"
        files = build_web(target, self.root, self.version(), self.data)
        return {"folder": str(target), "files": files, "version": self.version()}

    # Estilo de DOBBY (theme.js manda una copia; el celular también)
    def appearance(self):
        return self._get("appearance")

    def save_appearance(self, data):
        """Keep the newest copy of the style. An older one changes nothing."""
        if not isinstance(data, dict) or not data.get("updated_at"):
            raise MobileError("Falta la fecha del estilo.")
        clean = {"theme": data.get("theme") if data.get("theme") in ("auto", "light", "dark") else "dark",
                 "accent": data.get("accent") if data.get("accent") in ("green", "blue", "gray") else "green",
                 "sections": {key: value for key, value in dict(data.get("sections") or {}).items()
                              if key in ("mesa", "history", "memory", "jobs", "game", "connections", "settings")
                              and value in ("dark-green", "dark-blue", "dark-gray", "light-green", "light-blue", "light-gray")},
                 "updated_at": str(data["updated_at"])[:40]}
        current = self.appearance()
        if current and str(current.get("updated_at") or "") >= clean["updated_at"]:
            return current
        self._set("appearance", clean)
        return clean

    # La app del celular
    def build_app(self):
        return build_page(self.root, self.version())

    def _write_app(self, folder, force=False):
        if self.waiting_restart():  # Its files are newer than this code: they reach the phone after restarting DOBBY.
            return False
        html = self.build_app()
        digest = hashlib.sha256(html.encode("utf-8")).hexdigest()
        if not force and digest == self._get("app_digest") and (folder / "app" / "index.html").is_file():
            return False
        write_atomic(folder / "app" / "index.html", html)
        write_atomic(folder / "app" / "version.json", json.dumps({"version": self.running, "written_at": self._now()}, ensure_ascii=False))
        self._set("app_digest", digest)
        return True

    # Lo que la PC deja para el celular
    def snapshot(self):
        state = self.jobs.state()
        vacancies = []
        cvs = (state.get("cvs") or {}).get("items") or []
        for item in state["vacancies"]:
            if item.get("state") not in SHOWN:
                continue
            entry = {key: item.get(key) for key in VACANCY_FIELDS}
            entry.update({"fits": (item.get("fits") or [])[:4], "gaps": (item.get("gaps") or [])[:4], "confirm": (item.get("confirm") or [])[:3],
                          "summary": (item.get("description") or "")[:400]})
            entry["rating"] = phone_rating(item)  # 0.1.92: stars, sí / tal vez / no and why, as on the PC.
            entry["stars"] = (entry["rating"] or {}).get("stars")
            used = [cv for cv in cvs if item["id"] in (cv.get("used") or [])]
            entry["cv"] = phone_cv(used[0]) if used else None
            vacancies.append(entry)
        return {"format": PC_FORMAT, "version": self.running, "restart": self.waiting_restart(), "restart_at": self.restart_at(), "game": self.jobs.game.export(), "vacancies": vacancies[:250],
                "featured": [item["id"] for item in (state.get("featured") or {}).get("items") or []],
                "region": region.of(self.store).prefs, "appearance": self.appearance(), "applied": sorted(self._get("applied", [])), "answers": self._get("answers", {}),
                "chats": self._chats(), "cvs": [phone_cv(cv) for cv in cvs], "job_answers": self._get("job_answers", {}),
                "elf_questions": self.elf_questions(), "linkedin": phone_linkedin(state)}

    def _chats(self):
        """The PC's newest chats, for the phone: title, project, and their last messages as text."""
        if self.chat is None or not self._get("share_chats", True):
            return []
        phone = {conversation: thread for thread, conversation in self._get("threads", {}).items()}
        result = []
        for item in self.chat.conversations(0)[:CHATS_SHOWN]:
            try:
                history = self.chat.history(item["project_id"], item["id"])["items"][-CHAT_MESSAGES:]
            except ValueError:
                continue
            messages = []
            for message in history:
                if message.get("role") not in ("user", "assistant"):
                    continue
                text = str(message.get("content") or "")
                messages.append({"role": message["role"], "text": text[:CHAT_TEXT] + ("…" if len(text) > CHAT_TEXT else ""),
                                 "who": "Tú" if message["role"] == "user" else answer_label(message), "at": message.get("created_at"),
                                 "request": str(message.get("id") or "").rsplit(":", 1)[0]})
            result.append({"id": item["id"], "title": item.get("title") or "Chat", "updated_at": item.get("updated_at"),
                           "project": item.get("project_name") if item.get("project_kind") != "general" else None,
                           "thread": phone.get(item["id"]), "messages": messages})
        return result

    def share_chats(self, on):
        if type(on) is not bool:
            raise MobileError("Elige sí o no.")
        self._set("share_chats", on)
        return self.sync(force=True)

    def _export(self, folder, force=False):
        data = self.snapshot()
        self._export_cvs(folder, data.get("cvs") or [])
        body = json.dumps(data, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        last = self._get("last_export")
        fresh = last and self.clock() - datetime.fromisoformat(last) < HEARTBEAT
        if not force and digest == self._get("pc_digest") and fresh and (folder / "datos" / "pc.json").is_file():
            return False
        data["exported_at"] = self._now()
        write_atomic(folder / "datos" / "pc.json", identity.fill_json(json.dumps(data, ensure_ascii=False)))
        self._set("pc_digest", digest)
        self._set("last_export", data["exported_at"])
        return True

    # Lo que el celular dejó para la PC
    def _import(self, folder):
        path = folder / "datos" / "celular.json"
        if not path.is_file():
            return 0
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest == self._get("phone_digest"):
            return 0
        try:
            mine = json.loads(raw.decode("utf-8-sig"))
        except ValueError:
            raise MobileError("datos/celular.json no se puede leer (¿a medio subir?). Se vuelve a intentar en un minuto.")
        if not isinstance(mine, dict) or mine.get("format") != PHONE_FORMAT:
            raise MobileError("datos/celular.json no es un archivo de DOBBY.")
        applied, count = set(self._get("applied", [])), 0
        # Facts of the game, rewards and rules first: then a vacancy marked Enviada finds its coins already there.
        self.jobs.game.merge({"format": "dobby-juego-1", "events": mine.get("events") or [], "rewards": mine.get("rewards") or [],
                              "rules": mine.get("rules") or [], "started_week": mine.get("started_week"), "tasks": mine.get("tasks") or [],
                              "sections": mine.get("sections") or []})
        for item in sorted((entry for entry in mine.get("applications") or [] if isinstance(entry, dict)), key=lambda entry: str(entry.get("at"))):
            identifier = str(item.get("id") or "")[:80]
            if not identifier or identifier in applied:
                continue
            try:
                self.jobs.add_application({key: item.get(key) for key in ("title", "employer", "url", "location", "note")}, identifier=identifier)
            except JobError as error:
                print(f"DOBBY celular: no se registró un CV del celular ({error})", flush=True)
            applied.add(identifier); count += 1
        for change in sorted((entry for entry in mine.get("vacancy_changes") or [] if isinstance(entry, dict)), key=lambda entry: str(entry.get("at"))):
            identifier = str(change.get("id") or "")[:80]
            if not identifier or identifier in applied:
                continue
            applied.add(identifier); count += 1
            with self.store.connection() as db:
                row = db.execute("SELECT history FROM job_vacancies WHERE id=?", (str(change.get("vacancy")),)).fetchone()
            if row is None:
                continue
            latest = max((str(event.get("at") or "") for event in json.loads(row["history"] or "[]")), default="")
            if latest > str(change.get("at") or ""):
                continue  # Changed on the PC after that: the newest choice stays.
            try:
                self.jobs.update_vacancy(str(change["vacancy"]), str(change.get("state")), str(change.get("note") or ""), game=False)
            except (JobError, KeyError) as error:
                print(f"DOBBY celular: no se aplicó un cambio de vacante ({error})", flush=True)
        # Empleo from the phone (0.1.92): kept here until the PC answers them one by one (answer_jobs).
        self._elf_answers(mine.get("elf_answers") or [])
        asked = [str(item.get("id")) for item in mine.get("restart_requests") or [] if isinstance(item, dict) and item.get("id")]
        if asked:
            self._set("restart_asked", sorted(set(self._get("restart_asked", [])) | set(asked))[-50:])
        asked = {item["id"]: item for item in self._get("job_requests", [])}
        for item in mine.get("job_requests") or []:
            if isinstance(item, dict) and item.get("kind") in JOB_KINDS + LINKEDIN_KINDS and str(item.get("id") or "") and str(item["id"]) not in asked:
                asked[str(item["id"])[:80]] = {key: item.get(key) for key in ("id", "kind", "text", "url", "title", "employer", "vacancy", "new",
                                                                              "file", "name", "focus", "language", "at", "draft", "rev", "project",
                                                                              "when", "schedule", "confirmed")}
        self._set("job_requests", sorted(asked.values(), key=lambda item: str(item.get("at") or ""))[-JOB_ANSWERS_KEPT * 2:])
        if isinstance(mine.get("region"), dict) and mine["region"].get("updated_at") and hasattr(self.store, "region"):
            self.store.region.save(mine["region"])
        if isinstance(mine.get("appearance"), dict) and mine["appearance"].get("updated_at"):
            self.save_appearance(mine["appearance"])
        # The chat: every message is kept here. Recados («pc») are answered one by one by answer_pending (also with the
        # phone file unchanged); what Gemini answered goes into Chats with _record_turns.
        known = self._messages()
        for message in mine.get("messages") or []:
            entry = phone_message(message)
            if entry and (entry["id"] not in known or entry["updated_at"] >= known[entry["id"]].get("updated_at", "")):
                if entry["id"] in known and known[entry["id"]]["route"] == "pc":
                    entry["route"], entry["answer"] = "pc", None  # Once a recado, always a recado (it may be answered already).
                known[entry["id"]] = entry
        self._set("phone_messages", sorted(known.values(), key=lambda item: item["at"])[-MESSAGES_KEPT:])
        self._set("applied", sorted(applied))
        self._set("phone_digest", digest)
        self._set("phone_seen", str(mine.get("saved_at") or self._now()))
        return count

    # Recados: lo pesado del celular, contestado por la PC con el chat de DOBBY
    def _messages(self):
        saved = self._get("phone_messages")
        if saved is None:  # 0.1.64 kept only the recados.
            saved = [dict(item, route="pc", conversation=None, web=False, reason="", updated_at=item.get("at") or "", answer=None)
                     for item in self._get("recados", [])]
        return {item["id"]: item for item in saved}

    def pending(self):
        answers = self._get("answers", {})
        return [item for item in sorted(self._messages().values(), key=lambda item: item["at"]) if item["route"] == "pc" and item["id"] not in answers]

    def _place(self, message):
        """Where a phone message goes: the PC chat it continues, or the conversation of its phone topic («Sin proyecto»)."""
        if message.get("conversation"):
            with self.store.connection() as db:
                row = db.execute("SELECT project_id FROM chat_conversations WHERE id=?", (message["conversation"],)).fetchone()
            if row is not None:
                return message["conversation"], row["project_id"]
        threads = self._get("threads", {})
        if message["thread"] not in threads:
            threads[message["thread"]] = str(uuid.uuid4())
            self._set("threads", threads)
        conversation = threads[message["thread"]]
        with self.store.connection() as db:
            row = db.execute("SELECT project_id FROM chat_conversations WHERE id=?", (conversation,)).fetchone()
        if row is not None:
            # 0.1.71: the topic's chat may have been moved to a project (0.1.68). It follows the chat; before, the
            # recado went to «Sin proyecto» and failed with «La conversación no existe en este proyecto».
            return conversation, row["project_id"]
        project = self._general_project()
        self.chat.open_conversation(conversation, project, "📱 " + " ".join(message["text"].split()))
        return conversation, project

    def _record_turns(self):
        """What Gemini answered on the phone, into Chats in order: in each topic, up to its first recado still unanswered."""
        if self.chat is None or not hasattr(self.chat, "record_outside"):
            return 0
        answers, recorded, stopped, count = self._get("answers", {}), self._get("recorded", []), set(), 0
        done = set(recorded)
        for message in sorted(self._messages().values(), key=lambda item: item["at"]):
            if message["thread"] in stopped:
                continue
            if message["route"] == "pc":
                if message["id"] not in answers:
                    stopped.add(message["thread"])
                continue
            answer = message.get("answer")
            if message["id"] in done or not answer or answer.get("status") != "ok":
                continue
            conversation, project = self._place(message)
            self.chat.record_outside(task_id(message["id"]), conversation, project, message["text"], answer["text"], GEMINI_PHONE,
                                     "Gemini gratis · " + (answer.get("model") or "Gemini"), message["at"], "Lo contestó Gemini gratis en tu celular.")
            recorded.append(message["id"]); done.add(message["id"]); count += 1
        if count:
            self._set("recorded", recorded[-2000:])
        return count

    def _record_quietly(self):
        try:
            return self._record_turns()
        except Exception:  # Chats wait for the next minute; the sync and the recados go on.
            traceback.print_exc()
            return 0

    def _general_project(self):
        return next(project["id"] for project in self.store.projects(include_general=True) if project.get("kind") == "general")

    def answer_pending(self):
        """Answer the oldest recado. One at a time; returns its answer, or None when there is nothing to do."""
        if self.chat is None or not self._answering.acquire(blocking=False):
            return None
        try:
            waiting = self.pending()
            if not waiting:
                return None
            recado = waiting[0]
            self._record_quietly()  # What Gemini answered before it in this topic comes first in the conversation.
            conversation, project = self._place(recado)
            # What he typed stays the message (Chats shows only that); that it comes from the phone goes as «Datos de la
            # tarea», which the AI reads. What Gemini answered before is already in the conversation (0.1.65).
            # Normal mode, unless he chose free mode on the phone (0.1.96): then every action still asks him there first.
            request = {"id": task_id(recado["id"]), "conversation_id": conversation, "project_id": project, "task": recado["text"],
                       "details": ELFO_NOTE if recado.get("elfo") else PHONE_NOTE, "memory_mode": "auto"}
            if recado.get("elfo"):
                # free mode without its acceptance: every action waits for a «Sí» that comes from the phone (elf_questions).
                request["persona"] = "elfo"
            if recado.get("web"):
                request["web"] = True  # He asked to search the internet (🌐), or Gemini saw it needs something current.
            try:
                result = self.chat.send(request)
                answer = {"status": "ok", "text": result.get("answer") or "", "provider": result.get("provider"), "model": result.get("model")}
                web = result.get("web") if isinstance(result.get("web"), dict) else {}
                if web.get("searches") or web.get("queries"):
                    answer["searched"] = True
                elif web.get("missing"):
                    answer["text"] += "\n\n(No pudo buscar en internet: " + str(web["missing"])[:300] + ")"
            except ChatError as error:
                code = (error.payload or {}).get("code")
                if code == "chat_pending":
                    return None  # Already running (DOBBY restarted mid-answer): it finishes and is read next time.
                why = ("DOBBY pide confirmar la cuota antes de mandarlo, y desde el celular no se puede. Ábrelo en la PC o pregúntale a Gemini."
                       if code == "quota_confirmation_required" else str(error))
                answer = {"status": "needs_pc" if code == "quota_confirmation_required" else "error", "text": why, "provider": (error.payload or {}).get("provider")}
            except Exception as error:  # The recado gets the reason; DOBBY keeps going.
                traceback.print_exc()
                answer = {"status": "error", "text": "La PC no pudo contestar: " + (str(error) or error.__class__.__name__)}
            answer.update({"at": self._now(), "conversation_id": conversation})
            answers = self._get("answers", {})
            answers[recado["id"]] = answer
            self._set("answers", dict(sorted(answers.items(), key=lambda pair: pair[1].get("at") or "")[-ANSWERS_KEPT:]))
            self._record_quietly()  # Gemini's turns that came after it in the topic.
            folder = self.folder()
            if folder and folder.is_dir():
                self._export(folder, force=True)  # The phone sees it as soon as Drive uploads it.
            return answer
        finally:
            self._answering.release()

    def _alive(self, folder):
        last = self._get("alive_at")
        if last and self.clock() - datetime.fromisoformat(last) < ALIVE:
            return
        stamp = self._now()
        write_atomic(folder / "datos" / "pc-vivo.json", json.dumps({"at": stamp, "version": self.running, "restart": self.waiting_restart(),
                                                                     "restart_at": self.restart_at(), "pending": len(self.pending())}, ensure_ascii=False))
        self._set("alive_at", stamp)

    # Cada minuto
    def sync(self, force=False):
        folder = self.folder()
        if folder is None:
            return self.status()
        with self.lock:
            try:
                if not folder.is_dir():
                    raise MobileError(f"No encuentro {folder}. ¿Está abierto Google Drive para ordenadores?")
                imported = self._import(folder)
                imported += self._record_quietly()
                self._write_app(folder, force)
                self._export(folder, force or bool(imported))
                self._alive(folder)
                self._write_muse(folder, force)
                if imported:
                    self._set("last_import", self._now())
                self.last_error = None
            except Exception as error:  # Sync never stops DOBBY: the reason shows in Ajustes → Celular.
                self.last_error = str(error) or error.__class__.__name__
                if not isinstance(error, MobileError):
                    traceback.print_exc()
        return self.status()

    def _phone_stamp(self):
        folder = self.folder()
        try:
            return (folder / "datos" / "celular.json").stat().st_mtime_ns if folder is not None else None
        except OSError:
            return None

    def start(self, every=60, first=15, glance=15):
        def loop():
            if self._stop.wait(first):
                return
            seen, last = object(), 0.0
            while True:
                # 0.1.96: a quick look every 15 s; the full sync when the phone wrote something new, free mode waits, or each minute.
                stamp = self._phone_stamp()
                if stamp != seen or self.elf_questions() or time.monotonic() - last >= every:
                    seen, last = stamp, time.monotonic()
                    self.sync()
                    if (self.pending() or self.jobs_pending()) and self.folder() is not None:
                        # Answers take time (an AI is thinking): in their own thread, so the sync goes on.
                        threading.Thread(target=self._answer_all, name="dobby-recados", daemon=True).start()
                self.restart_check()
                if self._stop.wait(glance):
                    return
        self._thread = threading.Thread(target=loop, name="dobby-celular", daemon=True)
        self._thread.start()

    def _answer_all(self):
        while not self._stop.is_set() and self.answer_pending():
            pass
        while not self._stop.is_set() and self.answer_jobs():
            pass

    # free mode desde el celular (0.1.96): sus preguntas van en pc.json y sus respuestas vuelven en celular.json.
    def _elf_recados(self):
        return {task_id(item["id"]): item["id"] for item in self.pending() if item.get("elfo")}

    def elf_questions(self):
        """What free mode is asking right now for a phone message: {message id: question}, small enough for the phone."""
        approvals = getattr(getattr(self.chat, "elf", None), "approvals", None)
        if approvals is None:
            return {}
        asked = {}
        for request, message in self._elf_recados().items():
            prompt = approvals.view(request).get("permission")
            if not prompt:
                continue
            options = [{"id": option["id"], "label": option["label"]} for option in prompt.get("options") or []]
            asked[message] = {"request": request, "id": prompt["id"], "kind": prompt.get("kind"), "title": prompt.get("title"),
                              "target": (prompt.get("command") or prompt.get("target") or "")[:600], "note": prompt.get("note"),
                              "warning": prompt.get("warning"), "provider": prompt.get("provider"), "diff": (prompt.get("diff") or [])[:40],
                              "options": options}
        return asked

    def _elf_answers(self, answers):
        """«Sí», «No» or «No, y detener» from the phone, applied once and only to a question of a phone free mode message."""
        approvals = getattr(getattr(self.chat, "elf", None), "approvals", None)
        if approvals is None:
            return
        applied, mine = set(self._get("elf_applied", [])), self._elf_recados()
        for item in answers:
            if not isinstance(item, dict) or str(item.get("id") or "") in applied:
                continue
            request, choice = str(item.get("request") or ""), str(item.get("choice") or "")
            if request in mine and (choice in ELFO_CHOICES or re.fullmatch(r"o[0-5]", choice)):
                try:
                    approvals.answer(request, str(item.get("permission") or ""), choice)
                except ValueError:
                    pass  # An old card or a choice that question does not have: nothing happens.
            applied.add(str(item.get("id")))
        self._set("elf_applied", sorted(applied)[-200:])

    # Empleo desde el celular (0.1.92): calificar una plaza, el CV de una plaza y agregar un CV.
    def jobs_pending(self):
        answers = self._get("job_answers", {})
        return [item for item in self._get("job_requests", []) if item["id"] not in answers]

    def answer_jobs(self):
        """Answer the oldest Empleo request from the phone. Returns its answer, or None when there is nothing to do."""
        if not self._answering.acquire(blocking=False):
            return None
        try:
            waiting = self.jobs_pending()
            if not waiting:
                return None
            for item in waiting:
                answer = {"kind": item["kind"], "at": self._now()}
                try:
                    if item["kind"] == "rate":
                        result = self.jobs.insights.rate({key: item.get(key) for key in ("text", "url", "title", "employer")})
                        answer.update({"vacancy": result["vacancy"]["id"], "title": result["vacancy"].get("title"), "verdict": result["verdict"],
                                       "rating": phone_rating(result["vacancy"]), "by_ai": result["by_ai"], "note": result.get("error")})
                    elif item["kind"] in LINKEDIN_KINDS:
                        answer.update(self._linkedin(item))
                    elif item["kind"] == "cv":
                        result = self.jobs.cvs.for_vacancy({"vacancy_id": str(item.get("vacancy") or ""), "new": bool(item.get("new"))})
                        answer.update({"vacancy": str(item.get("vacancy")), "action": result["action"], "cv": phone_cv(result["cv"]),
                                       "why": result.get("why"), "tips": result.get("tips") or [], "confirm": result.get("confirm") or [],
                                       "why_new": result.get("why_new")})
                    else:
                        folder = self.folder()
                        name = str(item.get("file") or "")
                        path = folder / "subidos" / f"{name}.pdf" if folder is not None and CV_ID.match(name) else None
                        if path is None or not path.is_file():
                            raise MobileError("El PDF todavía no llega a tu PC por Google Drive. Se vuelve a intentar en un minuto.")
                        result = self.jobs.cvs.add({"name": item.get("name") or "CV.pdf", "data_base64": base64.b64encode(path.read_bytes()).decode(),
                                                    "text": "", "focus": item.get("focus"), "language": item.get("language") or "en"})
                        answer.update({"cv": phone_cv(result["cv"])})
                except MobileError:
                    continue  # Its PDF is not here yet: the next sync tries again; the others go on.
                except ValueError as error:
                    answer["error"] = str(error)
                except Exception:
                    answer["error"] = "Tu PC no pudo hacerlo. Vuelve a intentarlo o hazlo en DOBBY en la PC."
                break
            else:
                return None
            answers = self._get("job_answers", {})
            answers[item["id"]] = answer
            self._set("job_answers", dict(sorted(answers.items(), key=lambda pair: pair[1].get("at", ""))[-JOB_ANSWERS_KEPT:]))
            self.sync(force=True)
            return answer
        finally:
            self._answering.release()

    def _linkedin(self, item):
        """One LinkedIn request from the phone. Publishing and scheduling need the phone's confirmation, a fresh request and the
        same text the PC has (rev): otherwise nothing is sent and the answer says why."""
        kind, draft = item["kind"], str(item.get("draft") or "")
        if kind == "li_post":
            made = self.jobs.draft("linkedin_post", None, str(item.get("project") or "") or None)
            return {"draft": made["id"], "title": made["title"], "provider": made.get("provider")}
        if kind == "li_cancel":
            self.jobs.posts.cancel(str(item.get("schedule") or ""))
            return {"draft": draft, "done": "Programación cancelada."}
        with self.store.connection() as db:
            row = db.execute("SELECT content, title FROM job_drafts WHERE id=? AND kind='linkedin_post'", (draft,)).fetchone()
        if row is None:
            raise JobError("Ese post ya no está en tu PC.")
        if str(item.get("rev") or "") != text_rev(row["content"]):
            raise JobError("El texto cambió en tu PC después de que lo viste. Revisa el post de nuevo en el celular.")
        result = {"draft": draft, "title": row["title"]}
        if kind == "li_save":
            self.jobs.edits.save(draft, str(item.get("text") or ""))
            return result | {"done": "Texto guardado."}
        if item.get("confirmed") is not True:
            raise JobError("Falta tu confirmación en el celular.")
        try:
            asked = datetime.fromisoformat(str(item.get("at") or ""))
        except ValueError:
            asked = None
        if asked is None or self.clock() - asked.astimezone(timezone.utc) > LINKEDIN_FRESH:
            raise JobError("Lo pediste hace más de 2 días; no se publicó. Si aún lo quieres, confírmalo otra vez en el celular.")
        with self.store.connection() as db:
            photos = [photo["id"] for photo in db.execute("SELECT id FROM job_draft_images WHERE draft_id=? ORDER BY rowid", (draft,))]
        if kind == "li_publish":
            self.jobs.linkedin_publish(draft, row["content"], True, photos)
            return result | {"done": "Publicado en LinkedIn."}
        preview = self.jobs.posts.preview({"items": [{"draft_id": draft, "text": row["content"], "image_ids": photos}],
                                           "start_local": str(item.get("when") or ""), "interval": 1, "unit": "days"})
        blocking = [issue["message"] for entry in preview["plan"]["items"] for issue in entry["advice"]["timeline"] if issue["blocking"]]
        if blocking:
            raise JobError("Revisa las fechas del texto antes de programarlo: " + blocking[0])
        self.jobs.posts.confirm({"confirmed": True, "approval": preview["approval"], "plan": preview["plan"]})
        return result | {"done": "Programado.", "scheduled_at": preview["plan"]["items"][0]["at"]}

    def _export_cvs(self, folder, cvs):
        """The PDFs of «Tus CV» go to DOBBY-celular/cvs/<id>.pdf, so the phone can download them (Code.gs cvPdf)."""
        target = folder / "cvs"
        for cv in cvs:
            if not cv.get("pdf"):
                continue
            source, copy = self.jobs.cvs.folder / f"{cv['id']}.pdf", target / f"{cv['id']}.pdf"
            if source.is_file() and not copy.is_file():
                target.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, copy)

    def stop(self):
        self._stop.set()
