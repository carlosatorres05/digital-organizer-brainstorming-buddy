"""Desktop operations use only in-memory services, fake processes and temporary tests."""
from contextlib import contextmanager
from pathlib import Path
import json
import shutil
import subprocess
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import patch

import app
from test_workbench import MemorySocket
from workbench.desktop import DesktopLifecycle, root_id


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.stopped = threading.Event()
        self.jobs = SimpleNamespace(_running=None, _lock=threading.Lock(), _stop=self.stopped,
                                    monthly=SimpleNamespace(running=False,lock=threading.Lock()),
                                    posts=SimpleNamespace(tick_lock=threading.Lock()), stop=self.stopped.set)
        self.shutdown = threading.Event()
        self.server = SimpleNamespace(server_address=("127.0.0.1",8765),workbench_jobs=self.jobs,shutdown=self.shutdown.set)
        self.desktop = DesktopLifecycle(self.server, Path(__file__).parent)
        self.server.workbench_desktop = self.desktop

    def test_status_exposes_no_paths_or_database_content(self):
        state = self.desktop.status()
        self.assertEqual(state["application"], "DOBBY")
        self.assertEqual(state["root_id"], root_id(Path(__file__).parent))
        self.assertNotIn(str(Path(__file__).parent),json.dumps(state))
        self.assertFalse(state["busy"])
        self.assertEqual(state["asking"],0)
        # The questions come from free mode's approvals, when the chat exists.
        self.server.chat=SimpleNamespace(elf=SimpleNamespace(approvals=SimpleNamespace(waiting=lambda:2)))
        self.assertEqual(self.desktop.status()["asking"],2)

    def test_only_questions_waiting_for_carlos_can_be_answered_on_close(self):
        asking=[1]
        desktop=DesktopLifecycle(self.server,Path(__file__).parent,asking=lambda:asking[0])
        self.assertFalse(desktop.waiting_only(seconds=0))  # Nothing open: an ordinary close.
        with desktop.operation():
            self.assertTrue(desktop.waiting_only(seconds=0))
            asking[0]=0
            self.assertFalse(desktop.waiting_only(seconds=0))
            asking[0]=1
            with desktop.operation():  # Another chat works besides the one asking.
                self.assertFalse(desktop.waiting_only(seconds=0))
            self.jobs.monthly.running=True
            self.assertFalse(desktop.waiting_only(seconds=0))
            self.jobs.monthly.running=False

    def test_answered_question_closes_dobby_once_its_chat_ends(self):
        entered,release,answered=threading.Event(),threading.Event(),[]
        def chat():
            with self.desktop.operation():
                entered.set();release.wait(2)
        thread=threading.Thread(target=chat);thread.start()
        self.assertTrue(entered.wait(1))
        self.desktop.stop_when_answered(lambda:(answered.append(True),release.set()),pause=.01)
        self.assertTrue(self.shutdown.wait(2))
        thread.join(2)
        self.assertEqual(answered,[True])
        self.assertTrue(self.stopped.is_set())

    def test_close_after_answering_never_forces_what_still_runs(self):
        with self.desktop.operation():
            self.desktop.stop_when_answered(lambda:None,seconds=.1,pause=.01)
            self.assertFalse(self.shutdown.wait(.3))
        self.assertFalse(self.desktop.status()["stopping"])
        self.assertFalse(self.stopped.is_set())

    def test_active_request_rejects_close_and_does_not_stop_schedulers(self):
        with self.desktop.operation() as accepted:
            self.assertTrue(accepted)
            self.assertFalse(self.desktop.begin_stop())
        self.assertFalse(self.stopped.is_set())
        self.assertFalse(self.desktop.status()["stopping"])

    def test_search_monthly_and_publisher_each_block_close(self):
        for job in ("search","monthly","post"):
            with self.subTest(job=job):
                self.jobs._running = "run" if job=="search" else None
                self.jobs.monthly.running = job=="monthly"
                if job=="post": self.jobs.posts.tick_lock.acquire()
                self.assertFalse(self.desktop.begin_stop())
                self.assertFalse(self.stopped.is_set())
                if job=="post": self.jobs.posts.tick_lock.release()

    def test_shutdown_stops_schedulers_and_rejects_new_requests(self):
        self.assertTrue(self.desktop.begin_stop())
        self.assertTrue(self.stopped.is_set())
        with self.desktop.operation() as accepted:
            self.assertFalse(accepted)
        self.desktop.shutdown_async()
        self.assertTrue(self.shutdown.wait(2))

    def test_scheduler_crossing_the_stop_boundary_is_drained(self):
        self.assertTrue(self.desktop.begin_stop())
        self.jobs.monthly.running = True
        self.desktop.shutdown_async()
        self.assertFalse(self.shutdown.wait(.15))
        self.jobs.monthly.running = False
        self.assertTrue(self.shutdown.wait(2))

    def test_start_crossing_stop_is_rechecked_under_its_own_lock(self):
        finished=threading.Event()
        accepted=[]
        self.jobs._lock.acquire()
        def stop():
            accepted.append(self.desktop.begin_stop());finished.set()
        thread=threading.Thread(target=stop)
        thread.start()
        self.assertFalse(finished.wait(.1))
        self.jobs._running='started-before-stop'
        self.jobs._lock.release()
        thread.join(2)
        self.assertEqual(accepted,[False])
        self.assertFalse(self.stopped.is_set())

    def test_search_and_monthly_cannot_start_after_stop(self):
        from workbench.jobs import JobSearch
        from workbench.monthly_review import MonthlyReview
        self.jobs._run_safely=lambda *args:None
        monthly=SimpleNamespace(jobs=self.jobs,lock=threading.Lock(),running=False)
        self.stopped.set()
        with patch('threading.Thread',side_effect=AssertionError('No new workers')):
            self.assertFalse(JobSearch.start(self.jobs)['started'])
            self.assertFalse(MonthlyReview.start(monthly,'2026-11')['started'])

    def request(self,path,*,method="GET",headers=None,body=None):
        values={"Host":"127.0.0.1:8765",**(headers or {})}
        body = body or ("{}" if method=="POST" else "")
        if body:
            values.update({"Content-Type":"application/json","Content-Length":str(len(body))})
        raw=method+" "+path+" HTTP/1.0\r\n"+"\r\n".join(key+": "+value for key,value in values.items())+"\r\n\r\n"+body
        sock=MemorySocket(raw.encode())
        app.Handler(sock,("127.0.0.1",1234),self.server,store=object(),csrf="fixture-csrf")
        head,body=bytes(sock.output).split(b"\r\n\r\n",1)
        return int(head.split()[1]),json.loads(body)

    def test_http_status_needs_no_store_or_ai(self):
        with patch.object(app.Handler,"chat_service",side_effect=AssertionError("No AI")):
            code,result=self.request("/api/desktop/status")
        self.assertEqual(code,200)
        self.assertEqual(result["protocol"],1)
        self.assertEqual(self.request("/api/desktop/status",headers={"Host":"foreign.invalid"})[0],403)

    def test_stop_requires_csrf_local_origin_and_an_idle_service(self):
        for headers in ({},{"X-Workbench-Token":"fixture-csrf","Origin":"https://foreign.invalid"}):
            self.assertEqual(self.request("/api/desktop/stop",method="POST",headers=headers)[0],403)
        allowed={"X-Workbench-Token":"fixture-csrf","Origin":"http://127.0.0.1:8765"}
        with self.desktop.operation():
            self.assertEqual(self.request("/api/desktop/stop",method="POST",headers=allowed)[0],409)
        with patch.object(self.desktop,"shutdown_async") as close:
            self.assertEqual(self.request("/api/desktop/stop",method="POST",headers=allowed)[0],200)
            close.assert_called_once()
        self.assertEqual(self.request("/api/state")[0],503)

    def test_close_over_a_waiting_question_needs_carlos_yes_from_the_launcher(self):
        allowed={"X-Workbench-Token":"fixture-csrf","Origin":"http://127.0.0.1:8765"}
        approvals=SimpleNamespace(waiting=lambda:1,stop_waiting=lambda:1)
        self.server.workbench_chat=SimpleNamespace(elf=SimpleNamespace(approvals=approvals))
        with self.desktop.operation():  # The chat request that waits for his answer.
            with patch.object(self.desktop,"stop_when_answered") as close:
                self.assertEqual(self.request("/api/desktop/stop",method="POST",headers=allowed)[0],409)
                close.assert_not_called()
                code,result=self.request("/api/desktop/stop",method="POST",headers=allowed,body='{"answer_waiting":true}')
                self.assertEqual((code,result),(200,{"stopping":True,"answered":True}))
                close.assert_called_once_with(approvals.stop_waiting)
                with patch.object(self.desktop,"waiting_only",return_value=False):
                    self.assertEqual(self.request("/api/desktop/stop",method="POST",headers=allowed,body='{"answer_waiting":true}')[0],409)
                self.assertEqual(close.call_count,1)

    @unittest.skipUnless(shutil.which("powershell.exe"),"Windows PowerShell required")
    def test_windows_launcher_with_mock_processes_http_and_shortcut(self):
        script=Path(__file__).with_name("test_desktop_launcher.ps1")
        result=subprocess.run([shutil.which("powershell.exe"),"-NoProfile","-ExecutionPolicy","Bypass","-File",str(script),
                               "-ExpectedRootId",root_id(Path(__file__).resolve().parents[1])],
                              capture_output=True,text=True,timeout=40)
        self.assertEqual(result.returncode,0,result.stdout+"\n"+result.stderr)
        self.assertIn("PASS",result.stdout)


if __name__=="__main__":
    unittest.main()
