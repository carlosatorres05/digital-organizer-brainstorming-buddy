"""Comprobación real de Claude en DOBBY con la cuenta de esta computadora.

Usa el mismo código que la app sobre una base de datos temporal: lee el catálogo y la
cuota, manda un mensaje muy corto con cada modelo y prueba el chat con historial y Auto.
ChatGPT solo se consulta para leer su cuota; no recibe ningún mensaje.
Guarda en data/claude-probe.json lo que pasó, sin correo ni credenciales.

Ejecutar: python tests/probar_claude_real.py
Gasta una pequeña parte del plan de Claude porque los mensajes de prueba son reales.
"""
from __future__ import annotations

import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from workbench.chat import ChatService  # noqa: E402
from workbench.claude_client import ClaudeClient, ClaudeStreamProcess, locate_claude  # noqa: E402
from workbench.codex_client import CodexClient  # noqa: E402
from workbench.core import Store  # noqa: E402

OUTPUT = ROOT / "data" / "claude-probe.json"
TEST_PROMPT = "Responde únicamente con la palabra OK."
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def clean(text):
    return re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[correo]", text or "")


def attempt(action):
    """A failure in one check is reported and does not hide the others."""
    started = time.monotonic()
    try:
        result = action()
        return {"ok": True, "elapsed_ms": round((time.monotonic() - started) * 1000), **(result or {})}
    except Exception as error:
        return {"ok": False, "elapsed_ms": round((time.monotonic() - started) * 1000), "error": clean(type(error).__name__ + ": " + str(error))}


def message_checks(client):
    configuration = client.config()
    results = {}
    outside = [model for model in configuration.get("models", []) if model.get("needs_credits")]
    for model in outside:
        # Substitution stays off, so a refused model sends nothing and spends nothing.
        results[model["id"]] = attempt(lambda model_id=model["id"]: {"answer": client.complete(TEST_PROMPT, [], model_id, "low")["answer"]})
    for model in configuration.get("models", []):
        effort = "low" if "low" in model["efforts"] else "default"
        if model.get("needs_credits"):
            continue
        def send(model_id=model["id"], chosen=effort):
            answer = client.complete(TEST_PROMPT, [], model_id, chosen)
            return {key: answer.get(key) for key in ("answer", "model", "effort", "usage")}
        results[model["id"]] = attempt(send)
    return results


def refused_model(model_id):
    """Ask the program directly and record how it refuses. Substitution stays off."""
    with ClaudeStreamProcess(ROOT / "data" / "claude-runtime", model=model_id, effort="low") as stream:
        stream.control("initialize", {"hooks": {}, "sdkMcpServers": [], "skills": []}, timeout=45)
        stream.write({"type": "user", "session_id": "", "parent_tool_use_id": None, "client_composed": True,
                      "message": {"role": "user", "content": TEST_PROMPT}})
        deadline, frames = time.monotonic() + 60, []
        while time.monotonic() < deadline:
            frame = stream.next_event(deadline)
            frames.append({key: frame.get(key) for key in ("type", "subtype", "model", "is_error", "api_error", "is_api_error_message", "api_error_status", "fallbackModel") if frame.get(key) is not None})
            if frame.get("type") == "assistant":
                frames[-1]["message_model"] = frame.get("message", {}).get("model")
                frames[-1]["text"] = clean(json.dumps(frame.get("message", {}).get("content"), ensure_ascii=False))[:300]
            if frame.get("type") == "result":
                frames[-1]["result"] = clean(str(frame.get("result")))[:300]
                break
    return {"frames": frames}


def quota_fields(usage):
    return {key: (usage or {}).get(key) for key in ("used_percent", "remaining_percent", "observed_delta", "after_pending")}


def turn_fields(result):
    return {key: result.get(key) for key in ("provider", "model", "effort", "reason", "configuration_reason")}


def chat_checks(chat):
    conversation, results = str(uuid.uuid4()), {}
    def spec(task, **changes):
        return {"id": str(uuid.uuid4()), "conversation_id": conversation, "project_id": 1, "task": task, **changes}
    def first():
        request = spec(TEST_PROMPT, provider="Claude")
        plan = chat.plan(request)
        result = chat.send(request)
        time.sleep(3)
        saved = chat.history(1, conversation)["items"][-1]
        return {"plan": plan["decision"], "plan_remaining": plan["quota"]["remaining_percent"], **turn_fields(result),
                "usage": saved.get("usage"), "quota_usage": quota_fields(saved.get("quota_usage"))}
    def follow_up():
        result = chat.send(spec("¿Qué palabra respondiste antes? Contesta solo esa palabra.", provider="Claude"))
        return {"answer": result["answer"][:80], **turn_fields(result)}
    def written():
        return turn_fields(chat.send({**spec("Redacta en una sola línea un aviso de que llegaré tarde."), "conversation_id": str(uuid.uuid4()), "provider": "Claude"}))
    def auto_plans():
        development = chat.plan(spec("Escribe una función en Python para sumar valores."))
        general = chat.plan({**spec("Dame una idea para el nombre de un proyecto."), "conversation_id": str(uuid.uuid4())})
        return {"development": {key: development.get(key) for key in ("decision", "provider", "model", "effort")},
                "general": {key: general.get(key) for key in ("decision", "provider", "model", "effort")}}
    def auto_send():
        result = chat.send({**spec("Escribe en Python una función que devuelva 1. Contesta solo con el código."), "conversation_id": str(uuid.uuid4())})
        return {**turn_fields(result), "answer_characters": len(result["answer"])}
    for name, action in (("first_message", first), ("history", follow_up), ("written", written), ("auto_plans", auto_plans), ("auto_send", auto_send)):
        results[name] = attempt(action)
    return results


def suite(command):
    try:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, timeout=300, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as error:
        return {"ran": False, "error": clean(str(error))}
    output = (result.stdout + result.stderr).decode("utf-8", "replace")
    lines = [line for line in output.splitlines() if re.match(r"(Ran \d|OK|FAILED|\S* ?(tests|pass|fail) \d|FAIL:|ERROR:|not ok)", line)]
    return {"ran": True, "returncode": result.returncode, "summary": lines[-16:]}


def main():
    report = {"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "platform": platform.platform()}
    data = ROOT / "data"
    client = ClaudeClient(data / "claude-runtime")
    temporary = Path(tempfile.mkdtemp(prefix="dobby-probe-"))
    try:
        version = subprocess.run([locate_claude(), "--version"], capture_output=True, timeout=30, creationflags=NO_WINDOW)
        report["claude_version"] = version.stdout.decode("utf-8", "replace").strip()
        configuration = client.config()
        report["catalog"] = {key: configuration.get(key) for key in ("available", "auth_type", "default_model", "message")}
        report["catalog"]["models"] = [{key: model.get(key) for key in ("id", "name", "tier", "needs_credits", "aliases")} for model in configuration.get("models", [])]
        state = client.quota_state()
        report["quota"] = {key: state["limits"].get(key) for key in ("available", "connected", "buckets", "message")}
        report["messages"] = message_checks(client)
        doubtful = [name for name, result in report["messages"].items() if not result["ok"]]
        report["refused_models"] = {name: attempt(lambda name=name: refused_model(name)) for name in doubtful}
        report["needs_credits_after"] = [model["id"] for model in client.config().get("models", []) if model.get("needs_credits")]
        store = Store(temporary / "probe.sqlite3")
        store.seed()
        chat = ChatService(store, providers={"ChatGPT": CodexClient(data / "chat-runtime"), "Claude": client})
        chatgpt = chat.config("ChatGPT")
        report["chatgpt_catalog"] = {"default_model": chatgpt.get("default_model"), "models": [{key: model.get(key) for key in ("id", "name", "default_effort", "efforts")} for model in chatgpt.get("models", [])]}
        report["chat"] = chat_checks(chat)
        report["quota_after"] = client.quota_state()["limits"].get("buckets")
        report["finished"] = True
    except Exception as error:
        report["finished"] = False
        report["failure"] = clean(type(error).__name__ + ": " + str(error))
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
    report["python_tests"] = suite([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-q"])
    node = shutil.which("node")
    report["interface_tests"] = suite([node, "--test", "tests/test_frontend.cjs"]) if node else {"ran": False, "error": "node no encontrado"}
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Informe guardado en " + str(OUTPUT))
    print("Comprobacion terminada." if report["finished"] else "La comprobacion no termino: " + report["failure"])
    return 0 if report["finished"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
