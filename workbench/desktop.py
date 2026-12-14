"""Local desktop lifecycle. No database, model, credential or process termination access."""
from contextlib import contextmanager, ExitStack
import hashlib
from pathlib import Path
import threading
import time


def root_id(root):
    return hashlib.sha256(Path(root).resolve().as_posix().lower().encode("utf-8")).hexdigest()


def waiting_questions(server):
    """Questions an AI is waiting on the owner to answer in free mode. Each one keeps its chat request open."""
    chat = getattr(server, "chat", None) or getattr(server, "workbench_chat", None)
    approvals = getattr(getattr(chat, "elf", None), "approvals", None)
    return approvals.waiting() if approvals is not None else 0


class DesktopLifecycle:
    def __init__(self, server, root, asking=None):
        self.server, self.identity = server, root_id(root)
        self.asking = asking or (lambda: waiting_questions(server))
        self.lock = threading.Lock()
        self.active, self.stopping = 0, False

    @contextmanager
    def operation(self):
        with self.lock:
            accepted = not self.stopping
            if accepted:
                self.active += 1
        try:
            yield accepted
        finally:
            if accepted:
                with self.lock:
                    self.active -= 1

    def background_busy(self):
        jobs = getattr(self.server, "workbench_jobs", None)
        if jobs is None:
            return False
        monthly, posts = getattr(jobs, "monthly", None), getattr(jobs, "posts", None)
        return bool(getattr(jobs, "_running", None) or getattr(monthly, "running", False)
                    or posts and posts.tick_lock.locked())

    def status(self):
        asking = self.asking()
        with self.lock:
            return {"application": "DOBBY", "protocol": 1, "root_id": self.identity,
                    "busy": bool(self.active or self.background_busy()), "asking": asking, "stopping": self.stopping}

    def waiting_only(self, seconds=1.0, pause=0.05, clock=time.monotonic):
        """Whether all that keeps DOBBY open is AI questions waiting for the owner. The window's own quick
        checks come and go, so it is looked at again for up to a second before saying no."""
        deadline = clock() + seconds
        while True:
            with self.lock:
                active = self.active
            if not self.background_busy() and 0 < active <= self.asking():
                return True
            if clock() >= deadline:
                return False
            time.sleep(pause)

    def stop_when_answered(self, answer, seconds=55, pause=0.1, clock=time.monotonic):
        """the owner chose to close DOBBY while an AI waits for him: `answer` replies "Detener" to its
        question, and DOBBY closes once that chat has finished (its summary saved). Nothing is
        terminated: if something else is still running after `seconds`, DOBBY stays open."""
        answer()

        def close():
            deadline = clock() + seconds
            while clock() < deadline:
                if self.begin_stop():
                    self.shutdown_async()
                    return
                time.sleep(pause)
        threading.Thread(target=close, name="dobby-desktop-stop-answered", daemon=True).start()

    def begin_stop(self):
        with self.lock, ExitStack() as held:
            jobs = getattr(self.server, "workbench_jobs", None)
            for lock in (getattr(jobs, "_lock", None), getattr(getattr(jobs, "monthly", None), "lock", None)):
                if lock is not None:
                    held.enter_context(lock)
            if self.active or self.background_busy():
                return False
            self.stopping = True
            if jobs is not None:
                jobs.stop()
            return True

    def shutdown_async(self):
        def drain():
            # A scheduler that crossed the stop boundary may still be finishing.
            # Wait for it; never terminate Python or an in-flight publication.
            while self.background_busy():
                time.sleep(0.1)
            self.server.shutdown()
        threading.Thread(target=drain, name="dobby-desktop-stop", daemon=True).start()
