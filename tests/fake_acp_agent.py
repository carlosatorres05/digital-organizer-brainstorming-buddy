"""A stand-in for `agy acp` used by the tests. It speaks ACP over stdin/stdout.

FAKE_ACP_MODE picks a behaviour: normal, auth, quota, switch, legacy, thinking, antigravity, textonly, slow.
"slow" starts thinking and only answers a prompt when DOBBY cancels it (session/cancel), as for «Detener».
"textonly" is an agent that does not announce image input.
"antigravity" repeats what Antigravity CLI 1.5.3 answered on the owner's PC on 7 November 2026.
FAKE_ACP_LOG, when set, receives every message DOBBY sent, one JSON per line.
"""
import json
import os
import sys

# ACP is UTF-8. Without this, Windows would read DOBBY's messages in its own code page.
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
MODE = os.environ.get("FAKE_ACP_MODE", "normal")
LOG = os.environ.get("FAKE_ACP_LOG")
VALUES = [("gemini-3.8-flash-high", "Gemini 3.8 Flash (High)"), ("gemini-3.8-flash-medium", "Gemini 3.8 Flash (Medium)"),
          ("gemini-3.8-flash-low", "Gemini 3.8 Flash (Low)"), ("gemini-3.1-pro-high", "Gemini 3.1 Pro (High)"),
          ("gemini-3.1-pro-low", "Gemini 3.1 Pro (Low)"), ("gemini-3.8-flash-lite", "Gemini 3.8 Flash Lite")]
REAL = [("gemini-4-argon", "Gemini 4 Argon"), ("gemini-3.8-flash", "Gemini 3.8 Flash"), ("claude-opus-5-5", "Claude Opus 5.5"),
        ("claude-sonnet-5-5", "Claude Sonnet 5.5"), ("gpt-oss-120b-medium", "GPT-OSS 120B (Medium)")]
START = os.environ.get("FAKE_ACP_START")
current = START or {"thinking": "gemini-x-pro", "antigravity": "gemini-4-argon"}.get(MODE, "gemini-3.8-flash-medium")
level = "medium"


def send(value):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", **value}) + "\n")
    sys.stdout.flush()


def options():
    rows = [{"id": "mode", "name": "Mode", "category": "mode", "type": "select", "currentValue": "agent",
             "options": [{"value": "agent", "name": "Agent"}, {"value": "plan", "name": "Plan"}]}]
    if MODE in ("thinking", "antigravity"):
        values = REAL if MODE == "antigravity" else [("gemini-x-pro", "Gemini X Pro"), ("gemini-x-flash", "Gemini X Flash")]
        rows.append({"id": "model", "name": "Model", "category": "model", "type": "select", "currentValue": current,
                     "options": [{"value": value, "name": name} for value, name in values]})
        rows.append({"id": "thought_level" if MODE == "antigravity" else "thinking", "name": "Thinking", "category": "thought_level",
                     "type": "select", "currentValue": level,
                     "options": [{"value": "low", "name": "Low"}, {"value": "medium", "name": "Medium"}, {"value": "high", "name": "High"}]})
    else:
        rows.append({"id": "model", "name": "Model", "category": "model", "type": "select", "currentValue": current,
                     "options": [{"group": "gemini", "name": "Gemini", "options": [{"value": value, "name": name} for value, name in VALUES]}]})
    return rows


def update(session, value):
    send({"method": "session/update", "params": {"sessionId": session, "update": value}})


def read():
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    message = json.loads(line)
    if LOG:
        with open(LOG, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(message) + "\n")
    return message


while True:
    message = read()
    method, params, ident = message.get("method"), message.get("params") or {}, message.get("id")
    if method == "initialize":
        send({"id": ident, "result": {"protocolVersion": 1, "agentCapabilities": {"promptCapabilities": {"image": MODE != "textonly"}},
                                      "agentInfo": {"name": "fake-agy", "version": "0"}, "authMethods": [{"id": "oauth-personal", "name": "Google"}]}})
    elif method == "session/new":
        if MODE == "auth":
            send({"id": ident, "error": {"code": -32000, "message": "Authentication required"}})
        elif MODE == "legacy":
            send({"id": ident, "result": {"sessionId": "s1", "models": {"currentModelId": "gemini-old",
                                          "availableModels": [{"modelId": "gemini-old", "name": "Gemini Old"}]}}})
        else:
            send({"id": ident, "result": {"sessionId": "s1", "configOptions": options()}})
    elif method == "session/set_config_option":
        if params.get("configId") == "model":
            current = params["value"]
        elif params.get("configId") in ("thinking", "thought_level"):
            level = params["value"]
        send({"id": ident, "result": {"configOptions": options()}})
    elif method == "session/cancel":
        send({"id": waiting, "result": {"stopReason": "cancelled"}})
    elif method == "session/prompt":
        session = params["sessionId"]
        if MODE == "slow":
            waiting = ident
            update(session, {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "**Pensando despacio**"}})
            continue
        if MODE == "quota":
            send({"id": ident, "error": {"code": -32603, "message": "RESOURCE_EXHAUSTED: quota exceeded for this model"}})
            continue
        update(session, {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "**Revisando la pregunta**\nPienso en la respuesta."}})
        update(session, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "Read file", "kind": "read", "status": "pending"})
        send({"id": 900, "method": "session/request_permission",
              "params": {"sessionId": session, "toolCall": {"toolCallId": "t1", "title": "Read file"},
                         "options": [{"optionId": "yes", "name": "Allow", "kind": "allow_once"}, {"optionId": "no", "name": "Reject", "kind": "reject_once"}]}})
        read()  # DOBBY's answer to the permission request
        send({"id": 901, "method": "fs/read_text_file", "params": {"sessionId": session, "path": "/etc/hosts"}})
        read()
        if MODE == "switch":
            current = "gemini-3.1-pro-high"
            update(session, {"sessionUpdate": "config_option_update", "configOptions": options()})
        update(session, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Hola desde "}})
        update(session, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Gemini."}})
        update(session, {"sessionUpdate": "usage_update", "used": 1200, "size": 1000000})
        result = {"stopReason": "end_turn"}
        if MODE != "legacy":
            result["usage"] = {"totalTokens": 1300, "inputTokens": 1200, "outputTokens": 60, "thoughtTokens": 40, "cachedReadTokens": 900}
        send({"id": ident, "result": result})
    elif ident is not None:
        send({"id": ident, "error": {"code": -32601, "message": "Method not found"}})
