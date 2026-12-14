"""Dobby en la esquina (0.1.53): una ventanita que flota sobre las demás apps, como las mascotas de ChatGPT.

Muestra a Dobby y lo que hacen las IA de DOBBY (trabajando, te necesita, falló, listo), y deja escribirle o
dictarle un mensaje rápido. Es una ventana de pywebview aparte, siempre encima y sin marco. La página es
/esquina del servidor local; no habla con ninguna IA por su cuenta.

0.1.54:
- Dobby vive en un solo lugar a la vez: en el chat, en la esquina u oculto (`read_place`/`save_place`).
- Forma de la ventana: pywebview 6 ya no hace transparente la ventana en Windows (queda un rectángulo gris).
  Ahora la página dice dónde hay algo dibujado (las tarjetas, la barra y la silueta de Dobby en cada cuadro)
  y Windows recorta la ventana a esa forma con SetWindowRgn: lo de fuera no se ve ni recibe clics.
- No sale en la barra de tareas ni en Alt+Tab (WS_EX_TOOLWINDOW), como las mascotas de ChatGPT.
- Dictado dentro de la esquina, sin abrir el panel de Windows: `Listener` usa el reconocimiento de voz de
  Windows (dictado.ps1) y escribe el texto en el cuadro. Si no se puede, queda Windows + H como antes.

Uso:  python -m workbench.corner --port 8765   (lo abre el servidor cuando the owner pone a Dobby en la esquina)
Atajo:  Ctrl+Alt+D muestra a Dobby y pone el cursor en el chat rápido (Windows+Alt+D ya es la fecha de Windows).
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from workbench.window import ICON, window_folder

SIZE = (340, 620)  # Fixed: Windows cuts it to what the page draws, so the empty part is not there at all.
LIMITS = ((220, 140), (420, 640))
MARGIN = (16, 56)  # From the right edge and from the bottom, so it does not cover the taskbar.
EDGE = "#2c1f17"  # Dobby's outline: the half-drawn pixels at the edge of the cut blend into it.
PLACES = ("chat", "corner", "off")
STARTING_SECONDS = 20  # The little window takes a few seconds to appear after it is launched.
MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, VK_D, WM_HOTKEY = 0x1, 0x2, 0x4000, 0x44, 0x0312
KEYUP, VK_LWIN, VK_H = 0x2, 0x5B, 0x48
GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_LAYERED = -20, 0x80, 0x40000, 0x80000
RGN_OR, RDH_RECTANGLES = 2, 1
DICTATION = Path(__file__).resolve().with_name("dictado.ps1")
_launched = [0.0]


def corner_folder():
    folder = window_folder().parent / "esquina"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def read_place(folder=None):
    """Where Dobby lives: "chat" (beside the box to write), "corner" or "off". And whether the owner chose it."""
    try:
        place = json.loads(((folder or corner_folder()) / "dobby.json").read_text(encoding="utf-8")).get("place")
        if place in PLACES:
            return place, True
    except (OSError, ValueError, AttributeError):
        pass
    return "chat", False


def save_place(place, folder=None):
    if place not in PLACES:
        raise ValueError("Dobby puede estar en el chat, en la esquina u oculto.")
    ((folder or corner_folder()) / "dobby.json").write_text(json.dumps({"place": place}), encoding="utf-8")
    return place


def open_handle(folder):
    """The window of a Dobby already in the corner, or None."""
    try:
        hwnd = int((folder / "esquina.hwnd").read_text(encoding="ascii").strip())
        return hwnd if hwnd and ctypes.windll.user32.IsWindow(hwnd) else None
    except (OSError, ValueError, AttributeError):
        return None


def status(folder=None, clock=time.monotonic, seen=None):
    """Is Dobby in the corner now? `seen`: when its page last asked for the activity (works in a browser too).
    The server forgets `seen` as soon as the corner says goodbye, so Dobby can come back to the chat at once (0.1.55)."""
    folder = folder or corner_folder()
    alive = bool(os.name == "nt" and open_handle(folder)) or (seen is not None and clock() - seen < 12)
    place, chosen = read_place(folder)
    return {"windows": os.name == "nt", "open": alive, "place": place, "chosen": chosen,
            "starting": not alive and _launched[0] > 0 and clock() - _launched[0] < STARTING_SECONDS}


def first_place(screen_width, screen_height, size=SIZE):
    """Bottom right of the screen, like the pets of ChatGPT."""
    width, height = size
    return {"x": max(0, screen_width - width - MARGIN[0]), "y": max(0, screen_height - height - MARGIN[1])}


def saved_place(folder, screen_width, screen_height, size=SIZE):
    """Where the owner left Dobby, if it is still on the screen; otherwise the bottom right corner.
    Dobby is at the bottom of its (mostly invisible) window, so the window may go above the screen."""
    try:
        place = json.loads((folder / "esquina.json").read_text(encoding="utf-8"))
        if "right" in place:
            # 0.1.55: the window shrinks to what it shows, keeping its bottom right corner, so that corner is saved.
            x, y = int(place["right"]) - size[0], int(place["bottom"]) - size[1]
        else:
            x, y = int(place["x"]), int(place["y"])
        if -size[0] // 2 < x < screen_width - 60 and -(size[1] - 160) <= y < screen_height - 120:
            return {"x": x, "y": y}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return first_place(screen_width, screen_height, size)


def launch(root, port, popen=None, python=sys.executable, system=os.name, clock=time.monotonic):
    """Put Dobby in the corner: start the little window (or show it again if it was hidden). Its errors go to logs/esquina.log."""
    if system != "nt" and popen is None:
        raise ValueError("Dobby en la esquina es para Windows, con la ventana propia instalada.")
    log = Path(root) / "logs" / "esquina.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.is_file() and log.stat().st_size > 256 * 1024:
        log.write_text("", encoding="utf-8")  # Keep it small; a running corner keeps its lines otherwise (0.1.56).
    with open(log, "a", encoding="utf-8") as output:
        output.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "Abriendo a Dobby en la esquina.\n")
        output.flush()
        (popen or subprocess.Popen)([python, "-m", "workbench.corner", "--port", str(int(port))], cwd=str(root),
                                    stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _launched[0] = clock()
    return {"opened": True}


def merge_spans(spans):
    """Rows of a silhouette ([row, from, to), in pixels) as rectangles: equal rows one under another become one."""
    rows = {}
    for row, start, end in spans:
        if int(end) > int(start):
            rows.setdefault(int(row), set()).add((int(start), int(end)))
    open_rects, done = {}, []
    for row in sorted(rows):
        current = rows[row]
        for key in list(open_rects):
            if key not in current or open_rects[key][3] != row:
                done.append(open_rects.pop(key))
        for start, end in sorted(current):
            if (start, end) in open_rects:
                open_rects[(start, end)][3] = row + 1
            else:
                open_rects[(start, end)] = [start, row, end, row + 1]
    done.extend(open_rects.values())
    return [tuple(rect) for rect in sorted(done, key=lambda rect: (rect[1], rect[0]))]


def shape_parts(parts, client_width, frames=None, ratio=1.0):
    """What the page draws, in the window's own pixels.

    parts = {"view": CSS width of the page, "boxes": [[x, y, width, height, radius], ...] in CSS pixels,
             "pet": {"x", "y", "frame"} (a picture measured before, in `frames`) or {"x", "y", "ratio", "spans"}, or None}
    Dobby's outline was measured at the page's pixel ratio; the boxes are scaled by the window's real width.
    Returns (rounded boxes as (left, top, right, bottom, radius), rectangles of Dobby's silhouette)."""
    view = float(parts.get("view") or 0)
    scale = client_width / view if view > 0 and client_width > 0 else 1.0
    boxes = []
    for box in (parts.get("boxes") or [])[:24]:
        x, y, width, height, radius = (float(value) for value in (list(box) + [0])[:5])
        if width <= 0 or height <= 0:
            continue
        left, top = round(x * scale), round(y * scale)
        right, bottom = round((x + width) * scale), round((y + height) * scale)
        boxes.append((left, top, right, bottom, max(0, min(round(radius * scale), (right - left) // 2, (bottom - top) // 2))))
    rects = []
    pet = parts.get("pet")
    if isinstance(pet, dict):
        frame = pet.get("frame")
        if frames and isinstance(frame, int) and not isinstance(frame, bool) and 0 <= frame < len(frames):
            outline = frames[frame]
        else:
            outline, ratio = merge_spans((pet.get("spans") or [])[:4000]), pet.get("ratio") or 1
        factor = scale / (float(ratio or 1) or 1.0)
        left, top = round(float(pet.get("x", 0)) * scale), round(float(pet.get("y", 0)) * scale)
        if abs(factor - 1) < 0.01:
            rects = [(left + a, top + b, left + c, top + d) for a, b, c, d in outline]
        else:
            rects = [(left + round(a * factor), top + round(b * factor), left + round(c * factor), top + round(d * factor))
                     for a, b, c, d in outline]
    return boxes, rects


def apply_shape(hwnd, boxes, rects, gdi32=None, user32=None):
    """Cut the window to those shapes. Outside them it is not drawn and clicks reach the app below."""
    gdi32 = gdi32 or ctypes.WinDLL("gdi32")  # Its own copy: the return types set here change no one else.
    user32 = user32 or ctypes.windll.user32
    gdi32.CreateRectRgn.restype = gdi32.CreateRoundRectRgn.restype = gdi32.ExtCreateRegion.restype = ctypes.c_void_p
    region = gdi32.CreateRectRgn(0, 0, 0, 0)
    pieces = []
    for left, top, right, bottom, radius in boxes:
        pieces.append(gdi32.CreateRoundRectRgn(left, top, right + 1, bottom + 1, radius * 2, radius * 2) if radius
                      else gdi32.CreateRectRgn(left, top, right, bottom))
    if rects:
        class Rect(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        class Header(ctypes.Structure):
            _fields_ = [("dwSize", ctypes.c_ulong), ("iType", ctypes.c_ulong), ("nCount", ctypes.c_ulong),
                        ("nRgnSize", ctypes.c_ulong), ("rcBound", Rect)]

        class Data(ctypes.Structure):
            _fields_ = [("rdh", Header), ("buffer", Rect * len(rects))]

        data = Data()
        data.rdh.dwSize, data.rdh.iType, data.rdh.nCount = ctypes.sizeof(Header), RDH_RECTANGLES, len(rects)
        data.rdh.nRgnSize = ctypes.sizeof(Rect) * len(rects)
        data.rdh.rcBound = Rect(min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects))
        for index, rect in enumerate(rects):
            data.buffer[index] = Rect(*rect)
        pieces.append(gdi32.ExtCreateRegion(None, ctypes.sizeof(data), ctypes.byref(data)))
    for piece in pieces:
        if piece:
            gdi32.CombineRgn(ctypes.c_void_p(region), ctypes.c_void_p(region), ctypes.c_void_p(piece), RGN_OR)
            gdi32.DeleteObject(ctypes.c_void_p(piece))
    # From here Windows owns the region: it must not be deleted.
    return bool(user32.SetWindowRgn(ctypes.c_void_p(hwnd), ctypes.c_void_p(region), True))


def keep_off_taskbar(hwnd, user32=None):
    """Like ChatGPT's pets: no button in the taskbar (it showed Python's icon) and not in Alt+Tab."""
    if user32 is None:
        user32 = ctypes.WinDLL("user32")  # Its own copy, so these argument types do not change anyone else's.
        for name in ("GetWindowLongPtrW", "SetWindowLongPtrW"):
            function = getattr(user32, name, None)
            if function is not None:
                function.argtypes = [ctypes.c_void_p, ctypes.c_int] + ([ctypes.c_ssize_t] if name.startswith("Set") else [])
                function.restype = ctypes.c_ssize_t
    get = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
    put = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
    style = get(hwnd, GWL_EXSTYLE)
    # Not layered either (pywebview leaves it so while the window starts hidden): see_through needs a plain window.
    put(hwnd, GWL_EXSTYLE, (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW & ~WS_EX_LAYERED)
    return True


def see_through(window, hwnd, dwmapi=None, gdi32=None):
    """Real transparency (0.1.56). The cut of 0.1.54 (SetWindowRgn) left the page in view: WebView2 draws it apart
    (DirectComposition) and Windows does not cut that. So the page's empty parts are made clear instead:
    WebView2 without a background, the window painted black, and DWM told to treat that black as see-through
    (blur behind an empty region: no blur, just the alpha of each pixel). Returns what happened, for the log."""
    form = window.native
    from System import Func, Type
    from System.Drawing import Color

    def clear():
        form.BackColor = Color.Black
        form.webview.DefaultBackgroundColor = Color.Transparent

    form.Invoke(Func[Type](clear))

    class BlurBehind(ctypes.Structure):
        _fields_ = [("dwFlags", ctypes.c_ulong), ("fEnable", ctypes.c_int), ("hRgnBlur", ctypes.c_void_p), ("fTransitionOnMaximized", ctypes.c_int)]

    gdi32 = gdi32 or ctypes.WinDLL("gdi32")
    gdi32.CreateRectRgn.restype = ctypes.c_void_p
    empty = gdi32.CreateRectRgn(0, 0, -1, -1)
    blur = BlurBehind(0x1 | 0x2, 1, empty, 0)  # DWM_BB_ENABLE | DWM_BB_BLURREGION
    result = (dwmapi or ctypes.windll.dwmapi).DwmEnableBlurBehindWindow(ctypes.c_void_p(hwnd), ctypes.byref(blur))
    gdi32.DeleteObject(ctypes.c_void_p(empty))
    return f"fondo transparente; DWM {'aceptó' if result == 0 else 'rechazó (0x%08X)' % (result & 0xFFFFFFFF)} la transparencia"


def press_voice_typing(user32=None):
    """Windows' own voice typing (Windows + H): what the owner says is written in the box that has the focus.
    It is Windows dictating, not DOBBY recording: nothing is saved and no AI hears the audio."""
    user32 = user32 or ctypes.windll.user32
    for key, flags in ((VK_LWIN, 0), (VK_H, 0), (VK_H, KEYUP), (VK_LWIN, KEYUP)):
        user32.keybd_event(key, 0, flags, 0)
    return True


def dictation_event(line):
    """One line written by dictado.ps1, as an event for the page, or None if it is not one of its lines."""
    try:
        event = json.loads(line.lstrip("\ufeff").strip())
    except ValueError:
        return None
    if not isinstance(event, dict):
        return None
    allowed = {"ready", "language", "listening", "text", "done", "reason", "error", "code"}
    return {key: value for key, value in event.items() if key in allowed and isinstance(value, (str, bool, int))} or None


class Listener:
    """Dictation inside the corner: Windows' speech recognition (the same service as Windows + H) without its panel.

    dictado.ps1 stays open a while after the first use, ready, so the next time it listens at once.
    It only hears while the owner has the microphone on; the audio is not saved and does not reach any AI.
    `send(event)` takes each event: listening, text, done or error."""
    IDLE_SECONDS = 600

    def __init__(self, send, popen=None, script=DICTATION, clock=time.monotonic):
        self._send, self._popen, self._script, self._clock = send, popen or subprocess.Popen, script, clock
        self._process, self._lock, self._used = None, threading.Lock(), clock()

    def _ensure(self):
        if self._process and self._process.poll() is None:
            return self._process
        shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        # -Mta: like a console program, so Windows' speech recognition can finish its work from any thread.
        self._process = self._popen([str(shell), "-NoProfile", "-NonInteractive", "-Mta", "-ExecutionPolicy", "Bypass", "-File", str(self._script)],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    text=True, encoding="utf-8", errors="replace", bufsize=1,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=self._read, args=(self._process,), name="dobby-dictado", daemon=True).start()
        threading.Thread(target=self._expire, args=(self._process,), name="dobby-dictado-fin", daemon=True).start()
        return self._process

    def _read(self, process):
        for line in process.stdout:
            event = dictation_event(line)
            if event:
                self._send(event)
        if process is self._process:
            self._send({"done": True, "reason": "closed"})

    def _expire(self, process):
        while process.poll() is None:
            time.sleep(15)
            if self._clock() - self._used > self.IDLE_SECONDS:
                self._write(process, "quit")
                return

    def _write(self, process, command):
        try:
            process.stdin.write(command + "\n")
            process.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def warm(self):
        with self._lock:
            self._used = self._clock()
            self._ensure()
        return True

    def listen(self):
        with self._lock:
            self._used = self._clock()
            process = self._ensure()
            if not self._write(process, "listen"):
                self._process = None
                return False
            return True

    def stop(self):
        with self._lock:
            if self._process and self._process.poll() is None:
                return self._write(self._process, "stop")
            return False

    def close(self):
        with self._lock:
            if self._process and self._process.poll() is None:
                self._write(self._process, "quit")
            self._process = None


def listen_shortcut(on_press, user32=None):
    """Ctrl+Alt+D anywhere in Windows. Returns False if another program already uses that shortcut."""
    from ctypes import wintypes
    user32 = user32 or ctypes.windll.user32
    if not user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_D):
        print("Ctrl+Alt+D ya lo usa otro programa; Dobby sigue en la esquina sin atajo.", flush=True)
        return False
    message = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        if message.message == WM_HOTKEY:
            on_press()
    return True


class Api:
    """What the page in the corner can ask of its window: its shape and size, hide or close it, and dictation.
    Nothing else of the computer is reachable from the page through here."""
    def __init__(self, folder):
        self._folder, self._window, self._hwnd, self._shown = folder, None, None, False
        self._frames, self._ratio, self._told = None, 1.0, False
        self._listener = Listener(self._to_page)

    def _handle(self):
        if not self._hwnd and self._window is not None:
            try:
                self._hwnd = int(self._window.native.Handle.ToInt64())
            except Exception:
                return None
        return self._hwnd

    def _to_page(self, event):
        if self._window is not None:
            try:
                self._window.evaluate_js("window.cornerVoice && window.cornerVoice(" + json.dumps(event, ensure_ascii=False) + ")")
            except Exception:
                pass

    def sprite(self, frames, ratio):
        """Dobby's outline in each of his pictures, measured once by the page; kept as rectangles."""
        try:
            self._frames = [merge_spans(spans) for spans in list(frames)[:24]]
            self._ratio = float(ratio) or 1.0
        except (TypeError, ValueError):
            self._frames = None
        return bool(self._frames)

    def shape(self, parts):
        """The page says what it draws. Since 0.1.56 the window is not cut by default (Windows did not cut the page,
        and a cut window may lose its transparency): the window just appears. DOBBY_ESQUINA_RECORTE=1 tries the cut."""
        hwnd = self._handle()
        if not hwnd or not isinstance(parts, dict) or os.environ.get("DOBBY_ESQUINA_RECORTE") != "1":
            self.reveal()
            return False
        try:
            from ctypes import wintypes
            client = wintypes.RECT()
            ctypes.windll.user32.GetClientRect(ctypes.c_void_p(hwnd), ctypes.byref(client))
            boxes, rects = shape_parts(parts, client.right - client.left, self._frames, self._ratio)
            done = apply_shape(hwnd, boxes, rects)
            if not self._told:
                # What happened the first time, in logs/esquina.log: if the owner still sees a dark square, this says why.
                self._told = True
                gdi32 = ctypes.WinDLL("gdi32")
                gdi32.CreateRectRgn.restype = ctypes.c_void_p
                probe = gdi32.CreateRectRgn(0, 0, 0, 0)
                kind = ctypes.windll.user32.GetWindowRgn(ctypes.c_void_p(hwnd), ctypes.c_void_p(probe))
                gdi32.DeleteObject(ctypes.c_void_p(probe))
                print(f"Forma: ventana {client.right}x{client.bottom} px, página {parts.get('view')} px, {len(boxes)} tarjetas, "
                      f"silueta de {len(rects)} rectángulos ({'medida' if self._frames else 'sin medir'}), "
                      f"SetWindowRgn {'aplicado' if done else 'falló'}, región de tipo {kind} (0 error, 1 vacía, 2 simple, 3 compleja).", flush=True)
        except Exception as error:
            print(f"No se pudo recortar la ventana: {type(error).__name__}: {error}", flush=True)
            done = False
        self.reveal()
        return done

    def reveal(self):
        if not self._shown and self._window is not None:
            self._shown = True
            handle = self._handle()
            if handle:
                try:
                    keep_off_taskbar(handle)  # Again, just before showing: WinForms may have rewritten the style.
                except Exception:
                    pass
            self._window.show()
        return True

    def fit(self, width, height):
        """Without the cut (an old page), the window grows or shrinks to what it shows, keeping its bottom right corner."""
        if not self._window:
            return False
        from webview.window import FixPoint
        width = min(max(int(width), LIMITS[0][0]), LIMITS[1][0])
        height = min(max(int(height), LIMITS[0][1]), LIMITS[1][1])
        if (width, height) != (self._window.width, self._window.height):
            self._window.resize(width, height, FixPoint.SOUTH | FixPoint.EAST)
        return True

    def hide(self):
        if self._window:
            self._window.hide()

    def close(self):
        self._listener.close()
        if self._window:
            self._window.destroy()

    def voice_typing(self):
        return press_voice_typing()

    def allow_foreground(self):
        """the owner clicked here, so this window may let DOBBY's window come to the front (it opens from the server)."""
        try:
            return bool(ctypes.windll.user32.AllowSetForegroundWindow(-1 & 0xFFFFFFFF))  # ASFW_ANY
        except (AttributeError, OSError):
            return False

    def warm(self):
        return self._listener.warm()

    def listen(self):
        return self._listener.listen()

    def stop_listening(self):
        return self._listener.stop()

    def remember(self):
        try:
            window = self._window
            (self._folder / "esquina.json").write_text(json.dumps({"right": window.x + window.width, "bottom": window.y + window.height}),
                                                       encoding="utf-8")
        except Exception:
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="Dobby en la esquina")
    parser.add_argument("--port", type=int, default=8765)
    options = parser.parse_args(argv)
    try:
        import webview
    except ImportError:
        print("Falta pywebview. Abre instalar-ventana.cmd.", file=sys.stderr)
        return 3
    folder = corner_folder()
    try:
        from importlib.metadata import version
        print(f"Dobby en la esquina: pywebview {version('pywebview')}, Python {sys.version.split()[0]}.", flush=True)
    except Exception:
        pass
    hwnd = open_handle(folder)
    if hwnd:
        # Already in the corner (maybe hidden): show it again instead of opening a second Dobby.
        ctypes.windll.user32.ShowWindow(hwnd, 5)  # SW_SHOW
        ctypes.windll.user32.SetForegroundWindow(hwnd)
        return 0
    api = Api(folder)
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    webview.settings["DRAG_REGION_SELECTOR"] = ".corner-drag"
    try:
        screen = webview.screens[0]
        place = saved_place(folder, int(screen.width), int(screen.height))
    except Exception:
        place = {"x": None, "y": None}
    # Hidden until the page is ready. Black, which see_through turns into see-through (not pywebview's own «transparent»:
    # in pywebview 6 it leaves a grey window).
    window = webview.create_window("Dobby", f"http://127.0.0.1:{options.port}/esquina?forma=1", js_api=api,
                                  width=SIZE[0], height=SIZE[1], x=place["x"], y=place["y"], frameless=True, easy_drag=False,
                                  on_top=True, resizable=False, shadow=False, focus=True, hidden=True, background_color="#000000")
    api._window = window

    def shown():
        handle = api._handle()
        print(f"Ventana de la esquina: {'lista' if handle else 'sin número de ventana (no se podrá recortar)'}.", flush=True)
        if handle:
            try:
                keep_off_taskbar(handle)
                (folder / "esquina.hwnd").write_text(str(handle), encoding="ascii")
            except Exception as error:
                print(f"No se pudo guardar la ventana de la esquina: {type(error).__name__}.", flush=True)
            try:
                print("Transparencia: " + see_through(window, handle) + ".", flush=True)
            except Exception as error:
                print(f"Transparencia: no se pudo ({type(error).__name__}: {error}).", flush=True)

    def loaded():
        # If the page never says its shape (an error in it), show it anyway after a few seconds.
        threading.Timer(6.0, api.reveal).start()

    def shortcut():
        try:
            window.show()
            window.evaluate_js("window.cornerShortcut && window.cornerShortcut()")
        except Exception:
            pass

    def closed():
        api._listener.close()
        try:
            (folder / "esquina.hwnd").unlink()
        except OSError:
            pass

    window.events.shown += shown
    window.events.loaded += loaded
    window.events.closing += api.remember
    window.events.closed += closed
    threading.Thread(target=lambda: listen_shortcut(shortcut), name="dobby-esquina-atajo", daemon=True).start()
    webview.start(gui="edgechromium", private_mode=False, storage_path=str(folder / "perfil"), icon=str(ICON))
    return 0


if __name__ == "__main__":
    sys.exit(main())
