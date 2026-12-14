"""Ventana propia de DOBBY: sin Windows real, sin pywebview y sin abrir procesos."""
import ctypes
import io
import subprocess
import unittest
from pathlib import Path

from workbench import window

ROOT = Path(__file__).resolve().parents[1]


class FakeDwm:
    def __init__(self):
        self.calls = []

    def DwmSetWindowAttribute(self, hwnd, attribute, value, size):
        self.calls.append((hwnd.value, attribute, ctypes.cast(value, ctypes.POINTER(ctypes.c_int)).contents.value))
        return 0


class WindowTests(unittest.TestCase):
    def test_title_bar_takes_dobby_colours(self):
        dwm = FakeDwm()
        window.paint_title_bar(1234, "dark", dwm, type("NoTheme", (), {"SetWindowThemeAttribute": lambda *a: 0})())
        values = {attribute: value for _, attribute, value in dwm.calls}
        self.assertEqual(values[window.CAPTION], 0x00161514)  # #141516, the page background.
        self.assertEqual(values[window.BORDER], 0x00161514)
        self.assertEqual(values[window.DARK_MODE], 1)
        self.assertEqual(values[window.BACKDROP], 1)  # No Mica: it would hide the colour.
        self.assertEqual(values[window.TEXT], 0x00161514)  # No visible name in the bar.
        hidden = []
        class FakeTheme:
            def SetWindowThemeAttribute(self, hwnd, kind, options, size):
                hidden.append((kind, ctypes.cast(options, ctypes.POINTER(window.NonClientOptions)).contents.flags))
        window.paint_title_bar(1234, "dark", FakeDwm(), FakeTheme())
        self.assertEqual(hidden, [(1, window.NO_CAPTION | window.NO_ICON)])  # Neither name nor logo; buttons stay.
        dwm = FakeDwm(); window.paint_title_bar(1234, "light", dwm, FakeTheme())
        self.assertEqual({a: v for _, a, v in dwm.calls}[window.CAPTION], 0x00F8F8F7)

    def test_the_page_can_only_use_its_title_bar(self):
        api = window.Api()
        self.assertFalse(api.title_bar("dark"))  # Before the window exists nothing happens.
        self.assertEqual([name for name in dir(api) if not name.startswith("_")],
                         ["close", "fullscreen", "maximized", "minimize", "resize_to", "title_bar", "toggle_maximize"])

    def test_dragging_an_edge_keeps_the_opposite_side(self):
        import sys, types, enum
        class FixPoint(enum.Flag):
            NORTH = enum.auto(); WEST = enum.auto(); EAST = enum.auto(); SOUTH = enum.auto()
        fake = types.ModuleType("webview.window"); fake.FixPoint = FixPoint
        sys.modules.setdefault("webview", types.ModuleType("webview")); sys.modules["webview.window"] = fake
        try:
            calls = []
            api = window.Api(); api._window = type("W", (), {"resize": lambda self, w, h, fix: calls.append((w, h, fix))})()
            api._zoomed = lambda: False
            api.resize_to(1000, 300, "top-left")
            self.assertEqual(calls[-1], (1000, window.MIN_SIZE[1], FixPoint.EAST | FixPoint.SOUTH))
            api.resize_to(900, 700, "bottom-right")
            self.assertEqual(calls[-1], (900, 700, FixPoint.WEST | FixPoint.NORTH))
            api._zoomed = lambda: True
            self.assertFalse(api.resize_to(900, 700, "right"))  # Maximized windows do not resize by their edges.
        finally:
            del sys.modules["webview.window"]
            if not hasattr(sys.modules.get("webview"), "create_window"):
                sys.modules.pop("webview", None)

    def test_installer_opens_a_visible_window_and_reopen_a_hidden_launcher(self):
        calls = []
        popen = lambda command, **options: calls.append((command, options))
        self.assertEqual(window.open_installer(ROOT, popen, "nt"), {"opened": True})
        self.assertTrue(calls[0][0][2].endswith("instalar-ventana.cmd"))
        self.assertEqual(calls[0][1]["creationflags"], getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        self.assertEqual(window.reopen(ROOT, 8765, popen, "nt"), {"reopening": True})
        command = calls[1][0]
        self.assertIn("-Reiniciar", command); self.assertIn("-SinVentana", command)
        self.assertEqual(command[command.index("-Puerto") + 1], "8765")
        self.assertTrue(calls[1][1]["creationflags"] & getattr(subprocess, "CREATE_NO_WINDOW", 0) == getattr(subprocess, "CREATE_NO_WINDOW", 0))
        with self.assertRaises(ValueError):
            window.reopen(ROOT, 8765, popen, "posix")
        self.assertEqual(window.make_shortcut(ROOT, 8765, popen, "nt"), {"saved": True})
        self.assertIn("-Acceso", calls[2][0]); self.assertIn("-SinVentana", calls[2][0]); self.assertNotIn("-Reiniciar", calls[2][0])
        # «Cerrar DOBBY» in the corner: the hidden launcher stops it, and nothing else.
        self.assertEqual(window.close_dobby(ROOT, 8765, popen, "nt"), {"closing": True})
        self.assertIn("-Detener", calls[3][0]); self.assertNotIn("-Reiniciar", calls[3][0]); self.assertNotIn("-Acceso", calls[3][0])
        with self.assertRaises(ValueError):
            window.close_dobby(ROOT, 8765, popen, "posix")

    def test_closing_the_window_tells_dobby_to_leave_the_corner(self):
        calls = []
        def opener(request, timeout):
            calls.append(request)
            if isinstance(request, str):  # The page, for its local guard.
                return io.BytesIO(b'<html><meta name="workbench-token" content="abc-123"></html>')
            return io.BytesIO(b'{"closing": true, "place": "corner"}')
        self.assertTrue(window.tell_closed(8765, opener))
        self.assertEqual(calls[0], "http://127.0.0.1:8765/")
        sent = calls[1]
        self.assertEqual((sent.full_url, sent.get_method(), sent.get_header("X-workbench-token")),
                         ("http://127.0.0.1:8765/api/desktop/window-closed", "POST", "abc-123"))
        # DOBBY closing too, or a page without the guard: nothing is sent and nothing breaks.
        def down(request, timeout):
            raise ConnectionRefusedError()
        self.assertFalse(window.tell_closed(8765, down))
        self.assertFalse(window.tell_closed(8765, lambda request, timeout: io.BytesIO(b"<html></html>")))

    def test_launch_reports_why_the_window_did_not_open(self):
        import tempfile
        class Done:
            def __init__(self, code, text, options):
                options["stderr"].write(text); options["stderr"].flush(); self.code = code
            def poll(self):
                return self.code
        with tempfile.TemporaryDirectory() as root:
            started = []
            def popen(command, **options):
                started.append(command); return Done(1, "Traceback\nWebView2Exception: falta el motor\n", options)
            with self.assertRaisesRegex(ValueError, "falta el motor"):
                window.launch(root, 8765, popen, wait=1, python="python.exe")
            self.assertEqual(started[0], ["python.exe", "-m", "workbench.window", "--port", "8765"])
            missing = lambda command, **options: Done(3, "", options)
            with self.assertRaisesRegex(ValueError, "Instalar ventana propia"):
                window.launch(root, 8765, missing, wait=1)
            running = lambda command, **options: type("Running", (), {"poll": lambda self: None})()
            self.assertEqual(window.launch(root, 8765, running, wait=0.3), {"opened": True})

    def test_first_opening_is_two_fifths_wide_and_later_ones_remember(self):
        import tempfile, json
        self.assertEqual(window.first_size(1920, 1040), {"width": 768, "height": 853, "x": 576, "y": 93})
        self.assertEqual(window.first_size(1280, 680)["width"], 720)  # Never narrower than the minimum.
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            self.assertEqual(window.saved_place(folder, 1920, 1040)["width"], 768)
            (folder / "ventana.json").write_text(json.dumps({"width": 1000, "height": 700, "x": 100, "y": 50}))
            self.assertEqual(window.saved_place(folder, 1920, 1040), {"width": 1000, "height": 700, "x": 100, "y": 50})
            (folder / "ventana.json").write_text(json.dumps({"width": 1000, "height": 700, "x": 5000, "y": 50}))  # Screen that is gone.
            self.assertEqual(window.saved_place(folder, 1920, 1040)["x"], 576)

    def test_without_pywebview_the_window_says_so_and_the_launcher_falls_back(self):
        import builtins
        real = builtins.__import__
        def no_webview(name, *args, **kwargs):
            if name == "webview":
                raise ImportError(name)
            return real(name, *args, **kwargs)
        builtins.__import__ = no_webview
        try:
            self.assertEqual(window.main(["--port", "8765"]), 3)
        finally:
            builtins.__import__ = real
        script = (ROOT / "abrir-dobby.ps1").read_text(encoding="utf-8")
        self.assertLess(script.index("if(Open-DobbyOwnWindow)"), script.index("if($Native)"))
        self.assertLess(script.index("if($Native)"), script.index("if($Installed)"))
        self.assertIn("/api/desktop/open-window", script)  # The icon asks the running DOBBY, like the Ajustes button.
        # Python's error text on stderr must not stop the icon (Windows PowerShell made it a failure in 0.1.43).
        check = script[script.index("function Get-DobbyNativeWindow"):script.index("function Open-DobbyWindow")]
        self.assertNotIn("2>$null", check); self.assertIn("-Wait -PassThru", check); self.assertIn("catch {return $null}", check)


if __name__ == "__main__":
    unittest.main()


class BringBackTests(unittest.TestCase):
    """0.1.56: an open DOBBY is shown without un-maximizing it, and its log keeps what happened to it."""

    def test_a_minimized_window_is_restored_and_a_maximized_one_stays_maximized(self):
        import tempfile
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / "ventana.hwnd").write_text("77", encoding="ascii")
            for iconic, expected in ((True, 9), (False, 5)):
                shown = []
                user32 = SimpleNamespace(IsWindow=lambda hwnd: True, IsIconic=lambda hwnd, iconic=iconic: iconic,
                                         ShowWindow=lambda hwnd, how: shown.append(how), SetForegroundWindow=lambda hwnd: True)
                self.assertTrue(window.bring_back(folder, user32))
                self.assertEqual(shown, [expected])
            self.assertFalse(window.bring_back(folder / "otra", user32))

    def test_the_log_of_the_window_keeps_growing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            window.note("uno", folder)
            window.note("dos", folder)
            lines = (Path(folder) / "logs" / "ventana.log").read_text(encoding="utf-8").splitlines()
            self.assertEqual([line[20:] for line in lines], ["uno", "dos"])


class FakeStore:
    def __init__(self, fail=False):
        self.values, self.closed, self.fail = [], False, fail

    def set(self, pid, text):
        if self.fail:
            raise OSError("sin almacén")
        self.values.append((pid, text))

    def clear(self, pid):
        self.values.append((pid, None))

    def close(self):
        self.closed = True


class FakeUser32:
    def __init__(self):
        self.sent = []

    def GetSystemMetrics(self, metric):
        return {11: 32, 49: 16}[metric]

    def LoadImageW(self, module, path, kind, width, height, flags):
        return 1000 + width

    def SendMessageW(self, hwnd, message, kind, handle):
        self.sent.append((hwnd, message, kind, handle))


class TaskbarTests(unittest.TestCase):
    """0.1.70: the taskbar button shows DOBBY's logo, not Windows' generic icon."""

    def test_the_window_says_which_app_it_is_its_icon_and_how_to_open_it_again(self):
        store, user32, lines = FakeStore(), FakeUser32(), []
        self.assertTrue(window.set_taskbar_identity(4321, ROOT, store, user32, lines.append))
        values = dict(store.values)
        self.assertEqual([pid for pid, _ in store.values], [window.APP_MODEL_ID, window.RELAUNCH_ICON, window.RELAUNCH_COMMAND, window.RELAUNCH_NAME])
        self.assertEqual(values[window.APP_MODEL_ID], window.APP_ID)
        self.assertEqual(values[window.RELAUNCH_ICON], str(ROOT / "static" / "dobby-app.ico") + ",0")
        self.assertIn("abrir-dobby.ps1", values[window.RELAUNCH_COMMAND])
        self.assertTrue(values[window.RELAUNCH_COMMAND].endswith(" -Abrir"))
        self.assertEqual(values[window.RELAUNCH_NAME], "DOBBY")
        self.assertTrue(store.closed)
        # Big and small icon of the window, from the logo file.
        self.assertEqual(user32.sent, [(4321, window.WM_SETICON, window.ICON_BIG, 1032), (4321, window.WM_SETICON, window.ICON_SMALL, 1016)])
        self.assertEqual(lines, [])
        self.assertTrue((ROOT / "static" / "dobby-app.ico").is_file())

    def test_a_failure_is_written_down_and_never_stops_the_window(self):
        store, user32, lines = FakeStore(fail=True), FakeUser32(), []
        self.assertFalse(window.set_taskbar_identity(4321, ROOT, store, user32, lines.append))
        self.assertTrue(store.closed)
        self.assertIn("barra de tareas", lines[0])
        self.assertEqual(len(user32.sent), 2)  # The window icon still changes.

    def test_closing_clears_what_the_window_told_windows(self):
        store = FakeStore()
        self.assertTrue(window.clear_taskbar_identity(4321, store))
        self.assertEqual(sorted(pid for pid, _ in store.values), sorted(pid for pid, _ in window.taskbar_details()))
        self.assertTrue(all(text is None for _, text in store.values))
        self.assertTrue(store.closed)
