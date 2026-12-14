"""«Detener» en cualquier respuesta (0.1.53): cada conexión se interrumpe de verdad y la tarea queda cancelada."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

from test_chat import FakeProvider, FakeRpc
from test_claude_client import ACCOUNT, FakeStream, MODEL
from workbench.chat import ChatError, ChatService, failure_kind
from workbench.claude_client import ClaudeClient
from workbench.codex_client import CodexClient
from workbench.core import Store
from workbench.gemini_client import AcpProcess, GeminiClient

AGENT = str(Path(__file__).resolve().parent / "fake_acp_agent.py")


class Flag:
    """A «Detener» that is pressed after `after` checks (0: already pressed)."""
    def __init__(self, after=0):
        self.after, self.checks = after, 0

    def __call__(self):
        self.checks += 1
        return self.checks > self.after


class InterruptibleRpc(FakeRpc):
    def __init__(self):
        super().__init__()
        self.sent, self.serial = [], 0

    def send(self, message):
        self.sent.append(message)


class CodexStopTests(unittest.TestCase):
    def client(self, rpc):
        return CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: rpc)

    def test_stopped_before_the_turn_nothing_is_sent(self):
        rpc = InterruptibleRpc()
        with self.assertRaises(ChatError) as caught:
            self.client(rpc).complete("Hola", [], stop_requested=Flag(0))
        self.assertEqual(failure_kind(caught.exception), "cancelled")
        self.assertNotIn("turn/start", [method for method, _ in rpc.calls])

    def test_stopped_while_answering_interrupts_the_turn(self):
        rpc = InterruptibleRpc()
        flag = Flag(1)
        with self.assertRaises(ChatError) as caught:
            self.client(rpc).complete("Hola", [], stop_requested=flag)
        self.assertIn("detuvo", str(caught.exception))
        self.assertEqual(rpc.sent, [{"id": 1, "method": "turn/interrupt", "params": {"threadId": "test-thread", "turnId": "test-turn"}}])
        self.assertIs(rpc.stop_requested, flag)  # The real transport also watches it while it waits.


class SlowStream(FakeStream):
    def poll(self, seconds):
        return self.events.pop(0) if self.events else None


class ClaudeStopTests(unittest.TestCase):
    def client(self, stream):
        return ClaudeClient("runtime-for-test", transport_factory=lambda **kwargs: stream, auth_reader=lambda: dict(ACCOUNT))

    def test_stopped_while_answering_interrupts_claude(self):
        stream = SlowStream(events=[{"type": "system", "subtype": "init", "tools": [], "mcp_servers": [], "model": MODEL}])
        with self.assertRaises(ChatError) as caught:
            self.client(stream).complete("Prompt", [], stop_requested=Flag(2))
        self.assertEqual(failure_kind(caught.exception), "cancelled")
        self.assertEqual(stream.written[-1]["request"], {"subtype": "interrupt"})

    def test_stopped_before_sending_writes_no_message(self):
        stream = SlowStream()
        with self.assertRaises(ChatError):
            self.client(stream).complete("Prompt", [], stop_requested=Flag(0))
        self.assertEqual([item for item in stream.written if item.get("type") == "user"], [])


class GeminiStopTests(unittest.TestCase):
    def test_stopped_while_thinking_cancels_the_session(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "sent.jsonl"
            with patch.dict(os.environ, {"FAKE_ACP_MODE": "slow", "FAKE_ACP_LOG": str(log)}):
                runtime = Path(folder) / "runtime"
                client = GeminiClient(runtime, transport_factory=lambda: AcpProcess(runtime, command=[sys.executable, AGENT]))
                pressed = time.monotonic() + 1.0
                started = time.monotonic()
                with self.assertRaises(ChatError) as caught:
                    client.complete("Hola", [], stop_requested=lambda: time.monotonic() > pressed)
                self.assertLess(time.monotonic() - started, 10)
            self.assertEqual(failure_kind(caught.exception), "cancelled")
            sent = [line for line in log.read_text(encoding="utf-8").splitlines()]
            self.assertTrue(any('"session/cancel"' in line for line in sent))


class StoppableProvider(FakeProvider):
    can_stop = True

    def __init__(self):
        super().__init__()
        self.before = None

    def complete(self, prompt, history, model, effort, *, image_inputs=None, stop_requested=None):
        if self.before:
            self.before()
        if stop_requested():
            raise ChatError("{{owner}} detuvo esta respuesta. No se ha repetido la consulta.")
        return super().complete(prompt, history, model, effort, image_inputs=image_inputs)


class ChatStopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "stop.sqlite3")
        self.store.seed()
        self.provider = StoppableProvider()
        self.chat = ChatService(self.store, self.provider)

    def spec(self):
        return {"id": str(uuid.uuid4()), "conversation_id": str(uuid.uuid4()), "project_id": 1, "task": "Hola", "mode": "Automático", "provider": "ChatGPT"}

    def test_an_ordinary_answer_can_be_stopped_and_is_cancelled(self):
        spec = self.spec()
        self.provider.before = lambda: self.chat.stop({"request_id": spec["id"]})
        with self.assertRaises(ChatError) as caught:
            self.chat.send(spec)
        self.assertEqual(caught.exception.payload["kind"], "cancelled")
        self.assertNotIn("retry", caught.exception.payload)

    def test_stopped_before_asking_no_query_is_spent(self):
        spec = self.spec()
        self.chat.stop({"request_id": spec["id"]})
        with self.assertRaises(ChatError) as caught:
            self.chat.send(spec)
        self.assertEqual((caught.exception.payload["kind"], self.provider.calls), ("cancelled", []))

    def test_a_connection_without_stop_gets_no_extra_argument(self):
        provider = FakeProvider()  # Its complete() does not accept stop_requested.
        chat = ChatService(self.store, provider)
        self.assertEqual(chat.send(self.spec())["answer"], "Respuesta de prueba")


if __name__ == "__main__":
    unittest.main()
