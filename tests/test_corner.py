"""Dobby en la esquina (0.1.53): actividad de las IA, la ventanita, sus rutas y los fallos de Empleo.
0.1.54: dónde vive Dobby, la forma de la ventana, el dictado sin panel y la espera de novedades.

Sin Windows real, sin pywebview y sin abrir procesos: las partes de Windows se prueban con dobles.
"""
import contextlib
import io
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from app import Handler
from test_chat import FakeProvider
from workbench import chat as chat_module, corner
from workbench.activity import Activity
from workbench.chat import ChatError, ChatService
from workbench.core import Store
from workbench.search_assistant import ProposalPendingError


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class ActivityTests(unittest.TestCase):
    def test_states_follow_the_order_of_chatgpt_pets_and_the_newest_first(self):
        clock = Clock()
        board = Activity(clock)
        for name in ("a", "b", "c", "d"):
            board.start(name, "Tarea " + name)
            clock.now += 1
        board.finish("a", "ok", message="Hecho")
        board.finish("b", "error", message="Falló")
        view = board.view(lambda task_id: {"state": "needs_input", "question": "Claude quiere: Cambiar app.py"} if task_id == "c" else None)
        self.assertEqual([task["state"] for task in view["tasks"]], ["needs_input", "blocked", "ready", "running"])
        self.assertEqual(view["tasks"][0]["question"], "Claude quiere: Cambiar app.py")
        self.assertTrue(view["working"])
        self.assertEqual(view["last"]["outcome"], "error")

    def test_a_cancelled_task_leaves_and_a_seen_one_too_but_the_last_outcome_stays(self):
        board = Activity(Clock())
        self.assertTrue(board.start("a", "Uno", conversation_id="c1"))
        self.assertFalse(board.start("a", "Otra vez"))  # The same send twice: the first keeps it.
        board.start("b", "Dos")
        board.finish("b", "cancelled")
        board.finish("a", "ok")
        serial = board.view()["last"]["serial"]
        board.seen(conversation_id="c1")
        view = board.view()
        self.assertEqual(view["tasks"], [])
        self.assertEqual((view["last"]["outcome"], view["last"]["serial"]), ("ok", serial))

    def test_finished_tasks_expire_after_half_an_hour(self):
        clock = Clock()
        board = Activity(clock)
        board.start("a", "Uno")
        board.finish("a", "ok")
        clock.now += 1801
        self.assertEqual(board.view()["tasks"], [])

    def test_choosing_the_ai_is_work_and_the_send_takes_it_over(self):
        clock = Clock()
        board = Activity(clock)
        self.assertTrue(board.start("a", "Hola", planning=True, status="Eligiendo a quién enviarlo…"))
        self.assertEqual(board.view()["tasks"][0]["status"], "Eligiendo a quién enviarlo…")
        self.assertFalse(board.start("a", "Hola", planning=True))  # The same plan twice.
        board.ask("a", "Queda poca cuota: confirma en DOBBY si lo envías.")
        self.assertEqual(board.view()["top"], "needs_input")
        self.assertTrue(board.start("a", "Hola", provider="ChatGPT"))  # The send owns it now: it can end it.
        self.assertFalse(board.start("a", "Hola"))
        task = board.view()["tasks"][0]
        self.assertEqual((task["state"], task["provider"], "status" in task, "question" in task), ("running", "ChatGPT", False, False))
        board.start("b", "Nunca se envió", planning=True)
        clock.now += 181
        self.assertEqual([task["id"] for task in board.view()["tasks"]], ["a"])  # Planned and never sent: it leaves.

    def test_the_corner_waits_for_news_and_wakes_on_a_change_a_poke_or_closing(self):
        board = Activity()
        serial = board.view()["serial"]
        started = time.monotonic()
        self.assertEqual(board.wait(serial, 0.05), serial)  # Nothing new: back after the time.
        self.assertGreaterEqual(time.monotonic() - started, 0.04)
        for wake in (lambda: board.start("a", "Uno"), board.poke, board.close):
            threading.Timer(0.05, wake).start()
            started = time.monotonic()
            board.wait(board.view()["serial"], 5)
            self.assertLess(time.monotonic() - started, 2, wake)


class ChatActivityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "corner.sqlite3")
        self.store.seed()
        self.provider = FakeProvider()
        self.chat = ChatService(self.store, self.provider)

    def spec(self, task="Hola"):
        return {"id": str(uuid.uuid4()), "conversation_id": str(uuid.uuid4()), "project_id": 1, "task": task, "provider": "ChatGPT"}

    def test_a_chat_shows_as_ready_with_its_conversation_and_a_failure_as_blocked(self):
        spec = self.spec("Explícame la fotosíntesis")
        self.chat.send(spec)
        [task] = self.chat.activity_view()["tasks"]
        self.assertEqual((task["state"], task["label"], task["provider"], task["conversation_id"]), ("ready", "Explícame la fotosíntesis", "ChatGPT", spec["conversation_id"]))
        self.provider.failure = ChatError("Codex no completó la respuesta.")
        failed = self.spec()
        with self.assertRaises(ChatError):
            self.chat.send(failed)
        self.assertEqual(self.chat.activity_view()["tasks"][0]["state"], "blocked")

    def test_a_running_answer_says_what_it_does_and_a_question_means_it_needs_carlos(self):
        spec = self.spec()
        seen = {}
        def complete(*args, **kwargs):
            self.chat._report(spec["id"], "ChatGPT está pensando…")
            seen["plain"] = self.chat.activity_view()["tasks"][0]
            with patch.object(self.chat.elf.approvals, "view", return_value={"permission": {"provider": "Claude", "title": "Cambiar app.py"}}):
                seen["asking"] = self.chat.activity_view()["tasks"][0]
            return FakeProvider.complete(self.provider, *args, **kwargs)
        self.provider.complete = complete
        self.chat.send(spec)
        self.assertEqual((seen["plain"]["state"], seen["plain"]["status"]), ("running", "ChatGPT está pensando…"))
        self.assertEqual((seen["asking"]["state"], seen["asking"]["question"]), ("needs_input", "Claude quiere: Cambiar app.py"))
        self.assertEqual(seen["asking"]["permission"]["title"], "Cambiar app.py")  # 0.1.56: answered from the corner too.

    def test_the_corner_gets_what_it_needs_to_answer_and_no_more(self):
        from workbench.chat import corner_permission
        asked = {"id": "p1", "provider": "Claude", "title": "Ejecutar un comando", "kind": "command", "command": "git status\n" * 400,
                 "warning": "Lo que haga un comando no se puede deshacer desde DOBBY.", "folder": "C:/x", "target": "",
                 "diff": [{"mark": "+", "text": "linea %d" % n} for n in range(12)], "secret": "no viaja"}
        short = corner_permission(asked)
        self.assertEqual((short["id"], short["kind"], short["folder"], len(short["command"]), len(short["diff"]), short["diff_cut"]),
                         ("p1", "command", True, 1200, 8, True))
        self.assertNotIn("secret", short)
        self.assertIsNone(short["target"])

    def test_choosing_the_ai_shows_in_the_corner_before_the_answer(self):
        spec, seen = self.spec(), {}
        original = self.chat._preflight
        def preflight(request, packet):
            seen["task"] = self.chat.activity_view()["tasks"][0]
            return original(request, packet)
        with patch.object(self.chat, "_preflight", preflight):
            self.chat.plan(spec)
        self.assertEqual((seen["task"]["state"], seen["task"]["status"]), ("running", "Eligiendo a quién enviarlo…"))
        self.chat.send(spec)
        [task] = self.chat.activity_view()["tasks"]  # The same task: the send took it over and ended it.
        self.assertEqual((task["id"], task["state"]), (spec["id"], "ready"))
        self.provider.failure = ChatError("Sin sesión de Codex.", 401)
        with patch.object(self.chat, "_preflight", side_effect=ChatError("Sin sesión de Codex.", 401)):
            with self.assertRaises(ChatError):
                self.chat.plan(self.spec())
        self.assertEqual(self.chat.activity_view()["tasks"][0]["state"], "blocked")

    def test_the_quota_question_is_not_left_in_the_list(self):
        self.provider.quota_info["limits"]["buckets"][0]["primary"].update(used_percent=95, remaining_percent=5)
        with self.assertRaises(ChatError) as caught:
            self.chat.send({**self.spec(), "provider": "Automático"})
        self.assertEqual(caught.exception.payload["code"], "quota_confirmation_required")
        self.assertEqual(self.chat.activity_view()["tasks"], [])


class CornerWindowTests(unittest.TestCase):
    def test_it_starts_in_the_bottom_right_corner_and_remembers_where_carlos_left_it(self):
        self.assertEqual(corner.first_place(1920, 1080, (300, 300)), {"x": 1604, "y": 724})
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / "esquina.json").write_text(json.dumps({"x": 40, "y": 50}), encoding="utf-8")
            self.assertEqual(corner.saved_place(folder, 1920, 1080), {"x": 40, "y": 50})
            # Dobby is at the bottom of his window: dragged to the top of the screen, the window goes above it.
            (folder / "esquina.json").write_text(json.dumps({"x": 40, "y": -300}), encoding="utf-8")
            self.assertEqual(corner.saved_place(folder, 1920, 1080), {"x": 40, "y": -300})
            (folder / "esquina.json").write_text(json.dumps({"x": 5000, "y": 50}), encoding="utf-8")  # Another, bigger screen.
            self.assertEqual(corner.saved_place(folder, 1920, 1080), corner.first_place(1920, 1080))
            # 0.1.55: the window shrinks to what it shows, so its bottom right corner is what is kept.
            (folder / "esquina.json").write_text(json.dumps({"right": 1900, "bottom": 1000}), encoding="utf-8")
            self.assertEqual(corner.saved_place(folder, 1920, 1080), {"x": 1900 - corner.SIZE[0], "y": 1000 - corner.SIZE[1]})

    def test_dobby_lives_in_one_place_chosen_by_carlos(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            self.assertEqual(corner.read_place(folder), ("chat", False))  # Never chosen: beside the box to write.
            corner.save_place("corner", folder)
            self.assertEqual(corner.read_place(folder), ("corner", True))
            with self.assertRaises(ValueError):
                corner.save_place("escritorio", folder)
            (folder / "dobby.json").write_text("{roto", encoding="utf-8")
            self.assertEqual(corner.read_place(folder), ("chat", False))
            clock = Clock()
            with patch.object(corner, "_launched", [clock.now - 3]):
                status = corner.status(folder, clock)
                self.assertEqual((status["open"], status["starting"]), (False, True))  # Just launched: on its way.
                clock.now += corner.STARTING_SECONDS
                self.assertFalse(corner.status(folder, clock)["starting"])
                self.assertTrue(corner.status(folder, clock, seen=clock.now - 2)["open"])  # Its page asked a moment ago.

    def test_the_window_is_cut_to_the_cards_the_bar_and_dobbys_outline(self):
        self.assertEqual(corner.merge_spans([[0, 2, 5], [1, 2, 5], [2, 2, 5], [2, 7, 9], [3, 7, 9], [5, 2, 5], [6, 4, 4]]),
                         [(2, 0, 5, 3), (7, 2, 9, 4), (2, 5, 5, 6)])
        frames = [[(0, 0, 10, 3)]]
        # A screen at 150 %: the page is 340 CSS pixels wide in a window of 510.
        boxes, rects = corner.shape_parts({"view": 340, "boxes": [[10, 20, 100, 40, 12], [0, 0, 0, 10, 0], [5, 5, 30, 30, 999]],
                                           "pet": {"x": 100, "y": 200, "frame": 0}}, 510, frames, 1.5)
        self.assertEqual(boxes, [(15, 30, 165, 90, 18), (8, 8, 52, 52, 22)])  # Empty ones out; a pill is a half circle.
        self.assertEqual(rects, [(150, 300, 160, 303)])
        # Measured at 100 % and drawn at 150 %, the outline grows too.
        self.assertEqual(corner.shape_parts({"view": 340, "pet": {"x": 0, "y": 0, "frame": 0}}, 510, frames, 1.0)[1], [(0, 0, 15, 4)])
        self.assertEqual(corner.shape_parts({"view": 340, "pet": {"x": 0, "y": 0, "frame": 7}}, 340, frames, 1.0)[1], [])
        self.assertEqual(corner.shape_parts({"view": 340, "pet": None}, 340), ([], []))

    def test_the_cut_goes_to_windows_as_one_region(self):
        calls = []
        class Function:  # Like a function of ctypes: it can be given a return type.
            def __init__(self, kind): self.kind, self.restype = kind, None
            def __call__(self, *args): calls.append((self.kind, args)); return len(calls)
        gdi = SimpleNamespace(CreateRectRgn=Function("rect"), CreateRoundRectRgn=Function("round"), ExtCreateRegion=Function("outline"),
                              CombineRgn=Function("combine"), DeleteObject=Function("delete"))
        windows = []
        user32 = SimpleNamespace(SetWindowRgn=lambda *args: windows.append(args) or 1)
        self.assertTrue(corner.apply_shape(42, [(0, 0, 100, 40, 12), (0, 50, 30, 60, 0)], [(10, 70, 20, 80)], gdi, user32))
        kinds = [kind for kind, _ in calls]
        self.assertEqual(kinds.count("combine"), 3)
        self.assertEqual(kinds.count("delete"), 3)  # The pieces are freed; the region itself now belongs to Windows.
        self.assertEqual(calls[1], ("round", (0, 0, 101, 41, 24, 24)))
        self.assertEqual(windows[0][0].value, 42)

    def test_no_button_in_the_taskbar(self):
        styles = {}
        user32 = SimpleNamespace(GetWindowLongPtrW=lambda hwnd, index: 0x40000 | 0x80000 | 0x8,
                                 SetWindowLongPtrW=lambda hwnd, index, value: styles.update({index: value}))
        self.assertTrue(corner.keep_off_taskbar(7, user32))
        # Tool window, no longer an app window nor layered (see_through needs a plain one); the rest kept.
        self.assertEqual(styles[corner.GWL_EXSTYLE], 0x80 | 0x8)

    def test_launch_runs_its_own_module_hidden_and_refuses_outside_windows(self):
        calls = []
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(corner.launch(root, 8765, popen=lambda *args, **kwargs: calls.append((args, kwargs))), {"opened": True})
            self.assertTrue((Path(root) / "logs" / "esquina.log").exists())
            with self.assertRaises(ValueError):
                corner.launch(root, 8765, system="posix")
        self.assertEqual(calls[0][0][0][1:], ["-m", "workbench.corner", "--port", "8765"])

    def test_voice_typing_presses_windows_h_and_the_shortcut_is_ctrl_alt_d(self):
        keys = []
        user32 = SimpleNamespace(keybd_event=lambda key, scan, flags, extra: keys.append((key, flags)))
        corner.press_voice_typing(user32)
        self.assertEqual(keys, [(0x5B, 0), (0x48, 0), (0x48, 2), (0x5B, 2)])
        pressed, messages = [], [corner.WM_HOTKEY, 0x0012]
        def get_message(reference, *args):
            if not messages:
                return 0
            reference._obj.message = messages.pop(0)
            return 1
        registered = []
        user32 = SimpleNamespace(RegisterHotKey=lambda *args: registered.append(args) or True, GetMessageW=get_message)
        self.assertTrue(corner.listen_shortcut(lambda: pressed.append(True), user32))
        self.assertEqual((registered[0][2], registered[0][3], pressed), (corner.MOD_CONTROL | corner.MOD_ALT | corner.MOD_NOREPEAT, corner.VK_D, [True]))
        busy = SimpleNamespace(RegisterHotKey=lambda *args: False)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(corner.listen_shortcut(lambda: None, busy))  # Another program has it: Dobby stays, without shortcut.

    def test_dictation_lines_become_events_for_the_page(self):
        self.assertEqual(corner.dictation_event('\ufeff{"text":"hola Dobby"}\n'), {"text": "hola Dobby"})
        self.assertEqual(corner.dictation_event('{"error":"start","code":"privacy","extra":{"x":1}}'), {"error": "start", "code": "privacy"})
        self.assertIsNone(corner.dictation_event("Windows PowerShell"))
        self.assertIsNone(corner.dictation_event("[1, 2]"))

    def test_dictation_starts_once_hidden_listens_and_stops(self):
        started, events = [], []
        class Pipe(io.StringIO):
            def flush(self): pass
        class Process:
            def __init__(self, args, **options):
                started.append((args, options)); self.stdin = Pipe()
                self.stdout = io.StringIO('{"ready":true,"language":"es-MX"}\n{"listening":true}\n{"text":"hola"}\n')
                self.alive = True
            def poll(self): return None if self.alive else 0
        listener = corner.Listener(events.append, popen=Process, script=Path("dictado.ps1"))
        self.assertTrue(listener.listen())
        self.assertTrue(listener.listen())  # The second time it is already open: no new PowerShell.
        self.assertTrue(listener.stop())
        self.assertEqual(len(started), 1)
        args, options = started[0]
        self.assertEqual((Path(args[0]).name, args[-2:]), ("powershell.exe", ["-File", "dictado.ps1"]))
        self.assertEqual(options["creationflags"], getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0))
        process = listener._process
        self.assertEqual(process.stdin.getvalue(), "listen\nlisten\nstop\n")
        for _ in range(50):
            if len(events) >= 4:
                break
            time.sleep(0.02)
        self.assertEqual(events[:3], [{"ready": True, "language": "es-MX"}, {"listening": True}, {"text": "hola"}])
        listener.close()
        self.assertEqual(process.stdin.getvalue().splitlines()[-1], "quit")
        self.assertTrue(corner.DICTATION.is_file())
        script = corner.DICTATION.read_text(encoding="ascii")  # Windows PowerShell 5.1 reads plain ASCII without surprises.
        self.assertIn("SpeechRecognizer", script)
        self.assertNotIn("Invoke-Expression", script)

    def test_the_page_resizes_the_window_from_its_bottom_right_corner(self):
        class FixPoint:
            NORTH, SOUTH, EAST, WEST = 1, 2, 4, 8
        fake = types.ModuleType("webview.window"); fake.FixPoint = FixPoint
        added = "webview" not in sys.modules
        sys.modules.setdefault("webview", types.ModuleType("webview")); sys.modules["webview.window"] = fake
        try:
            resized = []
            api = corner.Api(Path("."))
            api._window = SimpleNamespace(width=300, height=300, resize=lambda *args: resized.append(args))
            api.fit(300, 900)
            self.assertEqual(resized, [(300, corner.LIMITS[1][1], FixPoint.SOUTH | FixPoint.EAST)])
        finally:
            del sys.modules["webview.window"]
            if added:
                sys.modules.pop("webview", None)


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.tmp.cleanup)
        # Where Dobby lives goes to this temporary folder, never to the real %LOCALAPPDATA%\DOBBY.
        environment = patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name})
        environment.start(); self.addCleanup(environment.stop)
        self.store = Store(Path(self.tmp.name) / "routes.sqlite3")
        self.store.seed()
        self.chat = ChatService(self.store, FakeProvider())
        self.server = SimpleNamespace(server_address=("127.0.0.1", 8765))
        self.log = []
        handler = logging.Handler(); handler.emit = lambda record: self.log.append(record.getMessage())
        chat_module.TASK_LOG.addHandler(handler); chat_module.TASK_LOG.setLevel(logging.INFO)
        self.addCleanup(chat_module.TASK_LOG.removeHandler, handler)

    def request(self, method, path, data=None, headers=None):
        body = json.dumps(data).encode() if data is not None else b""
        extra = "".join(f"{key}: {value}\r\n" for key, value in (headers or {}).items())
        raw = (f"{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n"
               f"X-Workbench-Token: test-token\r\n{extra}\r\n").encode() + body
        output = bytearray()
        sock = SimpleNamespace(makefile=lambda *_: io.BytesIO(raw), sendall=output.extend)
        Handler(sock, ("127.0.0.1", 1234), self.server, store=self.store, csrf="test-token", chat=self.chat)
        head, response = bytes(output).split(b"\r\n\r\n", 1)
        return int(head.split(b" ")[1]), response

    def test_the_corner_page_has_its_key_and_loads_dobby_before_its_script(self):
        code, page = self.request("GET", "/esquina")
        self.assertEqual(code, 200)
        self.assertIn(b'content="test-token"', page)
        self.assertLess(page.index(b'src="/dobby-mascota.js"'), page.index(b'src="/esquina.js"'))
        for name in ("/esquina.js", "/esquina.css"):
            self.assertEqual(self.request("GET", name)[0], 200, name)

    def test_dobby_goes_to_the_corner_and_back_and_the_goodbye_is_read_once(self):
        with patch("app.corner.launch", return_value={"opened": True}) as launch:
            code, body = self.request("POST", "/api/desktop/corner", {"action": "place", "place": "corner"})
        self.assertEqual((code, json.loads(body)["place"], launch.call_args[0][1]), (200, "corner", 8765))
        status = json.loads(self.request("GET", "/api/desktop/corner")[1])
        self.assertEqual((status["place"], status["chosen"]), ("corner", True))
        self.request("GET", "/api/activity?esquina=1")  # The corner's page asks: it is open.
        reply = json.loads(self.request("POST", "/api/desktop/corner", {"action": "place", "place": "chat"})[1])
        self.assertEqual((reply["place"], reply["closing"]), ("chat", True))
        self.assertTrue(json.loads(self.request("GET", "/api/activity?esquina=1")[1])["close"])
        # 0.1.55: once it got the goodbye it no longer counts as open, so Dobby comes back to the chat with one click.
        self.assertFalse(json.loads(self.request("GET", "/api/desktop/corner")[1])["open"])
        self.assertFalse(json.loads(self.request("GET", "/api/activity?esquina=1")[1])["close"])
        self.assertNotIn("close", json.loads(self.request("GET", "/api/activity")[1]))
        # «Volver al chat» from the corner itself: it already said goodbye, nobody has to tell it.
        reply = json.loads(self.request("POST", "/api/desktop/corner", {"action": "left", "place": "chat"})[1])
        self.assertFalse(reply["closing"])
        self.assertFalse(json.loads(self.request("GET", "/api/desktop/corner")[1])["open"])
        self.assertFalse(json.loads(self.request("GET", "/api/activity?esquina=1")[1])["close"])
        self.assertEqual(json.loads(self.request("POST", "/api/desktop/corner", {"action": "place", "place": "off"})[1])["place"], "off")
        self.assertEqual(self.request("POST", "/api/desktop/corner", {"action": "place", "place": "techo"})[0], 400)

    def test_closing_dobbys_window_sends_him_away_from_the_corner_and_keeps_his_place(self):
        with patch("app.corner.launch", return_value={"opened": True}), patch.object(corner, "_launched", [0]):
            self.request("POST", "/api/desktop/corner", {"action": "place", "place": "corner"})
            # No corner yet: nothing to tell, and the next corner is not sent away.
            self.assertFalse(json.loads(self.request("POST", "/api/desktop/window-closed", {})[1])["closing"])
            self.assertFalse(json.loads(self.request("GET", "/api/activity?esquina=1")[1])["close"])
            # The corner is there (it just asked): it hears the goodbye once.
            reply = json.loads(self.request("POST", "/api/desktop/window-closed", {})[1])
            self.assertEqual(reply, {"closing": True, "place": "corner"})
            self.assertTrue(json.loads(self.request("GET", "/api/activity?esquina=1")[1])["close"])
            status = json.loads(self.request("GET", "/api/desktop/corner")[1])
            self.assertEqual((status["place"], status["open"]), ("corner", False))  # He comes back with the window.

    def test_where_the_corner_cannot_open_dobby_stays_where_he_was(self):
        with patch("app.corner.launch", side_effect=ValueError("Dobby en la esquina es para Windows, con la ventana propia instalada.")):
            code, body = self.request("POST", "/api/desktop/corner", {"action": "place", "place": "corner"})
        self.assertEqual((code, json.loads(body)["error"]), (400, "Dobby en la esquina es para Windows, con la ventana propia instalada."))
        self.assertEqual(json.loads(self.request("GET", "/api/desktop/corner")[1])["place"], "chat")
        with patch("app.corner.launch", return_value={"opened": True}):  # Before 0.1.54 the window said «open».
            self.assertEqual(json.loads(self.request("POST", "/api/desktop/corner", {"action": "open"})[1])["place"], "corner")

    def test_the_corner_waits_for_news_and_hears_a_change_at_once(self):
        serial = json.loads(self.request("GET", "/api/activity?esquina=1")[1])["serial"]
        started = time.monotonic()
        self.request("GET", f"/api/activity?esquina=1&since={serial}&wait=0.2")
        self.assertGreaterEqual(time.monotonic() - started, 0.15)  # Nothing new: it waited.
        threading.Timer(0.1, lambda: self.chat.activity.start("x", "Nueva")).start()
        started = time.monotonic()
        view = json.loads(self.request("GET", f"/api/activity?esquina=1&since={serial}&wait=8")[1])
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(view["tasks"][0]["id"], "x")
        threading.Timer(0.1, lambda: self.request("POST", "/api/desktop/corner", {"action": "place", "place": "chat"})).start()
        started = time.monotonic()
        self.assertEqual(json.loads(self.request("GET", f"/api/activity?esquina=1&since={view['serial']}&wait=0.5")[1])["serial"], view["serial"])
        self.assertLess(time.monotonic() - started, 3)  # Working: back within a second for the new status text.

    def test_open_in_dobby_leaves_the_conversation_for_the_main_window(self):
        with patch("app.window.launch", side_effect=ValueError("La ventana propia es para Windows.")):
            code, body = self.request("POST", "/api/desktop/open-chat", {"project_id": 1, "conversation_id": "c1"})
        self.assertEqual(json.loads(body)["opened"], False)
        self.assertEqual(json.loads(self.request("POST", "/api/desktop/take-open", {})[1]), {"open": {"project_id": 1, "conversation_id": "c1"}})
        self.assertEqual(json.loads(self.request("POST", "/api/desktop/take-open", {})[1]), {"open": None})

    def test_an_empleo_failure_keeps_the_page_task_id_its_kind_and_goes_to_the_log(self):
        def broken(data):
            raise ChatError("Codex no respondió a tiempo. Revisa la conexión y los límites de tu cuenta.", 504)
        task = "tarea-" + str(uuid.uuid4())
        with patch.object(Handler, "jobs_service", lambda self: SimpleNamespace(insights=SimpleNamespace(insight=broken))):
            code, body = self.request("POST", "/api/jobs/insight", {"ids": ["v1"]}, {"X-Dobby-Task": task})
        result = json.loads(body)
        self.assertEqual((code, result["kind"], result["task_id"]), (504, "timeout", task))
        self.assertTrue(self.log[0].startswith(f"tarea={task} proveedor=- tipo=timeout"), self.log[0])
        self.assertIn("Empleo · qué harías", self.log[0])
        self.assertEqual(self.chat.activity_view()["tasks"][0]["state"], "blocked")

    def test_an_empleo_choice_error_stays_400_and_a_pending_proposal_is_no_failure(self):
        def invalid(data):
            raise ValueError("Esa vacante no existe.")
        def pending(data):
            raise ProposalPendingError("La propuesta sigue en curso.")
        with patch.object(Handler, "jobs_service", lambda self: SimpleNamespace(insights=SimpleNamespace(company=invalid), search_assistant=SimpleNamespace(propose=pending))):
            code, body = self.request("POST", "/api/jobs/company", {"vacancy_id": "v1"}, {"X-Dobby-Task": "no es un id"})
            self.assertEqual((code, json.loads(body)["error"]), (400, "Esa vacante no existe."))
            self.assertNotIn("kind", json.loads(body))
            uuid.UUID(json.loads(body)["task_id"])  # A bad id from the page is replaced by a new one.
            code, body = self.request("POST", "/api/jobs/search/propose", {})
        self.assertEqual((code, json.loads(body).get("code")), (409, "proposal_pending"))
        self.assertEqual(len(self.log), 1)

    def test_seen_and_stop_routes(self):
        self.chat.activity.start("a", "Uno", conversation_id="c1")
        self.chat.activity.finish("a", "ok")
        self.assertEqual(self.request("POST", "/api/activity/seen", {"conversation_id": "c1"})[0], 200)
        self.assertEqual(self.chat.activity_view()["tasks"], [])
        self.assertEqual(self.request("POST", "/api/activity/seen", {"ids": "a"})[0], 400)
        task = str(uuid.uuid4())
        self.assertEqual(json.loads(self.request("POST", "/api/chat/stop", {"request_id": task})[1]), {"stopping": True})
        self.assertTrue(self.chat.elf.approvals.stopping(task))


if __name__ == "__main__":
    unittest.main()
