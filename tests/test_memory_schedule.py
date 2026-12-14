"""Calendar scheduling and lifecycle boundaries, without real clocks, accounts or models."""
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest

from workbench.core import Store
from workbench.memory_review import MemoryReview, monthly_slot
from workbench.jobs import JobSearch
from workbench.desktop import DesktopLifecycle


class MemoryScheduleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='memory-schedule-',dir=Path(__file__).parent);self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'test.sqlite3');self.store.seed()
        self.stamp=datetime(2026,11,12,tzinfo=timezone.utc)
        self.review=MemoryReview(self.store,lambda:self.stamp)
        with self.store.connection() as db:
            db.execute('CREATE TABLE chat_messages(id TEXT,conversation_id TEXT,project_id INTEGER,role TEXT,content TEXT,created_at TEXT,model TEXT)')

    def message(self,body='Prefiero ejemplos.',project=1):
        with self.store.connection() as db:
            number=db.execute('SELECT COUNT(*) FROM chat_messages').fetchone()[0]
            db.execute('INSERT INTO chat_messages VALUES(?,?,?,?,?,?,?)',(str(number),'chat',project,'user',body,self.stamp.isoformat(),'ficticio'))

    def test_month_end_calendar_handles_summer_leap_year_and_year_boundary(self):
        self.assertEqual(monthly_slot(datetime(2026,6,30,17,tzinfo=timezone.utc)).isoformat(),'2026-06-30T17:00:00+00:00')
        self.assertEqual(monthly_slot(datetime(2026,6,30,16,59,tzinfo=timezone.utc)).date().isoformat(),'2026-05-31')
        self.assertEqual(monthly_slot(datetime(2028,2,1,tzinfo=timezone.utc),upcoming=True).date().isoformat(),'2028-02-29')
        self.assertEqual(monthly_slot(datetime(2027,1,1,tzinfo=timezone.utc)).date().isoformat(),'2026-12-31')

    def test_activation_is_not_retroactive_and_runs_at_eighteen(self):
        self.message();before=self.review.review({'project_id':1})
        self.assertEqual(before['scanned'],0);self.assertIsNone(before['due_at']);self.assertIn('2026-11-30T18',before['next_run'])
        self.stamp=datetime(2026,11,30,17,59,tzinfo=timezone.utc);self.assertEqual(self.review.review({'project_id':1})['scanned'],0)
        self.stamp=datetime(2026,11,30,18,tzinfo=timezone.utc)
        result=self.review.review({'project_id':1});self.assertEqual(result['scanned'],1);self.assertEqual(result['model_calls'],0)
        self.message('Estudio Python.');self.assertEqual(self.review.review({'project_id':1})['scanned'],0)

    def test_manual_review_does_not_postpone_scheduled_slot(self):
        self.message();self.stamp=datetime(2026,11,29,tzinfo=timezone.utc)
        self.assertEqual(self.review.review({'project_id':1,'force':True})['scanned'],1)
        self.message('Estudio IA.');self.stamp=datetime(2026,11,30,18,tzinfo=timezone.utc)
        result=self.review.review({'project_id':1});self.assertEqual(result['scanned'],1);self.assertIn('2026-12-31T18',result['next_run'])

    def test_reopening_recovers_latest_due_slot_once_and_respects_manual_only(self):
        self.message();self.review.settings({'project_id':2,'frequency':'off'});self.message('Estudio IA.',project=2)
        self.stamp=datetime(2027,1,2,tzinfo=timezone.utc)
        reopened=MemoryReview(self.store,lambda:self.stamp);result=reopened.tick()
        self.assertEqual(result[0]['scanned'],1);self.assertEqual(result[1]['scanned'],0)
        with self.store.connection() as db:self.assertIn('2026-12-31',db.execute('SELECT scheduled_slot FROM memory_review_settings WHERE project_id=1').fetchone()[0])
        self.assertEqual(reopened.tick()[0]['scanned'],0)

    def test_full_inbox_pauses_without_moving_cursor_and_resumes_after_dismissal(self):
        for n in range(21):self.message('Prefiero ejemplos '+str(n))
        self.stamp=datetime(2026,11,30,18,tzinfo=timezone.utc)
        first=self.review.review({'project_id':1});self.assertEqual(first['scanned'],20);self.assertTrue(first['paused'])
        second=self.review.review({'project_id':1});self.assertEqual(second['scanned'],0);self.assertEqual(first['last_run'],second['last_run'])
        self.review.dismiss({'project_id':1,'id':first['items'][0]['id']})
        third=self.review.review({'project_id':1});self.assertEqual(third['scanned'],1);self.assertFalse(third['more']);self.assertIsNone(third['due_at'])

    def test_scheduler_uses_existing_lifecycle_lock_and_never_runs_after_stop(self):
        entered=threading.Event();release=threading.Event();calls=[]
        def tick():entered.set();release.wait(3);calls.append('local')
        jobs=SimpleNamespace(_lock=threading.Lock(),_stop=threading.Event(),_running=None,monthly=None,posts=None,memory_review=SimpleNamespace(tick=tick))
        jobs.stop=lambda:jobs._stop.set()
        lifecycle=DesktopLifecycle(SimpleNamespace(workbench_jobs=jobs),Path(self.tmp.name))
        worker=threading.Thread(target=lambda:JobSearch.tick_memory(jobs));worker.start();self.assertTrue(entered.wait(2))
        stopped=[];stopper=threading.Thread(target=lambda:stopped.append(lifecycle.begin_stop()));stopper.start()
        self.assertFalse(jobs._stop.is_set());release.set();worker.join(3);stopper.join(3)
        self.assertFalse(worker.is_alive());self.assertFalse(stopper.is_alive());self.assertEqual(stopped,[True]);self.assertEqual(calls,['local'])
        JobSearch.tick_memory(jobs);self.assertEqual(calls,['local'])

    def test_new_project_is_registered_before_the_scheduler_checks_the_boundary(self):
        self.stamp=datetime(2026,11,30,17,59,tzinfo=timezone.utc)
        project=self.store.create_project('Proyecto nuevo','Prueba del horario')
        self.review.register_project(project);self.message('Prefiero ejemplos.',project=project)
        self.stamp=datetime(2026,11,30,18,5,tzinfo=timezone.utc)
        self.assertEqual(self.review.review({'project_id':project})['scanned'],1)


if __name__=='__main__':unittest.main()
