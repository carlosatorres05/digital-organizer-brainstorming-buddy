"""Las apps de DOBBY (0.1.72): DOBBY como centro de tus apps, y cada una se puede abrir sola.

- En la Mesa (chat vacío) se ven tus apps con lo más importante de cada una. Las que todavía no existen
  (Finanzas, Idiomas) salen como «en camino»: esta lista es la de la página (static/app.js, APPS).
- «Abrir sola»: la misma página de DOBBY con «?app=<id>» muestra solo esa app. Se abre en una ventana de app de
  Chrome o Edge (sin barra del navegador), como ya hace abrir-dobby.ps1 cuando no hay ventana propia.
- «Acceso directo»: un icono en el Escritorio, «DOBBY <App>», que llama a abrir-dobby.ps1 -Abrir -App <id>:
  arranca DOBBY si hace falta y abre solo esa app.
Nada de esto usa internet ni IA.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

APPS = {"empleo": "Empleo", "racha": "Racha y monedas", "tareas": "Tareas", "chats": "Chats y proyectos", "memoria": "Memoria"}
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: PowerShell without a black window.


class AppError(ValueError):
    pass


def check(app):
    app = str(app or "").strip().lower()
    if app not in APPS:
        raise AppError("Esa app no existe en DOBBY.")
    return app


def url(app, port):
    return f"http://127.0.0.1:{int(port)}/?app={check(app)}"


def find_browser():
    """Chrome or Edge, the same search as abrir-dobby.ps1 (Get-DobbyBrowser). None outside Windows or if neither is there."""
    if sys.platform != "win32":
        return None
    candidates = []
    try:
        import winreg
        for name in ("chrome.exe", "msedge.exe"):
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{name}") as key:
                        candidates.append(winreg.QueryValue(key, None))
                except OSError:
                    pass
    except ImportError:
        pass
    candidates += [shutil.which("chrome"), shutil.which("msedge")]
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
        if base:
            candidates += [os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
                           os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")]
    return next((path for path in candidates if path and os.path.isfile(path)), None)


def open_app(app, port, browser=None, start=subprocess.Popen):
    """Open one app alone in a Chrome or Edge app window. Without them, the page opens it itself (a new tab)."""
    address = url(app, port)
    browser = browser if browser is not None else find_browser()
    if not browser:
        return {"opened": False, "url": address}
    start([browser, f"--app={address}", "--new-window"], close_fds=True)
    return {"opened": True, "url": address}


SHORTCUT = r"""
$folder = if ($env:DOBBY_DESKTOP) { $env:DOBBY_DESKTOP } else { [Environment]::GetFolderPath('Desktop') }
$path = Join-Path $folder $env:DOBBY_LINK_NAME
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($path)
$link.TargetPath = Join-Path $PSHOME 'powershell.exe'
$link.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $env:DOBBY_LAUNCHER + '" -Abrir -App ' + $env:DOBBY_APP
$link.WorkingDirectory = $env:DOBBY_ROOT
$link.IconLocation = $env:DOBBY_ICON + ',0'
$link.WindowStyle = 7
$link.Description = 'DOBBY - ' + $env:DOBBY_NAME
$link.Save()
Write-Output $path
"""


def make_shortcut(app, root, desktop=None, run=subprocess.run):
    """«DOBBY <App>.lnk» on the Desktop (Windows says where it is, OneDrive included). The values go as environment
    variables, never inside the command."""
    app = check(app)
    if sys.platform != "win32" and run is subprocess.run:
        raise AppError("Los accesos directos se crean en Windows.")
    root = Path(root)
    if '"' in str(root):
        raise AppError("La ruta de DOBBY tiene comillas; no se puede crear el acceso directo.")
    name = f"DOBBY {APPS[app]}.lnk"
    env = {**os.environ, "DOBBY_DESKTOP": str(desktop or ""), "DOBBY_LINK_NAME": name, "DOBBY_LAUNCHER": str(root / "abrir-dobby.ps1"), "DOBBY_APP": app,
           "DOBBY_ROOT": str(root), "DOBBY_ICON": str(root / "static" / "dobby-app.ico"), "DOBBY_NAME": APPS[app]}
    result = run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", SHORTCUT],
                 env=env, capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW if sys.platform == "win32" else 0)
    if result.returncode != 0:
        raise AppError("No pude crear el acceso directo: " + ((result.stderr or result.stdout or "").strip()[:300] or "PowerShell falló."))
    lines = (result.stdout or "").strip().splitlines()
    return {"path": lines[-1] if lines else name, "name": name}
