"""Lo que hacen ahora las IA de DOBBY, para Dobby en la esquina (0.1.53).

Como las mascotas de ChatGPT, cada tarea está en uno de cuatro estados:
  running      una IA está trabajando (o DOBBY está eligiendo a quién enviarlo)
  needs_input  espera a the owner (una pregunta de free mode, o confirmar la cuota)
  blocked      falló
  ready        terminó bien y the owner todavía no la ha visto
Cuando hay varias, se muestran por ese orden de importancia: te necesita, falló, lista y trabajando.
Solo vive en memoria: no se guarda en data/ ni se envía a ninguna IA. Una tarea cancelada desaparece.

0.1.54: la esquina espera aquí los cambios (`wait`) en vez de preguntar cada segundo, así Dobby reacciona
al instante, igual que el de la ventana grande. Y el paso de elegir IA (plan) ya cuenta como trabajo.
"""
from __future__ import annotations

import threading
import time

RUNNING, NEEDS_INPUT, BLOCKED, READY = "running", "needs_input", "blocked", "ready"
ORDER = {NEEDS_INPUT: 0, BLOCKED: 1, READY: 2, RUNNING: 3}
KEEP_SECONDS = 1800  # A finished task stays in the list half an hour, or until the owner opens it.
MAX_ENDED = 12
PLAN_SECONDS = 180  # Chosen but never sent (the owner said no to the quota question): it leaves the list.


class Activity:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._changed = threading.Condition()
        self._lock = self._changed  # One lock for the list and for waking whoever waits for a change.
        self._tasks = {}
        self._serial = 0  # Grows with every change, so Dobby notices a task that ended between two readings.
        self._last = None  # How the latest task ended, even if the owner already saw it: Dobby celebrates once.
        self._pokes = 0  # Wakes the corner without a change in the list (DOBBY asked it to leave).
        self._closed = False

    def _bump(self):
        self._serial += 1
        self._changed.notify_all()

    def start(self, task_id, label, *, provider=None, source="chat", project_id=None, conversation_id=None,
              planning=False, status=None):
        """False if that task is already running (the same send arriving twice): the first one keeps it.
        A task that was only being planned is handed over to the send that follows it."""
        with self._lock:
            task = self._tasks.get(task_id)
            if task and task["state"] in (RUNNING, NEEDS_INPUT):
                if not task.get("planning") or planning:
                    return False
                task.update(state=RUNNING, planning=False, status=None, question=None,
                            provider=provider or task["provider"])
                self._bump()
                return True
            self._tasks[task_id] = {"id": task_id, "label": " ".join(str(label or "").split())[:120], "provider": provider,
                                    "source": source, "project_id": project_id, "conversation_id": conversation_id,
                                    "state": RUNNING, "started": self._clock(), "ended": None, "message": None,
                                    "planning": bool(planning), "status": status, "question": None}
            self._bump()
            return True

    def ask(self, task_id, question):
        """The task waits for the owner in the big window (for example, to confirm the quota)."""
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None or task["ended"] is not None:
                return
            task.update(state=NEEDS_INPUT, question=" ".join(str(question or "").split())[:200] or None)
            self._bump()

    def finish(self, task_id, outcome, *, provider=None, message=None):
        """outcome: "ok" (lista), "error" (falló) or "cancelled" (se quita)."""
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            self._last = {"id": task_id, "outcome": outcome, "serial": self._serial + 1}
            if outcome == "cancelled":
                del self._tasks[task_id]
            else:
                task.update(state=READY if outcome == "ok" else BLOCKED, ended=self._clock(), planning=False,
                            provider=provider or task["provider"], message=" ".join(str(message or "").split())[:300] or None)
                self._prune()
            self._bump()

    def seen(self, task_ids=None, conversation_id=None):
        """the owner saw them (some ids, one conversation or everything): finished tasks leave the list; running ones stay."""
        with self._lock:
            for task_id, task in list(self._tasks.items()):
                chosen = (task_ids is None or task_id in task_ids) and (conversation_id is None or task["conversation_id"] == conversation_id)
                if chosen and task["ended"] is not None:
                    del self._tasks[task_id]
                    self._bump()

    def poke(self):
        """Wake the corner now, for example because the owner asked Dobby to come back to the chat."""
        with self._lock:
            self._pokes += 1
            self._changed.notify_all()

    def close(self):
        """DOBBY is closing: nobody waits any longer."""
        with self._lock:
            self._closed = True
            self._changed.notify_all()

    def wait(self, serial, timeout):
        """Hold until the list changes from `serial` (or a poke, or `timeout` seconds). Returns the current serial."""
        with self._lock:
            pokes = self._pokes
            self._changed.wait_for(lambda: self._serial != serial or self._pokes != pokes or self._closed, max(0.0, float(timeout)))
            return self._serial

    def _prune(self):
        now = self._clock()
        for task in list(self._tasks.values()):
            if task.get("planning") and now - task["started"] > PLAN_SECONDS:
                del self._tasks[task["id"]]
        ended = sorted((task for task in self._tasks.values() if task["ended"] is not None), key=lambda task: task["ended"])
        for position, task in enumerate(ended):
            if now - task["ended"] > KEEP_SECONDS or position < len(ended) - MAX_ENDED:
                del self._tasks[task["id"]]

    def view(self, details=None):
        """The list for the corner. `details(task_id)` may add what a running task is doing or waiting for."""
        with self._lock:
            self._prune()
            now, serial, last = self._clock(), self._serial, dict(self._last) if self._last else None
            tasks = [dict(task) for task in self._tasks.values()]
        rows = []
        for task in tasks:
            extra = details(task["id"]) if details and task["state"] == RUNNING else None
            if extra:
                task.update({key: value for key, value in extra.items() if key in ("state", "status", "question", "permission")})
            if not task.get("question"):
                task.pop("question", None)
            if not task.get("status"):
                task.pop("status", None)
            task["seconds"] = round((task["ended"] or now) - task["started"])
            latest = task["ended"] or task["started"]
            for key in ("started", "ended", "planning"):
                task.pop(key, None)
            rows.append((ORDER.get(task["state"], 9), -latest, task))
        # Most important first; within the same state, the newest first.
        rows = [task for _, _, task in sorted(rows, key=lambda row: row[:2])]
        counts = {state: sum(1 for task in rows if task["state"] == state) for state in ORDER}
        return {"serial": serial, "last": last, "tasks": rows, "counts": counts,
                "working": counts[RUNNING] + counts[NEEDS_INPUT] > 0, "top": rows[0]["state"] if rows else None}
