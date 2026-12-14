"""Claude busca en internet en el chat normal (0.1.36): solo WebSearch y WebFetch, permitidas de antemano."""
import unittest

import copy

from test_claude_client import ACCOUNT, MODEL, FakeStream
from workbench import capabilities, claude_client
from workbench.chat import ChatError
from workbench.claude_client import WEB_INSTRUCTIONS, WEB_TOOLS, cli_arguments


def web_events(extra_block=None):
    blocks = [{"type": "server_tool_use", "id": "s1", "name": "WebSearch", "input": {"query": "Meta Muse agente"}},
              {"type": "web_search_tool_result", "tool_use_id": "s1", "content": []},
              {"type": "text", "text": "Muse es el agente de Meta. Fuente: ejemplo."}]
    if extra_block:
        blocks.insert(0, extra_block)
    return [{"type": "system", "subtype": "init", "tools": list(WEB_TOOLS), "mcp_servers": [], "model": MODEL},
            {"type": "assistant", "message": {"model": MODEL, "content": blocks}},
            {"type": "result", "subtype": "success", "is_error": False, "result": "Muse es el agente de Meta. Fuente: ejemplo.", "usage": {"input_tokens": 10, "output_tokens": 5}}]


class ClaudeWebTests(unittest.TestCase):
    def client(self, streams):
        self.streams, self.factory_calls = list(streams), []
        def factory(**kwargs):
            self.factory_calls.append(kwargs)
            return self.streams.pop(0)
        return claude_client.ClaudeClient("runtime-for-test", transport_factory=factory, auth_reader=lambda: copy.deepcopy(ACCOUNT))

    def test_the_process_gets_only_the_two_web_tools_already_allowed(self):
        args = cli_arguments("claude.exe", web=True)
        self.assertEqual(args[args.index("--tools") + 1], "WebSearch,WebFetch")
        self.assertEqual(args[args.index("--allowedTools") + 1], "WebSearch,WebFetch")
        self.assertEqual(args[args.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(args[args.index("--system-prompt") + 1], WEB_INSTRUCTIONS)
        self.assertIn("--no-session-persistence", args)
        self.assertEqual(cli_arguments("claude.exe")[cli_arguments("claude.exe").index("--tools") + 1], "")  # The ordinary chat stays text-only.

    def test_a_search_is_counted_and_its_query_returned(self):
        client = self.client([FakeStream(events=web_events())])
        result = client.complete("¿ubicas Muse?", [], web_search=True, web_purpose="chat")
        self.assertEqual((result["web_searches"], result["web_queries"]), (1, ["Meta Muse agente"]))
        self.assertIn("agente de Meta", result["answer"])
        self.assertEqual(self.factory_calls[-1].get("web"), True)

    def test_any_other_tool_closes_the_connection(self):
        client = self.client([FakeStream(events=web_events({"type": "tool_use", "id": "t", "name": "Bash", "input": {"command": "dir"}}))])
        with self.assertRaises(ChatError):
            client.complete("¿ubicas Muse?", [], web_search=True)

    def test_without_web_a_search_block_is_still_refused(self):
        client = self.client([FakeStream(events=web_events())])
        with self.assertRaises(ChatError):
            client.complete("Hola", [])

    def test_the_catalog_has_a_switch_on_by_default(self):
        self.assertTrue(claude_client.ClaudeClient.web_chat)
        item = capabilities.feature("Claude", "web_chat")
        self.assertEqual((item["default"], "later" in item), (True, False))


from test_provider_registry import AutoFixture, FakeClaude, FakeClassifier
from test_web_need import SearchingGPT
from workbench.chat import ChatService


class SearchingClaude(FakeClaude):
    web_chat = True

    def complete_for_account(self, prompt, history, model, effort, binding, expected_model, expected_effort, *, image_inputs=None, web_search=False, web_purpose=None):
        answer = super().complete_for_account(prompt, history, model, effort, binding, expected_model, expected_effort, image_inputs=image_inputs)
        self.calls[-1]["web_search"] = web_search
        return {**answer, "web_searches": 1, "web_queries": ["Instagram Graph API"]} if web_search else answer


class RoutingTests(AutoFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.gpt, self.claude = SearchingGPT(), SearchingClaude()
        from test_provider_registry import claude_limits
        self.claude.usage_limits = claude_limits
        self.reader = FakeClassifier("Desarrollo", "normal")
        self.reader.web = True
        original = self.reader.classify
        self.reader.classify = lambda text: {**original(text), "web": True} if original(text) else None
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt, "Claude": self.claude}, classifier=self.reader)

    def test_programming_with_internet_is_done_by_claude_alone_without_dividing(self):
        result = self.chat.send(self.spec("haz un script que publique en Instagram con su API actual"))
        self.assertEqual(result["provider"], "Claude")
        self.assertIn("Claude puede buscar en internet y programar en la misma respuesta", result["reason"])
        self.assertTrue(self.claude.calls[-1]["web_search"])
        self.assertEqual(self.gpt.calls, [])
        self.assertEqual((result["web"]["searches"], result["web"]["helper"] if "helper" in result["web"] else None), (1, None))

    def test_turning_claudes_web_off_brings_back_the_division(self):
        capabilities.set_switch(self.store, "Claude", "web_chat", False)
        result = self.chat.send(self.spec("haz un script que publique en Instagram con su API actual"))
        self.assertIn("Dividido en dos: ChatGPT busca en internet y Claude programa", result["reason"])


if __name__ == "__main__":
    unittest.main()
