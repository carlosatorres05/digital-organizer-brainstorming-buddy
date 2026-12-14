"""Vigía de terminales (0.1.54): qué programa abre las terminales que aparecen y se cierran solas.

the owner vio otra vez terminales que se abren y se cierran mientras usa DOBBY. Todo lo que DOBBY arranca va sin
ventana (tests/test_hidden_windows.py lo revisa), así que puede venir de un programa que abre otro (Ollama,
Codex, Claude Code, Antigravity) o de algo ajeno a DOBBY. Mientras DOBBY está abierto, Windows avisa aquí cada
vez que se muestra una ventana de terminal, y se apunta en logs/terminales.log: la hora, el tipo de terminal,
su título (suele ser la ruta del programa), el programa y quién lo abrió. Solo nombres de programas: nunca
el contenido de la terminal ni sus argumentos.

0.1.55: el registro mostró que eran ayudantes de Ollama (llama-server.exe) abiertos por un Ollama sin consola.
Quien escucha aquí (app.py) puede reaccionar: DOBBY reinicia Ollama sin ventana (workbench/local_model.py).
"""
from __future__ import annotations

import ctypes
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path, PureWindowsPath
import threading

LOG = logging.getLogger("dobby.terminales")
LOG.propagate = False
CONSOLES = {"ConsoleWindowClass": "consola", "CASCADIA_HOSTING_WINDOW_CLASS": "Windows Terminal",
            "PseudoConsoleWindow": "consola"}
EVENT_OBJECT_SHOW, WINEVENT_OUTOFCONTEXT, WINEVENT_SKIPOWNPROCESS, OBJID_WINDOW = 0x8002, 0x0, 0x2, 0
TH32CS_SNAPPROCESS, PROCESS_QUERY_LIMITED_INFORMATION = 0x2, 0x1000


def line(kind, title, program, parents):
    """One line of the log: what kind of terminal, its title, the program and who started it (names only)."""
    chain = " ← ".join(PureWindowsPath(name).name for name in parents if name) or "?"
    shown = " ".join(str(title or "").split())[:160] or "(sin título)"
    return f"{kind} · «{shown}» · {PureWindowsPath(program).name if program else '?'} · abierto por {chain}"


def processes():
    """{pid: (name, parent pid)} of every process now, from Windows' own list."""
    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", ctypes.c_ulong), ("cntUsage", ctypes.c_ulong), ("th32ProcessID", ctypes.c_ulong),
                    ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", ctypes.c_ulong), ("cntThreads", ctypes.c_ulong),
                    ("th32ParentProcessID", ctypes.c_ulong), ("pcPriClassBase", ctypes.c_long), ("dwFlags", ctypes.c_ulong),
                    ("szExeFile", ctypes.c_wchar * 260)]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    found = {}
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return found
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        more = kernel32.Process32FirstW(ctypes.c_void_p(snapshot), ctypes.byref(entry))
        while more:
            found[entry.th32ProcessID] = (entry.szExeFile, entry.th32ParentProcessID)
            more = kernel32.Process32NextW(ctypes.c_void_p(snapshot), ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(snapshot))
    return found


def ancestry(pid, table, depth=5):
    """The program and up to `depth` programs that started it, nearest first."""
    names, seen = [], set()
    current = table.get(pid)
    while current and len(names) < depth:
        parent = current[1]
        if parent in seen or parent == 0:
            break
        seen.add(parent)
        current = table.get(parent)
        if current:
            names.append(current[0])
    return names


LISTENERS = []  # Called as listener(title, program, parents) for each terminal that shows up.


def tell(title, program, parents, listeners=None):
    """Pass a terminal that showed up to whoever listens; one that fails never stops the others."""
    for listener in list(LISTENERS if listeners is None else listeners):
        try:
            listener(title, program, parents)
        except Exception as error:
            LOG.info(f"Quien escuchaba las terminales falló ({type(error).__name__}).")


def start(folder, system=os.name, listeners=()):
    """Begin watching (Windows only). Returns False where there is nothing to watch."""
    LISTENERS.extend(listeners)
    if system != "nt":
        return False
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if not LOG.handlers:
        handler = RotatingFileHandler(folder / "terminales.log", maxBytes=256 * 1024, backupCount=1, encoding="utf-8", delay=True)
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        LOG.addHandler(handler)
        LOG.setLevel(logging.INFO)
    threading.Thread(target=_watch, name="dobby-vigia-terminales", daemon=True).start()
    return True


def seen_on_screen(hwnd, user32=None):
    """Is that window really on the screen: visible and bigger than a few pixels?"""
    from ctypes import wintypes
    user32 = user32 or ctypes.windll.user32
    if not user32.IsWindowVisible(hwnd):
        return False
    box = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(box)):
        return False
    return box.right - box.left > 20 and box.bottom - box.top > 20


def _describe(hwnd, kind):
    user32 = ctypes.windll.user32
    title = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(ctypes.c_void_p(hwnd), title, 256)
    pid = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    table = processes()
    program, parents = table.get(pid.value, ("", 0))[0], ancestry(pid.value, table)
    LOG.info(line(kind, title.value, program, parents))
    tell(title.value, program, parents)


def _watch():
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                       wintypes.LONG, wintypes.DWORD, wintypes.DWORD)

    def shown(hook, event, hwnd, object_id, child_id, thread, when):
        if object_id != OBJID_WINDOW or not hwnd:
            return
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, name, 64)
        kind = CONSOLES.get(name.value)
        if not kind or not seen_on_screen(hwnd, user32):
            return  # 0.1.56: the hidden helper windows of a console (never on screen) are not terminals the owner sees.
        try:
            _describe(hwnd, kind)
            if kind == "Windows Terminal":
                # Windows Terminal names its window after the program a moment later.
                threading.Timer(0.4, lambda: _describe(hwnd, kind + " (después)")).start()
        except Exception as error:
            LOG.info(f"{kind} · no se pudo saber qué programa la abrió ({type(error).__name__})")

    callback = callback_type(shown)
    hook = user32.SetWinEventHook(EVENT_OBJECT_SHOW, EVENT_OBJECT_SHOW, None, callback, 0, 0,
                                  WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS)
    if not hook:
        LOG.info("No se pudo vigilar las terminales en esta sesión de Windows.")
        return
    LOG.info("DOBBY abierto: vigilando terminales.")
    message = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(message))
        user32.DispatchMessageW(ctypes.byref(message))
