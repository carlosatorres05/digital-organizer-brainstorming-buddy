"""Comprobación real de Gemini en DOBBY con la cuenta de esta computadora.

Abre el programa oficial `agy acp` (nunca `agy -p`), revisa la sesión y los modelos,
y manda dos mensajes muy cortos: uno con el modelo predeterminado y otro eligiendo
modelo, como hace DOBBY. Guarda en data/gemini-probe.json lo que pasó, sin correo
ni credenciales. Gasta una parte mínima de tu cuota de Gemini.

Ejecutar: python tests/probar_gemini_real.py
Con --login-check solo revisa si hay sesión: termina con 2 si falta iniciarla.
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

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from workbench.gemini_client import AUTH_REQUIRED, PROTOCOL_VERSION, AcpError, AcpProcess, GeminiClient, locate_agy  # noqa: E402

OUTPUT = ROOT / "data" / "gemini-probe.json"
RUNTIME = ROOT / "data" / "gemini-runtime"
TEST_PROMPT = "Responde únicamente con la palabra OK."
# AGENTS.md and GEMINI.md are for whoever edits DOBBY's code; the chat should not receive them.
RULES_PROMPT = ("Si entre tus instrucciones aparece el contenido de un archivo AGENTS.md o GEMINI.md, copia su primera línea. "
                "Si no aparece, responde únicamente NINGUNO.")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def clean(value):
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[correo]", text)
    return json.loads(text) if not isinstance(value, str) else text


def attempt(action):
    started = time.monotonic()
    try:
        result = action() or {}
        return {"ok": True, "elapsed_ms": round((time.monotonic() - started) * 1000), **result}
    except Exception as error:
        return {"ok": False, "elapsed_ms": round((time.monotonic() - started) * 1000), "error": clean(type(error).__name__ + ": " + str(error))}


def open_session(acp, updates):
    info = acp.request("initialize", {"protocolVersion": PROTOCOL_VERSION,
                                      "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
                                      "clientInfo": {"name": "dobby", "title": "DOBBY", "version": "1"}}, timeout=60, on_update=updates.append)
    session = acp.request("session/new", {"cwd": str(RUNTIME.resolve()), "mcpServers": []}, timeout=60, on_update=updates.append)
    return info, session


def login_check():
    try:
        with AcpProcess(RUNTIME) as acp:
            open_session(acp, [])
        return 0
    except AcpError as error:
        return 2 if error.code == AUTH_REQUIRED or "auth" in str(error).lower() else 1
    except Exception:
        return 1


def raw_turn():
    updates = []
    with AcpProcess(RUNTIME) as acp:
        info, session = open_session(acp, updates)
        started = time.monotonic()
        result = acp.request("session/prompt", {"sessionId": session["sessionId"], "prompt": [{"type": "text", "text": TEST_PROMPT}]},
                             timeout=300, on_update=updates.append)
        elapsed = round((time.monotonic() - started) * 1000)
        denied = list(acp.denied)
    kinds = {}
    for update in updates:
        kinds[str(update.get("sessionUpdate"))] = kinds.get(str(update.get("sessionUpdate")), 0) + 1
    answer = "".join(str((update.get("content") or {}).get("text") or "") for update in updates if update.get("sessionUpdate") == "agent_message_chunk")
    samples = {}
    for update in updates:
        kind = str(update.get("sessionUpdate"))
        if kind not in samples:
            samples[kind] = clean(update) if kind not in ("agent_message_chunk", "agent_thought_chunk") else sorted(update)
    return {"initialize": clean(info), "session_keys": sorted(session), "config_options": clean(session.get("configOptions")),
            "models_field": clean(session.get("models")), "modes_field": clean(session.get("modes")), "session_meta": clean(session.get("_meta")),
            "prompt_result": clean(result), "prompt_ms": elapsed, "update_kinds": kinds, "update_samples": samples,
            "commands": commands(updates), "answer": answer[:200], "tools_denied": denied}


def commands(updates):
    names = []
    for update in updates:
        if update.get("sessionUpdate") == "available_commands_update":
            names += [str(item.get("name")) for item in update.get("availableCommands") or [] if isinstance(item, dict)]
    return list(dict.fromkeys(names))


def usage_command(advertised):
    """Lee /usage como lo haría una app ACP, solo si el programa lo ofrece como comando.

    Es lo que DOBBY necesitaría para mostrar la cuota de Gemini y poder usarlo en Auto.
    """
    if "usage" not in [name.lstrip("/") for name in advertised]:
        return {"advertised": False}
    updates = []
    with AcpProcess(RUNTIME) as acp:
        _, session = open_session(acp, updates)
        result = acp.request("session/prompt", {"sessionId": session["sessionId"], "prompt": [{"type": "text", "text": "/usage"}]},
                             timeout=90, on_update=updates.append)
    text = "".join(str((update.get("content") or {}).get("text") or "") for update in updates if update.get("sessionUpdate") == "agent_message_chunk")
    kinds = sorted({str(update.get("sessionUpdate")) for update in updates})
    others = [clean(update) for update in updates if update.get("sessionUpdate") not in ("agent_message_chunk", "available_commands_update")][:8]
    return {"advertised": True, "prompt_result": clean(result), "update_kinds": kinds, "text": clean(text[:4000]), "other_updates": others}


def rules_check(client, model):
    """Same message from DOBBY's folder and from one outside the project: if Antigravity loaded
    AGENTS.md or GEMINI.md from a parent folder, the first one costs several hundred more tokens."""
    inside = client.complete(TEST_PROMPT, [], model, "low")
    outside = GeminiClient(Path(tempfile.gettempdir()) / "dobby-gemini-check").complete(TEST_PROMPT, [], model, "low")
    told = client.complete(RULES_PROMPT, [], model, "low")
    tokens = [(answer.get("usage") or {}).get("inputTokens") for answer in (inside, outside)]
    return {"input_tokens_inside": tokens[0], "input_tokens_outside": tokens[1],
            "difference": tokens[0] - tokens[1] if None not in tokens else None, "answer": told["answer"][:300]}


def program(arguments):
    result = subprocess.run([locate_agy(), *arguments], cwd=RUNTIME, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, creationflags=NO_WINDOW)
    # Some programs print their help to stderr.
    return clean((result.stdout + result.stderr).decode("utf-8", "replace").strip()[:3000])


def suite(command):
    try:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, timeout=300, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as error:
        return {"ran": False, "error": str(error)}
    output = (result.stdout + result.stderr).decode("utf-8", "replace")
    lines = [line for line in output.splitlines() if re.match(r"(Ran \d|OK|FAILED|\S* ?(tests|pass|fail) \d|FAIL:|ERROR:|not ok)", line)]
    return {"ran": True, "returncode": result.returncode, "summary": lines[-16:]}


def main():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    if "--login-check" in sys.argv:
        return login_check()
    report = {"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "platform": platform.platform()}
    report["version"] = attempt(lambda: {"text": program(["--version"])})
    report["models_command"] = attempt(lambda: {"text": program(["models"])})
    report["help"] = attempt(lambda: {"text": program(["--help"])})
    report["acp_help"] = attempt(lambda: {"text": program(["acp", "--help"])})
    report["raw_turn"] = attempt(raw_turn)
    report["usage_command"] = attempt(lambda: usage_command(report["raw_turn"].get("commands") or []))
    client = GeminiClient(RUNTIME)
    configuration = client.config()
    report["catalog"] = {key: configuration.get(key) for key in ("available", "auth_type", "default_model", "message")}
    report["catalog"]["models"] = [{key: row.get(key) for key in ("id", "name", "efforts", "default_effort", "tier")} for row in configuration.get("models", [])]
    seen = []

    def default_turn():
        result = client.complete(TEST_PROMPT, [], on_progress=lambda text, thought=None: seen.append(text))
        return {"answer": result["answer"][:200], "model": result["model"], "effort": result["effort"], "thought_characters": len(result["thought"] or ""),
                "usage": result["usage"]}
    report["dobby_default"] = attempt(default_turn)
    report["statuses"] = list(dict.fromkeys(seen))[:12]
    others = [row for row in configuration.get("models", []) if row["id"] != configuration.get("default_model")]
    if others:
        row = others[0]
        level = "low" if "low" in row["efforts"] else row["efforts"][0]
        report["dobby_chosen"] = attempt(lambda: {key: value for key, value in client.complete(TEST_PROMPT, [], row["id"], level).items()
                                                  if key in ("answer", "model", "effort")} | {"asked": [row["id"], level]})
    report["sees_rules"] = attempt(lambda: rules_check(client, configuration.get("default_model")))
    report["python_tests"] = suite([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-q"])
    node = shutil.which("node")
    report["interface_tests"] = suite([node, "--test", "tests/test_frontend.cjs"]) if node else {"ran": False}
    report["finished"] = True
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Informe guardado en " + str(OUTPUT))
    print("Gemini respondio." if report["raw_turn"].get("ok") else "Gemini no respondio: " + str(report["raw_turn"].get("error")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
