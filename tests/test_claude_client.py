import base64
import copy
import io
import json
from pathlib import Path
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from workbench.chat import ChatError
from workbench.claude_client import ClaudeClient, ClaudeStreamProcess, cli_arguments, locate_claude, measured_claude_usage, only_builtin_plugins, subscription_environment


MODEL = "claude-test-model"
ACCOUNT = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "email": "private@example.test", "orgId": "private-org", "subscriptionType": "pro"}
INFO = {"models": [{"value": "test-alias", "resolvedModel": MODEL, "displayName": "Modelo de prueba", "supportedEffortLevels": ["low", "high"]}]}
CONTEXT = {"model": MODEL, "mcpTools": [], "memoryFiles": [], "agents": []}
USAGE = {"rate_limits": {"five_hour": {"utilization": 23.5, "resets_at": "2026-11-06T14:00:00.123456+00:00"}, "seven_day": {"utilization": 41, "resets_at": "2026-11-10T01:20:00Z"}}}


class FakeStream:
    def __init__(self, *, info=None, context=None, mcp=None, events=None, usage=None):
        self.usage = copy.deepcopy({"rate_limits": None} if usage is None else usage)
        self.info = copy.deepcopy(INFO if info is None else info)
        self.context = copy.deepcopy(CONTEXT if context is None else context)
        self.mcp = copy.deepcopy({"mcpServers": []} if mcp is None else mcp)
        self.events = list(events or [])
        self.controls, self.written = [], []
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    def control(self, kind, payload=None, timeout=30):
        self.controls.append((kind, payload))
        return copy.deepcopy({"initialize": self.info, "mcp_status": self.mcp, "get_context_usage": self.context, "get_usage": self.usage}[kind])

    def write(self, message):
        self.written.append(copy.deepcopy(message))

    def next_event(self, _):
        if not self.events:
            raise ChatError("Mock ended")
        return self.events.pop(0)


def picture(size=(3, 2), format="PNG"):
    from PIL import Image
    stream = io.BytesIO()
    Image.new("RGB", size, "teal").save(stream, format=format)
    return stream.getvalue()


def answer_events(**result):
    return [{"type": "system", "subtype": "init", "tools": [], "mcp_servers": [], "model": MODEL},
            {"type": "assistant", "message": {"model": MODEL, "content": [{"type": "text", "text": "Respuesta"}]}},
            {"type": "result", "subtype": "success", "is_error": False, "result": "Respuesta", "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 7, "cache_creation_input_tokens": 3}, **result}]


class ClaudeClientTests(unittest.TestCase):
    def client(self, streams=None, account=None):
        self.streams = list(streams or [FakeStream()])
        self.factory_calls = []
        def factory(**kwargs):
            self.factory_calls.append(kwargs)
            return self.streams.pop(0)
        return ClaudeClient("runtime-for-test", transport_factory=factory,
                            auth_reader=lambda: copy.deepcopy(ACCOUNT if account is None else account))

    def test_metadata_catalog_is_reported_without_any_user_prompt(self):
        stream = FakeStream()
        client = self.client([stream])
        config = client.config()
        self.assertTrue(config["available"])
        self.assertEqual(config["provider"], "Claude")
        self.assertEqual(config["auth_type"], "claude_subscription")
        self.assertEqual(config["default_model"], MODEL)
        self.assertEqual(config["models"][0]["efforts"], ["default", "low", "high"])
        self.assertEqual(config["models"][0]["input_modalities"], ["text", "image"])
        self.assertEqual([kind for kind, _ in stream.controls], ["initialize", "mcp_status", "get_context_usage"])
        self.assertEqual(stream.written, [])
        self.assertTrue(stream.closed)
        self.assertNotIn("private@example.test", json.dumps(config))
        self.assertNotIn("private-org", json.dumps(config))

    def test_auth_is_only_the_official_subscription_not_console_or_environment_oauth(self):
        for method in ("api_key", "api_key_helper", "third_party", "oauth_token", "none"):
            with self.subTest(method=method):
                client = self.client(account={**ACCOUNT, "authMethod": method})
                config = client.config()
                self.assertFalse(config["available"])
                self.assertTrue(config["needs_login"])
                self.assertEqual(self.factory_calls, [])
        client = self.client(account={**ACCOUNT, "apiProvider": "bedrock"})
        self.assertFalse(client.config()["available"])

    def test_an_unverifiable_identity_never_opens_a_model_session(self):
        client = self.client(account={"loggedIn": True, "authMethod": "claude.ai"})
        self.assertFalse(client.config()["available"])
        self.assertEqual(self.factory_calls, [])

    def test_missing_binary_is_a_setup_state_not_an_unauthenticated_model(self):
        client = ClaudeClient("runtime-for-test")
        with patch("workbench.claude_client.locate_claude", side_effect=ChatError("Falta instalar", 503, {"code": "claude_not_installed"})):
            config = client.config()
        self.assertFalse(config["installed"])
        self.assertFalse(config["available"])
        self.assertEqual(config["login_command"], "claude auth login")
        self.assertEqual(config["models"], [])

    def test_models_and_default_are_never_guessed(self):
        for stream in (FakeStream(info={"models": []}), FakeStream(context={**CONTEXT, "model": "unlisted"}),
                       FakeStream(context={key: value for key, value in CONTEXT.items() if key != "model"})):
            with self.subTest(stream=stream):
                client = self.client([stream])
                config = client.config()
                self.assertFalse(config["available"])
                self.assertEqual(config["models"], [])
                self.assertEqual(stream.written, [])

    def test_loaded_host_resources_fail_before_a_prompt_is_sent(self):
        for field in ("memoryFiles", "mcpTools", "agents"):
            stream = FakeStream(context={**CONTEXT, field: ["unexpected"]})
            client = self.client([stream])
            self.assertFalse(client.config()["available"])
            self.assertEqual(stream.written, [])
        client = self.client([FakeStream(mcp={"mcpServers": [{"name": "external"}]})])
        self.assertFalse(client.config()["available"])

    def test_quota_is_unknown_with_a_private_account_binding(self):
        client = self.client()
        state = client.quota_state()
        self.assertTrue(state["limits"]["connected"])
        self.assertFalse(state["limits"]["available"])
        self.assertEqual(state["limits"]["buckets"], [])
        self.assertEqual(state["limits"]["source"], "claude_code")
        self.assertEqual(state["limits"]["provider"], "Claude")
        self.assertIsInstance(state["account_binding"], str)
        self.assertNotIn("private@example.test", json.dumps(state))

    def test_plan_percentages_come_from_the_program_without_a_message(self):
        stream = FakeStream(usage=USAGE)
        client = self.client([stream])
        state = client.quota_state()
        limits = state["limits"]
        self.assertTrue(limits["available"])
        bucket = limits["buckets"][0]
        self.assertEqual(bucket["primary"], {"used_percent": 23.5, "remaining_percent": 76.5, "window_minutes": 300, "resets_at": 1793973600})
        self.assertEqual(bucket["secondary"]["window_minutes"], 10080)
        self.assertEqual(bucket["secondary"]["used_percent"], 41)
        self.assertEqual(stream.controls, [("initialize", {"hooks": {}, "sdkMcpServers": [], "skills": []}), ("get_usage", {"skip_behaviors": True})])
        self.assertEqual(stream.written, [])
        self.assertEqual(client.quota_state()["limits"]["buckets"], limits["buckets"])
        self.assertEqual(self.factory_calls, [{"plan_meter": True}])

    def test_a_failed_meter_read_does_not_break_the_connection(self):
        client = self.client([FakeStream()])
        def broken(**_):
            raise ChatError("Se cerró", 503)
        client.transport_factory = broken
        limits = client.quota_state()["limits"]
        self.assertTrue(limits["connected"])
        self.assertFalse(limits["available"])

    def test_only_the_meter_read_allows_the_traffic_the_program_needs_for_it(self):
        self.assertEqual(subscription_environment({})["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"], "1")
        self.assertNotIn("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", subscription_environment({}, plan_meter=True))

    def test_a_failed_usage_reading_stays_unknown_and_never_reads_as_zero(self):
        for usage in ({"rate_limits": {"five_hour": {"utilization": None, "resets_at": None}}}, {"rate_limits": {"seven_day": {"utilization": "9"}}}, {}):
            with self.subTest(usage=usage):
                limits = self.client([FakeStream(usage=usage)]).quota_state()["limits"]
                self.assertFalse(limits["available"])
                self.assertEqual(limits["buckets"], [])

    def event_answer(self):
        info = {"status": "allowed", "unifiedWindows": {"five_hour": {"utilization": 0.13, "resetsAt": 1793973600}, "seven_day": {"utilization": 0.3333, "resetsAt": 1794266400}}}
        events = answer_events()
        events.insert(2, {"type": "rate_limit_event", "rate_limit_info": info})
        return events

    def test_after_an_answer_the_meter_is_read_again_from_the_same_source(self):
        client = self.client([FakeStream(usage=USAGE), FakeStream(events=self.event_answer()), FakeStream(usage={"rate_limits": {"five_hour": {"utilization": 24, "resets_at": "2026-11-06T14:00:00.700000+00:00"}, "seven_day": {"utilization": 41, "resets_at": "2026-11-10T01:20:00Z"}}})])
        before = client.quota_state()["limits"]
        client.complete("Prompt", [])
        after = client.quota_state()["limits"]
        self.assertEqual(before["source"], after["source"])
        self.assertEqual(after["buckets"][0]["primary"]["used_percent"], 24)
        self.assertEqual(after["buckets"][0]["primary"]["resets_at"], before["buckets"][0]["primary"]["resets_at"])

    def test_the_answers_reading_is_a_labelled_fallback(self):
        client = self.client([FakeStream(events=self.event_answer()), FakeStream()])
        client.complete("Prompt", [])
        limits = client.quota_state()["limits"]
        self.assertEqual(limits["source"], "claude_code_answer")
        self.assertEqual(limits["buckets"][0]["primary"]["used_percent"], 13)
        self.assertEqual(limits["buckets"][0]["secondary"]["used_percent"], 33.33)
        self.assertEqual(limits["buckets"][0]["secondary"]["remaining_percent"], 66.67)

    def test_a_model_outside_the_plan_stays_visible_and_marked(self):
        info = {"models": [{"value": "opus", "resolvedModel": MODEL, "displayName": "Opus"},
                           {"value": "claude-fable-5-1[1m]", "resolvedModel": "claude-fable-5-1", "displayName": "Fable", "description": "Fable 5.1 · Requires usage credits"}]}
        client = self.client([FakeStream(info=info)])
        rows = {model["id"]: model for model in client.config()["models"]}
        self.assertFalse(rows[MODEL]["needs_credits"])
        self.assertTrue(rows["claude-fable-5-1"]["needs_credits"])
        self.assertEqual(rows["claude-fable-5-1"]["name"], "Fable 5.1")

    def test_fable_is_marked_on_pro_but_not_on_plans_that_include_it(self):
        models = [{"value": "opus", "resolvedModel": MODEL, "displayName": "Opus"}, {"value": "claude-fable-5-1[1m]", "resolvedModel": "claude-fable-5-1", "displayName": "Fable"}]
        for plan, expected in (("Claude Pro", True), ("Claude Max", False), (None, False)):
            with self.subTest(plan=plan):
                info = {"models": models, "account": {"subscriptionType": plan}}
                rows = {model["id"]: model for model in self.client([FakeStream(info=info)]).config()["models"]}
                self.assertEqual(rows["claude-fable-5-1"]["needs_credits"], expected)
                self.assertFalse(rows[MODEL]["needs_credits"])

    def test_the_catalog_gives_each_family_a_tier(self):
        info = {"models": [{"value": "a", "resolvedModel": "claude-haiku-5-5", "displayName": "H"}, {"value": "b", "resolvedModel": "claude-sonnet-5-5", "displayName": "S"},
                           {"value": "c", "resolvedModel": "claude-opus-5-5", "displayName": "O"}, {"value": "d", "resolvedModel": "claude-fable-5-1", "displayName": "F"},
                           {"value": "e", "resolvedModel": "claude-opus-5-5[1m]", "displayName": "O 1M"}]}
        config = self.client([FakeStream(info=info, context={**CONTEXT, "model": "claude-opus-5-5"})]).config()
        self.assertEqual([model["tier"] for model in config["models"]], ["light", "normal", "heavy", None, None])

    def test_a_refusal_from_the_program_marks_the_model_and_is_not_replaced(self):
        info = {"models": [{"value": "opus", "resolvedModel": "claude-opus-5-5", "displayName": "Opus"}, {"value": "fable", "resolvedModel": "claude-fable-5-1", "displayName": "Fable"}]}
        context = {**CONTEXT, "model": "claude-fable-5-1"}
        refused = [{"type": "system", "subtype": "init", "tools": [], "mcp_servers": [], "model": "claude-fable-5-1"},
                   {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 1796083200}},
                   {"type": "assistant", "is_api_error_message": True, "api_error": "model_requires_usage_credits", "message": {"model": "<synthetic>", "content": [{"type": "text", "text": "Fable 5.1 requires usage credits."}]}},
                   {"type": "result", "subtype": "success", "is_error": True, "api_error": "model_requires_usage_credits", "result": "Fable 5.1 requires usage credits."}]
        client = self.client([FakeStream(info=info, context={**CONTEXT, "model": "claude-opus-5-5"}), FakeStream(info=info, context=context, events=refused), FakeStream(info=info, context={**CONTEXT, "model": "claude-opus-5-5"})])
        with self.assertRaises(ChatError) as caught:
            client.complete("Prompt", [], "claude-fable-5-1", "default")
        self.assertEqual(caught.exception.status, 400)
        self.assertEqual(caught.exception.payload["code"], "claude_model_needs_credits")
        self.assertIn("No se envió el mensaje", str(caught.exception))
        rows = {model["id"]: model for model in client.config()["models"]}
        self.assertTrue(rows["claude-fable-5-1"]["needs_credits"])

    def test_a_substitution_by_the_program_is_never_presented(self):
        events = answer_events()
        events.insert(1, {"type": "system", "subtype": "model_consent_fallback", "fallbackModel": "other"})
        client = self.client([FakeStream(events=events)])
        with self.assertRaises(ChatError):
            client.complete("Prompt", [])
        self.assertEqual(subscription_environment({})["CLAUDE_CODE_NO_MODEL_FALLBACK"], "1")
        # 0.1.99: long commands stay in the foreground, or free mode would end with «operación ajena al chat».
        self.assertEqual(subscription_environment({"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "0"})["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"], "1")

    def test_the_status_follows_what_claude_is_doing(self):
        events = answer_events()
        events[1:1] = [{"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "Comparando dos opciones"}}},
                       {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": " para el mensaje."}}},
                       {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hola"}}}]
        seen = []
        result = self.client([FakeStream(events=events)]).complete("Prompt", [], on_progress=lambda text, thought=None: seen.append(text))
        self.assertEqual(seen, ["Claude está leyendo tu mensaje…", "Claude está pensando: Comparando dos opciones", "Claude está pensando: Comparando dos opciones para el mensaje.", "Claude está escribiendo la respuesta…"])
        self.assertEqual(result["answer"], answer_events()[1]["message"]["content"][0]["text"])
        self.assertEqual(result["thought"], "Comparando dos opciones para el mensaje.")

    def test_the_program_is_asked_for_a_readable_summary_of_its_thinking(self):
        arguments = cli_arguments("claude")
        self.assertIn("--include-partial-messages", arguments)
        self.assertEqual(arguments[arguments.index("--thinking-display") + 1], "summarized")

    def test_reaching_the_plan_limit_says_so_and_is_not_repeated(self):
        events = answer_events()[:1] + [{"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 1793973600, "rateLimitType": "five_hour"}},
                                        {"type": "result", "subtype": "success", "is_error": True, "result": "limit"}]
        client = self.client([FakeStream(events=events)])
        with self.assertRaises(ChatError) as caught:
            client.complete("Prompt", [])
        self.assertIn("límite de tu plan", str(caught.exception))
        self.assertEqual(caught.exception.status, 429)
        self.assertEqual(len(self.factory_calls), 1)

    def test_an_account_change_is_rejected_before_any_prompt(self):
        client = self.client([FakeStream(), FakeStream(events=answer_events())])
        binding = client.quota_state()["account_binding"]
        calls = len(self.factory_calls)
        client.auth_reader = lambda: {**ACCOUNT, "email": "different@example.test"}
        with self.assertRaises(ChatError):
            client.complete_for_account("Hello", [], "Automático", "Automático", binding, MODEL, "default")
        self.assertEqual(len(self.factory_calls), calls)

    def test_the_catalog_uses_real_versions_and_lists_the_default_once(self):
        info = {"models": [{"value": "default", "resolvedModel": "claude-sonnet-5-5", "displayName": "Default (recommended)", "supportedEffortLevels": ["low"]},
                           {"value": "sonnet", "resolvedModel": "claude-sonnet-5-5", "displayName": "Sonnet", "supportedEffortLevels": ["low", "high"]},
                           {"value": "opus", "resolvedModel": "claude-opus-5-5", "displayName": "Opus"},
                           {"value": "blocked", "resolvedModel": "claude-opus-4-1-20250805", "displayName": "Blocked", "disabled": True},
                           {"value": "custom", "displayName": "Modelo propio"}]}
        client = self.client([FakeStream(info=info, context={**CONTEXT, "model": "claude-sonnet-5-5"})])
        config = client.config()
        self.assertEqual([(model["id"], model["name"]) for model in config["models"]],
                         [("claude-sonnet-5-5", "Sonnet 5.5"), ("claude-opus-5-5", "Opus 5.5"), ("custom", "Modelo propio")])
        self.assertEqual(config["default_model"], "claude-sonnet-5-5")
        self.assertEqual(config["models"][0]["efforts"], ["default", "low", "high"])

    def test_a_context_that_names_an_alias_still_confirms_the_default(self):
        client = self.client([FakeStream(context={**CONTEXT, "model": "test-alias"})])
        self.assertEqual(client.config()["default_model"], MODEL)

    def test_the_update_uses_the_official_command_and_refreshes_the_catalog(self):
        client = self.client([FakeStream(), FakeStream()])
        client.config()
        with patch("workbench.claude_client.locate_claude", return_value="claude.exe"), patch("workbench.claude_client.subprocess.run") as run, patch("pathlib.Path.mkdir"):
            client.update_program()
        self.assertEqual(run.call_args.args[0], ["claude.exe", "update"])
        self.assertNotIn("DISABLE_AUTOUPDATER", run.call_args.kwargs["env"])
        client.config()
        self.assertEqual(len(self.factory_calls), 2)

    def test_a_failed_update_is_silent(self):
        client = self.client()
        with patch("workbench.claude_client.locate_claude", side_effect=ChatError("Falta instalar", 503)), patch("pathlib.Path.mkdir"):
            client.update_program()

    def test_auto_is_resolved_from_metadata_and_only_one_user_message_is_written(self):
        answering = FakeStream(events=answer_events())
        client = self.client([FakeStream(), answering])
        binding = client.quota_state()["account_binding"]
        result = client.complete_for_account("Texto actual\n@file $(not-a-command)", [{"role": "assistant", "content": "Respuesta anterior"}],
                                             "Automático", "Automático", binding, MODEL, "default")
        self.assertEqual(result["answer"], "Respuesta")
        self.assertEqual(result["model"], MODEL)
        self.assertEqual(result["effort"], "default")
        self.assertEqual(result["usage"]["inputTokens"], 20)
        self.assertEqual(result["usage"]["totalTokens"], 25)
        self.assertEqual(len(answering.written), 1)
        sent = answering.written[0]
        self.assertTrue(sent["client_composed"])
        self.assertIn("@file $(not-a-command)", sent["message"]["content"])
        self.assertIn("Respuesta anterior", sent["message"]["content"])
        self.assertNotIn("private@example.test", sent["message"]["content"])
        self.assertEqual(self.factory_calls[1:], [{"model": None, "effort": "default"}])
        self.assertEqual([kind for kind, _ in answering.controls].count("get_context_usage"), 1)

    def test_a_chosen_model_and_effort_start_the_only_process(self):
        client = self.client([FakeStream(), FakeStream(events=answer_events())])
        client.config()  # The chat service reads the catalog before every send.
        result = client.complete("Prompt", [], MODEL, "high")
        self.assertEqual((result["model"], result["effort"]), (MODEL, "high"))
        self.assertEqual(self.factory_calls, [{}, {"model": MODEL, "effort": "high"}])

    def test_a_model_the_program_only_added_for_its_flag_is_rejected(self):
        info = {"models": [*INFO["models"], {"value": "custom", "resolvedModel": "custom", "supportedEffortLevels": []}]}
        forced = FakeStream(info=info, context={**CONTEXT, "model": "custom"}, events=answer_events())
        client = self.client([FakeStream(), forced])
        with self.assertRaises(ChatError):
            client.complete("Prompt", [], "custom")
        self.assertEqual(self.factory_calls, [{}])
        self.assertEqual(forced.written, [])

    def test_builtin_plugins_are_not_external_resources(self):
        builtin = {"name": "cc-plugin-privacy", "path": "builtin", "source": "cc-plugin-privacy@builtin"}
        events = answer_events()
        events[0]["plugins"] = [builtin]
        client = self.client([FakeStream(events=events)])
        self.assertEqual(client.complete("Prompt", [])["answer"], "Respuesta")
        self.assertTrue(only_builtin_plugins(None))
        self.assertTrue(only_builtin_plugins([]))
        for plugins in ([{"name": "x", "path": "/home/x", "source": "x@market"}], [{"name": "x", "path": "builtin", "source": "x@market"}],
                        [{"name": "x", "source": "x@builtin"}], ["cc-plugin-privacy"], "builtin", [builtin, {"name": "x"}]):
            with self.subTest(plugins=plugins):
                self.assertFalse(only_builtin_plugins(plugins))
                events = answer_events()
                events[0]["plugins"] = plugins
                client = self.client([FakeStream(events=events)])
                with self.assertRaises(ChatError):
                    client.complete("Prompt", [])

    def test_catalog_is_reused_for_the_same_account_and_only_when_it_succeeded(self):
        client = self.client([FakeStream()])
        first = client.config()
        first["models"].clear()
        self.assertEqual(len(client.config()["models"]), 1)
        self.assertEqual(len(self.factory_calls), 1)
        client = self.client([FakeStream(), FakeStream()])
        client.config()
        client.auth_reader = lambda: {**ACCOUNT, "email": "different@example.test"}
        client.config()
        self.assertEqual(len(self.factory_calls), 2)
        client = self.client([FakeStream()])
        client.config()
        with patch("workbench.claude_client.time.monotonic", return_value=time.monotonic() + 301):
            self.streams.append(FakeStream())
            client.config()
        self.assertEqual(len(self.factory_calls), 2)
        client = self.client([FakeStream(info={"models": []}), FakeStream()])
        self.assertFalse(client.config()["available"])
        self.assertTrue(client.config()["available"])

    def test_unknown_model_effort_or_images_never_reach_a_model(self):
        for kwargs in ({"model": "unlisted"}, {"effort": "max"}, {"image_inputs": [{"type": "image", "url": "data:..."}]}):
            client = self.client([FakeStream()])
            with self.assertRaises(ChatError):
                client.complete("Prompt", [], **kwargs)
            self.assertTrue(all(not stream.written for stream in self.streams))
            self.assertLessEqual(len(self.factory_calls), 1)

    def test_attached_images_travel_as_base64_blocks_before_the_text(self):
        raw = picture()
        image = {"type": "image", "url": "data:image/png;base64," + base64.b64encode(raw).decode()}
        stream = FakeStream(events=answer_events())
        seen = []
        result = self.client([stream]).complete("Describe la captura.", [{"role": "user", "content": "antes"}], image_inputs=[image, image],
                                                on_progress=lambda text, thought=None: seen.append(text))
        self.assertEqual(result["answer"], "Respuesta")
        content = stream.written[0]["message"]["content"]
        self.assertEqual([block["type"] for block in content], ["image", "image", "text"])
        self.assertEqual(content[0]["source"], {"type": "base64", "media_type": "image/png", "data": base64.b64encode(raw).decode()})
        self.assertTrue(content[2]["text"].endswith("Describe la captura."))
        self.assertIn("antes", content[2]["text"])
        self.assertEqual(seen[0], "Claude está mirando tus imágenes…")
        # Without images the message keeps the plain text shape that was already proven.
        plain = FakeStream(events=answer_events())
        self.client([plain]).complete("Hola", [])
        self.assertEqual(plain.written[0]["message"]["content"], "Hola")

    def test_only_validated_local_images_are_accepted(self):
        good = "data:image/png;base64," + base64.b64encode(picture()).decode()
        for inputs in ([{"type": "image", "url": "https://example.com/a.png"}], [{"type": "localImage", "path": "C:\\private.png"}],
                       [{"type": "image", "url": "data:image/gif;base64,R0lGOD"}], [{"type": "image", "url": "data:image/png;base64,***"}],
                       [{"type": "image", "url": good}] * 7, "data:image/png"):
            with self.subTest(inputs=str(inputs)[:40]):
                client = self.client([FakeStream()])
                with self.assertRaises(ChatError) as caught:
                    client.complete("Prompt", [], image_inputs=inputs)
                self.assertEqual(caught.exception.status, 400)
                self.assertEqual(self.factory_calls, [])

    def test_a_large_photo_is_reduced_before_it_reaches_claude(self):
        from PIL import Image
        buffer = io.BytesIO()
        Image.effect_noise((2600, 1800), 90).save(buffer, format="PNG")
        self.assertTrue(3_500_000 < len(buffer.getvalue()) < 8 * 1024 * 1024)
        stream = FakeStream(events=answer_events())
        self.client([stream]).complete("Mira", [], image_inputs=[{"type": "image", "url": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()}])
        source = stream.written[0]["message"]["content"][0]["source"]
        sent = base64.b64decode(source["data"])
        self.assertLessEqual(len(sent), 3_500_000)
        with Image.open(io.BytesIO(sent)) as reduced:
            self.assertLessEqual(max(reduced.size), 2576)
            self.assertEqual(source["media_type"], Image.MIME[reduced.format])

    def test_changed_default_is_rejected_instead_of_becoming_a_silent_fallback(self):
        client = self.client([FakeStream()])
        with self.assertRaises(ChatError):
            client.complete("Prompt", [], expected_model="another-default", expected_effort="default")
        self.assertEqual(len(self.factory_calls), 1)

    def test_unexpected_models_tools_or_missing_init_do_not_produce_a_success(self):
        cases = [answer_events(), answer_events(), answer_events(), answer_events()]
        cases[0][0]["model"] = "unselected"
        cases[1][0]["tools"] = ["Bash"]
        cases[2][1]["message"]["content"] = [{"type": "tool_use", "name": "Bash"}]
        cases[3] = cases[3][1:]
        for events in cases:
            client = self.client([FakeStream(events=events)])
            with self.assertRaises(ChatError):
                client.complete("Prompt", [])

    def test_child_environment_and_arguments_disable_tools_and_alternative_billing(self):
        environment = subscription_environment({"PATH": "test", "ANTHROPIC_API_KEY": "secret", "ANTHROPIC_BASE_URL": "untrusted",
                                              "CLAUDE_CODE_OAUTH_TOKEN": "secret", "CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDECODE": "1",
                                              "AWS_ACCESS_KEY_ID": "secret", "AZURE_API_KEY": "secret"})
        self.assertEqual(environment["PATH"], "test")
        self.assertNotIn("secret", environment.values())
        args = cli_arguments("claude.exe", model=MODEL)
        for required in ("--safe-mode", "--strict-mcp-config", "--setting-sources=", "--no-session-persistence",
                         "--disable-slash-commands", "--no-chrome"):
            self.assertIn(required, args)
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertEqual(args[args.index("--disallowedTools") + 1], "*")
        self.assertEqual(args[args.index("--permission-prompts") + 1], "none")
        self.assertFalse(any(item.startswith("--effort") for item in args))
        self.assertIn("--effort=low", cli_arguments("claude.exe", model=MODEL, effort="low"))
        self.assertNotIn("--dangerously-skip-permissions", args)
        self.assertTrue(json.loads(args[args.index("--settings") + 1])["disableAllHooks"])

    def test_token_usage_includes_separate_cache_inputs_once_and_preserves_unknowns(self):
        self.assertEqual(measured_claude_usage({"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 7, "cache_creation_input_tokens": 3}),
                         {"inputTokens": 20, "outputTokens": 5, "cachedInputTokens": 7, "cacheWriteInputTokens": 3, "totalTokens": 25})
        self.assertNotIn("totalTokens", measured_claude_usage({"input_tokens": 10, "output_tokens": 5}))
        self.assertEqual(measured_claude_usage({key: 0 for key in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")})["totalTokens"], 0)
        self.assertIsNone(measured_claude_usage({"input_tokens": True, "output_tokens": -1}))

    def test_control_transport_matches_responses_and_never_exposes_raw_errors(self):
        stream = ClaudeStreamProcess("unused")
        stream.process = SimpleNamespace(stdin=io.BytesIO())
        stream.frames.put({"type": "control_response", "response": {"subtype": "success", "request_id": "metadata-request", "response": {"models": []}}})
        with patch("workbench.claude_client.secrets.token_hex", return_value="metadata-request"):
            self.assertEqual(stream.control("initialize", {"hooks": {}}), {"models": []})
        outgoing = json.loads(stream.process.stdin.getvalue())
        self.assertEqual(outgoing["type"], "control_request")
        self.assertEqual(outgoing["request"]["subtype"], "initialize")
        self.assertNotIn("user", outgoing)
        stream.frames.put({"type": "control_response", "response": {"subtype": "error", "request_id": "bad-request", "error": "token=private-secret"}})
        with patch("workbench.claude_client.secrets.token_hex", return_value="bad-request"):
            with self.assertRaises(ChatError) as failure:
                stream.control("initialize")
        self.assertNotIn("private-secret", str(failure.exception))

    def test_an_incoming_tool_callback_is_denied_and_the_session_fails_closed(self):
        stream = ClaudeStreamProcess("unused")
        stream.process = SimpleNamespace(stdin=io.BytesIO())
        stream.frames.put({"type": "control_request", "request_id": "tool-request", "request": {"subtype": "can_use_tool", "tool_name": "Bash"}})
        with self.assertRaises(ChatError):
            stream.next_event(time.monotonic() + 1)
        response = json.loads(stream.process.stdin.getvalue())["response"]
        self.assertEqual(response["request_id"], "tool-request")
        self.assertEqual(response["subtype"], "error")
        self.assertNotIn("allow", response.values())

    def test_a_metadata_request_cannot_consume_a_model_response_as_configuration(self):
        stream = ClaudeStreamProcess("unused")
        stream.process = SimpleNamespace(stdin=io.BytesIO())
        stream.frames.put({"type": "assistant", "message": {"content": [{"type": "text", "text": "unexpected"}]}})
        with self.assertRaises(ChatError):
            stream.control("initialize")


class LoginWindowTests(unittest.TestCase):
    """«Iniciar sesión» opens the official sign-in in its own window; nothing from the request reaches the command."""
    def test_opens_the_fixed_script_in_a_new_window_only_on_windows(self):
        from workbench.claude_client import LOGIN_SCRIPT, open_login
        root = Path(__file__).resolve().parent.parent
        calls = []
        self.assertEqual(open_login(root, popen=lambda *args, **kwargs: calls.append((args, kwargs)), system="nt"), {"opened": True})
        self.assertEqual(calls[0][0][0], ["cmd.exe", "/c", str(root / LOGIN_SCRIPT)])
        self.assertEqual(calls[0][1]["cwd"], str(root))
        with self.assertRaises(ChatError):
            open_login(root, popen=lambda *args, **kwargs: calls.append(args), system="posix")
        with self.assertRaises(ChatError):
            open_login(root / "tests", popen=lambda *args, **kwargs: calls.append(args), system="nt")
        self.assertEqual(len(calls), 1)

    def test_the_script_only_runs_the_official_sign_in(self):
        from workbench.claude_client import LOGIN_SCRIPT
        text = (Path(__file__).resolve().parent.parent / LOGIN_SCRIPT).read_text(encoding="utf-8")
        self.assertIn('"%CLAUDE_EXE%" auth login --claudeai', text)
        self.assertNotIn("%1", text)  # It takes no arguments.
        self.assertNotIn("probar_claude_real", text)  # No test message: signing in spends nothing.


if __name__ == "__main__":
    unittest.main()
