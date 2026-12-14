import json
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

from test_chat import FakeProvider
from workbench.chat import ChatService
from workbench.core import Store
from workbench.quota import public_quota_usage, quota_snapshot, quota_usage


def snapshot(used, phase="before_send", reset=1800000000, duration=10080):
    return quota_snapshot({"source": "codex", "checked_at": "2026-10-28T12:00:00+00:00", "windows": [
        {"bucket_id": "codex", "window": "primary", "used_percent": used,
         "remaining_percent": None if used is None else 100 - used, "window_minutes": duration, "resets_at": reset}]}, phase)


class QuotaComparisonTests(unittest.TestCase):
    def test_recorded_zero_and_positive_percentage_point_change_are_not_token_conversions(self):
        for before, after, delta in ((0, 0, 0), (0, 1, 1), (20, 23, 3)):
            with self.subTest(before=before, after=after):
                info = quota_usage(snapshot(before), snapshot(after, "after_send"), before_binding="same", after_binding="same")
                self.assertEqual(info["used_percent"], after)
                self.assertEqual(info["display_source"], "after")
                self.assertTrue(info["observed_delta"]["comparable"])
                self.assertEqual(info["observed_delta"]["used_percentage_points"], delta)
                self.assertIn("no es el consumo exacto", info["note"])

    def test_reset_duration_source_and_unknown_window_identity_prevent_comparison(self):
        variants = [snapshot(21, reset=1900000000), snapshot(21, reset=None), snapshot(21, duration=300), snapshot(21, duration=None)]
        different_source = snapshot(21); different_source["source"] = "other"
        variants.append(different_source)
        different_scope = snapshot(21); different_scope["scope"] = "project"
        variants.append(different_scope)
        for after in variants:
            with self.subTest(after=after):
                info = quota_usage(snapshot(20), after, before_binding="same", after_binding="same")
                self.assertFalse(info["observed_delta"]["comparable"])
                self.assertIsNone(info["observed_delta"]["used_percentage_points"])
        info = quota_usage(snapshot(20, reset=None), snapshot(21, reset=None), before_binding="same", after_binding="same")
        self.assertIsNone(info["observed_delta"]["used_percentage_points"])

    def test_decreasing_counter_and_changed_account_are_not_message_consumption(self):
        info = quota_usage(snapshot(25), snapshot(20, "after_send"), before_binding="same", after_binding="same")
        self.assertEqual(info["used_percent"], 20)
        self.assertEqual(info["observed_delta"]["reason_code"], "counter_decreased")
        self.assertIsNone(info["observed_delta"]["used_percentage_points"])
        changed = quota_usage(snapshot(20), snapshot(50, "after_send"), before_binding="account-a", after_binding="account-b")
        self.assertEqual(changed["display_source"], "before")
        self.assertEqual(changed["used_percent"], 20)
        self.assertIsNone(changed["after"])
        self.assertEqual(changed["observed_delta"]["reason_code"], "account_changed")

    def test_unverified_account_binding_does_not_attach_an_unrelated_post_meter(self):
        for before_binding, after_binding in ((None, "account-b"), ("account-a", None), (None, None)):
            with self.subTest(before_binding=before_binding, after_binding=after_binding):
                info = quota_usage(snapshot(20), snapshot(50, "after_send"), before_binding=before_binding, after_binding=after_binding)
                self.assertEqual(info["display_source"], "before")
                self.assertEqual(info["used_percent"], 20)
                self.assertIsNone(info["after"])
                self.assertIsNone(info["observed_delta"]["used_percentage_points"])
                self.assertEqual(info["observed_delta"]["reason_code"], "account_unverified")

    def test_partial_post_does_not_fill_unknowns_from_pre_and_private_fields_are_stripped(self):
        before = snapshot(20)
        before["windows"].append({**before["windows"][0], "window": "secondary", "used_percent": 80, "remaining_percent": 20})
        after = snapshot(21, "after_send")
        after["windows"].append({**after["windows"][0], "window": "secondary", "used_percent": None, "remaining_percent": None})
        info = quota_usage(before, after, before_binding="same", after_binding="same")
        self.assertEqual(info["used_percent"], 21)
        self.assertIsNone(info["after"]["windows"][1]["used_percent"])
        self.assertEqual(info["observed_delta"]["reason_code"], "percent_unknown")
        info["account_binding"] = "PRIVATE_BINDING"
        info["before"]["account_binding"] = "PRIVATE_BINDING"
        info["windows"][0]["access_token"] = "PRIVATE_TOKEN"
        self.assertNotIn("PRIVATE", json.dumps(public_quota_usage(info)))


class QuotaMetadataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "metadata.sqlite3")
        self.store.seed()
        self.provider = FakeProvider()
        self.chat = ChatService(self.store, self.provider)

    def tearDown(self):
        self.tmp.cleanup()

    def spec(self, **overrides):
        data = {"id": str(uuid.uuid4()), "conversation_id": str(uuid.uuid4()), "project_id": 1,
                "task": "Redacta una respuesta breve.", "provider": "Automático"}
        data.update(overrides)
        return data

    def set_percent(self, used):
        window = self.provider.quota_info["limits"]["buckets"][0]["primary"]
        window["used_percent"], window["remaining_percent"] = used, 100 - used

    def test_after_snapshot_is_fresh_persisted_and_historical_metadata_survives_reopen(self):
        original = self.provider.complete
        def completed(*args):
            answer = original(*args)
            self.set_percent(23)
            self.provider.quota_info["limits"]["checked_at"] = "2026-10-28T12:01:00+00:00"
            return answer
        self.provider.complete = completed
        spec = self.spec()
        result = self.chat.send(spec)
        info = result["quota_usage"]
        self.assertEqual(info["before"]["used_percent"], 20)
        self.assertEqual(info["after"]["used_percent"], 23)
        self.assertEqual(info["used_percent"], 23)
        self.assertEqual(info["display_source"], "after")
        self.assertEqual(info["observed_delta"]["used_percentage_points"], 3)
        self.assertFalse(info["after_pending"])
        reopened = ChatService(Store(self.store.path), self.provider)
        self.assertEqual(reopened.history(1)["items"][1]["quota_usage"], info)
        self.assertNotIn("fake-account", json.dumps(result))
        reads = self.provider.quota_reads
        self.assertEqual(reopened.send(spec), result)
        self.assertEqual(self.provider.quota_reads, reads)
        self.assertEqual(len(self.provider.calls), 1)

    def test_manual_provider_keeps_its_choice_with_authenticated_before_and_after(self):
        result = self.chat.send(self.spec(provider="ChatGPT"))
        info = result["quota_usage"]
        self.assertIsNotNone(info["before"])
        self.assertFalse(result["auto_provider"])
        self.assertFalse(result["quota"]["applies"])
        self.assertEqual(info["display_source"], "after")
        self.assertEqual(info["used_percent"], 20)
        self.assertEqual(info["observed_delta"]["used_percentage_points"], 0)
        self.assertEqual(self.provider.quota_reads, 2)

    def test_failed_post_read_keeps_successful_answer_and_explicit_before_fallback(self):
        original = self.provider.quota_state
        def read():
            if self.provider.calls:
                raise RuntimeError("PRIVATE_PROVIDER_ERROR")
            return original()
        self.provider.quota_state = read
        spec = self.spec()
        result = self.chat.send(spec)
        self.assertEqual(result["answer"], "Respuesta de prueba")
        self.assertFalse(result["quota_usage"]["after_pending"])
        self.assertEqual(result["quota_usage"]["display_source"], "before")
        self.assertEqual(result["quota_usage"]["used_percent"], 20)
        self.assertEqual(result["quota_usage"]["observed_delta"]["reason_code"], "after_unavailable")
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual(self.chat.send(spec), result)
        self.assertEqual(len(self.provider.calls), 1)

    def slow_post(self):
        entered, release = threading.Event(), threading.Event()
        original = self.provider.quota_state
        def read():
            if self.provider.calls:
                entered.set()
                release.wait(5)
                self.set_percent(21)
            return original()
        self.provider.quota_state = read
        self.chat = ChatService(self.store, self.provider, metadata_wait_seconds=0)
        spec = self.spec()
        result = self.chat.send(spec)
        self.assertTrue(entered.wait(2))
        with self.chat._metadata_lock:
            worker = self.chat._metadata_workers[spec["id"]]
        return spec, result, worker, release

    def test_slow_post_does_not_delay_saved_answer_and_does_not_repeat_on_retry(self):
        spec, result, worker, release = self.slow_post()
        try:
            self.assertTrue(result["quota_usage"]["after_pending"])
            with self.store.connection() as db:
                row = db.execute("SELECT status,updated_at FROM chat_requests WHERE id=?", (spec["id"],)).fetchone()
                self.assertEqual(row["status"], "complete")
                completed_at = row["updated_at"]
            self.assertEqual(self.chat.send(spec)["answer"], result["answer"])
            self.assertEqual(len(self.provider.calls), 1)
        finally:
            release.set()
            self.assertTrue(worker["done"].wait(3))
        info = self.chat.history(1)["items"][1]["quota_usage"]
        self.assertFalse(info["after_pending"])
        self.assertEqual(info["used_percent"], 21)
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT updated_at FROM chat_requests WHERE id=?", (spec["id"],)).fetchone()[0], completed_at)

    def test_pending_metadata_without_surviving_worker_is_closed_without_reading_account(self):
        spec, result, worker, release = self.slow_post()
        try:
            reads = self.provider.quota_reads
            reopened = ChatService(Store(self.store.path), self.provider)
            info = reopened.history(1)["items"][1]["quota_usage"]
            self.assertFalse(info["after_pending"])
            self.assertEqual(info["display_source"], "before")
            self.assertEqual(info["observed_delta"]["reason_code"], "after_unavailable")
            self.assertEqual(self.provider.quota_reads, reads)
        finally:
            release.set()
            self.assertTrue(worker["done"].wait(3))
        self.assertEqual(reopened.history(1)["items"][1]["quota_usage"]["used_percent"], 20)
        self.assertEqual(len(self.provider.calls), 1)

    def test_pending_metadata_over_sixty_seconds_is_closed_and_late_worker_cannot_overwrite(self):
        spec, result, worker, release = self.slow_post()
        try:
            worker["started"] = time.monotonic() - 61
            info = self.chat.history(1)["items"][1]["quota_usage"]
            self.assertFalse(info["after_pending"])
            self.assertEqual(info["display_source"], "before")
        finally:
            release.set()
            self.assertTrue(worker["done"].wait(3))
        self.assertEqual(self.chat.history(1)["items"][1]["quota_usage"]["used_percent"], 20)


if __name__ == "__main__":
    unittest.main()
