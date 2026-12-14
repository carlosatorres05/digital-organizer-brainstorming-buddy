"""Ventana propia de DOBBY en Windows, sin navegador.

Abre DOBBY en una ventana de Windows normal (con su icono en la barra de tareas) que usa el motor de
Edge que ya trae Windows (WebView2), a través del paquete pywebview. No es Chrome ni Edge abiertos:
no hay extensiones, menús ni barra de direcciones. La barra de título se pinta del color de DOBBY.

Uso:  pythonw -m workbench.window --port 8765   (lo hace abrir-dobby.ps1 si pywebview está instalado)
DOBBY se sigue pudiendo abrir en Chrome o Edge en http://127.0.0.1:8765.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
ICON = ROOT / "static" / "dobby.ico"
APP_ID = "{{owner}}.DOBBY.Ventana"
# Windows COLORREF is 0x00BBGGRR. Dark: background #141516, text #a6ada8. Light: #f7f8f8 and #525954.
COLORS = {"dark": (0x00161514, 0x00A8ADA6, 1), "light": (0x00F8F8F7, 0x00545952, 0)}
DARK_MODE, BORDER, CAPTION, TEXT, BACKDROP = 20, 34, 35, 36, 38


def window_folder():
    folder = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "DOBBY" / "ventana"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


class NonClientOptions(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_uint32), ("mask", ctypes.c_uint32)]


NO_CAPTION, NO_ICON = 0x1, 0x2  # WTNCA_NODRAWCAPTION, WTNCA_NODRAWICON


def paint_title_bar(hwnd, theme="dark", dwm=None, uxtheme=None):
    """The title bar takes DOBBY's colour and shows only the window buttons: no name and no logo
    (the taskbar keeps both). Windows 11 paints the colour; older versions ignore it."""
    caption, _, dark = COLORS.get(theme, COLORS["dark"])
    dwm = dwm or ctypes.windll.dwmapi
    # Text in the bar's own colour too, in case Windows still draws the name.
    for attribute, value in ((DARK_MODE, dark), (BACKDROP, 1), (CAPTION, caption), (BORDER, caption), (TEXT, caption)):
        number = ctypes.c_int(value)
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), attribute, ctypes.byref(number), ctypes.sizeof(number))
    try:
        options = NonClientOptions(NO_CAPTION | NO_ICON, NO_CAPTION | NO_ICON)
        (uxtheme or ctypes.windll.uxtheme).SetWindowThemeAttribute(ctypes.c_void_p(hwnd), 1, ctypes.byref(options), ctypes.sizeof(options))
    except (AttributeError, OSError):
        pass


# 0.1.70 · El botón de la barra de tareas. Windows 11 junta las ventanas de una misma app en un botón y le pone el
# icono de la app, no el de la ventana: DOBBY corre con un Python sin icono propio, así que salía el icono genérico.
# Como hace Chrome con sus apps, la ventana le dice a Windows qué app es, su icono y cómo volver a abrirla.
PKEY_APP_MODEL = "9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"  # PKEY_AppUserModel_*
RELAUNCH_COMMAND, RELAUNCH_ICON, RELAUNCH_NAME, APP_MODEL_ID = 2, 3, 4, 5
WM_SETICON, ICON_SMALL, ICON_BIG, IMAGE_ICON, LR_LOADFROMFILE = 0x0080, 0, 1, 1, 0x0010


def taskbar_icon(root=ROOT):
    return Path(root) / "static" / "dobby-app.ico"


def relaunch_command(root=ROOT):
    """What Windows runs to open DOBBY from a pinned button: the same launcher as the desktop icon."""
    shell = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return f'"{shell}" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{Path(root) / "abrir-dobby.ps1"}" -Abrir'


def taskbar_details(root=ROOT):
    """(property, text) that the window gives Windows, in the order Chrome uses for its apps."""
    return [(APP_MODEL_ID, APP_ID), (RELAUNCH_ICON, f"{taskbar_icon(root)},0"), (RELAUNCH_COMMAND, relaunch_command(root)), (RELAUNCH_NAME, "DOBBY")]


class WindowProperties:
    """The property store of one window (SHGetPropertyStoreForWindow), only to write texts or clear them."""

    def __init__(self, hwnd):
        import uuid
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]

        class PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", GUID), ("pid", ctypes.c_uint32)]

        class PROPVARIANT(ctypes.Structure):  # 24 bytes on 64-bit Windows: type, 3 reserved words, a 16-byte value.
            _fields_ = [("vt", ctypes.c_uint16), ("reserved1", ctypes.c_uint16), ("reserved2", ctypes.c_uint16), ("reserved3", ctypes.c_uint16),
                        ("value", ctypes.c_void_p), ("extra", ctypes.c_void_p)]

        self._key, self._variant = PROPERTYKEY, PROPVARIANT
        # pywebview calls its events from other threads: COM must be ready in this one (S_OK 0 / S_FALSE 1 → undo at close).
        self._com = ctypes.windll.ole32.CoInitializeEx(None, 2) in (0, 1)  # COINIT_APARTMENTTHREADED
        self._fmtid = GUID.from_buffer_copy(uuid.UUID(PKEY_APP_MODEL).bytes_le)
        iid = GUID.from_buffer_copy(uuid.UUID("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99").bytes_le)  # IID_IPropertyStore
        get_store = ctypes.windll.shell32.SHGetPropertyStoreForWindow
        get_store.argtypes = [wintypes.HWND, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
        get_store.restype = ctypes.HRESULT
        self._store = ctypes.c_void_p()
        get_store(hwnd, ctypes.byref(iid), ctypes.byref(self._store))
        table = ctypes.cast(ctypes.cast(self._store, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        method = ctypes.WINFUNCTYPE
        self._set_value = method(ctypes.HRESULT, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))(table[6])
        self._release = method(ctypes.c_ulong, ctypes.c_void_p)(table[2])

    def _write(self, pid, text):
        variant, keep = self._variant(), None
        if text is not None:
            keep = ctypes.create_unicode_buffer(text)
            variant.vt, variant.value = 31, ctypes.cast(keep, ctypes.c_void_p).value  # VT_LPWSTR; the store keeps its own copy.
        self._set_value(self._store, ctypes.byref(self._key(self._fmtid, pid)), ctypes.byref(variant))

    def set(self, pid, text):
        self._write(pid, text)

    def clear(self, pid):
        self._write(pid, None)  # VT_EMPTY

    def close(self):
        if self._store:
            self._release(self._store)
            self._store = ctypes.c_void_p()
        if self._com:
            ctypes.windll.ole32.CoUninitialize()
            self._com = False


def set_window_icons(hwnd, icon, user32=None):
    """DOBBY's logo as the window's big and small icon (the big one is what the taskbar draws)."""
    if user32 is None:
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        # Handles and LPARAM are 64-bit: without these types ctypes would pass them as 32-bit numbers.
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.SendMessageW.restype = wintypes.LPARAM
    for kind, metric, least in ((ICON_BIG, 11, 32), (ICON_SMALL, 49, 16)):  # SM_CXICON, SM_CXSMICON
        size = max(least, int(user32.GetSystemMetrics(metric) or 0))
        handle = user32.LoadImageW(None, str(icon), IMAGE_ICON, size, size, LR_LOADFROMFILE)
        if handle:
            user32.SendMessageW(hwnd, WM_SETICON, kind, handle)


def set_taskbar_identity(hwnd, root=ROOT, store=None, user32=None, log=None):
    """Give the window DOBBY's identity in the taskbar. Never stops the window: a failure goes to logs/ventana.log."""
    log, done = log or note, True
    try:
        store = store or WindowProperties(hwnd)
        try:
            for pid, text in taskbar_details(root):
                store.set(pid, text)
        finally:
            store.close()
    except Exception as error:
        done = False
        log(f"No se pudo poner el icono de DOBBY en la barra de tareas ({type(error).__name__}: {error}).")
    try:
        set_window_icons(hwnd, taskbar_icon(root), user32)
    except Exception as error:
        done = False
        log(f"No se pudo poner el icono a la ventana ({type(error).__name__}: {error}).")
    return done


def clear_taskbar_identity(hwnd, store=None, log=None):
    """Windows asks to clear these properties before the window goes away."""
    try:
        store = store or WindowProperties(hwnd)
        try:
            for pid, _ in reversed(taskbar_details()):
                store.clear(pid)
        finally:
            store.close()
        return True
    except Exception as error:
        (log or note)(f"No se pudieron borrar los datos de la barra de tareas ({type(error).__name__}).")
        return False


def bring_back(folder, user32=None):
    """If a DOBBY window is already open, show it instead of opening another. True if it did.
    Minimized, it is restored; otherwise just shown, so a maximized window stays maximized (0.1.56)."""
    try:
        hwnd = int((folder / "ventana.hwnd").read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return False
    user32 = user32 or ctypes.windll.user32
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    user32.ShowWindow(hwnd, 9 if user32.IsIconic(hwnd) else 5)  # SW_RESTORE or SW_SHOW
    user32.SetForegroundWindow(hwnd)
    return True


def note(text, root=ROOT):
    """A line in logs/ventana.log, added at the end: what happened to the window, to know why it went black."""
    import time
    try:
        log = Path(root) / "logs" / "ventana.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as output:
            output.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


def watch_page(window, log=note):
    """If the page of the window stops (its WebView2 process fails), say why in the log and load it again,
    instead of leaving a black window that answers nothing (0.1.56). Returns False where it cannot watch."""
    form = window.native
    from System import Func, Type

    def failed(sender, args):
        kind = str(args.ProcessFailedKind)
        log(f"La página dejó de responder: {kind} ({getattr(args, 'Reason', '')}).")
        try:
            # The page's own process (or the browser's) is new after loading it again.
            form.Invoke(Func[Type](lambda: form.webview.Reload()))
            log("La página se cargó otra vez.")
        except Exception as error:
            log(f"No se pudo cargar otra vez ({type(error).__name__}): cierra DOBBY y ábrelo desde su icono.")

    def attach():
        core = form.webview.CoreWebView2
        if core is not None:
            core.ProcessFailed += failed

    window._dobby_failed = failed  # Kept alive while the window lives.
    form.Invoke(Func[Type](attach))
    return True


def open_installer(root, popen=None, system=os.name):
    """«Instalar ventana propia» in Ajustes: a visible window runs instalar-ventana.cmd so the owner sees pip."""
    import subprocess
    if system != "nt":
        raise ValueError("La ventana propia es para Windows.")
    script = Path(root) / "instalar-ventana.cmd"
    if not script.is_file():
        raise ValueError("Falta instalar-ventana.cmd en la carpeta de DOBBY.")
    (popen or subprocess.Popen)(["cmd.exe", "/c", str(script)], cwd=str(root), creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0), close_fds=True)
    return {"opened": True}


def launcher(root, port, switches, popen=None):
    """Run abrir-dobby.ps1 hidden with fixed switches; nothing from a request reaches the command."""
    import subprocess
    script = Path(root) / "abrir-dobby.ps1"
    (popen or subprocess.Popen)(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(script),
                                 *switches, "-SinVentana", "-Puerto", str(int(port))], cwd=str(root),
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0), close_fds=True)


def reopen(root, port, popen=None, system=os.name):
    """«Reabrir ahora»: the launcher stops this DOBBY, starts the new version and does not open another window;
    the page that asked reloads itself when the new one answers."""
    if system != "nt":
        raise ValueError("Reabrir desde aquí es para Windows. Vuelve a abrir DOBBY.")
    launcher(root, port, ["-Reiniciar"], popen)
    return {"reopening": True}


def tell_closed(port, opener=None, timeout=3):
    """DOBBY's window closed: Dobby leaves the corner too (0.1.58). His place stays «En la esquina», so he comes
    back when the window opens again. It reads the page's local guard, like the launcher; if DOBBY does not
    answer (it is closing too), nothing happens. Returns whether the corner was told to leave."""
    import re
    import urllib.request
    base = f"http://127.0.0.1:{int(port)}"
    # Straight to this computer: never through a proxy set in Windows.
    send = opener or urllib.request.build_opener(urllib.request.ProxyHandler({})).open
    try:
        with send(base + "/", timeout=timeout) as page:
            found = re.search(rb'<meta name="workbench-token" content="([^"]+)"', page.read(65536))
        if not found:
            return False
        request = urllib.request.Request(base + "/api/desktop/window-closed", data=b"{}", method="POST", headers={
            "Content-Type": "application/json", "X-Workbench-Token": found.group(1).decode("ascii")})
        with send(request, timeout=timeout) as reply:
            return bool(json.loads(reply.read(65536) or b"{}").get("closing"))
    except (OSError, ValueError):
        return False


def close_dobby(root, port, popen=None, system=os.name):
    """«Cerrar DOBBY» from the corner: the launcher closes all of it, the corner too. If an AI is waiting
    for the owner's answer, the launcher asks him first; a task still at work keeps DOBBY open."""
    if system != "nt":
        raise ValueError("Cerrar desde aquí es para Windows. Usa cerrar-dobby.cmd.")
    launcher(root, port, ["-Detener"], popen)
    return {"closing": True}


def make_shortcut(root, port, popen=None, system=os.name):
    """«Poner el icono de DOBBY en el escritorio»: the launcher writes its DOBBY shortcut again, replacing one
    with the same name that Chrome may have left there, so the icon opens DOBBY's own window."""
    if system != "nt":
        raise ValueError("El icono del escritorio es para Windows.")
    launcher(root, port, ["-Acceso"], popen)
    return {"saved": True}


def status(python=sys.executable):
    """Whether DOBBY's own window can open here: pywebview installed for the Python that runs DOBBY."""
    import importlib.util
    return {"windows": os.name == "nt", "installed": importlib.util.find_spec("webview") is not None,
            "open": bring_back_possible()}


def bring_back_possible():
    try:
        hwnd = int((window_folder() / "ventana.hwnd").read_text(encoding="ascii").strip())
        return os.name == "nt" and bool(ctypes.windll.user32.IsWindow(hwnd))
    except (OSError, ValueError, AttributeError):
        return False


def launch(root, port, popen=None, wait=4.0, python=sys.executable):
    """«Abrir ventana propia»: start it now, hidden console, its errors saved to logs/ventana.log.
    If it stops within a few seconds, say why instead of leaving the owner without a window."""
    import subprocess
    import time
    if os.name != "nt" and popen is None:
        raise ValueError("La ventana propia es para Windows.")
    # Already open: shown from here, without starting another program (and without emptying its log).
    if popen is None and bring_back(window_folder()):
        return {"opened": True, "existing": True}
    log = Path(root) / "logs" / "ventana.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a", encoding="utf-8") as output:
        process = (popen or subprocess.Popen)([python, "-m", "workbench.window", "--port", str(int(port))], cwd=str(root),
                                              stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        code = process.poll()
        if code is not None:
            text = log.read_text(encoding="utf-8", errors="replace")[-4000:].strip().splitlines()
            if code == 0:
                return {"opened": True, "existing": True}
            reason = "Falta pywebview: pulsa Instalar ventana propia." if code == 3 else " ".join(text[-3:])[:600] or f"Se cerró con el código {code}."
            raise ValueError("La ventana propia no se pudo abrir. " + reason)
        time.sleep(0.25)
    return {"opened": True}


MIN_SIZE = (720, 520)


def first_size(screen_width, screen_height):
    """The first time: two fifths of the screen wide (at least the minimum) and most of its height, centred."""
    width = max(MIN_SIZE[0], round(screen_width * 0.4))
    height = max(MIN_SIZE[1], round(screen_height * 0.82))
    width, height = min(width, screen_width), min(height, screen_height)
    return {"width": width, "height": height, "x": (screen_width - width) // 2, "y": max(0, (screen_height - height) // 2)}


def saved_place(folder, screen_width, screen_height):
    """Where the owner left the window last time, if it still fits on the screen; otherwise the first size."""
    try:
        place = json.loads((folder / "ventana.json").read_text(encoding="utf-8"))
        width, height, x, y = (int(place[key]) for key in ("width", "height", "x", "y"))
        if MIN_SIZE[0] <= width <= screen_width and MIN_SIZE[1] <= height <= screen_height and -width // 2 < x < screen_width - 80 and 0 <= y < screen_height - 60:
            return {"width": width, "height": height, "x": x, "y": y}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return first_size(screen_width, screen_height)


class Api:
    """What DOBBY's own title bar can ask of this window: its buttons, moving its edges and the border colour.
    Nothing else of the computer is reachable from the page through here."""
    def __init__(self):
        self._hwnd, self._window = None, None

    def _zoomed(self):
        try:
            return bool(self._hwnd and ctypes.windll.user32.IsZoomed(self._hwnd))
        except (AttributeError, OSError):
            return False

    def title_bar(self, theme):
        if self._hwnd and theme in COLORS:
            paint_title_bar(self._hwnd, theme)
        return bool(self._hwnd)

    def minimize(self):
        if self._window:
            self._window.minimize()

    def toggle_maximize(self):
        if not self._window:
            return False
        if self._zoomed():
            self._window.restore()
        else:
            self._window.maximize()
        return self.maximized()

    def maximized(self):
        return self._zoomed()

    def close(self):
        if self._window:
            self._window.destroy()

    def fullscreen(self):
        if self._window:
            self._window.toggle_fullscreen()

    def resize_to(self, width, height, edge):
        """Drag of an edge or corner of the window; the opposite side stays where it is."""
        if not self._window or self._zoomed():
            return False
        from webview.window import FixPoint
        edge = str(edge)
        fix = (FixPoint.EAST if "left" in edge else FixPoint.WEST) | (FixPoint.SOUTH if "top" in edge else FixPoint.NORTH)
        width, height = max(MIN_SIZE[0], int(width)), max(MIN_SIZE[1], int(height))
        self._window.resize(width, height, fix)
        return True


def main(argv=None):
    parser = argparse.ArgumentParser(description="Ventana propia de DOBBY")
    parser.add_argument("--port", type=int, default=8765)
    options = parser.parse_args(argv)
    try:
        import webview
    except ImportError:
        print("Falta pywebview. Abre instalar-ventana.cmd.", file=sys.stderr)
        return 3
    folder = window_folder()
    if bring_back(folder):
        return 0
    # Its own entry in the taskbar, with the DOBBY icon, apart from Python.
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except (AttributeError, OSError):
        pass
    api = Api()
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    # Frameless: DOBBY draws its own title bar (menu, side bar, back/forward, where you are, Nueva and the window buttons).
    webview.settings["DRAG_REGION_SELECTOR"] = ".window-drag"
    webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
    try:
        screen = webview.screens[0]
        place = saved_place(folder, int(screen.width), int(screen.height))
    except Exception:
        place = {"width": 1100, "height": 800, "x": None, "y": None}
    window = webview.create_window("DOBBY", f"http://127.0.0.1:{options.port}/", js_api=api, width=place["width"], height=place["height"],
                                   x=place["x"], y=place["y"], min_size=MIN_SIZE, background_color="#141516", text_select=True, frameless=True,
                                   easy_drag=False, shadow=True)
    api._window = window

    def shown():
        try:
            hwnd = int(window.native.Handle.ToInt64())
        except Exception:
            return
        api._hwnd = hwnd
        paint_title_bar(hwnd, "dark")
        set_taskbar_identity(hwnd)
        try:
            (folder / "ventana.hwnd").write_text(str(hwnd), encoding="ascii")
        except OSError:
            pass

    def closing():
        if getattr(api, "_hwnd", None):
            clear_taskbar_identity(api._hwnd)
        # Remember size and place (not when maximized: then it would always open maximized-sized).
        try:
            if not api.maximized():
                (folder / "ventana.json").write_text(json.dumps({"width": window.width, "height": window.height, "x": window.x, "y": window.y}), encoding="utf-8")
        except Exception:
            pass

    def closed():
        try:
            (folder / "ventana.hwnd").unlink()
        except OSError:
            pass

    def loaded():
        if getattr(window, "_dobby_watching", False):
            return
        window._dobby_watching = True
        try:
            watch_page(window)
        except Exception as error:
            note(f"No se pudo vigilar la página ({type(error).__name__}).")

    note(f"Ventana de DOBBY abierta (puerto {options.port}).")
    window.events.shown += shown
    window.events.loaded += loaded
    window.events.closing += closing
    window.events.closed += closed
    webview.start(gui="edgechromium", private_mode=False, storage_path=str(folder / "perfil"), icon=str(ICON))
    # Closing the window closes Dobby in the corner too; DOBBY itself keeps working in the background.
    note("Ventana de DOBBY cerrada" + (": Dobby se fue de la esquina." if tell_closed(options.port) else "."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
