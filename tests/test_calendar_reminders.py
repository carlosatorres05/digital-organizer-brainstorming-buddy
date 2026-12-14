"""Calendar files use fake projects; no account or mobile service is contacted."""
from datetime import datetime, timedelta, timezone
import unittest
import test_linkedin_media as fixtures
from workbench.calendar_reminders import calendar, fold
from workbench.jobs import london


class CalendarTests(unittest.TestCase):
    def test_utc_reminder_is_small_and_does_not_contain_post_or_account_details(self):
        now=datetime(2026,11,9,tzinfo=timezone.utc)
        schedule={"id":"schedule1","draft_id":"d1","status":"scheduled","scheduled_at":(now+timedelta(days=1)).isoformat(),
                  "text":"PRIVATE-DRAFT-CONTENT","owner":"PRIVATE-ACCOUNT","image_ids":"PRIVATE-PHOTO"}
        result=calendar(schedule,"Prototipo",now)
        self.assertIn("DTSTART:20261110T000000Z",result["calendar"])
        self.assertIn("TRIGGER:-PT15M",result["calendar"])
        self.assertNotIn("PRIVATE-",result["calendar"])
        self.assertNotIn("127.0.0.1",result["calendar"])
        self.assertTrue(result["calendar"].endswith("\r\n"))

    def test_escaping_and_utf8_folding_do_not_allow_injected_calendar_properties(self):
        now=datetime(2026,11,9,tzinfo=timezone.utc)
        row={"draft_id":"d1","status":"scheduled","scheduled_at":(now+timedelta(days=1)).isoformat()}
        result=calendar(row,"Robótica, integración;\nBEGIN:VEVENT",now)["calendar"]
        self.assertEqual(result.count("\r\nBEGIN:VEVENT\r\n"),1)
        self.assertIn("\\, integración\\;\\nBEGIN",result)
        for line in fold("SUMMARY:"+"á"*200).split("\r\n"):
            self.assertLessEqual(len(line.encode("utf-8")),75)

    def test_only_future_confirmed_schedules_can_be_exported(self):
        now=datetime(2026,11,9,tzinfo=timezone.utc)
        for state,delta in (("missed",1),("cancelled",1),("scheduled",-1),("needs_review",1)):
            with self.subTest(state=state,delta=delta),self.assertRaises(ValueError):
                calendar({"draft_id":"d1","status":state,"scheduled_at":(now+timedelta(days=delta)).isoformat()},"Test",now)


class CalendarStoreTests(unittest.TestCase):
    setUp=fixtures.LinkedInMediaTests.setUp
    connect=fixtures.LinkedInMediaTests.connect
    post=fixtures.LinkedInMediaTests.post

    def test_export_is_local_and_a_deleted_or_cancelled_schedule_is_not_exported(self):
        self.connect()
        draft=self.post()
        preview=self.jobs.posts.preview({"items":[{"draft_id":draft["id"],"text":draft["content"],"image_ids":[]}],
                                         "start_local":london(self.moment+timedelta(days=1)).isoformat(timespec="minutes")})
        self.jobs.posts.confirm({**preview,"confirmed":True})
        identity=self.jobs.state()["drafts"][0]["schedule"]["id"]
        self.assertIn("BEGIN:VCALENDAR",self.jobs.posts.calendar(identity)["calendar"])
        self.assertEqual(self.web.requests,[])
        self.jobs.posts.cancel(identity)
        with self.assertRaises(ValueError):self.jobs.posts.calendar(identity)


class AccountBindingTests(unittest.TestCase):
    setUp=fixtures.LinkedInMediaTests.setUp
    connect=fixtures.LinkedInMediaTests.connect
    post=fixtures.LinkedInMediaTests.post

    def test_a_different_linkedin_account_after_review_is_rejected_before_any_upload(self):
        self.connect();draft=self.post()
        revision=self.jobs.state()["linkedin"]["account_revision"]
        with self.store.connection() as db:self.jobs._set(db,"linkedin_person","urn:li:person:other")
        with self.assertRaisesRegex(ValueError,"Cambió la cuenta"):
            self.jobs.linkedin_publish(draft["id"],draft["content"],True,[],account_revision=revision)
        self.assertEqual(self.web.requests,[])

    def test_current_account_revision_allows_only_the_reviewed_profile(self):
        self.connect();draft=self.post()
        revision=self.jobs.state()["linkedin"]["account_revision"]
        self.jobs.linkedin_publish(draft["id"],draft["content"],True,[],account_revision=revision)
        self.assertTrue(self.web.requests)


if __name__=="__main__":
    unittest.main()
