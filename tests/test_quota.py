import json
import tempfile
import unittest
import uuid
from pathlib import Path

from test_chat import FakeProvider
from workbench.chat import ChatError, ChatService
from workbench.core import Store
from workbench.quota import observed_delta, quota_snapshot


class QuotaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "quota.sqlite3")
        self.store.seed()
        self.provider = FakeProvider()
        self.clock = 1000
        self.chat = ChatService(self.store, self.provider, clock=lambda: self.clock)
        self.conversation = str(uuid.uuid4())

    def tearDown(self):
        self.tmp.cleanup()

    def spec(self, **overrides):
        result = {"id": str(uuid.uuid4()), "conversation_id": self.conversation, "project_id": 1,
                  "task": "Explícame cómo funciona una función de Python.", "provider": "Automático"}
        result.update(overrides)
        return result

    def remaining(self, value):
        window = self.provider.quota_info["limits"]["buckets"][0]["primary"]
        window["remaining_percent"] = value
        window["used_percent"] = None if value is None else 100 - value

    def assert_no_turn_or_request(self):
        self.assertEqual(self.provider.calls, [])
        with self.store.connection() as db:
            for table in ("chat_requests", "chat_conversations", "chat_messages"):
                self.assertEqual(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0)

    def assert_blocked(self, spec):
        with self.assertRaises(ChatError) as caught:
            self.chat.send(spec)
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.payload["code"], "quota_confirmation_required")
        self.assertIn("confirmation_token", caught.exception.payload["plan"])
        self.assert_no_turn_or_request()
        return caught.exception.payload["plan"]

    def test_strict_threshold_and_unknown_quota_preflight_do_not_infer(self):
        for remaining, decision, reason in ((9.9, "confirmation_required", "quota_low"), (10, "ready", "quota_ready"),
                                            (0, "confirmation_required", "quota_low"), (None, "confirmation_required", "quota_unknown")):
            with self.subTest(remaining=remaining):
                self.remaining(remaining)
                plan = self.chat.plan(self.spec())
                self.assertEqual(plan["decision"], decision)
                self.assertEqual(plan["quota"]["reason_code"], reason)
                self.assertEqual(plan["quota"]["remaining_percent"], remaining)
                self.assertEqual(plan["alternatives"], [])
                self.assertEqual(plan["quota"]["windows"][0]["window_minutes"], 10080)
                self.assertEqual("confirmation_token" in plan, decision == "confirmation_required")
        self.assert_no_turn_or_request()

    def test_only_applicable_codex_windows_determine_the_minimum(self):
        buckets = self.provider.quota_info["limits"]["buckets"]
        buckets.append({"id": "unrelated-model", "primary": {"remaining_percent": 0}, "secondary": None})
        buckets[0]["secondary"] = {"remaining_percent": 15, "used_percent": 85, "window_minutes": 300, "resets_at": 1900000000}
        self.assertEqual(self.chat.plan(self.spec())["quota"]["remaining_percent"], 15)
        buckets[0]["secondary"]["remaining_percent"] = 9.9
        self.assertEqual(self.chat.plan(self.spec())["decision"], "confirmation_required")
        buckets[0]["primary"] = None
        buckets[0]["secondary"]["remaining_percent"] = 10
        plan = self.chat.plan(self.spec())
        self.assertEqual(plan["decision"], "ready")
        self.assertEqual(len(plan["quota"]["windows"]), 1)
        self.assertEqual(plan["quota"]["windows"][0]["window"], "secondary")

    def test_missing_windows_are_unknown_and_can_be_confirmed_with_verified_account(self):
        self.provider.quota_info["limits"]["buckets"] = []
        spec = self.spec()
        plan = self.chat.plan(spec)
        self.assertEqual(plan["quota"]["reason_code"], "quota_unknown")
        self.assertIsNone(plan["quota"]["remaining_percent"])
        self.assertEqual(plan["quota"]["windows"], [])
        result = self.chat.send({**spec, "confirmation_token": plan["confirmation_token"]})
        self.assertTrue(result["quota_confirmed"])
        self.assertEqual(len(self.provider.calls), 1)

    def test_direct_post_and_boolean_confirmation_cannot_bypass_low_quota(self):
        self.remaining(9)
        spec = self.spec()
        self.assert_blocked(spec)
        self.assert_blocked({**spec, "confirmed": True})
        self.assert_blocked({**spec, "confirmation_token": True})

    def test_confirmation_survives_percentage_change_but_is_single_use_and_idempotent(self):
        self.remaining(9)
        spec = self.spec()
        plan = self.chat.plan(spec)
        self.remaining(8)
        self.provider.quota_info["limits"]["checked_at"] = "2026-10-28T12:04:00+00:00"
        result = self.chat.send({**spec, "confirmation_token": plan["confirmation_token"]})
        self.assertTrue(result["quota_confirmed"])
        self.assertEqual(result["quota"]["remaining_percent"], 8)
        before = (self.provider.config_reads, self.provider.quota_reads)
        self.remaining(0)
        self.assertEqual(self.chat.send(spec), result)
        cached_plan = self.chat.plan(spec)
        self.assertEqual(cached_plan["decision"], "ready")
        self.assertTrue(cached_plan["cached"])
        self.assertNotIn("confirmation_token", cached_plan)
        self.assertEqual((self.provider.config_reads, self.provider.quota_reads), before)
        self.assertEqual(len(self.provider.calls), 1)
        self.assertNotIn("fake-account", json.dumps(plan))
        with self.store.connection() as db:
            stored = db.execute("SELECT * FROM chat_quota_confirmations").fetchall()
        self.assertNotIn(plan["confirmation_token"], json.dumps([dict(row) for row in stored]))

    def test_tokens_reject_changed_request_fields_tampering_and_expiry(self):
        self.remaining(9)
        changes = ({"task": "Una tarea distinta que no se ha aprobado."}, {"details": "Datos distintos"},
                   {"id": str(uuid.uuid4())}, {"conversation_id": str(uuid.uuid4())}, {"project_id": 2},
                   {"model": "gpt-6-sol", "effort": "max"})
        for changed in changes:
            with self.subTest(changed=changed):
                spec = self.spec()
                token = self.chat.plan(spec)["confirmation_token"]
                self.assert_blocked({**spec, **changed, "confirmation_token": token})
        spec = self.spec()
        token = self.chat.plan(spec)["confirmation_token"]
        self.assert_blocked({**spec, "confirmation_token": token[:-1] + ("x" if token[-1] != "x" else "y")})
        self.clock += 301
        self.assert_blocked({**spec, "confirmation_token": token})

    def test_tokens_are_bound_to_prompt_account_catalog_default_and_reset(self):
        self.remaining(9)
        note = self.store.save_note(1, "Contexto", "Contenido original", True)
        spec = self.spec(note_ids=[note])
        token = self.chat.plan(spec)["confirmation_token"]
        self.store.save_note(1, "Contexto", "Contenido editado", True, note)
        self.assert_blocked({**spec, "confirmation_token": token})
        token = self.chat.plan(spec)["confirmation_token"]
        self.provider.quota_info["account_binding"] = "fake-account-2"
        self.assert_blocked({**spec, "confirmation_token": token})
        token = self.chat.plan(spec)["confirmation_token"]
        self.provider.quota_info["limits"]["buckets"][0]["primary"]["resets_at"] += 100
        self.assert_blocked({**spec, "confirmation_token": token})
        token = self.chat.plan(spec)["confirmation_token"]
        self.provider.default_model = "gpt-6-sol"
        self.assert_blocked({**spec, "confirmation_token": token})

    def test_quota_falling_after_ready_plan_requires_fresh_confirmation(self):
        self.remaining(10)
        spec = self.spec()
        self.assertEqual(self.chat.plan(spec)["decision"], "ready")
        self.remaining(9.9)
        fresh = self.assert_blocked(spec)
        result = self.chat.send({**spec, "confirmation_token": fresh["confirmation_token"]})
        self.assertTrue(result["quota_confirmed"])
        self.assertEqual(len(self.provider.calls), 1)

    def test_confirmation_is_bound_to_the_actual_conversation_snapshot(self):
        self.chat.send(self.spec())
        self.remaining(9)
        spec = self.spec()
        plan = self.chat.plan(spec)
        self.chat.send(self.spec(provider="ChatGPT", task="Otro mensaje intervenido en la conversación."))
        with self.assertRaises(ChatError) as caught:
            self.chat.send({**spec, "confirmation_token": plan["confirmation_token"]})
        self.assertEqual(caught.exception.payload["code"], "quota_confirmation_required")
        self.assertEqual(len(self.provider.calls), 2)
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_requests").fetchone()[0], 2)

    def test_manual_provider_is_explicit_and_never_redirected_or_given_fake_alternatives(self):
        self.remaining(0)
        spec = self.spec(provider="ChatGPT", model="gpt-6-sol", effort="max")
        plan = self.chat.plan(spec)
        self.assertEqual(plan["decision"], "ready")
        self.assertEqual(plan["quota"]["reason_code"], "manual_provider")
        self.assertEqual((plan["provider"], plan["model"], plan["effort"]), ("ChatGPT", "gpt-6-sol", "max"))
        quota_reads = self.provider.quota_reads
        result = self.chat.send(spec)
        self.assertEqual((result["model"], result["effort"]), ("gpt-6-sol", "max"))
        self.assertEqual(self.provider.quota_reads, quota_reads + 2)
        self.assertIsNotNone(result["quota_usage"]["before"])
        self.assertEqual(result["quota_usage"]["display_source"], "after")
        self.assertFalse(result["quota_confirmed"])
        self.assertEqual(plan["alternatives"], [])

    def test_canceling_a_plan_leaves_no_pending_request_or_generation(self):
        self.remaining(0)
        self.chat.plan(self.spec())
        self.assert_no_turn_or_request()

    def test_missing_account_identity_returns_clear_error_without_unusable_token(self):
        self.remaining(None)
        self.provider.quota_info["account_binding"] = None
        with self.assertRaises(ChatError) as caught:
            self.chat.plan(self.spec())
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(caught.exception.payload["code"], "quota_account_unverified")
        self.assertNotIn("plan", caught.exception.payload)
        self.assert_no_turn_or_request()



class QuotaSourceTests(unittest.TestCase):
    def reading(self, used, source="claude_code", reset=1800000000):
        return quota_snapshot({"provider": "Claude", "source": source, "connected": True, "checked_at": "2026-11-06T12:00:00+00:00", "buckets": [
            {"id": "claude", "primary": {"used_percent": used, "remaining_percent": 100 - used, "window_minutes": 300, "resets_at": reset}}]}, "x", limits=True)

    def test_readings_from_different_sources_are_not_compared(self):
        delta = observed_delta(self.reading(4), self.reading(3, "claude_code_answer"), "account", "account")
        self.assertFalse(delta["comparable"])
        self.assertEqual(delta["reason_code"], "measurement_scope_changed")

    def test_the_first_message_of_a_window_is_measured_from_zero(self):
        delta = observed_delta(self.reading(0, reset=None), self.reading(2), "account", "account")
        self.assertTrue(delta["comparable"])
        self.assertEqual(delta["windows"][0]["used_percentage_points"], 2)


if __name__ == "__main__":
    unittest.main()
