"""Horarios y cola de posts con reloj, cuenta y LinkedIn ficticios. Sin red ni data real."""
from datetime import datetime, timedelta, timezone
import json
import threading
from types import SimpleNamespace
import unittest

import test_linkedin_media as fixtures
from app import Handler
from test_workbench import MemorySocket
from workbench import linkedin_media
from workbench.post_schedule import PostScheduler


class PostScheduleTests(unittest.TestCase):
    setUp = fixtures.LinkedInMediaTests.setUp
    connect = fixtures.LinkedInMediaTests.connect
    post = fixtures.LinkedInMediaTests.post
    add = fixtures.LinkedInMediaTests.add

    def preview(self, drafts, start="2026-11-10T10:00", interval=3, unit="days"):
        return self.jobs.posts.preview({"items": [{"draft_id": draft["id"], "text": "Reviewed " + str(index),
                "image_ids": [image["id"] for image in self.images(draft)]} for index, draft in enumerate(drafts)],
                "start_local": start, "interval": interval, "unit": unit})

    def images(self, draft):
        with self.store.connection() as db:
            return linkedin_media.photos(db, draft["id"])

    def schedule(self, drafts, **options):
        review = self.preview(drafts, **options)
        return self.jobs.posts.confirm({**review, "confirmed": True})

    def row(self, draft):
        return next(item for item in self.jobs.state()["drafts"] if item["id"] == draft["id"])

    def due(self, draft, seconds=5):
        at = self.row(draft)["schedule"]["scheduled_at"]
        self.moment = datetime.fromisoformat(at) + timedelta(seconds=seconds)

    def test_programming_approves_exact_text_photos_account_and_times_without_sending(self):
        self.connect()
        first, second = self.post(), self.post()
        image = self.add(first)
        writer_calls = len(self.chat.providers["Gemini"].prompts)
        review = self.preview([first, second])
        self.assertEqual([item["at"] for item in review["plan"]["items"]], ["2026-11-10T10:00:00+00:00", "2026-11-13T10:00:00+00:00"])
        self.assertEqual(review["plan"]["items"][0]["image_ids"], [image["id"]])
        self.assertEqual(self.row(first)["content"], first["content"])
        with self.assertRaises(ValueError):
            self.jobs.posts.confirm({**review, "confirmed": False})
        self.assertEqual(self.jobs.posts.confirm({**review, "confirmed": True}), {"scheduled": 2})
        self.assertEqual(self.row(first)["content"], "Reviewed 0")
        self.assertEqual(self.row(first)["publish_state"], "scheduled")
        self.assertEqual(self.web.requests, [])
        self.assertEqual(len(self.chat.providers["Gemini"].prompts), writer_calls)
        self.assertNotIn("TOKEN-PRIVADO", json.dumps(review))
        self.assertNotIn("TOKEN-PRIVADO", json.dumps(self.jobs.state()))
        with self.assertRaises(ValueError):
            self.jobs.posts.confirm({**review, "confirmed": True})

    def test_clock_and_selection_validation(self):
        self.connect()
        draft = self.post()
        for start in ("2026-11-08T10:00", "2030-01-01T10:00", "2026-11-10T10:00+04:00", "not a time", "0001-01-01T00:00"):
            with self.subTest(start=start), self.assertRaises(ValueError):
                self.preview([draft], start=start)
        for interval, unit in ((0, "days"), (True, "days"), (1, "minutes")):
            with self.subTest(interval=interval, unit=unit), self.assertRaises(ValueError):
                self.preview([draft], interval=interval, unit=unit)
        with self.assertRaises(ValueError):
            self.preview([draft, draft])

    def test_london_day_intervals_keep_wall_time_across_dst_and_ambiguous_times_are_rejected(self):
        self.moment = datetime(2027, 3, 26, 10, tzinfo=timezone.utc)
        self.connect()
        first, second = self.post(), self.post()
        review = self.preview([first, second], start="2027-03-27T10:00", interval=1)
        self.assertEqual([item["at"] for item in review["plan"]["items"]], ["2027-03-27T10:00:00+00:00", "2027-03-28T09:00:00+00:00"])
        for start in ("2027-03-28T01:30", "2027-10-31T01:30"):
            with self.subTest(start=start), self.assertRaises(ValueError):
                self.preview([first], start=start)

    def test_tampered_expired_or_photo_changed_review_cannot_create_a_schedule(self):
        self.connect()
        draft = self.post()
        review = self.preview([draft])
        changed = json.loads(json.dumps(review))
        changed["plan"]["items"][0]["text"] = "A different text"
        with self.assertRaises(ValueError):
            self.jobs.posts.confirm({**changed, "confirmed": True})
        self.add(draft)
        with self.assertRaises(ValueError):
            self.jobs.posts.confirm({**review, "confirmed": True})
        review = self.preview([draft])
        self.moment += timedelta(minutes=11)
        with self.assertRaises(ValueError):
            self.jobs.posts.confirm({**review, "confirmed": True})
        self.assertIsNone(self.row(draft)["schedule"])
        self.assertEqual(self.web.requests, [])

    def test_account_change_at_confirmation_rejects_the_entire_batch(self):
        self.connect()
        first, second = self.post(), self.post()
        review = self.preview([first, second])
        with self.store.connection() as db:
            self.jobs._set(db, "linkedin_person", "urn:li:person:other")
        with self.assertRaises(ValueError):
            self.jobs.posts.confirm({**review, "confirmed": True})
        self.assertTrue(all(item["schedule"] is None for item in self.jobs.state()["drafts"]))

    def test_tick_waits_until_the_approved_time_then_publishes_once(self):
        self.connect()
        first, second = self.post(), self.post()
        self.add(first)
        self.schedule([first, second])
        calls = len(self.chat.providers["Gemini"].prompts)
        self.jobs.posts.tick()
        self.assertEqual(self.web.requests, [])
        self.due(first)
        self.jobs.posts.tick()
        self.assertTrue(self.row(first)["published_at"])
        self.assertEqual(self.row(first)["schedule"]["status"], "published")
        self.assertIsNone(self.row(second)["published_at"])
        self.assertEqual(self.web.posted["specificContent"]["com.linkedin.ugc.ShareContent"]["shareCommentary"]["text"], "Reviewed 0")
        sent = len(self.web.requests)
        self.jobs.posts.tick()
        self.assertEqual(len(self.web.requests), sent)
        self.assertEqual(len(self.chat.providers["Gemini"].prompts), calls)

    def test_cancel_stops_the_future_send_and_keeps_the_draft(self):
        self.connect()
        draft = self.post()
        self.schedule([draft])
        schedule = self.row(draft)["schedule"]
        self.jobs.posts.cancel(schedule["id"])
        self.moment = datetime.fromisoformat(schedule["scheduled_at"]) + timedelta(seconds=5)
        self.jobs.posts.tick()
        self.assertIsNone(self.row(draft)["publish_state"])
        self.assertEqual(self.row(draft)["content"], "Reviewed 0")
        self.assertEqual(self.web.requests, [])

    def test_deleting_a_scheduled_draft_cancels_it_and_restore_does_not_rearm_it(self):
        self.connect()
        draft = self.post()
        self.schedule([draft])
        at = self.row(draft)["schedule"]["scheduled_at"]
        self.jobs.set_draft_deleted(draft["id"], True)
        self.jobs.set_draft_deleted(draft["id"], False)
        self.moment = datetime.fromisoformat(at) + timedelta(seconds=5)
        self.jobs.posts.tick()
        self.assertIsNone(self.row(draft)["schedule"])
        self.assertIsNone(self.row(draft)["publish_state"])
        self.assertEqual(self.web.requests, [])

    def test_scheduled_content_cannot_be_sent_manually_or_have_its_photos_changed(self):
        self.connect()
        draft = self.post()
        image = self.add(draft)
        self.schedule([draft])
        with self.assertRaises(ValueError):
            self.jobs.linkedin_publish(draft["id"], "Now", True, [image["id"]])
        with self.assertRaises(ValueError):
            self.add(draft)
        with self.assertRaises(ValueError):
            linkedin_media.remove_photo(self.store, draft["id"], image["id"])
        self.assertEqual(self.web.requests, [])

    def test_changed_account_expired_permission_or_changed_content_prevents_dispatch(self):
        for problem in ("account", "expired", "text", "photos"):
            # Fresh fixture per case to keep each schedule independent.
            with self.subTest(problem=problem):
                self.connect()
                draft = self.post()
                image = self.add(draft)
                self.schedule([draft])
                self.due(draft)
                with self.store.connection() as db:
                    if problem == "account":
                        self.jobs._set(db, "linkedin_person", "urn:li:person:other")
                    elif problem == "expired":
                        self.jobs._set(db, "linkedin_expires", "2026-11-01T00:00:00Z")
                    elif problem == "text":
                        db.execute("UPDATE job_drafts SET content='Changed' WHERE id=?", (draft["id"],))
                    else:
                        db.execute("DELETE FROM job_draft_images WHERE id=?", (image["id"],))
                self.jobs.posts.tick()
                self.assertEqual(self.row(draft)["schedule"]["status"], "needs_review")
                self.assertEqual(self.web.requests, [])
                self.jobs.posts.tick()
                self.assertEqual(self.web.requests, [])
                self.moment = datetime(2026, 11, 9, 9, 30, tzinfo=timezone.utc)

    def test_uncertain_post_failure_never_retries_automatically(self):
        self.connect()
        draft = self.post()
        self.schedule([draft])
        self.due(draft)
        calls = []
        def cut(*args, **kwargs):
            calls.append(args)
            raise TimeoutError()
        self.jobs.fetch = cut
        self.jobs.posts.tick()
        self.assertEqual(self.row(draft)["publish_state"], "uncertain")
        self.assertEqual(self.row(draft)["schedule"]["status"], "needs_review")
        self.jobs.posts.tick()
        self.assertEqual(len(calls), 1)

    def test_missed_time_is_held_on_reopening_and_can_be_reprogrammed(self):
        self.connect()
        draft = self.post()
        self.schedule([draft])
        self.due(draft)
        self.jobs.posts.recover()
        self.jobs.posts.tick()
        self.assertEqual(self.row(draft)["schedule"]["status"], "missed")
        self.assertIsNone(self.row(draft)["publish_state"])
        self.assertEqual(self.web.requests, [])
        self.schedule([draft], start="2026-11-11T10:00")
        self.assertEqual(self.row(draft)["schedule"]["status"], "scheduled")

    def test_running_scheduler_also_holds_a_time_missed_by_more_than_a_minute(self):
        self.connect()
        draft = self.post()
        self.schedule([draft])
        self.due(draft, seconds=61)
        self.jobs.posts.tick()
        self.assertEqual(self.row(draft)["schedule"]["status"], "needs_review")
        self.assertIsNone(self.row(draft)["publish_state"])
        self.assertEqual(self.web.requests, [])

    def test_recovery_after_a_confirmed_or_interrupted_send_never_republishes(self):
        self.connect()
        draft = self.post()
        self.schedule([draft])
        self.due(draft)
        self.jobs.posts.tick()
        before = len(self.web.requests)
        with self.store.connection() as db:
            db.execute("UPDATE job_post_schedules SET status='publishing' WHERE draft_id=?", (draft["id"],))
        self.jobs.posts.recover()
        self.jobs.posts.tick()
        self.assertEqual(self.row(draft)["schedule"]["status"], "published")
        self.assertEqual(len(self.web.requests), before)
        self.moment = datetime(2026, 11, 9, 9, 30, tzinfo=timezone.utc)
        second = self.post()
        self.schedule([second])
        with self.store.connection() as db:
            db.execute("UPDATE job_post_schedules SET status='publishing' WHERE draft_id=?", (second["id"],))
        self.jobs.posts.recover()
        self.assertEqual(self.row(second)["publish_state"], "uncertain")
        self.assertEqual(self.row(second)["schedule"]["status"], "needs_review")

    def test_two_workers_and_cancellation_during_dispatch_cannot_duplicate_a_post(self):
        self.connect()
        draft = self.post()
        self.schedule([draft])
        self.due(draft)
        started, release = threading.Event(), threading.Event()
        web = self.web
        def delayed(url, **kwargs):
            if url.endswith("/ugcPosts"):
                started.set()
                release.wait(3)
            return web(url, **kwargs)
        self.jobs.fetch = delayed
        worker = threading.Thread(target=self.jobs.posts.tick)
        worker.start()
        try:
            self.assertTrue(started.wait(3))
            another = PostScheduler(self.jobs, self.jobs.posts.local_time)
            another.tick()
            with self.assertRaises(ValueError):
                self.jobs.posts.cancel(self.row(draft)["schedule"]["id"])
        finally:
            release.set()
            worker.join(4)
        self.assertFalse(worker.is_alive())
        self.assertEqual(sum(url.endswith("/ugcPosts") for _, url, _, _ in self.web.requests), 1)
        self.assertEqual(self.row(draft)["schedule"]["status"], "published")

    def test_a_batch_that_changed_after_review_is_not_partly_scheduled(self):
        self.connect()
        first, second = self.post(), self.post()
        review = self.preview([first, second])
        self.jobs.set_draft_deleted(second["id"], True)
        with self.assertRaises(ValueError):
            self.jobs.posts.confirm({**review, "confirmed": True})
        self.assertIsNone(self.row(first)["schedule"])
        self.assertIsNone(self.row(first)["publish_state"])
        self.assertEqual(self.web.requests, [])

    def test_photo_upload_failure_is_visible_and_never_sends_a_partial_post(self):
        self.connect()
        draft = self.post()
        self.add(draft)
        self.schedule([draft])
        self.due(draft)
        self.web.upload_status = 500
        self.jobs.posts.tick()
        self.assertIsNone(self.web.posted)
        self.assertEqual(self.row(draft)["schedule"]["status"], "needs_review")
        count = len(self.web.requests)
        self.jobs.posts.tick()
        self.assertEqual(len(self.web.requests), count)

    def test_scheduled_drafts_remain_visible_beyond_the_recent_forty(self):
        self.connect()
        draft = self.post()
        self.schedule([draft])
        with self.store.connection() as db:
            for index in range(41):
                db.execute("INSERT INTO job_drafts(id,kind,title,content,created_at) VALUES(?,?,?,?,?)",
                           ("recent-" + str(index), "linkedin_post", "Recent", "Text", f"2026-11-09T10:{index:02d}:00Z"))
        self.assertEqual(self.row(draft)["publish_state"], "scheduled")
        self.assertEqual(len(self.jobs.state()["drafts"]), 41)

    def test_a_future_permission_expiry_is_warned_before_confirmation(self):
        self.connect()
        draft = self.post()
        review = self.preview([draft], start="2027-02-10T10:00")
        self.assertTrue(review["plan"]["warnings"])
        self.assertIn("misma cuenta", review["plan"]["warnings"][0])
        self.jobs.posts.confirm({**review, "confirmed": True})
        self.assertEqual(self.web.requests, [])

    def test_manually_publishing_a_missed_post_clears_its_old_schedule_warning(self):
        self.connect()
        draft = self.post()
        self.schedule([draft])
        self.due(draft)
        self.jobs.posts.recover()
        self.jobs.linkedin_publish(draft["id"], "Reviewed 0", True)
        schedule = self.row(draft)["schedule"]
        self.assertEqual(schedule["status"], "published")
        self.assertIsNone(schedule["error"])

    def test_http_preview_confirm_and_cancel_are_explicit_local_actions(self):
        self.connect()
        draft = self.post()
        server = SimpleNamespace(server_address=("127.0.0.1", 8765), workbench_jobs=self.jobs)
        def post(path, payload):
            body = json.dumps(payload).encode()
            raw = (f"POST {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\nContent-Type: application/json\r\n"
                   f"X-Workbench-Token: fixture-csrf\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body
            sock = MemorySocket(raw)
            Handler(sock, ("127.0.0.1", 1), server, store=self.store, csrf="fixture-csrf", chat=self.chat)
            head, answer = bytes(sock.output).split(b"\r\n\r\n", 1)
            self.assertIn(b"200 OK", head, answer)
            return json.loads(answer)
        review = post("/api/linkedin/schedule/preview", {"items": [{"draft_id": draft["id"], "text": "Approved", "image_ids": []}], "start_local": "2026-11-10T10:00"})
        post("/api/linkedin/schedule", {**review, "confirmed": True})
        post("/api/linkedin/schedule/cancel", {"id": self.row(draft)["schedule"]["id"]})
        self.assertEqual(self.web.requests, [])


if __name__ == "__main__":
    unittest.main()
