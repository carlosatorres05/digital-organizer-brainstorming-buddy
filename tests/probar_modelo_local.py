"""Prueba el modelo local con mensajes reales y mide cuánto tarda y cuánto ocupa.

Ejecutar: python tests/probar_modelo_local.py
Descarga el modelo si falta. Todo corre en esta computadora y no gasta ningún plan.
El resultado queda en data/ollama-probe.json.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from workbench.local_model import DEFAULT_MODEL, OLLAMA_URL, LocalClassifier, local_request  # noqa: E402

OUTPUT = ROOT / "data" / "ollama-probe.json"
MODELS = (os.environ.get("DOBBY_LOCAL_MODEL") or DEFAULT_MODEL,)
SAMPLES = (
    ("necesito algo que me calcule las propinas y me las guarde", {"Desarrollo"}),
    ("quiero que mis facturas se ordenen solas en carpetas cada mes", {"Desarrollo"}),
    ("mi página no carga el botón de pagar", {"Desarrollo"}),
    ("como hago que excel sume solo las celdas en rojo", {"Desarrollo"}),
    ("super quiero que me hagas un programa sencillo de como  multiplicar por 4", {"Desarrollo"}),
    ("por que me sale undefined cuando llamo a esa variable", {"Desarrollo"}),
    ("hazme un jueguito donde una pelota rebote", {"Desarrollo"}),
    ("agrega un modo oscuro a dobby", {"Desarrollo"}),
    ("explícame qué es la fotosíntesis", {"Estudio"}),
    ("no entiendo las derivadas, me ayudas a repasar?", {"Estudio"}),
    ("cómo funcionan los agujeros negros", {"Estudio", "General"}),
    ("redacta un correo para avisar que llegaré tarde", {"Escritura"}),
    ("corrige este párrafo: ayer fuimos al parque y estubo bien", {"Escritura"}),
    ("resume en tres líneas la historia de Roma", {"Escritura", "Estudio"}),
    ("dame ideas para el nombre de un restaurante", {"General", "Escritura"}),
    ("que onda como estas", {"General"}),
    ("qué película me recomiendas para hoy", {"General"}),
    ("cuánta proteína tiene un huevo", {"General", "Estudio"}),
    ("vi un programa de televisión muy bueno ayer", {"General"}),
    ("programar una cita con el dentista el lunes", {"General"}),
)


def server_ready():
    try:
        return local_request(OLLAMA_URL + "/api/version", timeout=3).get("version")
    except Exception:
        return None


def start_server():
    if server_ready():
        return
    executable = shutil.which("ollama") or str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe")
    if Path(executable).exists():
        subprocess.Popen([executable, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(60):
        if server_ready():
            return
        time.sleep(1)
    raise RuntimeError("Ollama no respondió. Ábrelo desde el menú Inicio y vuelve a intentar.")


def pull(model):
    print(f"Descargando {model} si hace falta...", flush=True)
    request = Request(OLLAMA_URL + "/api/pull", data=json.dumps({"model": model}).encode("utf-8"), headers={"Content-Type": "application/json"})
    shown = -10
    with build_opener(ProxyHandler({})).open(request, timeout=3600) as response:
        for line in response:
            event = json.loads(line)
            if event.get("error"):
                raise RuntimeError(event["error"])
            if event.get("total") and event.get("completed"):
                percent = event["completed"] * 100 // event["total"]
                if percent >= shown + 10:
                    print(f"  {percent} %", flush=True)
                    shown = percent


def loaded(model):
    rows = local_request(OLLAMA_URL + "/api/ps", timeout=10).get("models", [])
    row = next((item for item in rows if item.get("name") == model), None)
    gigabyte = 1024 ** 3
    return {"memory_gb": round(row.get("size", 0) / gigabyte, 2), "graphics_memory_gb": round(row.get("size_vram", 0) / gigabyte, 2)} if row else None


def nvidia():
    """Memory in use on each NVIDIA card, to see whether Ollama uses the RTX."""
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits"],
                                capture_output=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    rows = []
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) == 3:
            rows.append({"name": parts[0], "used_mb": parts[1], "total_mb": parts[2]})
    return rows


def installed():
    gigabyte = 1024 ** 3
    return [{"name": row.get("name"), "size_gb": round(row.get("size", 0) / gigabyte, 2)} for row in local_request(OLLAMA_URL + "/api/tags", timeout=10).get("models", [])]


def wait_loaded(reader, seconds=180):
    for _ in range(seconds * 4):
        if reader._loaded() and not reader._loading:
            return True
        time.sleep(0.25)
    return False


def unload(model):
    local_request(OLLAMA_URL + "/api/chat", {"model": model, "messages": [], "keep_alive": 0}, timeout=30)


def evaluate(model):
    reader = LocalClassifier(model)
    unload(model)
    time.sleep(1)
    report = {"nvidia_before": nvidia()}
    # What DOBBY does when the model is not loaded: answer with its rules right away and load it.
    started = time.monotonic()
    first = reader.classify("necesito una app para mis gastos")
    report["unloaded_message_ms"] = round((time.monotonic() - started) * 1000)
    report["unloaded_message_used_rules"] = first is None
    report["load_ms"] = round((time.monotonic() - started) * 1000) if wait_loaded(reader) else None
    report["nvidia_loaded"] = nvidia()
    mistakes, failures, times = [], [], []
    for text, accepted in SAMPLES:
        started = time.monotonic()
        try:
            answer = reader._ask(text, timeout=60)
        except Exception as error:
            failures.append({"text": text, "error": type(error).__name__ + ": " + str(error)[:200]})
            continue
        elapsed = round((time.monotonic() - started) * 1000)
        times.append(elapsed)
        if answer["mode"] not in accepted:
            mistakes.append({"text": text, "answered": answer["mode"], "expected": sorted(accepted)})
        print(f"  {'bien' if answer['mode'] in accepted else 'MAL '}  {answer['mode']:<10} {answer['weight']:<6} {elapsed:>6} ms  {text[:60]}", flush=True)
    report["memory_while_loaded"] = loaded(model)
    unload(model)
    time.sleep(2)
    # A second load from disk, as when you come back after the 3 minutes.
    started = time.monotonic()
    reader.warm()
    report["second_load_ms"] = round((time.monotonic() - started) * 1000) if wait_loaded(reader) else None
    unload(model)
    time.sleep(2)
    report.update({"correct": len(SAMPLES) - len(mistakes) - len(failures), "total": len(SAMPLES),
                   "average_ms": round(sum(times) / len(times)) if times else None, "slowest_ms": max(times) if times else None,
                   "freed_after_unload": loaded(model) is None, "nvidia_after": nvidia(), "mistakes": mistakes, "failures": failures})
    return report


def main():
    report = {"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        start_server()
        report["ollama_version"] = server_ready()
        report["installed_before"] = installed()
        report["models"] = {}
        for model in MODELS:
            pull(model)
            print(f"Probando {model}...", flush=True)
            report["models"][model] = evaluate(model)
        report["finished"] = True
    except Exception as error:
        report["finished"] = False
        report["failure"] = type(error).__name__ + ": " + str(error)[:400]
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Informe guardado en " + str(OUTPUT))
    for model, result in report.get("models", {}).items():
        print(f"{model}: {result['correct']} de {result['total']} bien, {result['average_ms']} ms en promedio, carga {result['load_ms']} ms")
    if not report["finished"]:
        print("La comprobacion no termino: " + report["failure"])
    return 0 if report["finished"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
