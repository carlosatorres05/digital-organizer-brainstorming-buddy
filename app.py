"""Run with: python app.py. Only listens on the local computer."""
from __future__ import annotations

import argparse
import html
import json
import re
import secrets
import time
import uuid
import threading
import traceback
import webbrowser
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from workbench.core import AUTOMATIC, MODES, PROVIDERS, Store
from workbench.diagnostics import diagnostics
from workbench.chat import ChatError, ChatService, failure_kind, log_failure, start_task_log
from workbench.dobby_actions import ActionError, DobbyActions
from workbench import region
from workbench.jobs import JobError, JobSearch
from workbench.chat_imports import ChatImports
from workbench.search_assistant import ProposalPendingError
from workbench import console_watch, corner, linkedin_media, local_model, memory_context, self_knowledge, window
from workbench import identity as names
from workbench.connections import Connections
from workbench.attachments import AttachmentError, MAX_UPLOAD_BODY
from workbench.project_knowledge import KnowledgeError

# DOBBY instalado como app de Chrome o Edge: sin barra de título, con los botones de la ventana encima
# de la página (window-controls-overlay). El color es el fondo oscuro de DOBBY.
MANIFEST = {"id": "/", "name": "DOBBY", "short_name": "DOBBY", "description": "Tu organizador digital y compañero de ideas.",
            "start_url": "/", "scope": "/", "display": "standalone", "display_override": ["window-controls-overlay"],
            "background_color": "#141516", "theme_color": "#141516",
            "icons": [{"src": "/dobby-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/dobby-512.png", "sizes": "512x512", "type": "image/png"}]}
from workbench.memory import MemoryRequestError, MemoryService
from workbench.memory_review import MemoryReview
from workbench.mobile import MobileSync
from workbench.notices import Notices
from workbench import apps as dobby_apps
from workbench.message_cleanup import clean_message
from workbench.version import VersionTracker
from workbench.desktop import DesktopLifecycle

ROOT = Path(__file__).resolve().parent
# AI work outside the chat (0.1.53): Dobby in the corner follows it and its failures go to logs/tareas.log, like the chat's.
AI_TASKS = {"/api/jobs/insight": "Empleo · qué harías", "/api/jobs/company": "Empleo · de qué va la empresa", "/api/jobs/rate": "Empleo · ¿me conviene?",
            "/api/jobs/cv/for": "Empleo · CV para la plaza",
            "/api/jobs/search/propose": "Empleo · criterios de búsqueda", "/api/jobs/materials/review": "LinkedIn · material del post",
            "/api/jobs/profile/propose": "Empleo · tu perfil con IA"}
TASK_ID = re.compile(r"(tarea-)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
VERSION_TRACKER = VersionTracker(ROOT)
DESKTOP_LOCK = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, store, csrf, chat=None, **kwargs):
        self.store, self.csrf, self.chat = store, csrf, chat
        super().__init__(*args, **kwargs)

    def chat_service(self):
        if self.chat is None:
            self.chat = getattr(self.server, "workbench_chat", None)
        if self.chat is None:
            self.chat = ChatService(self.store)
            self.server.workbench_chat = self.chat
        return self.chat

    def connections_service(self):
        service = getattr(self.server, "workbench_connections", None)
        if service is None:
            service = Connections(self.store, self.chat_service(), ROOT / ".env")
            self.server.workbench_connections = service
        return service

    def jobs_service(self):
        service = getattr(self.server, "workbench_jobs", None)
        if service is None:
            service = JobSearch(self.store, self.chat_service(), Path(self.store.path).parent / "empleo")
            self.server.workbench_jobs = service
            service.memory_review = self.memory_review_service()
        return service

    def desktop_service(self):
        with DESKTOP_LOCK:
            if not hasattr(self.server, "workbench_desktop"):
                self.server.workbench_desktop = DesktopLifecycle(self.server, ROOT)
            return self.server.workbench_desktop

    def linkedin_redirect(self):
        # LinkedIn accepts http only for localhost; it must match the URL registered in the owner's app exactly.
        return f"http://localhost:{self.server.server_address[1]}/api/linkedin/callback"

    def redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format, *args):
        # Avoid logging task text, query strings, or private note content.
        pass

    def memory_service(self):
        service = getattr(self.server, "workbench_memory", None)
        if service is None:
            service = MemoryService(self.store)
            self.server.workbench_memory = service
        return service

    def dobby_actions_service(self):
        """Acciones de DOBBY. The Empleo and memory services are only built when an action needs them."""
        with DESKTOP_LOCK:
            service = getattr(self.server, "workbench_dobby_actions", None)
            if service is None:
                service = DobbyActions(self.store, self.jobs_service, self.memory_service)
                self.server.workbench_dobby_actions = service
            return service

    def imports_service(self):
        """Tus chats de ChatGPT y Claude: importación, búsqueda y revisión mensual."""
        service = getattr(self.server, "workbench_imports", None)
        if service is None:
            jobs, actions = self.jobs_service(), self.dobby_actions_service
            with DESKTOP_LOCK:
                service = getattr(self.server, "workbench_imports", None)
                if service is None:
                    service = ChatImports(jobs, actions, jobs.region.local)
                    self.server.workbench_imports = jobs.imports = service
        return service

    def mobile_service(self):
        # DOBBY en el celular y el estilo de cada sección (workbench/mobile.py).
        # Empleo is built before taking the lock: building it takes the same lock (memory review) and would wait forever.
        jobs, chat = self.jobs_service(), self.chat_service()
        with DESKTOP_LOCK:
            service = getattr(self.server, "workbench_mobile", None)
            if service is None:
                service = MobileSync(self.store, jobs, ROOT, Path(self.store.path).parent, chat=chat)
                self.server.workbench_mobile = service
            return service

    def notices_service(self):
        # Avisos de DOBBY (0.1.71, workbench/notices.py): ordered by urgency; the phone folder gets a copy for Muse.
        jobs, mobile = self.jobs_service(), self.mobile_service()
        with DESKTOP_LOCK:
            service = getattr(self.server, "workbench_notices", None)
            if service is None:
                service = Notices(self.store, jobs, mobile)
                self.server.workbench_notices = mobile.notices = service
            return service

    def memory_review_service(self):
        with DESKTOP_LOCK:
            service=getattr(self.server,"workbench_memory_review",None)
            if service is None:
                service=MemoryReview(self.store)
                self.server.workbench_memory_review=service
            return service

    def ai_task(self, path, data, work):
        """One AI job of Empleo or LinkedIn (0.1.53): Dobby in the corner sees it working, and a failure is logged with
        the same task id the page shows, like a failed chat. The page sends its id; otherwise one is made here."""
        chat, label = self.chat_service(), AI_TASKS[path]
        sent = self.headers.get("X-Dobby-Task", "")
        task = sent if TASK_ID.fullmatch(sent or "") else str(uuid.uuid4())
        provider = data.get("provider") if data.get("provider") in PROVIDERS else None
        owned = chat.activity.start(task, label, provider=provider, source="empleo")
        try:
            result = work()
        except ProposalPendingError:
            if owned:
                chat.activity.finish(task, "cancelled")  # The same proposal is still running: not a failure.
            raise
        except Exception as error:
            kind = failure_kind(error)
            log_failure(task, provider, kind, error, label)
            if owned:
                chat.activity.finish(task, "cancelled" if kind == "cancelled" else "error", provider=provider, message=str(error) if isinstance(error, (ChatError, ValueError)) else None)
            if isinstance(error, ChatError):
                raise ChatError(str(error), error.status, {**error.payload, "kind": kind, "provider": provider, "task_id": task}) from error
            # A choice that is not valid (400) or a fault of DOBBY (500): no kind of AI failure, but the same task id.
            status, public = ((400, str(error)) if isinstance(error, (ValueError, TypeError, KeyError))
                              else (500, "No se pudo completar la operación. Los datos anteriores se conservan."))
            raise ChatError(public, status, {"task_id": task}) from error
        if owned:
            chat.activity.finish(task, "ok", provider=result.get("provider") if isinstance(result, dict) else provider, message=label + " terminó.")
        return result

    def reply(self, status, data, mime="application/json; charset=utf-8", headers=None):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode("utf-8")
        if mime.startswith(("application/json", "text/html", "text/javascript", "application/manifest+json")) and b"{{" in body:
            # 0.1.100: the names this person chose (identity.py) go into texts that say the owner, the assistant, free mode.
            text = body.decode("utf-8")
            body = (names.fill_json(text) if "json" in mime else names.fill(text)).encode("utf-8")
        extra = dict(headers or {})
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", extra.pop("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"))
        for name, value in extra.items():  # 0.1.88: a CV's PDF downloads with its own name.
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def valid_host(self):
        port = self.server.server_address[1]
        return self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def do_GET(self):
        path = urlsplit(self.path).path
        # Dobby in the corner waits on /api/activity and the window asks where he is: never hold up closing DOBBY.
        if path.startswith("/api/") and path not in {"/api/version", "/api/desktop/status", "/api/activity", "/api/desktop/corner"}:
            with self.desktop_service().operation() as accepted:
                if not accepted:
                    return self.reply(503, {"error": "DOBBY se está cerrando. Vuelve a abrirlo desde el icono."})
                return self._get_request()
        return self._get_request()

    def _get_request(self):
        if not self.valid_host():
            return self.reply(403, {"error": "Host no permitido."})
        parsed = urlsplit(self.path)
        try:
            if parsed.path == "/":
                # Not called "html": that name would hide the html module in all of do_GET and break the LinkedIn page.
                source = ROOT / "static/index.html"
                content = source.read_bytes()
                index = content.decode("utf-8-sig")
                return self.reply(200, VERSION_TRACKER.inject(index, source=source, source_bytes=content).replace("__CSRF__", self.csrf).encode("utf-8"), "text/html; charset=utf-8")
            if parsed.path == "/esquina":
                # Dobby en la esquina (0.1.53): the page of the little window that floats over the other apps.
                source = ROOT / "static/esquina.html"
                content = source.read_bytes()
                return self.reply(200, VERSION_TRACKER.inject(content.decode("utf-8-sig"), source=source, source_bytes=content).replace("__CSRF__", self.csrf).encode("utf-8"),
                                  "text/html; charset=utf-8")
            assets = {"/app.js": "text/javascript", "/style.css": "text/css", "/themes.css": "text/css", "/theme.js": "text/javascript",
                      "/dobby-mascota.js": "text/javascript", "/esquina.js": "text/javascript", "/esquina.css": "text/css",
                      "/region.js": "text/javascript", "/album.js": "text/javascript", "/racha.css": "text/css", "/arte-racha.css": "text/css",
                      # 0.1.76: PDF.js (Mozilla, Apache-2.0) turns a PDF into photos for a LinkedIn post, in this PC.
                      "/vendor/pdfjs/pdf.min.mjs": "text/javascript", "/vendor/pdfjs/pdf.worker.min.mjs": "text/javascript"}
            if parsed.path in {"/dobby-mascota.js", "/dobby-logo.png", "/dobby-sprites.png", "/dobby-espera.png"} and not (ROOT / "static" / parsed.path[1:]).is_file():
                # Without the mascot's files the page still works: it shows the state as text.
                return self.reply(404, {"error": "No encontrado."})
            if parsed.path in assets:
                content = (ROOT / "static" / parsed.path[1:]).read_bytes()
                if parsed.path == "/app.js":
                    content = VERSION_TRACKER.inject(content.decode("utf-8-sig"), source=ROOT / "static/app.js", source_bytes=content).encode("utf-8")
                return self.reply(200, content, assets[parsed.path] + "; charset=utf-8")
            if parsed.path == "/manifest.webmanifest":
                return self.reply(200, json.dumps(MANIFEST, ensure_ascii=False).encode("utf-8"), "application/manifest+json; charset=utf-8")
            if parsed.path == "/sw.js":
                return self.reply(200, (ROOT / "static/sw.js").read_bytes(), "text/javascript; charset=utf-8")
            # The logo of the header and the mascot's sprite sheets (0.1.52; what he does while waiting, 0.1.59).
            if parsed.path in {"/dobby-192.png", "/dobby-512.png", "/dobby-logo.png", "/dobby-sprites.png", "/dobby-espera.png"}:
                return self.reply(200, (ROOT / "static" / parsed.path[1:]).read_bytes(), "image/png")
            card_art = re.fullmatch(r"/ilustraciones/cartas/[0-9]{2}-(?:normal|cromatica)\.webp", parsed.path)
            if card_art:
                image = ROOT / "static" / parsed.path[1:]
                if not image.is_file():
                    return self.reply(404, {"error": "Ilustración pendiente."})
                return self.reply(200, image.read_bytes(), "image/webp")
            if parsed.path in {"/ilustraciones/racha-poses.webp", "/ilustraciones/callejon-pc.webp"}:
                return self.reply(200, (ROOT / "static" / parsed.path[1:]).read_bytes(), "image/webp")
            if parsed.path == "/favicon.ico":
                # The same icon as the desktop shortcut, so DOBBY's tab is easy to find.
                return self.reply(200, (ROOT / "static/dobby.ico").read_bytes(), "image/x-icon")
            if parsed.path == "/api/desktop/status":
                return self.reply(200, self.desktop_service().status())
            if parsed.path == "/api/activity":
                # What the AIs are doing now; Dobby in the corner also learns here if it was asked to leave.
                query, activity = parse_qs(parsed.query), self.chat_service().activity
                from_corner = query.get("esquina", [""])[0] == "1"
                if from_corner:
                    self.server.corner_seen = time.monotonic()
                    # 0.1.54: the corner waits here for the next change instead of asking every second, so its Dobby
                    # reacts at once. While an AI works it comes back each second for the new status text.
                    since = query.get("since", [""])[0]
                    if since.isdigit() and not getattr(self.server, "corner_close", False):
                        try:
                            wait = min(8.0, max(0.0, float(query.get("wait", ["0"])[0])))
                        except ValueError:
                            wait = 0.0
                        activity.wait(int(since), min(wait, 1.0) if activity.view()["working"] else wait)
                    self.server.corner_seen = time.monotonic()
                view = self.chat_service().activity_view()
                if from_corner:
                    view["close"] = bool(getattr(self.server, "corner_close", False))
                    self.server.corner_close = False
                    if view["close"]:
                        self.server.corner_seen = None  # It leaves now: the window can bring Dobby back at once (0.1.55).
                return self.reply(200, view)
            if parsed.path == "/api/desktop/corner":
                # Where Dobby lives (chat, corner or hidden) and whether the little window is there.
                return self.reply(200, corner.status(seen=getattr(self.server, "corner_seen", None)))
            if parsed.path == "/api/desktop/window":
                return self.reply(200, window.status())
            if parsed.path == "/api/version":
                return self.reply(200, VERSION_TRACKER.status())
            if parsed.path == "/api/jobs/cv/file":
                # 0.1.88: a CV of the list. PDF to download (or see, with ver=1); HTML only to see, without scripts.
                query = parse_qs(parsed.query)
                kind = "html" if query.get("kind", ["pdf"])[0] == "html" else "pdf"
                try:
                    source, name, mime = self.jobs_service().cvs.file(query.get("id", [""])[0], kind)
                except ValueError as error:
                    return self.reply(404, {"error": str(error)})
                shown = kind == "html" or query.get("ver", [""])[0] == "1"
                headers = {"Content-Disposition": ("inline" if shown else "attachment") + "; filename*=UTF-8''" + quote(name)}
                if kind == "html":
                    headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
                return self.reply(200, source.read_bytes(), mime, headers)
            if parsed.path == "/api/linkedin/schedule/calendar":
                identity = parse_qs(parsed.query).get("id", [""])[0]
                return self.reply(200, self.jobs_service().posts.calendar(identity))
            if parsed.path == "/api/state":
                return self.reply(200, {"projects": self.store.projects(include_general=True), "providers": (AUTOMATIC, *PROVIDERS), "modes": (AUTOMATIC, *MODES),
                                        "custom_modes": self.store.modes.list(), "mode_groups": self.store.modes.groups(), "diagnostics": diagnostics()})
            if parsed.path == "/api/setup":
                # 0.1.100: the setup screen and Ajustes: the names and how each AI is connected (never a key).
                return self.reply(200, {"identity": names.view(), **self.connections_service().view()})
            if parsed.path == "/api/chat/config":
                requested = parse_qs(parsed.query).get("provider", [AUTOMATIC])[0]
                return self.reply(200, self.chat_service().config(requested))
            if parsed.path == "/api/chat/usage":
                return self.reply(200, self.chat_service().usage())
            if parsed.path == "/api/connections/computer":
                # 0.1.83: is Computer Use on in the Codex app? Reads its plugin list; no model, no turn.
                return self.reply(200, self.chat_service().computer_status())
            if parsed.path == "/api/connections/tools":
                # Conexiones · Herramientas: every tool of every connection, with its switch (capabilities.py).
                from workbench import capabilities
                return self.reply(200, capabilities.board(self.store))
            if parsed.path == "/api/stats/weekly":
                # Weekly figures per model; the same data is written to data/estadisticas.
                return self.reply(200, self.chat_service().weekly_stats())
            if parsed.path == "/api/jobs/state":
                return self.reply(200, self.jobs_service().state(parse_qs(parsed.query).get("all", ["0"])[0] == "1"))
            if parsed.path == "/api/region":
                return self.reply(200, self.store.region.prefs)
            if parsed.path == "/api/appearance":
                return self.reply(200, self.mobile_service().appearance() or {})
            if parsed.path == "/api/mobile/status":
                self.notices_service()  # So the status already says whether Muse's file is written.
                return self.reply(200, self.mobile_service().status())
            if parsed.path == "/api/notices":
                return self.reply(200, self.notices_service().state())
            if parsed.path == "/api/apps":  # 0.1.72: one line per app for its tile on the desk.
                return self.reply(200, self.notices_service().apps())
            if parsed.path == "/api/game/state":
                # Racha y monedas (job_game.py). The same JSON a phone version will read.
                return self.reply(200, {**self.jobs_service().game.state(), "region": region.of(self.store).prefs})
            if parsed.path == "/api/jobs/materials":
                return self.reply(200, self.jobs_service().materials.state(parse_qs(parsed.query).get("draft_id", [""])[0]))
            if parsed.path.startswith("/api/jobs/materials/image/"):
                mime, content = self.jobs_service().materials.image_content(parsed.path.removeprefix("/api/jobs/materials/image/"))
                return self.reply(200, content, mime)
            if parsed.path.startswith("/api/jobs/photos/"):
                self.jobs_service()
                mime, content = linkedin_media.photo_content(self.store, parsed.path.removeprefix("/api/jobs/photos/"))
                return self.reply(200, content, mime)
            if parsed.path == "/api/linkedin/connect":
                return self.redirect(self.jobs_service().linkedin_auth_url(self.linkedin_redirect()))
            if parsed.path == "/api/linkedin/callback":
                query = parse_qs(parsed.query)
                try:
                    if "error" in query:
                        raise JobError("LinkedIn no dio el permiso: " + query.get("error_description", query["error"])[0])
                    self.jobs_service().linkedin_callback(query.get("code", [""])[0], query.get("state", [""])[0], self.linkedin_redirect())
                    message = "LinkedIn quedó conectado. Ya puedes cerrar esta pestaña y volver a DOBBY."
                except JobError as error:
                    message = str(error)
                except Exception:
                    traceback.print_exc()
                    message = "DOBBY falló al terminar la conexión con LinkedIn. El detalle quedó en la ventana negra de DOBBY."
                page = ('<!doctype html><html lang="es"><meta charset="utf-8"><title>DOBBY · LinkedIn</title>'
                        '<link rel="stylesheet" href="/themes.css"><link rel="stylesheet" href="/style.css"><script src="/theme.js"></script><body class="callback-page"><p>' + html.escape(message) + '</p></body></html>')
                return self.reply(200, page.encode("utf-8"), "text/html; charset=utf-8")
            if parsed.path == "/api/imports":
                return self.reply(200, self.imports_service().state())
            if parsed.path == "/api/imports/search":
                return self.reply(200, self.imports_service().search(parse_qs(parsed.query).get("q", [""])[0]))
            if parsed.path == "/api/imports/chat":
                query = parse_qs(parsed.query)
                return self.reply(200, self.imports_service().conversation(query.get("provider", [""])[0], query.get("id", [""])[0]))
            if parsed.path == "/api/self":
                # The exact card «free mode» receives, so the owner can read what DOBBY is told about itself.
                project = parse_qs(parsed.query).get("project_id", [None])[0]
                return self.reply(200, {"name": self_knowledge.ELF_NAME, "stage": self_knowledge.STAGE,
                                        "card": self.chat_service().self_card(int(project) if project else None)})
            if parsed.path == "/api/chat/progress":
                return self.reply(200, self.chat_service().progress(parse_qs(parsed.query).get("id", [""])[0]))
            attachment_path = parsed.path.split("/")
            if len(attachment_path) == 5 and attachment_path[1:3] == ["api", "attachments"] and attachment_path[4] == "content":
                project = int(parse_qs(parsed.query).get("project_id", ["0"])[0])
                data, mime = self.chat_service().attachments.image_content(project, attachment_path[3])
                return self.reply(200, data, mime)
            # 0.1.68: instructions and files of a project, and another chat as reference.
            if parsed.path == "/api/project/knowledge":
                return self.reply(200, self.store.knowledge.state(int(parse_qs(parsed.query).get("project_id", ["0"])[0])))
            if parsed.path == "/api/project/file":
                query = parse_qs(parsed.query)
                return self.reply(200, self.store.knowledge.read(int(query.get("project_id", ["0"])[0]), query.get("id", [""])[0]))
            if parsed.path == "/api/chat/reference":
                return self.reply(200, self.chat_service().reference_outline(parse_qs(parsed.query).get("conversation_id", [""])[0]))
            if parsed.path in {"/api/chat/conversations", "/api/chat/history"}:
                query = parse_qs(parsed.query)
                project = int(query.get("project_id", ["0"])[0])
                if parsed.path.endswith("conversations"):
                    return self.reply(200, {"items": self.chat_service().conversations(project)})
                return self.reply(200, self.chat_service().history(project, query.get("conversation_id", [None])[0]))
            if parsed.path in {"/api/notes", "/api/history"}:
                project = int(parse_qs(parsed.query).get("project_id", ["0"])[0])
                result = self.store.notes(project) if parsed.path.endswith("notes") else self.store.history(project)
                return self.reply(200, {"items": result})
            return self.reply(404, {"error": "No encontrado."})
        except ChatError as error:
            return self.reply(error.status, {"error": str(error), **error.payload})
        except AttachmentError as error:
            return self.reply(error.status, {"error": str(error), "code": "invalid_attachment"})
        except KnowledgeError as error:
            return self.reply(error.status, {"error": str(error), "code": "project_knowledge"})
        except (ValueError, TypeError) as error:
            return self.reply(400, {"error": str(error)})
        except Exception:
            # Never leave the browser with an empty response; the detail goes to DOBBY's console window.
            traceback.print_exc()
            return self.reply(500, {"error": "No se pudo completar la operación. El detalle quedó en la ventana negra de DOBBY."})

    def do_POST(self):
        if urlsplit(self.path).path == "/api/desktop/stop":
            return self._post_request()
        with self.desktop_service().operation() as accepted:
            if not accepted:
                return self.reply(503, {"error": "DOBBY se está cerrando. Vuelve a abrirlo desde el icono."})
            return self._post_request()

    def _post_request(self):
        port = self.server.server_address[1]
        origin = self.headers.get("Origin")
        if not self.valid_host() or self.headers.get("X-Workbench-Token") != self.csrf or (
            origin and origin not in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
        ):
            return self.reply(403, {"error": "Solicitud local no autorizada."})
        try:
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                raise ValueError("Se requiere JSON.")
            size = int(self.headers.get("Content-Length", "0"))
            path = urlsplit(self.path).path
            upload = path in {"/api/attachments", "/api/jobs/photos", "/api/jobs/materials/upload", "/api/project/files", "/api/jobs/cvs/add"}
            maximum = MAX_UPLOAD_BODY if upload else 262144
            if not 0 < size <= maximum:
                return self.reply(413, {"error": "El archivo supera el límite de carga de 8 MiB." if upload else "La solicitud debe ocupar como máximo 256 KB."})
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("La solicitud debe ser un objeto.")

            def text(name, default=None):
                value = data.get(name, default)
                if not isinstance(value, str):
                    raise ValueError(f"El campo {name} debe ser texto.")
                return value

            def integer(name, nullable=False):
                value = data.get(name)
                if nullable and value is None:
                    return None
                if type(value) is not int:
                    raise ValueError(f"El campo {name} debe ser un entero.")
                return value

            path = urlsplit(self.path).path
            if path == "/api/desktop/stop":
                desktop = self.desktop_service()
                if not desktop.begin_stop():
                    # Only AI questions waiting for the owner, and he said in the launcher to close anyway:
                    # each one is answered «Detener» and DOBBY closes when those chats end.
                    if data.get("answer_waiting") is True and desktop.waiting_only():
                        desktop.stop_when_answered(self.chat_service().elf.approvals.stop_waiting)
                        return self.reply(200, {"stopping": True, "answered": True})
                    return self.reply(409, {"error": "DOBBY está terminando una tarea. Espera a que acabe antes de cerrarlo o reiniciarlo."})
                try:
                    return self.reply(200, {"stopping": True})
                finally:
                    desktop.shutdown_async()
            elif path == "/api/desktop/install-window":
                result = window.open_installer(ROOT)
            elif path == "/api/desktop/open-window":
                result = window.launch(ROOT, port)
            elif path == "/api/desktop/shortcut":
                result = window.make_shortcut(ROOT, port)
            elif path == "/api/desktop/reopen":
                result = window.reopen(ROOT, port)
            elif path == "/api/desktop/close":
                result = window.close_dobby(ROOT, port)
            elif path == "/api/desktop/open-in-browser":
                # A normal browser tab, where Chrome and Edge offer "Instalar DOBBY"; nothing else is opened.
                url = f"http://127.0.0.1:{port}/" + ("?instalar=1" if data.get("install") is True else "")
                result = {"opened": bool(webbrowser.open(url, new=2))}
            elif path == "/api/chat":
                # In free mode, what the acceptance already allows (a pending LinkedIn topic) is done now.
                result = self.dobby_actions_service().automatic(self.chat_service().send(data))
            elif path == "/api/chat/rating":
                result = self.chat_service().rate(data)
            elif path == "/api/setup/identity":
                result = {"identity": names.save(self.store, data, finish=data.get("finish") is True)}
            elif path == "/api/setup/key/test":
                result = self.connections_service().test(data)
            elif path == "/api/setup/key":
                result = self.connections_service().save_key(data)
            elif path == "/api/setup/key/remove":
                result = self.connections_service().remove_key(data)
            elif path == "/api/setup/method":
                result = self.connections_service().set_method(data)
            elif path in ("/api/connections/tools", "/api/connections/tools/reset"):
                from workbench import capabilities
                if path.endswith("/reset"):
                    provider = data.get("provider")
                    if provider is not None and provider not in capabilities.FEATURES:
                        raise ValueError("Esa conexión no existe.")
                    result = capabilities.reset(self.store, provider)
                else:
                    result = capabilities.set_switch(self.store, data.get("provider"), data.get("feature"), data.get("enabled"))
            elif path == "/api/gemini/usage":
                from workbench.gemini_client import open_usage
                result = open_usage(ROOT)
            elif path == "/api/claude/login":
                from workbench.claude_client import open_login
                result = open_login(ROOT)
            elif path == "/api/dobby/action":
                result = self.dobby_actions_service().act(data)
            elif path == "/api/imports/scan":
                result = self.imports_service().start_scan()
            elif path == "/api/imports/settings":
                result = self.imports_service().save_settings(data)
            elif path == "/api/imports/reminder":
                result = self.imports_service().hide_reminder()
            elif path == "/api/imports/review":
                result = self.imports_service().start_review("manual", data.get("chats"))
            elif path == "/api/imports/action":
                result = self.imports_service().act(data)
            elif path == "/api/elf/decision":
                result = self.chat_service().elf_decision(data)
            elif path == "/api/elf/activate":
                result = self.chat_service().elf_activate(data)
            elif path in ("/api/elf/stop", "/api/chat/stop"):
                result = self.chat_service().stop(data)
            elif path == "/api/elf/undo":
                result = self.chat_service().elf_undo(data)
            elif path == "/api/message/clean":
                result = clean_message(text("task"))
            elif path == "/api/attachments":
                result = {"item": self.chat_service().attachments.upload(data)}
            elif path == "/api/memory/suggest":
                result = self.memory_service().suggest(data)
            elif path == "/api/memory/save":
                result = self.memory_service().save(data)
            elif path in {"/api/memory/review", "/api/memory/review/settings", "/api/memory/review/dismiss"}:
                review = self.memory_review_service()
                result = (review.settings(data) if path.endswith("/settings") else review.dismiss(data) if path.endswith("/dismiss") else review.review(data))
            elif path == "/api/chat/plan":
                result = self.chat_service().plan(data)
            elif path == "/api/jobs/run":
                result = self.jobs_service().start("manual")
            elif path == "/api/jobs/search/propose":
                result = self.ai_task(path, data, lambda: self.jobs_service().search_assistant.propose(data))
            elif path == "/api/jobs/profile/propose":
                result = self.ai_task(path, data, lambda: self.jobs_service().profile_builder.propose(data))
            elif path == "/api/jobs/profile/save":
                result = self.jobs_service().profile_builder.save(data)
            elif path == "/api/jobs/insight":
                result = self.ai_task(path, data, lambda: self.jobs_service().insights.insight(data))
            elif path == "/api/jobs/company":
                result = self.ai_task(path, data, lambda: self.jobs_service().insights.company(data))
            elif path == "/api/jobs/rate":  # «¿Me conviene esta plaza?» (0.1.84).
                result = self.ai_task(path, data, lambda: self.jobs_service().insights.rate(data))
            elif path == "/api/jobs/cv/for":  # «CV para esta plaza» (0.1.88): a CV of the list, or a new one.
                result = self.ai_task(path, data, lambda: self.jobs_service().cvs.for_vacancy(data))
            elif path == "/api/jobs/cvs/add":
                result = self.jobs_service().cvs.add(data)
            elif path == "/api/jobs/cvs/bullets":  # 0.1.104: «Elegir viñetas» (no AI: just reading and printing again).
                result = self.jobs_service().cvs.bullets(text("id"))
            elif path == "/api/jobs/cvs/choose":
                result = self.jobs_service().cvs.choose(data)
            elif path == "/api/jobs/cvs/update":
                result = self.jobs_service().cvs.update(data)
            elif path in {"/api/jobs/cvs/remove", "/api/jobs/cvs/restore"}:
                result = self.jobs_service().cvs.remove(text("id"), path.endswith("/remove"))
            elif path == "/api/jobs/materials/review":
                result = self.ai_task(path, data, lambda: self.jobs_service().materials.review(data))
            elif path == "/api/activity/seen":
                ids = data.get("ids")
                if ids is not None and (not isinstance(ids, list) or not all(isinstance(item, str) for item in ids)):
                    raise ValueError("ids debe ser una lista de textos.")
                conversation = data.get("conversation_id")
                self.chat_service().activity.seen(ids, conversation if isinstance(conversation, str) else None)
                result = {"ok": True}
            elif path == "/api/desktop/corner":
                # Where Dobby lives (0.1.54): «place» chat, corner or off. To the corner it opens (or shows) the little
                # window; elsewhere the window says goodbye and leaves. «left»: the corner itself sent him back.
                # Before 0.1.54 the window sent «open» and «close»: they still mean corner and chat.
                action = data.get("action")
                place = {"open": "corner", "close": "chat"}.get(action) or data.get("place")
                if action not in ("place", "left", "open", "close") or place not in corner.PLACES:
                    raise ValueError("Dobby puede estar en el chat, en la esquina u oculto.")
                status = corner.status(seen=getattr(self.server, "corner_seen", None))
                if place == "corner":
                    self.server.corner_close = False
                    corner.launch(ROOT, port)  # Outside Windows it says why, and Dobby stays where he was.
                    corner.save_place(place)
                    result = {**corner.status(seen=getattr(self.server, "corner_seen", None)), "opened": True}
                else:
                    corner.save_place(place)
                    closing = action != "left" and status["open"]
                    if action == "left":
                        self.server.corner_seen = None  # The corner already said goodbye and is closing.
                    if closing:
                        self.server.corner_close = True
                        self.chat_service().activity.poke()  # The corner is waiting for news: it learns now.
                    result = {**corner.status(seen=getattr(self.server, "corner_seen", None)), "closing": closing}
            elif path == "/api/desktop/window-closed":
                # 0.1.58: DOBBY's window closed, so Dobby leaves the corner too (also if it is still starting).
                # His place stays «corner»: the window brings him back when it opens again.
                status = corner.status(seen=getattr(self.server, "corner_seen", None))
                closing = bool(status["open"] or status["starting"])
                if closing:
                    self.server.corner_close = True
                    self.chat_service().activity.poke()  # The corner is waiting for news: it learns now.
                result = {"closing": closing, "place": status["place"]}
            elif path == "/api/desktop/open-chat":
                # From the corner: open DOBBY's window on that conversation (the page takes it with take-open).
                self.server.pending_open = {"project_id": integer("project_id"), "conversation_id": text("conversation_id")}
                try:
                    result = window.launch(ROOT, port)
                except ValueError as error:
                    result = {"opened": False, "reason": str(error)}
            elif path == "/api/desktop/take-open":
                result = {"open": getattr(self.server, "pending_open", None)}
                self.server.pending_open = None
            elif path == "/api/jobs/search/preferences":
                result = self.jobs_service().save_search_preferences(data)
            elif path == "/api/jobs/keys":
                result = self.jobs_service().save_keys(data)
            elif path == "/api/jobs/vacancy":
                result = self.jobs_service().update_vacancy(text("id"), text("state"), text("note", ""))
            elif path == "/api/jobs/application":
                result = self.jobs_service().add_application(data)
            elif path == "/api/game/album":
                result = self.jobs_service().game.album_action(text("action"), text("ref"))
            elif path == "/api/game/reward":
                result = self.jobs_service().game.save_reward(data)
            elif path == "/api/game/reward/delete":
                result = self.jobs_service().game.delete_reward(text("id"))
            elif path == "/api/game/redeem":
                result = self.jobs_service().game.redeem(data)
            elif path == "/api/game/undo":
                result = self.jobs_service().game.undo(text("id"))
            elif path == "/api/game/rules":
                result = self.jobs_service().game.save_rules(data)
            elif path == "/api/game/task":  # Tareas que dan monedas (0.1.72).
                result = self.jobs_service().game.save_task(data)
            elif path == "/api/game/task/delete":
                result = self.jobs_service().game.delete_task(text("id"))
            elif path == "/api/game/task/done":
                result = self.jobs_service().game.do_task(text("id"))
            elif path == "/api/game/section":  # Secciones de tareas (0.1.80).
                result = self.jobs_service().game.save_section(data)
            elif path == "/api/game/section/delete":
                result = self.jobs_service().game.delete_section(text("id"))
            elif path == "/api/apps/open":  # 0.1.72: one app alone, in a Chrome or Edge app window.
                result = dobby_apps.open_app(text("app"), self.server.server_address[1])
            elif path == "/api/apps/shortcut":
                result = dobby_apps.make_shortcut(text("app"), ROOT)
            elif path == "/api/region":
                result = self.store.region.save(data)
            elif path == "/api/appearance":
                result = self.mobile_service().save_appearance(data)
            elif path == "/api/mobile/activate":
                result = self.mobile_service().activate(text("folder", ""))
            elif path == "/api/mobile/deactivate":
                result = self.mobile_service().deactivate()
            elif path == "/api/mobile/url":
                result = self.mobile_service().save_url(text("url", ""))
            elif path == "/api/mobile/own-app":
                result = self.mobile_service().save_own_app(text("url", ""))
            elif path == "/api/mobile/own-app/build":
                result = self.mobile_service().build_own_app(text("folder", ""))
            elif path == "/api/mobile/sync":
                result = self.mobile_service().sync(force=True)
            elif path == "/api/mobile/chats":
                result = self.mobile_service().share_chats(data.get("on"))
            elif path == "/api/mobile/muse":
                self.notices_service()
                result = self.mobile_service().muse(data.get("on"))
            elif path == "/api/jobs/draft":
                result = {"draft": self.jobs_service().draft(text("kind"), data.get("vacancy_id"), data.get("project_id"))}
            elif path == "/api/jobs/draft/text":
                result = self.jobs_service().edits.save(text("id"), data.get("text"))
            elif path == "/api/jobs/draft/ask":
                result = self.jobs_service().edits.ask(text("id"), data.get("instruction"), data.get("text"), data.get("fresh", False))
            elif path == "/api/jobs/draft/undo":
                result = self.jobs_service().edits.undo(text("id"))
            elif path in {"/api/jobs/draft/delete", "/api/jobs/draft/restore"}:
                result = self.jobs_service().set_draft_deleted(text("id"), path.endswith("/delete"))
            elif path == "/api/jobs/photos":
                self.jobs_service()
                result = {"image": linkedin_media.add_photo(self.store, data, self.jobs_service()._now())}
            elif path == "/api/jobs/photos/remove":
                result = linkedin_media.remove_photo(self.store, text("draft_id"), text("image_id"))
            elif path in {"/api/jobs/materials/upload", "/api/jobs/materials/remove", "/api/jobs/materials/review", "/api/jobs/materials/apply", "/api/jobs/materials/photo"}:
                materials = self.jobs_service().materials
                action = path.rsplit("/", 1)[1]
                result = getattr(materials, "promote" if action == "photo" else action)(data)
            elif path == "/api/jobs/project/archive":
                result = self.jobs_service().archive_project(text("project_id"), data.get("archived"))
            elif path == "/api/linkedin/profile":
                result = self.jobs_service().save_linkedin_profile(text("url"))
            elif path == "/api/jobs/project/context":
                result = self.jobs_service().editorial.save_context(data)
            elif path == "/api/jobs/project/add":
                result = self.jobs_service().editorial.add_project(text("title"), text("summary"))
            elif path == "/api/jobs/monthly/settings":
                result = self.jobs_service().monthly.save(data)
            elif path == "/api/jobs/monthly/review":
                result = self.jobs_service().monthly.start()
            elif path == "/api/linkedin/review":
                result = self.jobs_service().editorial.review_post(text("draft_id"), text("text"))
            elif path == "/api/linkedin/schedule/preview":
                result = self.jobs_service().posts.preview(data)
            elif path == "/api/linkedin/schedule":
                result = self.jobs_service().posts.confirm(data)
            elif path == "/api/linkedin/schedule/cancel":
                result = self.jobs_service().posts.cancel(text("id"))
            elif path == "/api/linkedin/publish":
                result = self.jobs_service().linkedin_publish(text("draft_id"), text("text"), data.get("confirmed"), data.get("image_ids"), account_revision=text("account_revision", ""))
            elif path == "/api/linkedin/disconnect":
                result = self.jobs_service().linkedin_disconnect()
            elif path == "/api/local/warm":
                result = {"loading": self.chat_service().warm_local_model()}
            elif path == "/api/projects/pin":
                result = self.store.set_pinned(integer("id"), data.get("pinned") is True)
            elif path == "/api/projects":
                result = {"id": self.store.create_project(text("name"), text("goal"), integer("parent_id") if data.get("parent_id") is not None else None)}
                self.memory_review_service().register_project(result["id"])
            elif path == "/api/projects/update":
                result = self.store.update_project(integer("id"), text("name"), text("goal"))
            elif path == "/api/projects/move":
                result = self.store.move_project(integer("id"), integer("parent_id") if data.get("parent_id") is not None else None)
            elif path == "/api/projects/mode":
                result = self.store.set_project_mode(integer("id"), text("mode", ""))
            elif path == "/api/modes":
                group = ({"group_id": integer("group_id") if data["group_id"] is not None else None} if "group_id" in data else {})
                result = self.store.modes.save(text("name"), text("rules"), text("icon", ""), integer("id") if data.get("id") is not None else None, **group)
            elif path == "/api/modes/group":  # Grupos de modos (0.1.82).
                result = self.store.modes.save_group(text("name"), text("icon", ""), integer("id") if data.get("id") is not None else None)
            elif path == "/api/modes/group/delete":
                result = self.store.modes.delete_group(integer("id"))
            elif path == "/api/modes/delete":
                result = self.store.modes.delete(integer("id"))
            elif path == "/api/project/instructions":
                result = self.store.knowledge.save_instructions(integer("project_id"), text("text"))
            elif path == "/api/project/files":
                result = self.store.knowledge.upload(integer("project_id"), text("folder", ""), text("name"), text("data_base64"))
            elif path == "/api/project/note":
                result = self.store.knowledge.save_note(integer("project_id"), data.get("id"), text("folder", ""), text("name"), text("text"))
            elif path == "/api/project/files/update":
                result = self.store.knowledge.update(integer("project_id"), text("id"), data.get("folder"), data.get("name"), data.get("enabled"))
            elif path == "/api/project/files/delete":
                result = self.store.knowledge.delete(integer("project_id"), text("id"))
            elif path == "/api/project/folder":
                action, knowledge = text("action"), self.store.knowledge
                if action == "rename":
                    result = knowledge.rename_folder(integer("project_id"), text("folder"), text("new_folder", ""))
                elif action == "delete":
                    result = knowledge.delete_folder(integer("project_id"), text("folder"))
                elif action == "enable":
                    result = knowledge.set_folder_enabled(integer("project_id"), text("folder", ""), data.get("enabled"))
                else:
                    raise ValueError("Esa acción de carpeta no existe.")
            elif path == "/api/chat/move":
                result = self.chat_service().move_conversation(text("conversation_id"), integer("project_id"), data.get("draft_attachment_ids", []))
            elif path == "/api/notes":
                approved = data.get("approved", False)
                if type(approved) is not bool:
                    raise ValueError("approved debe ser verdadero o falso.")
                result = {"id": self.store.save_note(integer("project_id", True), text("title"), text("body"), approved, integer("id", True), data.get("always_use"), category=data.get("category"), subgroup=data.get("subgroup"),project_relevance=data.get("project_relevance"))}
            elif path == "/api/notes/delete":
                self.store.delete_note(integer("id"))
                result = {"ok": True}
            elif path == "/api/suggest":
                result = {"items": self.store.suggest_notes(integer("project_id"), text("task"))}
            elif path in {"/api/prepare", "/api/save"}:
                note_ids = data.get("note_ids", [])
                if not isinstance(note_ids, list) or any(type(i) is not int for i in note_ids):
                    raise ValueError("La selección de notas no es válida.")
                packet = self.store.prepare(integer("project_id"), text("task"), text("mode", AUTOMATIC), text("provider", AUTOMATIC), note_ids, text("details", ""), text("memory_mode", "auto"), memory_context.conversation_query(self.store, integer("project_id"), data.get("conversation_id"), text("task")) if text("memory_mode", "auto") == "auto" else "")
                result = packet if path.endswith("prepare") else {"id": self.store.save_packet(text("id"), packet)}
            elif path == "/api/response":
                self.store.record_response(text("id"), text("response"), integer("rating", True))
                result = {"ok": True}
            else:
                return self.reply(404, {"error": "No encontrado."})
            return self.reply(200, result)
        except ChatError as error:
            return self.reply(error.status, {"error": str(error), **error.payload})
        except AttachmentError as error:
            return self.reply(error.status, {"error": str(error), "code": "invalid_attachment"})
        except KnowledgeError as error:
            return self.reply(error.status, {"error": str(error), "code": "project_knowledge"})
        except MemoryRequestError as error:
            return self.reply(error.status, {"error": str(error), "code": error.code})
        except ActionError as error:
            return self.reply(409, {"error": str(error), "code": "dobby_action"})
        except ProposalPendingError as error:
            return self.reply(409, {"error": str(error), "code": "proposal_pending"})
        except (ValueError, TypeError, KeyError) as error:
            return self.reply(400, {"error": str(error)})
        except Exception:
            return self.reply(500, {"error": "No se pudo completar la operación. Los datos anteriores se conservan."})


def ollama_terminal(chat, title, program, parents):
    """A terminal showed up: if Ollama opened it, start Ollama again without windows (once per session)."""
    if local_model.opened_by_ollama(title, program, parents) and callable(getattr(chat.classifier, "repair", None)):
        chat.classifier.repair("abría terminales al cargar el modelo")


def make_server(port=8765, database=None):
    store = Store(database or ROOT / "data/workbench.sqlite3")
    store.seed()
    store.region = region.Region(store)
    names.load(store)  # 0.1.100: before the chat, so its first texts already carry the chosen names.
    chat = ChatService(store)
    server = ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, store=store, csrf=secrets.token_urlsafe(32), chat=chat))
    server.chat = chat
    server.workbench_jobs = server.jobs = JobSearch(store, chat, Path(store.path).parent / "empleo")
    server.workbench_memory_review=server.jobs.memory_review=MemoryReview(store)
    # Tus chats de ChatGPT y Claude: the 5-minute cycle of Empleo looks in Descargas and starts the monthly review.
    server.workbench_memory = MemoryService(store)
    server.workbench_dobby_actions = DobbyActions(store, lambda: server.workbench_jobs, lambda: server.workbench_memory)
    server.workbench_imports = server.jobs.imports = ChatImports(server.jobs, lambda: server.workbench_dobby_actions, server.jobs.region.local)
    server.workbench_mobile = MobileSync(store, server.jobs, ROOT, Path(store.path).parent, chat=chat)
    # Avisos de DOBBY (0.1.71): the page shows them on opening; the phone sync leaves a copy for Muse in Drive.
    server.workbench_notices = server.workbench_mobile.notices = Notices(store, server.jobs, server.workbench_mobile)
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="DOBBY local")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--database", type=Path)
    args = parser.parse_args()
    server = make_server(args.port, args.database)
    # Failed tasks: what failed and its technical cause, with the task id the chat shows (logs/tareas.log).
    start_task_log(ROOT / "logs")
    print(f"DOBBY: http://127.0.0.1:{server.server_address[1]}", flush=True)
    print("Ctrl+C para detener. El chat usa los inicios de sesión oficiales de Codex y Claude Code.", flush=True)
    if callable(getattr(server.chat.providers.get("Claude"), "update_program", None)):
        threading.Thread(target=server.chat.providers["Claude"].update_program, name="dobby-claude-update", daemon=True).start()
    # Lunes 9:00 (hora local): busca vacantes; si DOBBY estaba cerrado, lo hace al abrirlo.
    server.jobs.start_scheduler()
    server.jobs.posts.start()
    # DOBBY en el celular (0.1.63): cada minuto lee lo del celular y deja la app y los datos en Google Drive.
    # 0.1.98: the phone's «Reiniciar DOBBY», and by itself 2 h after a new version is saved, uses «Reabrir ahora».
    server.workbench_mobile.reopen = lambda: window.reopen(ROOT, server.server_address[1])
    server.workbench_mobile.start()
    # Terminals that open and close by themselves (0.1.54): which program opened each one goes to logs/terminales.log.
    # 0.1.55: they came from Ollama started without a console. DOBBY starts it again hidden: on opening, if it was left
    # by an older DOBBY or a program that is gone, and if one of its terminals still shows up.
    console_watch.start(ROOT / "logs", listeners=[partial(ollama_terminal, server.chat)])
    if callable(getattr(server.chat.classifier, "check_stray", None)):
        threading.Thread(target=server.chat.classifier.check_stray, name="dobby-ollama-revisar", daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.chat.activity.close()  # Nobody keeps waiting for news of the corner.
        server.jobs.stop()
        server.workbench_mobile.stop()
        server.server_close()

