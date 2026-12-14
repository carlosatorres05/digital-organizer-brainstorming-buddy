"""ChatGPT uses the computer with Computer Use (0.1.83): a fake Codex, no model, no real screen."""
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

from test_chat import FakeRpc
from workbench import capabilities, elf, self_knowledge
from workbench.chat import ChatError
from workbench.codex_client import COMPUTER_PLUGIN, CodexClient, JsonRpcProcess, disabled_features

INSTALLED = {"marketplaces": [{"name": "openai-bundled", "plugins": [
    {"id": COMPUTER_PLUGIN, "name": "computer-use", "installed": True, "enabled": True},
    {"id": "notes@market", "name": "notes", "installed": True, "enabled": True},
    {"id": "never@market", "name": "never", "installed": False, "enabled": False}]}]}
APP_QUESTION = {"threadId": "test-thread", "turnId": "test-turn", "serverName": "computer-use", "mode": "form",
                "message": "Allow Codex to use Google Chrome?", "_meta": {"codex_approval_kind": "mcp_tool_call", "persist": ["session", "always"],
                                                                         "tool_name": "open_app"},
                "requestedSchema": {"type": "object", "properties": {}}}
STEP = {"id": "step-1", "type": "mcpToolCall", "server": "computer-use", "tool": "click", "arguments": {"app": "Google Chrome", "x": 10, "y": 20}}
TYPED = {"id": "step-2", "type": "mcpToolCall", "server": "computer-use", "tool": "type_text", "arguments": {"text": "dobby-celular " * 10}}
QUESTION = {"threadId": "test-thread", "turnId": "test-turn", "itemId": "q", "isBlocking": True, "questions": [
    {"id": "q1", "header": "Approve app tool call?", "question": "Allow computer-use to run tool \"press_key\"?", "isOther": False, "isSecret": False,
     "options": [{"label": "Allow", "description": ""}, {"label": "Allow for this session", "description": ""}, {"label": "Cancel", "description": ""}]}]}


class ComputerRpc(FakeRpc):
    """Codex with the Computer Use plugin: one app question, two steps, one tool question, then the answer."""

    def __init__(self, installed=INSTALLED, extra=(), **kwargs):
        super().__init__(**kwargs)
        self.installed, self.extra, self.sent = installed, list(extra), []

    def send(self, message):
        self.sent.append(message)

    def call(self, method, params, timeout=None):
        if method == "plugin/installed":
            self.calls.append((method, params))
            return self.installed
        if method == "config/read":
            self.calls.append((method, params))
            return {"config": {"mcp_servers": {"inherited": {}, "computer-use": {}}, "features": {"hooks": False}, "notify": []}}
        result = super().call(method, params, timeout)
        if method == "thread/start":
            result["approvalPolicy"] = params["approvalPolicy"]
        if method == "turn/start":
            base = {"threadId": "test-thread", "turnId": "test-turn"}
            self.events[:0] = [{"method": "mcpServer/elicitation/request", "id": 50, "params": APP_QUESTION},
                               {"method": "item/started", "params": {**base, "item": STEP}},
                               {"method": "item/completed", "params": {**base, "item": {**STEP, "status": "completed"}}},
                               {"method": "item/started", "params": {**base, "item": TYPED}},
                               {"method": "item/completed", "params": {**base, "item": {**TYPED, "status": "failed", "error": {"message": "La ventana se cerró"}}}},
                               {"method": "item/tool/requestUserInput", "id": 51, "params": QUESTION}, *self.extra]
        return result


class ComputerUseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dobby-computer-", dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        (self.root / "app").mkdir()
        self.workshop = elf.Workshop(self.root / "app", self.root / "app" / "data", seconds=0.1)
        self.session = self.workshop.session(str(uuid.uuid4()), "conversation", automatic=True, provider="ChatGPT")
        self.prompts = []

    def answers(self, *choices):
        replies = iter(choices)
        def wait(request_id, prompt):
            self.prompts.append(prompt)
            return next(replies)
        return patch.object(self.session.approvals, "wait", side_effect=wait)

    def client(self, rpc):
        return CodexClient(self.root / "runtime", transport_factory=lambda: rpc)

    def test_carlos_allows_the_app_and_each_step_is_listed(self):
        rpc = ComputerRpc()
        with self.answers("o1", "o0"):
            answer = self.client(rpc).complete("Activa GitHub Pages en mi navegador", [], tools=self.session, computer=True)
        self.assertEqual(answer["answer"], "OK")
        # The app's question went to the chat with its options, plus «No» and «Detener» on the page.
        self.assertEqual((self.prompts[0]["kind"], self.prompts[0]["target"], [item["label"] for item in self.prompts[0]["options"]]),
                         ("computer", "Allow Codex to use Google Chrome?", ["Permitir", "Permitir en esta tarea"]))
        self.assertIn("open_app", self.prompts[0]["title"])
        self.assertEqual([item["label"] for item in self.prompts[1]["options"]], ["Permitir", "Permitir en esta tarea"])  # «Cancel» is DOBBY's «No».
        replies = {message["id"]: message["result"] for message in rpc.sent}
        self.assertEqual(replies[50], {"action": "accept", "content": {}, "_meta": {"persist": "session"}})
        self.assertEqual(replies[51], {"answers": {"q1": {"answers": ["Allow"]}}})
        actions = self.session.public_actions()
        self.assertEqual([(item["kind"], item["outcome"], item["ok"]) for item in actions],
                         [("computer", "approved", True), ("computer", "computer", True), ("computer", "computer", False), ("computer", "approved", True)])
        self.assertIn("click · app: Google Chrome, x: 10, y: 20", actions[1]["target"])
        self.assertTrue(actions[2]["target"].endswith("…"))  # A long text it typed is cut.
        self.assertEqual(actions[2]["error"], "La ventana se cerró")
        self.assertTrue(self.session.acted)
        # The thread: Computer Use on, every other plugin and MCP server off, approvals asked, no shell.
        thread = next(params for method, params in rpc.calls if method == "thread/start")
        self.assertEqual(thread["approvalPolicy"], "on-request")
        self.assertEqual(thread["config"]["plugins"], {"notes@market": {"enabled": False}, COMPUTER_PLUGIN: {"enabled": True}})
        self.assertEqual(thread["config"]["mcp_servers"], {"inherited": {"enabled": False}})
        self.assertNotIn("computer_use", thread["config"]["features"]); self.assertIn("shell_tool", thread["config"]["features"])
        self.assertIn("Computer Use", thread["baseInstructions"]); self.assertIn("contraseñas", thread["baseInstructions"])
        self.assertEqual(next(params for method, params in rpc.calls if method == "turn/start")["approvalPolicy"], "on-request")

    def test_no_and_stop_are_answered_to_codex(self):
        rpc = ComputerRpc()
        with self.answers("deny", "stop"), self.assertRaisesRegex(ChatError, "detuvo"):
            self.client(rpc).complete("Abre Chrome", [], tools=self.session, computer=True)  # «Detener» ends the answer, as in free mode.
        replies = {message["id"]: message["result"] for message in rpc.sent}
        self.assertEqual(replies[50]["action"], "decline")
        self.assertEqual(replies[51], {"answers": {"q1": {"answers": ["Cancel"]}}})
        self.assertEqual([item["outcome"] for item in self.session.public_actions()][::3], ["declined", "stopped"])

    def test_a_form_dobby_cannot_fill_and_another_server_are_refused(self):
        form = {**APP_QUESTION, "message": "Escribe tu contraseña", "_meta": {}, "requestedSchema": {"type": "object", "properties": {
            "password": {"type": "string"}, "user": {"type": "string"}}}}
        rpc = ComputerRpc(extra=[{"method": "mcpServer/elicitation/request", "id": 52, "params": form}])
        with self.answers("o0", "o0"):
            self.client(rpc).complete("Entra a mi cuenta", [], tools=self.session, computer=True)
        self.assertEqual(next(message for message in rpc.sent if message["id"] == 52)["result"]["action"], "decline")
        other = ComputerRpc(extra=[{"method": "item/started", "params": {"threadId": "test-thread", "turnId": "test-turn",
                                                                          "item": {"id": "x", "type": "mcpToolCall", "server": "gmail", "tool": "send"}}}])
        with self.answers("o0", "o0"), self.assertRaisesRegex(ChatError, "no es Computer Use"):
            self.client(other).complete("Manda un correo", [], tools=self.session, computer=True)

    def test_without_computer_use_in_codex_elfo_still_works_and_the_ai_is_told(self):
        missing = {"marketplaces": [{"name": "openai-bundled", "plugins": [{"id": COMPUTER_PLUGIN, "name": "computer-use", "installed": False, "enabled": False}]}]}
        client = self.client(ComputerRpc(installed=missing))
        status = client.computer_status()
        self.assertFalse(status["ready"]); self.assertIn("Configuración → Computer use → Any App", status["message"])
        plain = FakeRpc()
        client.computer_transport_factory = lambda: ComputerRpc(installed=missing)
        client.elf_transport_factory = lambda: plain
        self.assertEqual(client.complete("Abre Chrome", [], tools=self.session, computer=True)["answer"], "OK")
        turn = next(params for method, params in plain.calls if method == "turn/start")
        self.assertIn("no puedes usar la computadora", turn["input"][0]["text"])
        self.assertEqual(next(params for method, params in plain.calls if method == "thread/start")["approvalPolicy"], "never")
        with self.assertRaisesRegex(ChatError, "solo usa tu computadora en {{free_mode}}"):
            client.complete("Abre Chrome", [], computer=True)

    def test_the_process_and_the_switch(self):
        process = JsonRpcProcess(self.root / "runtime", file_tools=True, computer=True)
        self.assertTrue(process.computer)
        self.assertNotIn("computer_use", disabled_features(False, True, False, True)); self.assertNotIn("plugins", disabled_features(False, True, False, True))
        self.assertIn("computer_use", disabled_features(False, True)); self.assertIn("browser_use", disabled_features(False, True, False, True))
        row = next(item for item in capabilities.board(None)["connections"][0]["features"] if item["id"] == "computer")
        self.assertEqual((row["state"], row["on"], row["where"]), ("switch", True, "elfo"))
        can, _ = capabilities.this_message("ChatGPT", elfo=True, tools=True)
        self.assertTrue(any("Computer Use" in item for item in can))
        self.assertIn("Computer Use", self_knowledge.powers("ChatGPT", True, False, "files", computer=True))
        self.assertNotIn("Computer Use", self_knowledge.powers("ChatGPT", True, False, "files"))
        # The transport sends Computer Use's questions to DOBBY even while it waits for a reply.
        rpc = JsonRpcProcess(self.root / "runtime"); sent = []; rpc.send = sent.append
        rpc.request_handlers = {"mcpServer/elicitation/request": lambda method, params: {"action": "decline", "content": None}}
        rpc.messages.put({"id": 7, "method": "mcpServer/elicitation/request", "params": {}}); rpc.messages.put({"id": 1, "result": {"ok": True}})
        self.assertEqual(rpc.call("turn/start", {}), {"ok": True})
        self.assertEqual(sent[1], {"id": 7, "result": {"action": "decline", "content": None}})


class ChatWiring(unittest.TestCase):
    """free mode with ChatGPT asks for Computer Use; Conexiones can switch it off; Normal never does."""

    def test_the_switch_decides(self):
        from test_chat import FakeProvider
        from workbench.chat import ChatService
        from workbench.core import Store

        class Hands(FakeProvider):
            elf_tools, computer, elf_capabilities = True, True, "files"

            def complete(self, *args, tools=None, computer=False, **kwargs):
                self.asked = computer
                return super().complete(*args, **kwargs)

        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent); self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / "cu.sqlite3"); store.seed()
        provider = Hands(); chat = ChatService(store, providers={"ChatGPT": provider})
        conversation = str(uuid.uuid4())
        proof = chat.elf_activate({"project_id": 1, "conversation_id": conversation, "policy": "local-v1"})["proof"]
        def send(**extra):
            return chat.send({"project_id": 1, "conversation_id": conversation, "id": str(uuid.uuid4()), "task": "Abre Chrome y entra a GitHub",
                              "provider": "ChatGPT", **extra})
        send(persona="elfo", elf_access=proof); self.assertTrue(provider.asked)
        self.assertIn("Computer Use", provider.calls[-1]["prompt"])
        capabilities.set_switch(store, "ChatGPT", "computer", False)
        send(persona="elfo", elf_access=proof); self.assertFalse(provider.asked)
        self.assertEqual(chat.computer_status()["message"], "Lo apagaste aquí en Conexiones.")
        capabilities.set_switch(store, "ChatGPT", "computer", True)
        provider.asked = None; send(); self.assertFalse(provider.asked)  # Normal: no tools, no computer.


class ApprovalOptions(unittest.TestCase):
    def test_an_option_must_belong_to_the_question(self):
        approvals = elf.Approvals(seconds=1)
        import threading
        result = {}
        thread = threading.Thread(target=lambda: result.setdefault("choice", approvals.wait("r", {"title": "x", "options": [{"id": "o0", "label": "Permitir"}]})))
        thread.start()
        while approvals.view("r")["permission"] is None:
            pass
        permission = approvals.view("r")["permission"]
        with self.assertRaises(ValueError):
            approvals.answer("r", permission["id"], "o3")
        with self.assertRaises(ValueError):
            approvals.answer("r", permission["id"], "o; drop")
        self.assertTrue(approvals.answer("r", permission["id"], "o0"))
        thread.join(2)
        self.assertEqual(result["choice"], "o0")


if __name__ == "__main__":
    unittest.main()
