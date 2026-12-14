"""Multiple official adapters using only injected local providers."""
import copy
import tempfile
import unittest
import uuid
from pathlib import Path

import test_chat
from test_chat import FakeProvider
from workbench.chat import ChatError, ChatService
from workbench.core import Store
from workbench.quota import observed_delta, quota_snapshot, quota_usage


class FakeClaude:
    def __init__(self):
        self.calls = []
        self.auth_type = "claude_subscription"
        self.binding = "private-claude-test-account"
        self.default_model = "claude-test-from-initialize"
        self.configuration_reads = 0
        self.quota_reads = 0

    def config(self):
        self.configuration_reads += 1
        return {"provider": "Claude", "available": True, "auth_type": self.auth_type,
                "installed": True, "needs_login": False, "message": "Sesión simulada de Claude",
                "default_model": self.default_model,
                "models": [{"id": self.default_model, "name": "Claude de prueba", "default_effort": "default",
                            "efforts": ["default", "high"], "input_modalities": ["text"]}]}

    def usage_limits(self):
        return {"provider": "Claude", "scope": "account", "source": "claude_code", "connected": True,
                "available": False, "buckets": [], "checked_at": "2026-10-28T12:00:00Z",
                "message": "La conexión no informa una cuota porcentual."}

    def quota_state(self):
        self.quota_reads += 1
        return {"limits": self.usage_limits(), "account_binding": self.binding}

    def complete_for_account(self, prompt, history, model, effort, binding, expected_model, expected_effort, *, image_inputs=None):
        if binding != self.binding:
            raise ChatError("La cuenta de Claude cambió antes del envío.")
        self.calls.append({"prompt": prompt, "history": copy.deepcopy(history), "model": model, "effort": effort,
                           "expected_model": expected_model, "expected_effort": expected_effort,
                           "image_inputs": image_inputs})
        return {"answer": "Respuesta simulada de Claude", "model": expected_model, "effort": expected_effort,
                "usage": {"totalTokens": 13, "inputTokens": 8, "outputTokens": 5},
                "catalog_default_model": self.default_model, "model_default_effort": "default",
                "configuration_reason": "Valores confirmados por el adaptador simulado."}


def claude_limits(remaining_primary=80, remaining_secondary=70):
    return {"provider": "Claude", "scope": "account", "source": "claude_code", "connected": True, "available": True,
            "checked_at": "2026-11-06T12:00:00+00:00", "message": "Porcentajes de prueba",
            "buckets": [{"id": "claude", "primary": {"used_percent": 100 - remaining_primary, "remaining_percent": remaining_primary, "window_minutes": 300, "resets_at": 1800000000},
                         "secondary": {"used_percent": 100 - remaining_secondary, "remaining_percent": remaining_secondary, "window_minutes": 10080, "resets_at": 1800300000}}]}


class AutoFixture:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "auto.sqlite3")
        self.store.seed()
        self.gpt, self.claude = FakeProvider(), FakeClaude()
        self.claude.usage_limits = claude_limits
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt, "Claude": self.claude})

    def tearDown(self):
        self.tmp.cleanup()

    def spec(self, task="Redacta un correo con los datos proporcionados.", **changes):
        return {"project_id": 1, "conversation_id": str(uuid.uuid4()), "id": str(uuid.uuid4()), "task": task, "provider": "Automático", **changes}

    def low_gpt(self):
        window = self.gpt.quota_info["limits"]["buckets"][0]["primary"]
        window["used_percent"], window["remaining_percent"] = 95, 5

    def tiers(self):
        row = lambda model, name, tier, **extra: {"id": model, "name": name, "default_effort": "default", "efforts": ["default", "low", "high"], "input_modalities": ["text"], "tier": tier, **extra}
        models = [row("claude-opus-5-5", "Opus 5.5", "heavy"), row("claude-fable-5-1", "Fable 5.1", None, needs_credits=True),
                  row("claude-sonnet-5-5", "Sonnet 5.5", "normal"), row("claude-haiku-5-5", "Haiku 5.5", "light")]
        self.claude.config = lambda: {"provider": "Claude", "available": True, "auth_type": "claude_subscription", "default_model": "claude-opus-5-5", "models": models, "message": "Sesión"}


class AutoDestinationTests(AutoFixture, unittest.TestCase):
    def test_auto_picks_the_model_and_effort_by_how_demanding_the_task_is(self):
        self.tiers()
        cases = (("Dame una idea para el nombre de un proyecto.", "claude-haiku-5-5", "low"),
                 ("Redacta un correo para avisar que llegaré tarde.", "claude-sonnet-5-5", "default"),
                 ("Escribe una función en Python para sumar valores.", "claude-opus-5-5", "high"),
                 ("Analiza a fondo las ventajas de cada opción.", "claude-opus-5-5", "high"))
        for task, model, effort in cases:
            with self.subTest(task=task):
                result = self.chat.send(self.spec(task, provider="Claude"))
                self.assertEqual((result["model"], result["effort"]), (model, effort))
                self.assertTrue(result["auto_model"])
                self.assertIn("elegido por Auto", result["configuration"]["reason"])

    def test_a_fixed_model_or_effort_is_always_respected(self):
        self.tiers()
        result = self.chat.send(self.spec("Dame una idea para el nombre de un proyecto.", provider="Claude", model="claude-opus-5-5", effort="high"))
        self.assertEqual((result["model"], result["effort"]), ("claude-opus-5-5", "high"))
        self.assertFalse(result["auto_model"])
        self.assertEqual(self.claude.calls[-1]["model"], "claude-opus-5-5")
        result = self.chat.send(self.spec("Escribe una función en Python para sumar valores.", provider="Claude", model="claude-haiku-5-5"))
        self.assertEqual((result["model"], result["effort"]), ("claude-haiku-5-5", "high"))

    def test_auto_never_picks_a_model_that_needs_credits(self):
        self.tiers()
        for task in ("Hola", "Escribe una función en Python para sumar valores."):
            self.assertNotEqual(self.chat.send(self.spec(task, provider="Claude"))["model"], "claude-fable-5-1")

    def test_a_model_that_needs_credits_can_still_be_chosen_by_hand(self):
        self.tiers()
        self.assertEqual(self.chat.send(self.spec(provider="Claude", model="claude-fable-5-1"))["model"], "claude-fable-5-1")

    def test_a_connection_without_tiers_keeps_its_default_model(self):
        result = self.chat.send(self.spec())
        self.assertEqual(result["model"], self.gpt.default_model)
        self.assertEqual(self.gpt.calls[0]["model"], "Automático")

    def test_a_short_reply_continues_the_task_in_progress(self):
        self.tiers()
        first = self.spec("Escribe una función en Python para sumar valores.")
        self.chat.send(first)
        result = self.chat.send(self.spec("¿y eso?", conversation_id=first["conversation_id"]))
        self.assertEqual((result["provider"], result["model"], result["effort"]), ("Claude", "claude-opus-5-5", "high"))
        self.assertEqual(self.gpt.calls, [])

    def test_a_program_requested_after_small_talk_moves_to_claude(self):
        self.tiers()
        first = self.spec("que onda")
        self.assertEqual(self.chat.send(first)["provider"], "ChatGPT")
        result = self.chat.send(self.spec("super quiero que me hagas un programa sencillo de como  multiplicar por 4", conversation_id=first["conversation_id"]))
        self.assertEqual((result["provider"], result["model"]), ("Claude", "claude-sonnet-5-5"))

    def test_a_new_explicit_task_is_judged_again(self):
        self.tiers()
        first = self.spec("Escribe una función en Python para sumar valores.")
        self.chat.send(first)
        result = self.chat.send(self.spec("Redacta un correo para avisar que llegaré tarde.", conversation_id=first["conversation_id"]))
        self.assertEqual(result["provider"], "ChatGPT")

    def test_a_development_task_goes_to_claude_and_the_rest_to_chatgpt(self):
        result = self.chat.send(self.spec("Escribe una función en Python para sumar valores."))
        self.assertEqual(result["provider"], "Claude")
        self.assertTrue(result["auto_provider"])
        self.assertIn("elegido por Auto", result["reason"])
        self.assertEqual(self.gpt.calls, [])
        self.assertEqual(self.chat.send(self.spec())["provider"], "ChatGPT")

    def test_the_preferred_connection_does_not_read_the_other_one(self):
        self.chat.send(self.spec())
        self.assertEqual(self.claude.quota_reads, 0)
        self.assertEqual(self.claude.configuration_reads, 0)

    def test_low_quota_moves_the_message_before_it_is_sent(self):
        self.low_gpt()
        plan = self.chat.plan(self.spec())
        self.assertEqual(plan["decision"], "ready")
        self.assertEqual(plan["provider"], "Claude")
        result = self.chat.send(self.spec())
        self.assertEqual(result["provider"], "Claude")
        self.assertIn("a ChatGPT le queda menos del 10 %", result["reason"])
        self.assertEqual(self.gpt.calls, [])

    def test_an_unknown_quota_also_prefers_the_connection_that_reports_one(self):
        self.gpt.quota_info["limits"]["buckets"] = []
        result = self.chat.send(self.spec())
        self.assertEqual(result["provider"], "Claude")
        self.assertIn("no se pudo comprobar la cuota de ChatGPT", result["reason"])

    def test_when_neither_has_quota_the_preferred_one_still_asks_first(self):
        self.low_gpt()
        self.claude.usage_limits = lambda: claude_limits(4, 70)
        plan = self.chat.plan(self.spec())
        self.assertEqual(plan["decision"], "confirmation_required")
        self.assertEqual(plan["provider"], "ChatGPT")
        self.assertIn("No hay otra conexión con cuota suficiente", plan["reason"])

    def test_the_low_quota_notice_names_a_second_option_that_can_take_the_message(self):
        self.low_gpt()
        self.claude.usage_limits = lambda: claude_limits(4, 70)
        plan = self.chat.plan(self.spec())
        self.assertEqual((plan["decision"], plan["provider"]), ("confirmation_required", "ChatGPT"))
        self.assertEqual(plan["alternatives"], [{"provider": "Claude", "model": "claude-test-from-initialize", "model_name": "Claude de prueba",
                                                "effort": "default", "remaining_percent": 4, "quota_reported": True}])
        self.assertEqual(plan["unavailable"], [])
        self.assertTrue(plan["confirmation_token"])
        self.assertEqual((self.gpt.calls, self.claude.calls), ([], []))
        # Choosing it sends that one message there by hand, with no second question.
        request = self.spec(provider="Claude")
        self.assertEqual(self.chat.plan(request)["decision"], "ready")
        result = self.chat.send(request)
        self.assertEqual(result["provider"], "Claude")
        self.assertIn("elegido por ti", result["reason"])
        self.assertEqual(self.gpt.calls, [])

    def test_a_model_fixed_by_hand_still_gets_a_second_option_with_room(self):
        self.tiers()
        self.low_gpt()
        plan = self.chat.plan(self.spec("Dame una idea para el nombre de un proyecto.", model="gpt-6.1-sol"))
        self.assertEqual((plan["decision"], plan["provider"], plan["model"]), ("confirmation_required", "ChatGPT", "gpt-6.1-sol"))
        self.assertEqual(plan["alternatives"], [{"provider": "Claude", "model": "claude-haiku-5-5", "model_name": "Haiku 5.5", "effort": "low",
                                                "remaining_percent": 70, "quota_reported": True}])

    def test_a_connection_that_cannot_take_the_message_is_explained_instead_of_offered(self):
        self.low_gpt()
        self.claude.usage_limits = lambda: claude_limits(0, 70)
        plan = self.chat.plan(self.spec())
        self.assertEqual(plan["alternatives"], [])
        self.assertEqual(plan["unavailable"], [{"provider": "Claude", "reason": "A Claude no le queda cuota en este periodo."}])
        down = lambda: {"provider": "Claude", "available": False, "models": [], "default_model": None, "message": "Sin sesión"}
        self.claude.config = down
        self.assertEqual(self.chat.plan(self.spec())["unavailable"], [{"provider": "Claude", "reason": "Claude no está disponible."}])

    def test_a_ready_plan_reads_no_other_connection_for_alternatives(self):
        plan = self.chat.plan(self.spec())
        self.assertEqual((plan["decision"], plan["alternatives"]), ("ready", []))
        self.assertNotIn("unavailable", plan)
        self.assertEqual(self.claude.quota_reads, 0)

    def test_a_greeting_or_thanks_after_a_demanding_task_does_not_inherit_it(self):
        self.tiers()
        first = self.spec("Escribe una función en Python para sumar valores.")
        self.assertEqual(self.chat.send(first)["provider"], "Claude")
        for task in ("gracias", "¡Hola, DOBBY!", "Muchas gracias."):
            with self.subTest(task=task):
                result = self.chat.send(self.spec(task, conversation_id=first["conversation_id"]))
                self.assertEqual((result["provider"], result["effort"]), ("ChatGPT", "low"))
        # A real continuation, or an «ok» that approves the next step, stays with the task in progress.
        for task in ("¿y eso?", "ok", "vale, hazlo"):
            with self.subTest(task=task):
                result = self.chat.send(self.spec(task, conversation_id=first["conversation_id"]))
                self.assertEqual((result["provider"], result["model"], result["effort"]), ("Claude", "claude-opus-5-5", "high"))

    def test_an_exact_reserve_keeps_the_preferred_connection(self):
        window = self.gpt.quota_info["limits"]["buckets"][0]["primary"]
        window["used_percent"], window["remaining_percent"] = 90, 10
        self.assertEqual(self.chat.plan(self.spec())["provider"], "ChatGPT")

    def test_an_unavailable_connection_is_skipped(self):
        def unavailable():
            return {"provider": "Claude", "available": False, "models": [], "default_model": None, "message": "Sin sesión"}
        self.claude.config = unavailable
        result = self.chat.send(self.spec("Escribe una función en Python para sumar valores."))
        self.assertEqual(result["provider"], "ChatGPT")
        self.assertIn("Claude no está disponible", result["reason"])

    def test_with_no_connection_nothing_is_sent(self):
        unavailable = lambda: {"available": False, "models": [], "default_model": None, "message": "Sin sesión"}
        self.claude.config = self.gpt.config = unavailable
        with self.assertRaises(ChatError) as caught:
            self.chat.send(self.spec())
        self.assertEqual(caught.exception.payload["code"], "chat_unavailable")
        self.assertEqual(self.gpt.calls + self.claude.calls, [])

    def test_a_manual_model_or_effort_keeps_the_connection_that_has_it(self):
        task = "Escribe una función en Python para sumar valores."
        self.assertEqual(self.chat.send(self.spec(task, model="gpt-6-sol"))["provider"], "ChatGPT")
        self.assertEqual(self.chat.send(self.spec(task, effort="max"))["provider"], "ChatGPT")
        self.assertEqual(self.chat.send(self.spec(model=self.claude.default_model))["provider"], "Claude")

    def test_a_failed_send_is_not_moved_to_the_other_account(self):
        self.gpt.failure = ChatError("Falló", 503)
        with self.assertRaises(ChatError):
            self.chat.send(self.spec())
        self.assertEqual(self.claude.calls, [])

    def test_repeating_a_request_returns_the_saved_destination(self):
        self.low_gpt()
        spec = self.spec()
        first = self.chat.send(spec)
        self.gpt.quota_info["limits"]["buckets"][0]["primary"].update(used_percent=10, remaining_percent=90)
        self.assertEqual(self.chat.send(spec)["provider"], first["provider"])
        self.assertEqual(self.chat.plan(spec)["provider"], "Claude")
        self.assertEqual(len(self.claude.calls), 1)

    def test_the_observed_change_of_a_message_uses_the_plan_windows(self):
        readings = iter([claude_limits(80, 70), claude_limits(78, 69.5)])
        self.claude.usage_limits = lambda: next(readings)
        result = self.chat.send(self.spec(provider="Claude"))
        history = self.chat.history(1, result["conversation_id"])["items"][-1]
        delta = history["quota_usage"]["observed_delta"]
        self.assertTrue(delta["comparable"])
        self.assertEqual([(item["window_minutes"], item["used_percentage_points"]) for item in delta["windows"]], [(300, 2), (10080, 0.5)])


class FakeClassifier:
    def __init__(self, mode="Desarrollo", weight="normal"):
        self.mode, self.weight, self.calls = mode, weight, []

    def classify(self, text):
        self.calls.append(text)
        return None if self.mode is None else {"mode": self.mode, "weight": self.weight, "model": "modelo:prueba"}


class LocalModelRoutingTests(AutoFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.tiers()
        self.reader = FakeClassifier()
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt, "Claude": self.claude}, classifier=self.reader)

    tricky = "necesito algo que me calcule las propinas y me las guarde"

    def test_programming_without_technical_words_reaches_claude(self):
        result = self.chat.send(self.spec(self.tricky))
        self.assertEqual((result["provider"], result["model"], result["mode"]), ("Claude", "claude-sonnet-5-5", "Desarrollo"))
        self.assertTrue(result["auto_mode"])
        self.assertIn("según el modelo local (modelo:prueba)", result["reason"])
        self.assertIn("Modelo local (modelo:prueba)", result["configuration"]["reason"])

    def test_the_prompt_uses_the_mode_the_model_found(self):
        self.chat.send(self.spec(self.tricky))
        self.assertIn("Propón un cambio pequeño", self.claude.calls[0]["prompt"])

    def test_the_model_settles_how_demanding_a_clear_program_is(self):
        self.reader.weight = "light"
        self.assertEqual(self.chat.send(self.spec("haz un programa de multiplicacion"))["model"], "claude-haiku-5-5")
        self.reader.weight = "heavy"
        self.assertEqual(self.chat.send(self.spec("haz un programa de suma"))["model"], "claude-opus-5-5")

    def test_a_clear_word_is_not_overruled_by_the_model(self):
        self.reader.mode = "General"
        self.assertEqual(self.chat.send(self.spec("escribe una función en Python para sumar"))["provider"], "Claude")

    def test_a_mode_chosen_by_hand_is_respected(self):
        result = self.chat.send(self.spec(self.tricky, mode="Escritura"))
        self.assertEqual((result["mode"], result["provider"]), ("Escritura", "ChatGPT"))
        self.assertFalse(result["auto_mode"])

    def test_without_ollama_the_rules_keep_working(self):
        self.reader.mode = None
        result = self.chat.send(self.spec("haz un programa de multiplicacion"))
        self.assertEqual((result["provider"], result["model"]), ("Claude", "claude-opus-5-5"))
        self.assertNotIn("modelo local", result["reason"])

    def test_a_greeting_does_not_wake_the_model(self):
        self.chat.send(self.spec("que onda"))
        self.assertEqual(self.reader.calls, [])

    def test_nothing_is_read_when_everything_is_fixed(self):
        self.chat.send(self.spec(self.tricky, mode="General", provider="Claude", model="claude-opus-5-5", effort="high"))
        self.assertEqual(self.reader.calls, [])

    def test_a_very_long_task_stays_demanding(self):
        self.reader.weight = "light"
        self.assertEqual(self.chat.send(self.spec("necesito ayuda con esto " * 80))["model"], "claude-opus-5-5")

    def test_a_short_reply_after_a_program_stays_on_claude(self):
        first = self.spec(self.tricky)
        self.chat.send(first)
        self.reader.mode, self.reader.weight = "General", "light"
        result = self.chat.send(self.spec("y ahora que también guarde la fecha", conversation_id=first["conversation_id"]))
        self.assertEqual((result["provider"], result["model"]), ("Claude", "claude-sonnet-5-5"))


class ProgressTests(AutoFixture, unittest.TestCase):
    def test_each_stage_is_visible_while_it_happens_and_gone_afterwards(self):
        seen = []
        class Reader:
            def classify(reader, text):
                seen.append(self.chat.progress(spec["id"]))
        answering = self.claude.complete_for_account
        def complete(*args, **kwargs):
            seen.append(self.chat.progress(spec["id"]))
            return answering(*args, **kwargs)
        self.claude.complete_for_account = complete
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt, "Claude": self.claude}, classifier=Reader())
        spec = self.spec("Haz una lista larga de cosas para el viaje", provider="Claude")
        self.chat.send(spec)
        self.assertEqual([item["status"] for item in seen], ["Leyendo tu mensaje…", "Enviando a Claude…"])
        self.assertEqual(self.chat.progress(spec["id"]), {"status": "", "thought": "", "seconds": 0})

    def test_a_connection_that_reports_receives_the_callback(self):
        statuses = []
        original = self.chat._report
        self.chat._report = lambda request_id, text, thought=None: (statuses.append(text), original(request_id, text, thought))
        self.claude.reports_progress = True
        answering = self.claude.complete_for_account
        seen = []
        def complete(*args, on_progress, **kwargs):
            on_progress("Claude está pensando…")
            on_progress("Claude está pensando: Comparar", "**Comparar**\nopciones")
            seen.append(self.chat.progress(spec["id"]))
            return {**answering(*args, **kwargs), "thought": "**Comparar**\nopciones"}
        self.claude.complete_for_account = complete
        spec = self.spec(provider="Claude")
        result = self.chat.send(spec)
        self.assertIn("Claude está pensando…", statuses)
        self.assertEqual(seen[0]["thought"], "**Comparar**\nopciones")
        self.assertEqual(result["thought"], "**Comparar**\nopciones")
        self.assertIsInstance(result["response_seconds"], int)
        saved = self.chat.history(1, result["conversation_id"])["items"][-1]
        self.assertEqual(saved["thought"], "**Comparar**\nopciones")
        self.assertIsInstance(saved["response_seconds"], int)

    def test_an_answer_without_thinking_saves_none(self):
        result = self.chat.send(self.spec(provider="Claude"))
        self.assertIsNone(result["thought"])
        self.assertIsNone(self.chat.history(1, result["conversation_id"])["items"][-1]["thought"])


class GeminiInChatTests(AutoFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        import os, sys
        from unittest.mock import patch
        from workbench.gemini_client import AcpProcess, GeminiClient
        agent = str(Path(__file__).resolve().parent / "fake_acp_agent.py")
        environment = patch.dict(os.environ, {"FAKE_ACP_MODE": "normal"})
        environment.start()
        self.addCleanup(environment.stop)
        runtime = Path(self.tmp.name) / "gemini-runtime"
        self.gemini = GeminiClient(runtime, transport_factory=lambda: AcpProcess(runtime, command=[sys.executable, agent]))
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt, "Claude": self.claude, "Gemini": self.gemini})

    def test_gemini_answers_when_chosen_by_hand(self):
        result = self.chat.send(self.spec("Dame una idea para un proyecto.", provider="Gemini"))
        self.assertEqual((result["provider"], result["answer"]), ("Gemini", "Hola desde Gemini."))
        self.assertIn("elegido por ti", result["reason"])
        self.assertEqual(result["thought"], "**Revisando la pregunta**\nPienso en la respuesta.")
        self.assertEqual(result["quota"]["reason_code"], "manual_provider")

    def test_auto_picks_the_gemini_model_by_how_demanding_the_task_is(self):
        cases = (("Hola, ¿qué tal todo por allá?", "gemini-3.8-flash-lite"), ("Redacta un correo para avisar que llegaré tarde.", "gemini-3.8-flash"),
                 ("Analiza a fondo las ventajas de cada opción.", "gemini-3.1-pro"))
        for task, model in cases:
            with self.subTest(task=task):
                self.assertEqual(self.chat.send(self.spec(task, provider="Gemini"))["model"], model)

    def test_study_and_writing_go_to_gemini_in_auto_without_asking_for_quota(self):
        for task in ("Explícame la fotosíntesis paso a paso.", "Redacta un correo para avisar que llegaré tarde."):
            with self.subTest(task=task):
                result = self.chat.send(self.spec(task))
                self.assertEqual(result["provider"], "Gemini")
                self.assertEqual(result["quota"]["reason_code"], "quota_unreported")
                self.assertIn("no informa su cuota", result["reason"])
        self.assertEqual(self.gpt.calls, [])

    def test_when_gemini_fails_auto_tries_once_on_another_ai(self):
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {"FAKE_ACP_MODE": "quota"}):
            result = self.chat.send(self.spec("Explícame la fotosíntesis paso a paso."))
        self.assertEqual((result["provider"], result["answer"]), ("ChatGPT", "Respuesta de prueba"))
        self.assertEqual(result["fallback"]["from"], "Gemini")
        self.assertEqual(result["fallback"]["error_status"], 429)
        self.assertIn("porque Gemini no respondió", result["reason"])
        self.assertEqual(len(self.gpt.calls), 1)
        rows = {(row["ia"], row["modelo"]): row for row in self.chat.weekly_stats()["por_modelo"]}
        self.assertEqual(rows[("Gemini", "")]["fallidos"], 1)
        self.assertEqual(rows[("ChatGPT", "gpt-6.1-sol")]["rescates_hechos"], 1)

    def test_gemini_chosen_by_hand_is_never_replaced(self):
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {"FAKE_ACP_MODE": "quota"}):
            with self.assertRaises(ChatError) as caught:
                self.chat.send(self.spec("Explícame la fotosíntesis paso a paso.", provider="Gemini"))
        self.assertEqual(caught.exception.status, 429)
        self.assertEqual(self.gpt.calls, [])
        # DOBBY does not switch on its own; it names the AI it would try so the owner decides.
        retry = caught.exception.payload["retry"]
        self.assertEqual((retry["from"], retry["provider"], retry["model"], retry["model_name"]), ("Gemini", "ChatGPT", "gpt-6.1-sol", "GPT-6.1 Sol"))
        self.assertEqual(retry["remaining_percent"], 80)

    def test_without_another_ai_with_room_nothing_is_offered(self):
        import os
        from unittest.mock import patch
        down = lambda: {"available": False, "models": [], "default_model": None, "message": "Sin sesión"}
        self.gpt.config = self.claude.config = down
        with patch.dict(os.environ, {"FAKE_ACP_MODE": "quota"}):
            with self.assertRaises(ChatError) as caught:
                self.chat.send(self.spec("Explícame la fotosíntesis paso a paso.", provider="Gemini"))
        self.assertNotIn("retry", caught.exception.payload)

    def test_a_failure_elsewhere_is_still_not_moved(self):
        self.gpt.failure = ChatError("Falla simulada de ChatGPT.")
        with self.assertRaises(ChatError):
            self.chat.send(self.spec("Organiza las actividades de mi semana."))
        self.assertEqual(self.claude.calls, [])

    def test_the_second_options_put_known_room_first_and_say_when_quota_is_not_reported(self):
        self.low_gpt()
        plan = self.chat.plan(self.spec("Organiza las actividades de mi semana.", model="gpt-6.1-sol"))
        self.assertEqual(plan["decision"], "confirmation_required")
        self.assertEqual([(item["provider"], item["remaining_percent"], item["quota_reported"]) for item in plan["alternatives"]],
                         [("Claude", 70, True), ("Gemini", None, False)])
        self.assertEqual(plan["alternatives"][1]["model_name"], "Gemini 3.8 Flash Lite")

    def test_an_attached_image_moves_to_a_connection_that_reads_images_when_chatgpt_runs_low(self):
        import base64, io
        from PIL import Image
        stream = io.BytesIO()
        Image.new("RGB", (3, 2), "teal").save(stream, format="PNG")
        upload = self.chat.attachments.upload({"project_id": 1, "name": "captura.png", "mime_type": "image/png",
                                               "data_base64": base64.b64encode(stream.getvalue()).decode()})
        self.low_gpt()
        self.claude.usage_limits = lambda: claude_limits(5, 5)
        # The test Claude stays text-only, so it is explained; Gemini's agent announces images.
        plan = self.chat.plan(self.spec("dime qué ves", attachment_ids=[upload["id"]]))
        self.assertEqual((plan["decision"], plan["provider"]), ("ready", "Gemini"))
        result = self.chat.send(self.spec("dime qué ves", attachment_ids=[upload["id"]]))
        self.assertEqual((result["provider"], result["answer"]), ("Gemini", "Hola desde Gemini."))
        self.assertIn("Claude no admite imágenes en esta conexión", result["reason"])
        self.assertEqual(self.gpt.calls, [])

    def test_gemini_is_the_reserve_when_the_others_run_low(self):
        self.low_gpt()
        self.claude.usage_limits = lambda: claude_limits(5, 5)
        result = self.chat.send(self.spec("Organiza las actividades de mi semana."))
        self.assertEqual(result["provider"], "Gemini")
        self.assertIn("menos del 10", result["reason"])

    def test_connections_list_includes_gemini(self):
        names = [item["provider"] for item in self.chat.config()["connections"]]
        self.assertEqual(names, ["ChatGPT", "Claude", "Gemini"])
        self.assertTrue(self.chat.config("Gemini")["available"])


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "registry.sqlite3")
        self.store.seed()
        self.gpt, self.claude = FakeProvider(), FakeClaude()
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt, "Claude": self.claude})
        self.conversation = str(uuid.uuid4())

    def tearDown(self):
        self.tmp.cleanup()

    def spec(self, **changes):
        return {"project_id": 1, "conversation_id": self.conversation, "id": str(uuid.uuid4()),
                "task": "Redacta un correo con los datos proporcionados.", "provider": "Claude", **changes}

    def test_config_uses_the_selected_catalog_and_reports_other_connections_without_generation(self):
        config = self.chat.config("Claude")
        self.assertEqual(config["provider"], "Claude")
        self.assertEqual(config["default_model"], self.claude.default_model)
        self.assertEqual({item["provider"] for item in config["connections"]}, {"ChatGPT", "Claude"})
        self.assertEqual(self.chat.config()["provider"], "ChatGPT")
        self.assertEqual(self.chat.config("Gemini")["models"], [])
        self.assertFalse(self.chat.config("Gemini")["available"])
        self.assertEqual(self.gpt.calls, [])
        self.assertEqual(self.claude.calls, [])

    def test_http_config_query_selects_claude_catalog_and_validates_the_provider(self):
        status, config = test_chat.ChatTests.request(self, "GET", "/api/chat/config?provider=Claude")
        self.assertEqual(status, 200)
        self.assertEqual(config["provider"], "Claude")
        self.assertEqual(config["auth_type"], "claude_subscription")
        self.assertEqual(test_chat.ChatTests.request(self, "GET", "/api/chat/config?provider=unknown")[0], 400)
        self.assertEqual(self.gpt.calls, [])
        self.assertEqual(self.claude.calls, [])

    def test_manual_claude_keeps_unknown_quota_and_records_the_real_provider(self):
        request = self.spec()
        plan = self.chat.plan(request)
        self.assertEqual(plan["provider"], "Claude")
        self.assertEqual(plan["decision"], "ready")
        self.assertEqual(plan["quota"]["source"], "claude_code")
        self.assertIsNone(plan["quota"]["remaining_percent"])
        self.assertEqual(plan["quota"]["windows"], [])
        self.assertFalse(plan["quota"]["applies"])
        self.assertEqual(self.claude.calls, [])
        result = self.chat.send(request)
        self.assertEqual(result["provider"], "Claude")
        self.assertEqual(result["routing"]["provider"], "Claude")
        self.assertIn("Destino: Claude, elegido por ti", result["reason"])
        self.assertEqual(result["quota_usage"]["provider"], "Claude")
        self.assertEqual(result["quota_usage"]["source"], "claude_code")
        self.assertFalse(result["quota_usage"]["observed_delta"]["comparable"])
        self.assertIsNone(result["quota_usage"]["used_percent"])
        self.assertEqual(self.claude.calls[0]["expected_effort"], "default")
        self.assertIn(request["task"], self.claude.calls[0]["prompt"])
        self.assertEqual(self.gpt.calls, [])
        self.assertEqual(self.gpt.quota_reads, 0, "Claude metadata must not read another adapter's quota")
        self.assertGreaterEqual(self.claude.quota_reads, 3)
        history = self.chat.history(1, self.conversation)
        self.assertEqual(history["items"][1]["routing"]["provider"], "Claude")
        self.assertEqual(history["items"][1]["usage"]["totalTokens"], 13)
        self.assertNotIn(self.claude.binding, str(result))
        self.assertNotIn(self.claude.binding, str(history))
        self.assertEqual(self.chat.send(request), result)
        self.assertEqual(len(self.claude.calls), 1)

    def test_auto_stays_on_chatgpt_and_low_quota_does_not_silently_fall_back_to_claude(self):
        request = self.spec(provider="Automático")
        window = self.gpt.quota_info["limits"]["buckets"][0]["primary"]
        window.update(used_percent=93, remaining_percent=7)
        plan = self.chat.plan(request)
        self.assertEqual(plan["provider"], "ChatGPT")
        self.assertEqual(plan["decision"], "confirmation_required")
        # Claude is named as a second option with its unknown quota, but nothing moves on its own.
        self.assertEqual(plan["alternatives"], [{"provider": "Claude", "model": "claude-test-from-initialize", "model_name": "Claude de prueba",
                                                "effort": "default", "remaining_percent": None, "quota_reported": True}])
        with self.assertRaises(ChatError) as blocked:
            self.chat.send(request)
        self.assertEqual(blocked.exception.payload["code"], "quota_confirmation_required")
        self.assertEqual(self.gpt.calls, [])
        self.assertEqual(self.claude.calls, [])

    def test_model_effort_and_subscription_auth_are_checked_before_any_claude_turn(self):
        for change in ({"model": "gpt-6.1-sol"}, {"effort": "max"}):
            with self.subTest(change=change), self.assertRaises(ChatError) as blocked:
                self.chat.send(self.spec(**change))
            self.assertIn(blocked.exception.payload["code"], {"invalid_model", "invalid_effort"})
        self.claude.auth_type = "api_key"
        self.assertFalse(self.chat.config("Claude")["available"])
        with self.assertRaises(ChatError) as blocked:
            self.chat.send(self.spec())
        self.assertEqual(blocked.exception.payload["code"], "chat_unavailable")
        self.assertEqual(self.claude.calls, [])

    def test_usage_separates_provider_limits_and_combines_only_recorded_dobby_tokens(self):
        self.chat.send(self.spec())
        usage = self.chat.usage()
        claude = next(item for item in usage["connections"] if item["provider"] == "Claude")
        self.assertTrue(claude["connected"])
        self.assertFalse(claude["limits"]["available"])
        self.assertEqual(claude["limits"]["buckets"], [])
        self.assertEqual(usage["app"]["tokens"]["total"], 13)
        self.assertNotIn(self.claude.binding, str(usage))
        self.assertEqual(next(item for item in usage["connections"] if item["provider"] == "Gemini")["status"], "not_connected")

    def test_same_conversation_can_move_providers_without_rewriting_previous_metadata(self):
        first = self.chat.send(self.spec(provider="Automático", task="Escribe un saludo."))
        self.chat.send(self.spec(task="Ahora hazlo más breve."))
        self.assertEqual(first["provider"], "ChatGPT")
        self.assertIn("Respuesta de prueba", str(self.claude.calls[0]["history"]))
        history = self.chat.history(1, self.conversation)["items"]
        self.assertEqual([item["routing"]["provider"] for item in history if item["role"] == "assistant"], ["ChatGPT", "Claude"])

    def test_claude_snapshot_retains_its_scope_and_different_providers_are_never_comparable(self):
        limits = self.claude.usage_limits()
        snapshot = quota_snapshot(limits, "before_send", limits=True)
        self.assertEqual(snapshot["provider"], "Claude")
        self.assertEqual(snapshot["source"], "claude_code")
        self.assertFalse(snapshot["available"])
        self.assertIsNone(quota_usage(snapshot)["used_percent"])
        known = {**limits, "available": True, "buckets": [{"id": "official-test-counter", "primary": {
            "used_percent": 10, "remaining_percent": 90, "window_minutes": 10080, "resets_at": 1800000000}}]}
        before = quota_snapshot(known, "before_send", limits=True)
        after = {**before, "provider": "ChatGPT", "phase": "after_send"}
        delta = observed_delta(before, after, "same-private-id", "same-private-id")
        self.assertFalse(delta["comparable"])
        self.assertEqual(delta["reason_code"], "measurement_scope_changed")


if __name__ == "__main__":
    unittest.main()
