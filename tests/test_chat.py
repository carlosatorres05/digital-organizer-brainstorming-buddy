import io
import copy
import json
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from app import Handler
from workbench.chat import ChatError, ChatService
from workbench.codex_client import CodexClient
from workbench.core import Store


class FakeProvider:
    def __init__(self):
        self.calls = []
        self.failure = None
        self.usage = None
        self.configuration_reason = "Configuración confirmada por el proveedor de prueba."
        self.default_model = "gpt-6.1-sol"
        self.config_reads = self.quota_reads = 0
        self.input_modalities = ["text", "image"]
        self.quota_info = {"account_binding": "fake-account-1", "limits": {"available": True, "connected": True, "source": "codex",
                           "checked_at": "2026-10-28T12:00:00+00:00", "buckets": [{"id": "codex", "primary": {
                               "used_percent": 20, "remaining_percent": 80, "window_minutes": 10080, "resets_at": 1800000000}, "secondary": None}]}}

    def config(self):
        self.config_reads += 1
        return {"available": True, "provider": "ChatGPT", "auth_type": "chatgpt", "message": "Conectado",
                "models": [{"id": "gpt-6.1-sol", "name": "GPT-6.1 Sol", "default_effort": "low", "efforts": ["low", "max"], "input_modalities": self.input_modalities},
                           {"id": "gpt-6-sol", "name": "GPT-6 Sol", "default_effort": "medium", "efforts": ["medium", "max"], "input_modalities": self.input_modalities}],
                "default_model": self.default_model}

    def quota_state(self):
        self.quota_reads += 1
        return copy.deepcopy(self.quota_info)

    def complete(self, prompt, history, model, effort, *, image_inputs=None):
        self.calls.append({"prompt": prompt, "history": history, "model": model, "effort": effort})
        if image_inputs:
            self.calls[-1]["image_inputs"] = image_inputs
        if self.failure:
            raise self.failure
        actual_model = self.default_model if model == "Automático" else model
        default_effort = "medium" if actual_model == "gpt-6-sol" else "low"
        return {"answer": "Respuesta de prueba", "model": actual_model, "effort": default_effort if effort == "Automático" else effort, "usage": self.usage,
                "configuration_reason": self.configuration_reason, "catalog_default_model": self.default_model, "model_default_effort": default_effort}

    def usage_limits(self):
        return {"available": False, "connected": True, "provider": "ChatGPT", "scope": "account", "source": "codex",
                "checked_at": "2026-10-28T12:00:00+00:00", "buckets": [], "message": "No hay datos de cuota."}


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "chat.sqlite3")
        self.store.seed()
        self.provider = FakeProvider()
        self.chat = ChatService(self.store, self.provider)
        self.conversation = str(uuid.uuid4())

    def tearDown(self):
        self.tmp.cleanup()

    def spec(self, **overrides):
        result = {"id": str(uuid.uuid4()), "conversation_id": self.conversation, "project_id": 1,
                  "task": "Escribe una función en Python para sumar valores.", "mode": "Automático", "provider": "Automático"}
        result.update(overrides)
        return result

    def test_chat_auto_uses_only_connected_provider_and_does_not_change_prepare(self):
        result = self.chat.send(self.spec())
        self.assertEqual((result["mode"], result["provider"]), ("Desarrollo", "ChatGPT"))
        self.assertTrue(result["auto_mode"])
        self.assertTrue(result["auto_provider"])
        self.assertEqual(result["answer"], "Respuesta de prueba")
        self.assertIsNone(result["usage"])
        self.assertEqual(self.store.prepare(1, "Escribe una función en Python.")["provider"], "Claude")

    def test_retry_returns_saved_result_and_changed_request_is_rejected(self):
        spec = self.spec()
        first = self.chat.send(spec)
        self.assertEqual(self.chat.send(spec), first)
        self.assertEqual(len(self.provider.calls), 1)
        with self.assertRaises(ValueError):
            self.chat.send({**spec, "details": "Different material"})
        reopened = ChatService(Store(self.store.path), self.provider)
        self.assertEqual(reopened.send(spec), first)
        self.assertEqual(len(self.provider.calls), 1)

    def test_reviewed_task_preserves_original_locally_without_sending_or_replaying_it(self):
        task = "Resume este texto en dos frases."
        original = "Bueno, o sea, pues, " + task + "  \n"
        spec = self.spec(task=task, original_task=original)
        first = self.chat.send(spec)
        self.assertEqual(first["original_task"], original)
        self.assertIn(task, self.provider.calls[0]["prompt"])
        self.assertNotIn("Bueno, o sea, pues", self.provider.calls[0]["prompt"])
        self.assertEqual(self.chat.send(spec), first)
        reopened = ChatService(Store(self.store.path), self.provider)
        self.assertEqual(reopened.send(spec), first)
        self.assertEqual(len(self.provider.calls), 1)
        user, assistant = reopened.history(1, self.conversation)["items"]
        self.assertEqual(user["content"], task)
        self.assertEqual(user["original_task"], original)
        self.assertNotIn("original_task", assistant)
        self.assertEqual(reopened.conversations(1)[0]["title"], task)
        with self.store.connection() as db:
            saved = db.execute("SELECT content,context FROM chat_messages WHERE role='user'").fetchone()
        self.assertEqual(saved["content"], task)
        self.assertNotIn("Bueno, o sea, pues", saved["context"])
        with self.assertRaises(ValueError):
            reopened.send({**spec, "original_task": original + " Otro original."})
        reopened.send(self.spec(task="Ahora hazlo más breve."))
        replay = json.dumps(self.provider.calls[-1]["history"], ensure_ascii=False)
        self.assertIn(task, replay)
        self.assertNotIn("Bueno, o sea, pues", replay)

    def test_original_equal_to_task_keeps_legacy_idempotency_shape(self):
        spec = self.spec()
        first = self.chat.send(spec)
        same = self.chat.send({**spec, "original_task": spec["task"]})
        self.assertEqual(first, same)
        self.assertNotIn("original_task", same)
        self.assertNotIn("original_task", self.chat.history(1)["items"][0])
        self.assertEqual(len(self.provider.calls), 1)

    def test_invalid_original_text_is_rejected_before_account_access(self):
        for original in (None, True, 2, [], {}, "", " \n", "x" * 100001):
            with self.subTest(type=type(original).__name__, length=len(original) if isinstance(original, str) else None):
                with self.assertRaises(ValueError):
                    self.chat.send(self.spec(original_task=original))
        self.assertEqual(self.provider.config_reads, 0)
        self.assertEqual(self.provider.quota_reads, 0)
        self.assertEqual(self.provider.calls, [])

    def test_quota_consent_is_bound_to_the_reviewed_original_as_well_as_the_sent_task(self):
        window = self.provider.quota_info["limits"]["buckets"][0]["primary"]
        window["remaining_percent"], window["used_percent"] = 9, 91
        spec = self.spec(original_task="Bueno, o sea, escribe una función en Python para sumar valores.")
        plan = self.chat.plan(spec)
        with self.assertRaises(ChatError) as caught:
            self.chat.send({**spec, "original_task": spec["original_task"] + " Otra versión.",
                            "confirmation_token": plan["confirmation_token"]})
        self.assertEqual(caught.exception.payload["code"], "quota_confirmation_required")
        self.assertEqual(self.provider.calls, [])

    def test_history_preserves_actual_usage_and_configuration_after_reopen(self):
        self.provider.usage = {"totalTokens": 20, "inputTokens": 15, "outputTokens": 5,
                               "reasoningOutputTokens": 2, "cachedInputTokens": 3, "cacheWriteInputTokens": 0}
        spec = self.spec(mode="Escritura", provider="ChatGPT", model="gpt-6.1-sol", effort="low")
        result = self.chat.send(spec)
        reopened = ChatService(Store(self.store.path), self.provider)
        item = reopened.history(1)["items"][1]
        self.assertEqual(item["usage"], self.provider.usage)
        self.assertEqual(item["routing"]["requested_mode"], "Escritura")
        self.assertFalse(item["routing"]["auto_provider"])
        self.assertEqual(item["routing"]["reason"], result["reason"])
        self.assertEqual(item["configuration"]["requested_model"], "gpt-6.1-sol")
        self.assertFalse(item["configuration"]["auto_model"])
        self.assertFalse(item["configuration"]["auto_effort"])
        self.assertEqual(item["configuration"]["reason"], self.provider.configuration_reason)
        self.assertEqual(reopened.send(spec)["usage"], self.provider.usage)
        self.assertEqual(len(self.provider.calls), 1)

    def test_legacy_history_recovers_saved_facts_without_guessing_model_selection(self):
        spec = self.spec()
        result = self.chat.send(spec)
        legacy = {key: result[key] for key in ("id", "conversation_id", "provider", "mode", "model", "effort", "auto_mode", "auto_provider", "reason")}
        legacy["usage"] = {"inputTokens": 10, "outputTokens": 2}
        with self.store.connection() as db:
            db.execute("UPDATE chat_requests SET result=? WHERE id=?", (json.dumps(legacy), spec["id"]))
        item = self.chat.history(1)["items"][1]
        self.assertEqual(item["usage"], legacy["usage"])
        self.assertNotIn("totalTokens", item["usage"])
        self.assertEqual(item["routing"]["requested_mode"], "Automático")
        self.assertEqual(item["routing"]["reason"], legacy["reason"])
        for key in ("requested_model", "requested_effort", "auto_model", "auto_effort", "reason"):
            self.assertIsNone(item["configuration"][key])
        self.assertEqual(item["configuration"]["model"], "gpt-6.1-sol")

    def test_seven_day_usage_counts_unique_completed_requests_and_keeps_missing_totals_unknown(self):
        self.provider.usage = {"totalTokens": 20, "inputTokens": 15, "outputTokens": 5, "reasoningOutputTokens": 2}
        first = self.spec()
        self.chat.send(first)
        self.chat.send(first)
        self.provider.usage = {"totalTokens": 30, "inputTokens": 20, "outputTokens": 10}
        self.chat.send(self.spec(project_id=2, conversation_id=str(uuid.uuid4())))
        old = self.spec()
        self.chat.send(old)
        checked = datetime.now(timezone.utc) + timedelta(seconds=1)
        with self.store.connection() as db:
            db.execute("UPDATE chat_requests SET updated_at=? WHERE id=?", ((checked - timedelta(days=8)).isoformat(), old["id"]))
        self.provider.failure = ChatError("Fallo de prueba")
        with self.assertRaises(ChatError):
            self.chat.send(self.spec())
        self.provider.failure = None
        app = self.chat.usage(at=checked)["app"]
        self.assertEqual(app["completed_requests"], 2)
        self.assertEqual(app["messages"], 4)
        self.assertEqual(app["tokens"]["total"], 50)
        self.assertEqual(app["tokens"]["input"], 35)
        self.assertEqual(app["tokens"]["output"], 15)
        self.assertIsNone(app["tokens"]["reasoning"])
        self.assertEqual(app["known_tokens"]["reasoning"], 2)
        self.assertEqual(app["unknown"]["reasoning"], 1)
        self.provider.usage = {"inputTokens": 7, "outputTokens": 3}
        self.chat.send(self.spec())
        count_before_read = len(self.provider.calls)
        app = self.chat.usage(at=checked)["app"]
        self.assertEqual(app["completed_requests"], 3)
        self.assertIsNone(app["tokens"]["total"])
        self.assertEqual(app["known_tokens"]["total"], 50)
        self.assertEqual(app["unknown"]["total"], 1)
        self.assertEqual(app["tokens"]["input"], 42)
        self.assertEqual(len(self.provider.calls), count_before_read)

    def test_empty_usage_and_unconnected_providers_are_unknown_not_zero(self):
        result = self.chat.usage()
        self.assertEqual(result["app"]["completed_requests"], 0)
        self.assertIsNone(result["app"]["tokens"]["total"])
        self.assertIsNone(result["app"]["known_tokens"]["total"])
        self.assertTrue(result["connections"][0]["connected"])
        self.assertFalse(result["connections"][0]["limits"]["available"])
        for connection in result["connections"][1:]:
            self.assertFalse(connection["connected"])
            self.assertEqual(connection["limits"]["buckets"], [])
        self.assertEqual(self.provider.calls, [])

    def test_startup_seed_renames_only_the_original_first_project_name(self):
        self.assertEqual(self.store.project(1)["name"], "DOBBY")
        with self.store.connection() as db:
            db.execute("UPDATE projects SET name='AI Workbench' WHERE id=1")
        self.store.seed()
        self.assertEqual(self.store.project(1)["name"], "DOBBY")
        with self.store.connection() as db:
            db.execute("UPDATE projects SET name='Mi nombre personal' WHERE id=1")
            db.execute("UPDATE projects SET name='AI Workbench' WHERE id=2")
        self.store.seed()
        self.assertEqual(self.store.project(1)["name"], "Mi nombre personal")
        self.assertEqual(self.store.project(2)["name"], "AI Workbench")
        code, state = self.request("GET", "/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(state["projects"][0]["kind"], "general")  # «Sin proyecto» first in the selector (0.1.49).
        self.assertEqual(state["projects"][1]["name"], "Mi nombre personal")

    def test_actual_saved_context_is_replayed_and_history_has_real_roles(self):
        note = self.store.save_note(1, "Contexto", "KEEP_CONTEXT_123", True)
        first = self.spec(task="Explícame qué es una función.", note_ids=[note])
        self.chat.send(first)
        self.store.delete_note(note)
        self.chat.send(self.spec(task="Dame otro ejemplo del mismo concepto.", mode="Estudio", provider="ChatGPT"))
        history = self.provider.calls[1]["history"]
        self.assertEqual([item["role"] for item in history], ["user", "assistant"])
        self.assertIn("KEEP_CONTEXT_123", history[0]["content"])
        self.assertEqual(history[1]["content"], "Respuesta de prueba")
        records = self.chat.history(1)
        self.assertEqual(records["conversation_id"], self.conversation)
        self.assertEqual([item["role"] for item in records["items"]], ["user", "assistant", "user", "assistant"])
        self.assertEqual(records["items"][0]["content"], first["task"])

    def test_conversations_and_messages_cannot_cross_projects(self):
        self.chat.send(self.spec())
        self.assertEqual(len(self.chat.conversations(1)), 1)
        self.assertEqual(self.chat.conversations(2), [])
        self.assertEqual(self.chat.history(2), {"conversation_id": None, "items": []})
        with self.assertRaises(ValueError):
            self.chat.history(2, self.conversation)
        with self.assertRaises(ValueError):
            self.chat.send(self.spec(project_id=2))
        private_note = self.store.save_note(2, "Private", "OTHER_PROJECT", True)
        with self.assertRaises(ValueError):
            self.chat.send(self.spec(note_ids=[private_note]))
        self.assertEqual(len(self.provider.calls), 1)

    def test_invalid_manual_provider_mode_or_uuid_never_calls_provider(self):
        for override in ({"provider": "Claude"}, {"provider": "Gemini"}, {"mode": "Invalid"},
                         {"id": "not-uuid"}, {"project_id": True}, {"note_ids": [True]}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.chat.send(self.spec(**override))
        self.assertEqual(self.provider.calls, [])

    def test_provider_failure_is_sanitized_and_retry_does_not_send_again(self):
        self.provider.failure = RuntimeError("PRIVATE_TOKEN_SHOULD_NOT_LEAK")
        spec = self.spec()
        for _ in range(2):
            with self.assertRaises(ChatError) as caught:
                self.chat.send(spec)
            self.assertNotIn("PRIVATE_TOKEN", str(caught.exception))
        self.assertEqual(len(self.provider.calls), 1)
        self.assertEqual(self.chat.history(1)["items"], [])

    def test_concurrent_retry_is_reserved_before_provider_call(self):
        entered, release = threading.Event(), threading.Event()
        original = self.provider.complete
        def blocked(*args):
            entered.set()
            release.wait(5)
            return original(*args)
        self.provider.complete = blocked
        spec = self.spec()
        result = []
        worker = threading.Thread(target=lambda: result.append(self.chat.send(spec)))
        worker.start()
        try:
            self.assertTrue(entered.wait(3))
            with self.assertRaises(ChatError) as caught:
                self.chat.send(spec)
            self.assertEqual(caught.exception.status, 409)
        finally:
            release.set()
            worker.join(5)
        self.assertEqual(len(result), 1)
        self.assertEqual(len(self.provider.calls), 1)

    def request(self, method, path, data=None, token=True, host="127.0.0.1:8765", origin=None):
        body = json.dumps(data).encode() if data is not None else b""
        raw = f"{method} {path} HTTP/1.0\r\nHost: {host}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n"
        if token:
            raw += "X-Workbench-Token: test-token\r\n"
        if origin:
            raw += f"Origin: {origin}\r\n"
        class Socket:
            output = bytearray()
            def makefile(self, *_):
                return io.BytesIO(raw.encode() + b"\r\n" + body)
            def sendall(self, value):
                self.output.extend(value)
        sock = Socket()
        Handler(sock, ("127.0.0.1", 1234), SimpleNamespace(server_address=("127.0.0.1", 8765)),
                store=self.store, csrf="test-token", chat=self.chat)
        headers, response = bytes(sock.output).split(b"\r\n\r\n", 1)
        return int(headers.split(b" ")[1]), json.loads(response)

    def test_cleanup_endpoint_is_local_and_never_initializes_chat_or_reads_accounts(self):
        task = "Bueno, o sea, necesito un resumen en español, sin perder la fecha 28/10/2026."
        with patch.object(Handler, "chat_service", side_effect=AssertionError("Cleanup must not access any chat service")):
            code, result = self.request("POST", "/api/message/clean", {"task": task})
        self.assertEqual(code, 200)
        self.assertEqual(result["original"], task)
        self.assertTrue(result["changed"])
        self.assertLess(result["cleaned_characters"], result["original_characters"])
        self.assertIn("sin perder la fecha 28/10/2026", result["cleaned"])
        self.assertEqual(self.provider.config_reads, 0)
        self.assertEqual(self.provider.quota_reads, 0)
        self.assertEqual(self.provider.calls, [])
        self.assertEqual(self.chat.app_usage()["completed_requests"], 0)

    def test_cleanup_endpoint_preserves_local_http_protections_and_validates_task(self):
        data = {"task": "Bueno, necesito una explicación."}
        self.assertEqual(self.request("POST", "/api/message/clean", data, token=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/message/clean", data, host="evil.example")[0], 403)
        self.assertEqual(self.request("POST", "/api/message/clean", data, origin="https://evil.example")[0], 403)
        for invalid in ({}, {"task": None}, {"task": True}, {"task": 3}, {"task": []}, {"task": "x" * 100001}):
            self.assertEqual(self.request("POST", "/api/message/clean", invalid)[0], 400)
        self.assertEqual(self.provider.calls, [])

    def test_http_contract_and_csrf_cover_live_chat_routes(self):
        code, config = self.request("GET", "/api/chat/config")
        self.assertEqual(code, 200)
        self.assertEqual(config["auth_type"], "chatgpt")
        spec = self.spec()
        self.assertEqual(self.request("POST", "/api/chat", spec, token=False)[0], 403)
        code, sent = self.request("POST", "/api/chat", spec)
        self.assertEqual(code, 200)
        self.assertEqual(sent["id"], spec["id"])
        code, conversations = self.request("GET", "/api/chat/conversations?project_id=1")
        self.assertEqual(code, 200)
        self.assertEqual(conversations["items"][0]["id"], self.conversation)
        code, history = self.request("GET", "/api/chat/history?project_id=1&conversation_id=" + self.conversation)
        self.assertEqual(code, 200)
        self.assertEqual(len(history["items"]), 2)
        self.assertEqual(self.request("GET", "/api/chat/history?project_id=2&conversation_id=" + self.conversation)[0], 400)
        code, usage = self.request("GET", "/api/chat/usage")
        self.assertEqual(code, 200)
        self.assertEqual(usage["app"]["completed_requests"], 1)
        self.assertEqual(usage["connections"][0]["provider"], "ChatGPT")

    def test_http_quota_plan_and_direct_chat_protection_share_the_same_guard(self):
        window = self.provider.quota_info["limits"]["buckets"][0]["primary"]
        window["remaining_percent"], window["used_percent"] = 9, 91
        spec = self.spec()
        self.assertEqual(self.request("POST", "/api/chat/plan", spec, token=False)[0], 403)
        code, plan = self.request("POST", "/api/chat/plan", spec)
        self.assertEqual(code, 200)
        self.assertEqual(plan["decision"], "confirmation_required")
        self.assertEqual(self.provider.calls, [])
        code, blocked = self.request("POST", "/api/chat", spec)
        self.assertEqual(code, 409)
        self.assertEqual(blocked["code"], "quota_confirmation_required")
        self.assertIn("confirmation_token", blocked["plan"])
        code, result = self.request("POST", "/api/chat", {**spec, "confirmation_token": blocked["plan"]["confirmation_token"]})
        self.assertEqual(code, 200)
        self.assertTrue(result["quota_confirmed"])
        self.assertEqual(len(self.provider.calls), 1)


def model(model_id, default=False, hidden=False):
    return {"id": model_id, "model": model_id, "displayName": model_id,
            "isDefault": default, "hidden": hidden, "defaultReasoningEffort": "low",
            "supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "max"}], "inputModalities": ["text"]}


class FakeRpc:
    def __init__(self, account="chatgpt", models=None, tool=False, limits=None):
        self.account, self.models, self.tool = account, models or [model("gpt-6.1-sol", True), model("gpt-6-sol", hidden=True)], tool
        self.calls, self.notifications, self.closed = [], [], False
        self.events = []
        self.limits = limits or {}
        self.account_email = "PRIVATE_EMAIL@example.test"
        self.workspace_id = "PRIVATE_WORKSPACE"

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    def notify(self, *args):
        self.notifications.append(args)

    def call(self, method, params, timeout=None):
        self.calls.append((method, params))
        if method == "initialize":
            return {}
        if method == "account/read":
            return {"account": {"type": self.account, "email": self.account_email}, "workspaceRouting": {
                "chatgptAccountId": self.workspace_id, "backendOrigin": "https://chatgpt.com", "accountRoutingOverride": None}}
        if method == "account/rateLimits/read":
            return self.limits
        if method == "model/list":
            return {"data": self.models, "nextCursor": None}
        if method == "config/read":
            return {"config": {"mcp_servers": {"inherited": {"bearer_token": "PRIVATE_MCP_TOKEN"}}, "features": {"hooks": False}, "notify": []}}
        if method == "thread/start":
            return {"thread": {"id": "test-thread", "environments": []}, "model": params["model"],
                    "modelProvider": "openai", "sandbox": {"type": "readOnly"}, "approvalPolicy": "never", "instructionSources": []}
        if method == "turn/start":
            self.events = [
                {"method": "item/started", "params": {"threadId": "test-thread", "turnId": "test-turn", "item": {"id": "item", "type": "commandExecution" if self.tool else "agentMessage"}}},
                {"method": "item/completed", "params": {"threadId": "test-thread", "turnId": "test-turn", "item": {"id": "item", "type": "agentMessage", "phase": "final_answer", "text": "OK"}}},
                {"method": "thread/tokenUsage/updated", "params": {"threadId": "test-thread", "turnId": "test-turn", "tokenUsage": {"last": {"inputTokens": 12, "outputTokens": 1}}}},
                {"method": "turn/completed", "params": {"threadId": "test-thread", "turn": {"id": "test-turn", "status": "completed"}}},
            ]
            return {"turn": {"id": "test-turn"}}
        raise AssertionError("Unexpected method: " + method)

    def next_event(self, deadline):
        return self.events.pop(0)


class ProtocolTests(unittest.TestCase):
    def client(self, rpc):
        return CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: rpc)

    def test_auth_and_full_catalog_are_sanitized_and_discovered(self):
        rpc = FakeRpc()
        result = self.client(rpc).config()
        self.assertTrue(result["available"])
        self.assertEqual(result["default_model"], "gpt-6.1-sol")
        self.assertEqual(result["models"][1]["id"], "gpt-6-sol")
        self.assertTrue(result["models"][1]["hidden"])
        self.assertIn("max", result["models"][1]["efforts"])
        self.assertNotIn("PRIVATE_EMAIL", json.dumps(result))
        self.assertTrue(next(params for method, params in rpc.calls if method == "model/list")["includeHidden"])
        self.assertEqual(rpc.calls[0][1]["clientInfo"]["name"], "dobby_local")
        self.assertEqual(rpc.calls[0][1]["clientInfo"]["title"], "DOBBY")

    def test_api_key_auth_never_starts_a_model_turn(self):
        rpc = FakeRpc(account="apiKey")
        result = self.client(rpc).config()
        self.assertFalse(result["available"])
        self.assertIsNone(result["auth_type"])
        self.assertEqual([name for name, _ in rpc.calls], ["initialize", "account/read"])
        with self.assertRaises(ChatError):
            self.client(rpc).complete("Private task", [])
        self.assertNotIn("turn/start", [name for name, _ in rpc.calls])

    def test_invalid_manual_model_and_effort_are_never_substituted(self):
        for requested_model, effort in (("not-in-catalog", "low"), ("gpt-6.1-sol", "ultra")):
            rpc = FakeRpc()
            with self.subTest(model=requested_model, effort=effort), self.assertRaises(ChatError) as caught:
                self.client(rpc).complete("A task", [], requested_model, effort)
            self.assertEqual(caught.exception.status, 400)
            self.assertNotIn("thread/start", [name for name, _ in rpc.calls])

    def test_hidden_manual_model_max_and_text_only_protocol(self):
        rpc = FakeRpc()
        result = self.client(rpc).complete("User text: $(do not execute)", [{"role": "assistant", "content": "Previous answer"}], "gpt-6-sol", "max")
        self.assertEqual((result["model"], result["effort"], result["answer"]), ("gpt-6-sol", "max", "OK"))
        self.assertEqual(result["usage"], {"inputTokens": 12, "outputTokens": 1})
        self.assertEqual(result["requested_model"], "gpt-6-sol")
        self.assertEqual(result["requested_effort"], "max")
        self.assertFalse(result["auto_model"])
        self.assertFalse(result["auto_effort"])
        self.assertIn("elegido por ti", result["configuration_reason"])
        thread = next(params for name, params in rpc.calls if name == "thread/start")
        self.assertTrue(thread["ephemeral"])
        self.assertFalse(thread["allowProviderModelFallback"])
        self.assertEqual(thread["environments"], [])
        self.assertEqual(thread["dynamicTools"], [])
        self.assertEqual(thread["sandbox"], "read-only")
        self.assertEqual(thread["config"]["mcp_servers"], {"inherited": {"enabled": False}})
        self.assertFalse(thread["config"]["features"]["hooks"])
        self.assertNotIn("PRIVATE_MCP_TOKEN", json.dumps(thread))
        turn = next(params for name, params in rpc.calls if name == "turn/start")
        self.assertEqual(turn["environments"], [])
        self.assertIn("$(do not execute)", turn["input"][0]["text"])
        self.assertIn("Previous answer", turn["input"][0]["text"])
        self.assertTrue(rpc.closed)

    def test_auto_uses_catalog_default_not_a_hardcoded_model(self):
        rpc = FakeRpc(models=[model("gpt-6-sol", default=True), model("gpt-6.1-sol")])
        result = self.client(rpc).complete("A task", [])
        self.assertEqual((result["model"], result["effort"]), ("gpt-6-sol", "low"))
        self.assertTrue(result["auto_model"])
        self.assertTrue(result["auto_effort"])
        self.assertEqual(result["requested_model"], "Automático")
        self.assertEqual(result["catalog_default_model"], "gpt-6-sol")
        self.assertIn("predeterminado del catálogo", result["configuration_reason"])

    def test_turn_input_identifies_public_configuration_as_dobbys_catalog_or_manual_choice(self):
        for requested_model, requested_effort in (("Automático", "Automático"), ("gpt-6-sol", "max")):
            with self.subTest(model=requested_model, effort=requested_effort):
                rpc = FakeRpc()
                result = self.client(rpc).complete("¿Cómo se decidió esta configuración?", [], requested_model, requested_effort)
                turn = next(params for name, params in rpc.calls if name == "turn/start")
                text = turn["input"][0]["text"]
                header = "Configuración aplicada por DOBBY: "
                self.assertTrue(text.startswith(header))
                public = json.loads(text.splitlines()[0][len(header):])
                self.assertEqual(public, {key: result[key] for key in ("requested_model", "model", "requested_effort", "effort", "configuration_reason")})
                self.assertIn("predeterminado del catálogo" if requested_model == "Automático" else "elegido por ti", public["configuration_reason"])
                self.assertNotIn("yo elegí", public["configuration_reason"].lower())
                self.assertNotIn("PRIVATE", text)
                self.assertNotIn("mcp_servers", text)
                self.assertIn("¿Cómo se decidió esta configuración?", text)

    def test_usage_limits_only_reads_auth_and_limits_and_prefers_bucket_map(self):
        rpc = FakeRpc(limits={"accountId": "PRIVATE_ACCOUNT", "rateLimitResetCredits": {"private": "secret"},
                             "rateLimits": {"primary": {"usedPercent": 99}},
                             "rateLimitsByLimitId": {"codex": {"limitName": "Codex", "primary": {"usedPercent": 25, "windowDurationMins": 300, "resetsAt": 1800000000},
                                                               "secondary": {"usedPercent": 120}},
                                                     "other": {"primary": {"usedPercent": -5}}}})
        result = self.client(rpc).usage_limits()
        self.assertTrue(result["available"])
        self.assertTrue(result["connected"])
        self.assertEqual([name for name, _ in rpc.calls], ["initialize", "account/read", "account/rateLimits/read"])
        self.assertTrue(rpc.calls[-1][1]["excludeResetCreditDetails"])
        self.assertEqual(len(result["buckets"]), 2)
        self.assertEqual(result["buckets"][0]["primary"]["remaining_percent"], 75)
        self.assertEqual(result["buckets"][0]["primary"]["window_minutes"], 300)
        self.assertEqual(result["buckets"][0]["secondary"]["remaining_percent"], 0)
        self.assertEqual(result["buckets"][1]["primary"]["remaining_percent"], 100)
        self.assertIsNone(result["buckets"][1]["secondary"])
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertNotIn("secret", json.dumps(result))

    def test_usage_limits_missing_null_or_unreported_percent_remains_unknown(self):
        for limits in ({}, {"rateLimits": None, "rateLimitsByLimitId": None},
                       {"rateLimits": {"primary": None, "secondary": {"usedPercent": None, "windowDurationMins": 10080}}}):
            with self.subTest(limits=limits):
                rpc = FakeRpc(limits=limits)
                result = self.client(rpc).usage_limits()
                self.assertFalse(result["available"])
                self.assertTrue(result["connected"])
                if result["buckets"]:
                    self.assertIsNone(result["buckets"][0]["primary"])
                    self.assertIsNone(result["buckets"][0]["secondary"]["used_percent"])
                    self.assertIsNone(result["buckets"][0]["secondary"]["remaining_percent"])
                    self.assertIsNone(result["buckets"][0]["secondary"]["resets_at"])
                    self.assertEqual(result["buckets"][0]["secondary"]["window_minutes"], 10080)
                self.assertNotIn("turn/start", [name for name, _ in rpc.calls])

    def test_usage_limits_rejects_api_key_auth_without_reading_quota(self):
        rpc = FakeRpc(account="apiKey")
        result = self.client(rpc).usage_limits()
        self.assertFalse(result["available"])
        self.assertFalse(result["connected"])
        self.assertEqual([name for name, _ in rpc.calls], ["initialize", "account/read"])

    def test_private_account_binding_is_not_public_and_generation_rechecks_it(self):
        rpc = FakeRpc()
        client = self.client(rpc)
        state = client.quota_state()
        self.assertTrue(state["account_binding"])
        self.assertNotIn("account_binding", client.usage_limits())
        self.assertNotIn("PRIVATE", json.dumps(state["limits"]))
        rpc.workspace_id = "ANOTHER_WORKSPACE"
        with self.assertRaises(ChatError) as caught:
            client.complete_for_account("A task", [], "Automático", "Automático", state["account_binding"], "gpt-6.1-sol", "low")
        self.assertEqual(caught.exception.status, 401)
        self.assertNotIn("turn/start", [name for name, _ in rpc.calls])

    def test_tool_items_abort_without_returning_a_fabricated_answer(self):
        rpc = FakeRpc(tool=True)
        with self.assertRaises(ChatError):
            self.client(rpc).complete("A task", [])
        self.assertTrue(rpc.closed)


if __name__ == "__main__":
    unittest.main()
