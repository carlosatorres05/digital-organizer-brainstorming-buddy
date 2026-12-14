"""Tope de cuota de un mensaje y subagentes de Claude (0.1.37)."""
import copy
import unittest

from test_claude_client import ACCOUNT, MODEL, FakeStream
from test_provider_registry import AutoFixture
from workbench import capabilities, claude_client, elf
from workbench.chat import ChatService


class Session:
    """The bits of an free mode session the Claude client reads."""
    workdir = "elfo-vacio"
    allowed_tools = claude_client.ELF_TOOLS + ("Agent",)
    budget_percent = 5

    def stop_requested(self):
        return False

    def finished(self, *args):
        pass


def limit(used):
    return {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {"five_hour": {"utilization": used, "resetsAt": 1795300000}}}}


class CapTests(unittest.TestCase):
    def client(self, events):
        self.calls = []
        def factory(**kwargs):
            self.calls.append(kwargs)
            stream = FakeStream(events=events)
            stream.poll = lambda timeout: stream.events.pop(0) if stream.events else None
            return stream
        return claude_client.ClaudeClient("runtime-for-test", transport_factory=factory, auth_reader=lambda: copy.deepcopy(ACCOUNT))

    def events(self, *middle):
        return [{"type": "system", "subtype": "init", "tools": list(Session.allowed_tools), "mcp_servers": [], "model": MODEL}, *middle,
                {"type": "assistant", "message": {"model": MODEL, "content": [{"type": "text", "text": "Llevo la mitad."}]}},
                {"type": "result", "subtype": "success", "is_error": False, "result": "Llevo la mitad.", "usage": {"input_tokens": 1, "output_tokens": 1}}]

    def test_claude_is_stopped_when_the_window_grows_by_the_cap(self):
        client = self.client(self.events(limit(0.40), limit(0.43), limit(0.46)))
        result = client.complete("Arregla las pruebas", [], tools=Session())
        self.assertEqual(result["budget_reached"], 6.0)
        self.assertIn("llegó al tope de 5 % de cuota", result["answer"])
        self.assertIn("Agent", self.calls[-1]["tools"])

    def test_under_the_cap_the_answer_is_normal(self):
        client = self.client(self.events(limit(0.40), limit(0.42)))
        result = client.complete("Arregla las pruebas", [], tools=Session())
        self.assertNotIn("budget_reached", result)

    def test_a_subagent_waits_for_carlos(self):
        action = claude_client.claude_action("Agent", {"description": "Revisar las pruebas", "subagent_type": "general-purpose"})
        self.assertEqual(action.kind, elf.AGENT)
        self.assertEqual(elf.describe(action), "quiere lanzar un subagente")


class ToolsTests(AutoFixture, unittest.TestCase):
    def test_subagents_only_with_a_cap_and_with_the_switch_on(self):
        self.assertNotIn("Agent", capabilities.claude_tools(self.store))
        self.assertIn("Agent", capabilities.claude_tools(self.store, budget=10))
        capabilities.set_switch(self.store, "Claude", "subagents", False)
        self.assertNotIn("Agent", capabilities.claude_tools(self.store, budget=10))
        args = claude_client.cli_arguments("claude.exe", tools=("Read", "Agent"))
        self.assertEqual(args[args.index("--tools") + 1], "Read,Agent")

    def test_the_cap_is_validated_and_only_recorded_when_set(self):
        chat = ChatService(self.store, providers={"ChatGPT": self.gpt})
        request = chat._request(self.spec(budget_percent=10))
        self.assertEqual(request["budget_percent"], 10)
        self.assertNotIn("budget_percent", chat._request(self.spec()))
        for bad in (-1, 31, 2.5, "5"):
            with self.assertRaises(ValueError):
                chat._request(self.spec(budget_percent=bad))


if __name__ == "__main__":
    unittest.main()
