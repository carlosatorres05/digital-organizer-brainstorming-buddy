"""Comprobación real de la búsqueda web de ChatGPT que usa la sección Empleo.

Abre el programa oficial de Codex igual que la búsqueda de Empleo y pide una búsqueda muy corta.
Guarda en data/busqueda-web-probe.json lo que pasó, sin correo, cuentas ni credenciales.
Usa tu plan: un solo mensaje. El contexto de las herramientas también consume tokens, aunque
el mensaje sea breve. No reintenta con permisos más amplios.

Ejecutar: python tests/probar_busqueda_web.py  (o doble clic en probar-busqueda-web.cmd)
"""
from __future__ import annotations

import json
from pathlib import Path, PureWindowsPath
import platform
import re
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from workbench import codex_client  # noqa: E402
from workbench.codex_client import SEARCH_INSTRUCTIONS, CodexClient, JsonRpcProcess, locate_codex  # noqa: E402
from workbench.jobs import SEARCH_MODEL  # noqa: E402

OUTPUT = ROOT / "data" / "busqueda-web-probe.json"
RUNTIME = ROOT / "data" / "chat-runtime"
PROMPT = ("Usa la herramienta de búsqueda web para buscar «Reed jobs Hull» y responde solo con el título de la primera "
          "página que encuentres. Si no tienes una herramienta de búsqueda web, responde exactamente: SIN_HERRAMIENTA")
LOOSE = ("environments", "runtimeWorkspaceRoots", "dynamicTools")
# One check matching Empleo. Do not spend extra turns widening permissions automatically.
VARIANTS = (("como_dobby", {}),)


class ProbeError(Exception):
    pass


def clean(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[correo]", text)
    text = re.sub(r"[A-Za-z]:(?:\\\\|\\)Users(?:\\\\|\\)[^\\\"]+", "[usuario]", text)
    return text if isinstance(value, str) else json.loads(text)


def raw_call(rpc, method, params, timeout=60):
    """Like JsonRpcProcess.call, but keeps Codex's own error text (without e-mail or user folder)."""
    rpc.serial += 1
    request_id = rpc.serial
    rpc.send({"method": method, "id": request_id, "params": params})
    deadline = time.monotonic() + timeout
    while True:
        message = rpc._next(deadline)
        if message.get("id") == request_id:
            if "error" in message:
                raise ProbeError(clean(message["error"]))
            return message.get("result", {})
        rpc.events.append(message)


def search_settings(effective):
    found = {"web_search": effective.get("web_search"), "tools.web_search": (effective.get("tools") or {}).get("web_search"),
             "sandbox_mode": effective.get("sandbox_mode")}
    found.update({"features." + key: value for key, value in (effective.get("features") or {}).items() if "search" in key})
    return clean(found)


def turn(name, options):
    record = {"variant": name}
    saved = codex_client.DISABLED_FEATURES
    if options.get("disable") is False:
        codex_client.DISABLED_FEATURES = ()
    try:
        with JsonRpcProcess(RUNTIME, web_search="live") as rpc:
            started = raw_call(rpc, "initialize", {"clientInfo": {"name": "dobby_local", "title": "DOBBY", "version": "0.4.0"},
                                                   "capabilities": {"experimentalApi": True}}, timeout=30)
            rpc.notify("initialized", {})
            record["user_agent"] = clean(str(started.get("userAgent") or ""))[:200]
            account = raw_call(rpc, "account/read", {"refreshToken": False}, timeout=30).get("account") or {}
            record["account_type"], record["plan"] = account.get("type"), account.get("planType")
            catalog = CodexClient(RUNTIME, transport_factory=lambda: rpc)._catalog(rpc)
            row = next((item for item in catalog["models"] if item["id"] == SEARCH_MODEL), None) or next(
                item for item in catalog["models"] if item["id"] == catalog["default_model"])
            effort = next((level for level in ("minimal", "low", "medium") if level in row["efforts"]), row["default_effort"])
            record["model"], record["effort"] = row["id"], effort
            effective = raw_call(rpc, "config/read", {"includeLayers": False, "cwd": str(RUNTIME)}, timeout=30).get("config", {})
            record["settings"] = search_settings(effective)
            config = {"mcp_servers": {server: {"enabled": False} for server in effective.get("mcp_servers", {})},
                      "developer_instructions": "", "instructions": "", "project_doc_max_bytes": 0, "web_search": "live", "notify": []}
            if options.get("disable") is not False:
                config["features"] = {feature: False for feature in codex_client.disabled_features(web_search=True)}
            params = {"model": row["id"], "modelProvider": "openai", "allowProviderModelFallback": False, "cwd": str(RUNTIME),
                      "approvalPolicy": "never", "sandbox": "read-only", "environments": [], "runtimeWorkspaceRoots": [],
                      "dynamicTools": [], "ephemeral": True, "baseInstructions": SEARCH_INSTRUCTIONS,
                      "developerInstructions": SEARCH_INSTRUCTIONS, "config": config, "serviceName": "dobby_local"}
            if options.get("own_instructions") is False:
                del params["baseInstructions"]
            for key in options.get("drop", ()):
                params.pop(key, None)
            thread = raw_call(rpc, "thread/start", params, timeout=45)
            inner = thread.get("thread") or {}
            record["thread"] = {"keys": sorted(thread), "thread_keys": sorted(inner), "model": thread.get("model"),
                                "sandbox": clean(thread.get("sandbox")), "environments": len(inner.get("environments") or []),
                                "instruction_sources": len(thread.get("instructionSources") or [])}
            turn_params = {"threadId": inner.get("id"), "model": row["id"], "effort": effort, "summary": "auto", "approvalPolicy": "never",
                           "sandboxPolicy": {"type": "readOnly"}, "environments": [], "runtimeWorkspaceRoots": [],
                           "input": [{"type": "text", "text": PROMPT}]}
            for key in options.get("drop", ()):
                turn_params.pop(key, None)
            raw_call(rpc, "turn/start", turn_params, timeout=45)
            kinds, searches, answer, deadline = {}, [], "", time.monotonic() + 240
            while True:
                event = rpc.next_event(deadline)
                method, payload = event.get("method"), event.get("params", {})
                item = payload.get("item") or {}
                kind = method + (":" + str(item.get("type")) if item else "")
                kinds[kind] = kinds.get(kind, 0) + 1
                if method == "item/started" and item.get("type") == "webSearch":
                    searches.append(clean({"query": item.get("query"), "action": item.get("action")}))
                if method == "item/completed" and item.get("type") == "agentMessage":
                    answer = str(item.get("text") or "")
                if method == "thread/tokenUsage/updated":
                    record["usage"] = (payload.get("tokenUsage") or {}).get("last")
                if method == "turn/completed":
                    done = payload.get("turn") or {}
                    record["turn_status"] = done.get("status")
                    if done.get("error"):
                        record["turn_error"] = clean(done.get("error"))
                    break
            record.update({"events": kinds, "web_searches": searches, "answer": clean(answer[:300]), "worked": bool(searches)})
    except Exception as error:
        record.update({"worked": False, "error": clean(type(error).__name__ + ": " + str(error))[:600]})
    finally:
        codex_client.DISABLED_FEATURES = saved
    return record


def main():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    report = {"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "platform": platform.platform(), "attempts": []}
    try:
        report["codex"] = clean("/".join(PureWindowsPath(locate_codex()).parts[-3:]))
    except Exception as error:
        report["codex"] = clean(str(error))
    for name, options in VARIANTS:
        print("Probando: " + name + " ...", flush=True)
        result = turn(name, options)
        report["attempts"].append(result)
        print("  busco en la web" if result.get("worked") else "  no busco: " + str(result.get("error") or result.get("answer") or "")[:160], flush=True)
        if result.get("worked"):
            report["works_with"] = name
            break
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Informe guardado en " + str(OUTPUT))
    print("La busqueda web funciono con: " + report["works_with"] if report.get("works_with") else "La busqueda web no funciono con ninguna forma.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
