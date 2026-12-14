"""«free mode» with tools: what is free, what is refused, what waits for the owner, and undoing."""
import json
import ntpath
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench import claude_client, elf
from workbench.chat import ChatError, ChatService
from workbench.claude_client import ClaudeClient, cli_arguments, claude_action
from workbench.core import Store
from test_chat import FakeProvider
from test_claude_client import CONTEXT, INFO, MODEL, FakeStream


class Folders(unittest.TestCase):
    """A program folder with its data, a backup beside it and another folder, all temporary."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        base = Path(self.tmp.name).resolve()
        self.root, self.other = base / "Projects" / "ai-workbench", base / "otra"
        for folder in (self.root / "data", self.root / "workbench", base / "Projects" / "Respaldos", self.other):
            folder.mkdir(parents=True)
        (self.root / "app.py").write_text("print('hola')\nx = 1\n", encoding="utf-8")
        (self.root / "data" / "secreto.txt").write_text("clave\n", encoding="utf-8")
        (self.other / "nota.txt").write_text("nota\n", encoding="utf-8")
        self.shop = elf.Workshop(self.root, self.root / "data", seconds=5)
        self.policy = self.shop.policy

    def tearDown(self):
        self.tmp.cleanup()

    def judge(self, kind, path=None, granted=(), **fields):
        return self.policy.judge(elf.Action(kind, "Herramienta", path=str(path) if path else None, **fields), granted)


class PolicyTests(Folders):
    def test_reading_the_program_is_free_and_data_is_always_refused(self):
        self.assertEqual(self.judge(elf.READ, self.root / "app.py").decision, elf.ALLOW)
        self.assertEqual(self.judge(elf.LIST, self.root).decision, elf.ALLOW)
        self.assertEqual(self.judge(elf.SEARCH, self.root / "workbench").decision, elf.ALLOW)
        for kind in (elf.READ, elf.LIST, elf.SEARCH, elf.WRITE):
            verdict = self.judge(kind, self.root / "data" / "secreto.txt", old="a", new="b")
            self.assertEqual((verdict.decision, verdict.outcome), (elf.DENY, "protected"), kind)
        self.assertEqual(self.judge(elf.READ, self.root.parent / "Respaldos" / "x" / "app.py").decision, elf.DENY)
        # No detour reaches it: `..`, another spelling, or a link placed inside the program.
        self.assertEqual(self.judge(elf.READ, self.root / "workbench" / ".." / "data" / "secreto.txt").decision, elf.DENY)
        self.assertEqual(self.judge(elf.READ, "../../data/secreto.txt").decision, elf.DENY)  # from the work folder
        if hasattr(os, "symlink") and os.name != "nt":
            os.symlink(self.root / "data", self.root / "atajo")
            self.assertEqual(self.judge(elf.READ, self.root / "atajo" / "secreto.txt").decision, elf.DENY)

    def test_credentials_are_refused_wherever_they_are(self):
        for path in (self.other / ".ssh" / "id_ed25519", self.other / ".env", self.other / "proyecto" / ".env.local", self.other / "llave.pem",
                     self.other / ".codex" / "auth.json", self.other / ".claude" / "x.json", self.other / "AppData" / "Local" / "Google" / "Chrome" / "User Data" / "Login Data",
                     self.other / "client_secret_1.json", self.other / ".git-credentials"):
            self.assertEqual(self.judge(elf.READ, path).decision, elf.DENY, path)
        self.assertEqual(self.judge(elf.READ, self.other / "environment.py").decision, elf.ASK)

    def test_everything_else_waits_for_carlos(self):
        outside = self.judge(elf.READ, self.other / "nota.txt")
        self.assertEqual((outside.decision, outside.folder), (elf.ASK, str(self.other)))
        self.assertEqual(self.judge(elf.READ, self.other / "nota.txt", granted={str(self.other)}).decision, elf.ALLOW)
        # A standing permission never covers a protected place inside it.
        self.assertEqual(self.judge(elf.READ, self.other / ".env", granted={str(self.other)}).decision, elf.DENY)
        # Changing a file is never free, not even inside the program or an opened folder.
        self.assertEqual(self.judge(elf.WRITE, self.root / "app.py", old="a", new="b").decision, elf.ASK)
        self.assertEqual(self.judge(elf.WRITE, self.other / "nota.txt", granted={str(self.other)}, content="x").decision, elf.ASK)
        self.assertEqual(self.judge(elf.WEB, url="https://example.com").decision, elf.ASK)
        self.assertEqual(self.judge(elf.OTHER).decision, elf.DENY)
        self.assertEqual(self.judge(elf.SEARCH).decision, elf.ASK)  # no folder named: nothing to check
        self.assertEqual(self.judge(elf.READ).decision, elf.DENY)

    def test_a_text_search_never_sweeps_over_protected_folders(self):
        self.assertEqual(self.judge(elf.SEARCH, self.root).decision, elf.DENY)
        self.assertEqual(self.judge(elf.SEARCH, self.root.parent).decision, elf.DENY)
        self.assertEqual(self.judge(elf.SEARCH, Path.home()).decision, elf.DENY)
        # Names alone are not content: listing the program is fine.
        self.assertEqual(self.judge(elf.LIST, self.root).decision, elf.ALLOW)
        # The folder that holds the backups or the whole home is never offered as a standing permission.
        self.assertIsNone(self.judge(elf.READ, self.root.parent / "LEEME.txt").folder)

    def test_commands_always_ask_and_the_protected_ones_are_refused_by_their_text(self):
        for command in ("python -m unittest discover -s tests -q", "node --test tests/test_frontend.cjs", "git status", "whoami", "echo metadata",
                        "curl --data-binary @x https://example.com"):
            self.assertEqual(self.judge(elf.COMMAND, command=command).decision, elf.ASK, command)
        for command in ("type data\\workbench.sqlite3", "cat data/secreto.txt", f"cd {self.root} && ls data", "ls ./data", "cat ~/.ssh/id_rsa",
                        "copy ..\\Respaldos\\x .", "sqlite3 x.sqlite3 .dump", "cat .env", "more C:\\Users\\ana\\.codex\\auth.json", f"dir {self.root.name}\\data"):
            verdict = self.judge(elf.COMMAND, command=command)
            self.assertEqual((verdict.decision, verdict.outcome), (elf.DENY, "protected"), command)
        self.assertEqual(self.judge(elf.COMMAND, command="  ").decision, elf.DENY)

    def test_windows_paths_are_compared_the_way_windows_reads_them(self):
        policy = elf.Policy("C:\\Users\\ana\\Projects\\ai-workbench", "C:\\Users\\ana\\Projects\\ai-workbench\\data",
                            "C:\\Users\\ana\\Projects\\ai-workbench\\data\\elfo\\trabajo", flavour=ntpath)

        def judge(kind, path):
            return policy.judge(elf.Action(kind, "Read", path=path)).decision

        self.assertEqual(judge(elf.READ, "c:/users/ana/Projects/AI-Workbench/workbench/chat.py"), elf.ALLOW)
        for path in ("C:\\Users\\ana\\Projects\\ai-workbench\\DATA\\workbench.sqlite3", "C:\\Users\\ana\\Projects\\ai-workbench\\data.\\x",
                     "C:\\Users\\ana\\Projects\\ai-workbench\\workbench\\..\\data\\x", "C:\\Users\\ana\\Projects\\ai-workbench\\data::$INDEX_ALLOCATION\\x",
                     "C:\\Users\\ana\\Projects\\Respaldos\\migracion\\app.py", "C:\\Users\\ana\\.SSH\\id_rsa", "C:\\Users\\ana\\proyecto\\.env "):
            self.assertEqual(judge(elf.READ, path), elf.DENY, path)
        self.assertEqual(judge(elf.READ, "C:\\Users\\ana\\Documents\\nota.txt"), elf.ASK)
        self.assertEqual(judge(elf.READ, "D:\\Users\\ana\\Projects\\ai-workbench\\app.py"), elf.ASK)  # another drive is another place


class ChangesTests(Folders):
    def test_the_changes_of_one_answer_are_put_back(self):
        changes, app, new = elf.Changes(self.shop.changes, "r1"), self.root / "app.py", self.root / "nuevo.py"
        self.assertTrue(changes.keep(str(app)) and changes.keep(str(new)))
        app.write_text("print('adiós')\n", encoding="utf-8"); new.write_text("y = 2\n", encoding="utf-8")
        changes.seal(str(app)); changes.seal(str(new))
        # A second change of the same file in the same answer keeps the first copy.
        self.assertTrue(changes.keep(str(app)))
        app.write_text("print('tercero')\n", encoding="utf-8"); changes.seal(str(app))
        self.assertEqual(sorted(changes.changed()), sorted([str(app), str(new)]))
        report = self.shop.undo("r1")
        self.assertEqual((sorted(report["restored"]), report["skipped"]), (sorted([str(app), str(new)]), []))
        self.assertEqual(app.read_text(encoding="utf-8"), "print('hola')\nx = 1\n")
        self.assertFalse(new.exists())
        self.assertEqual(self.shop.undo("r1")["message"], "Esos cambios ya se deshicieron.")
        self.assertIn("No hay cambios", self.shop.undo("otra")["message"])

    def test_a_file_changed_again_afterwards_is_left_alone(self):
        changes, app = elf.Changes(self.shop.changes, "r2"), self.root / "app.py"
        changes.keep(str(app)); app.write_text("uno\n", encoding="utf-8"); changes.seal(str(app))
        app.write_text("otra IA lo cambió después\n", encoding="utf-8")
        report = self.shop.undo("r2")
        self.assertEqual((report["restored"], report["skipped"][0]["path"]), ([], str(app)))
        self.assertEqual(app.read_text(encoding="utf-8"), "otra IA lo cambió después\n")

    def test_a_change_the_tool_never_made_is_not_undone(self):
        changes, app = elf.Changes(self.shop.changes, "r3"), self.root / "app.py"
        changes.keep(str(app))  # approved, but the tool failed: nothing was sealed
        self.assertEqual(changes.changed(), [])
        self.assertEqual(self.shop.undo("r3")["restored"], [])

    def test_the_preview_is_the_real_difference_of_the_file(self):
        app = str(self.root / "app.py")
        shown = elf.preview(elf.Action(elf.WRITE, "Edit", path=app, old="hola", new="adiós"), app)
        self.assertEqual([(row["mark"], row["text"]) for row in shown["lines"] if row["mark"] in "+-"], [("-", "print('hola')"), ("+", "print('adiós')")])
        self.assertFalse(shown["new_file"])
        new = elf.preview(elf.Action(elf.WRITE, "Write", path=str(self.root / "n.py"), content="a = 1\nb = 2"), str(self.root / "n.py"))
        self.assertEqual((new["new_file"], [row["mark"] for row in new["lines"]]), (True, ["+", "+"]))
        missing = elf.preview(elf.Action(elf.WRITE, "Edit", path=app, old="no está", new="x"), app)
        self.assertIn("no aparece", missing["note"])


class SessionTests(Folders):
    def carlos(self, request_id, choices):
        """Answers each question in order, the way the owner presses a button; returns what he was shown."""
        seen, pending = [], list(choices)

        def run():
            deadline = time.monotonic() + 5
            while pending and time.monotonic() < deadline:
                view = self.shop.approvals.view(request_id)["permission"]
                if view and view["id"] not in [item["id"] for item in seen]:
                    seen.append(view)
                    self.shop.approvals.answer(request_id, view["id"], pending.pop(0))
                time.sleep(0.01)
        thread = threading.Thread(target=run, daemon=True); thread.start()
        return seen, thread

    def test_one_answer_from_reading_to_changing_with_each_decision_recorded(self):
        session = self.shop.session("r1", "c1", provider="Claude")
        seen, thread = self.carlos("r1", ["allow_folder", "allow", "deny"])
        app, note = str(self.root / "app.py"), str(self.other / "nota.txt")
        self.assertTrue(session.authorize(elf.Action(elf.READ, "Read", path=app, key="t1")).allowed)  # free
        self.assertFalse(session.authorize(elf.Action(elf.READ, "Read", path=str(self.root / "data" / "secreto.txt"), key="t2")).allowed)
        self.assertTrue(session.authorize(elf.Action(elf.READ, "Read", path=note, key="t3")).allowed)  # asked: folder opened
        self.assertTrue(session.authorize(elf.Action(elf.READ, "Read", path=note, key="t4")).allowed)  # free from now on
        self.assertTrue(session.authorize(elf.Action(elf.WRITE, "Edit", path=app, old="hola", new="adiós", key="t5")).allowed)
        Path(app).write_text("print('adiós')\nx = 1\n", encoding="utf-8"); session.finished("t5", True)
        declined = session.authorize(elf.Action(elf.COMMAND, "Bash", command="git push", key="t6"))
        thread.join(2)
        self.assertEqual((declined.allowed, declined.message, declined.stop), (False, elf.DECLINED, False))
        self.assertEqual([view["title"] for view in seen], ["Leer un archivo fuera de la carpeta de DOBBY", "Cambiar un archivo", "Ejecutar un comando"])
        self.assertEqual(seen[0]["folder"], str(self.other))
        self.assertEqual([row["mark"] for row in seen[1]["diff"] if row["mark"] in "+-"], ["-", "+"])
        self.assertEqual(seen[2]["command"], "git push")
        self.assertEqual([(row["tool"], row["outcome"], row["ok"]) for row in session.public_actions()],
                         [("Read", "allowed", None), ("Read", "protected", None), ("Read", "approved", None), ("Read", "allowed", None),
                          ("Edit", "approved", True), ("Bash", "declined", None)])
        self.assertEqual(session.changes.changed(), [app])
        self.assertTrue(session.acted)
        self.assertIn("Edit " + app, session.summary())
        # 0.1.60: what it asked for and did not happen also goes to the next turn, for whichever AI answers it.
        self.assertIn("[Pidió permiso y no se hizo: Bash git push ({{owner}} dijo que no)]", session.summary())
        # The opened folder belongs to the conversation, not to the answer.
        again = self.shop.session("r2", "c1")
        self.assertEqual(again.screen(elf.Action(elf.READ, "Read", path=note))[0], "allow")
        self.assertEqual(self.shop.session("r3", "otra").screen(elf.Action(elf.READ, "Read", path=note))[0], "ask")

    def test_the_first_look_never_waits_and_never_frees_what_it_cannot_check(self):
        session = self.shop.session("r1", "c1")
        self.assertEqual(session.screen(elf.Action(elf.READ, "Read", path=str(self.root / "app.py")))[0], "allow")
        self.assertEqual(session.screen(elf.Action(elf.READ, "Read", path=str(self.root / "data" / "x")))[0], "deny")
        self.assertEqual(session.screen(elf.Action(elf.WRITE, "Edit", path=str(self.root / "app.py"), old="a", new="b"))[0], "ask")
        self.assertEqual(session.screen(elf.Action(elf.COMMAND, "Bash", command="whoami"))[0], "ask")
        self.assertEqual(session.screen(elf.Action(elf.COMMAND, "Bash", command="cat data/x"))[0], "deny")
        self.assertEqual(session.screen(elf.Action(elf.SEARCH, "Grep", note="clave"))[0], "pass")
        self.assertEqual(session.screen(elf.Action(elf.OTHER, "Agent"))[0], "deny")
        # Only what was decided here is on the record; the questions are recorded when the owner answers.
        self.assertEqual([row["outcome"] for row in session.public_actions()], ["allowed", "protected", "protected", "refused"])

    def test_stopping_ends_the_answer_and_refuses_whatever_comes_next(self):
        session = self.shop.session("r1", "c1")
        seen, thread = self.carlos("r1", ["stop"])
        stopped = session.authorize(elf.Action(elf.WRITE, "Write", path=str(self.root / "n.py"), content="x", key="t1"))
        thread.join(2)
        self.assertEqual((stopped.allowed, stopped.stop), (False, True))
        self.assertTrue(session.stop_requested())
        after = session.authorize(elf.Action(elf.READ, "Read", path=str(self.root / "app.py")))
        self.assertEqual((after.allowed, after.stop), (False, True))
        self.assertEqual(session.screen(elf.Action(elf.READ, "Read", path=str(self.root / "app.py")))[0], "deny")
        self.assertFalse((self.root / "n.py").exists())

    def test_an_unanswered_question_is_a_no(self):
        shop = elf.Workshop(self.root, self.root / "data", seconds=0.05)
        answer = shop.session("r1", "c1").authorize(elf.Action(elf.COMMAND, "Bash", command="git status"))
        self.assertEqual((answer.allowed, answer.message), (False, elf.UNANSWERED))

    def test_a_decision_only_counts_for_the_question_on_screen(self):
        approvals = self.shop.approvals
        self.assertFalse(approvals.answer("r1", "nada", "allow"))
        result = {}
        thread = threading.Thread(target=lambda: result.update(choice=approvals.wait("r1", {"kind": "command"})), daemon=True); thread.start()
        while approvals.view("r1")["permission"] is None:
            time.sleep(0.01)
        current = approvals.view("r1")["permission"]["id"]
        self.assertFalse(approvals.answer("r1", "otra-pregunta", "allow"))
        with self.assertRaises(ValueError):
            approvals.answer("r1", current, "siempre")
        with self.assertRaises(ValueError):
            approvals.answer("r1", current, "allow_folder")  # this question offers no folder
        self.assertTrue(approvals.answer("r1", current, "allow"))
        self.assertFalse(approvals.answer("r1", current, "deny"))  # a second press changes nothing
        thread.join(2)
        self.assertEqual(result["choice"], "allow")

    def test_a_change_is_refused_when_no_copy_can_be_kept(self):
        session = self.shop.session("r1", "c1")
        seen, thread = self.carlos("r1", ["allow"])
        answer = session.authorize(elf.Action(elf.WRITE, "Write", path=str(self.root / "workbench"), content="x"))  # a folder, not a file
        thread.join(2)
        self.assertFalse(answer.allowed)
        self.assertIn("copia", answer.message)


class ClaudeToolsTests(Folders):
    """The connector in «free mode», with a stand-in for the program's stream."""

    def test_only_elf_mode_starts_the_program_with_tools(self):
        plain, tools = cli_arguments("claude"), cli_arguments("claude", tools=True)
        self.assertEqual(plain[plain.index("--tools") + 1], "")
        self.assertIn("--disallowedTools", plain)
        self.assertEqual(tools[tools.index("--tools") + 1], "Read,Glob,Grep,Edit,Write,Bash,PowerShell,WebFetch,WebSearch")
        self.assertEqual((tools[tools.index("--permission-mode") + 1], tools[tools.index("--permission-prompt-tool") + 1]), ("manual", "stdio"))
        self.assertNotIn("--disallowedTools", tools)
        for args in (plain, tools):  # the owner's own hooks, plugins, MCP servers and settings stay out in both
            self.assertIn("--safe-mode", args)
            self.assertIn("--setting-sources=", args)
            self.assertEqual(args[args.index("--mcp-config") + 1], '{"mcpServers":{}}')

    def test_each_tool_call_is_put_in_dobbys_words(self):
        self.assertEqual(claude_action("Read", {"file_path": "/a/b.py"}).kind, elf.READ)
        edit = claude_action("Edit", {"file_path": "/a/b.py", "old_string": "x", "new_string": "", "replace_all": True}, "t1")
        self.assertEqual((edit.kind, edit.old, edit.new, edit.everywhere, edit.key), (elf.WRITE, "x", "", True, "t1"))
        self.assertEqual(claude_action("Glob", {"pattern": self.root.as_posix()+"/**/*.py"}).path, self.root.as_posix())
        self.assertIsNone(claude_action("Glob", {"pattern": "**/*.py"}).path)
        self.assertEqual(claude_action("Grep", {"pattern": "x"}, blocked="/c").path, "/c")
        self.assertEqual(claude_action("PowerShell", {"command": "dir"}).kind, elf.COMMAND)
        self.assertEqual(claude_action("WebSearch", {"query": "clima"}).kind, elf.WEB)
        # Since 0.1.37 a subagent is its own kind: the owner approves it (it only exists with a quota cap).
        self.assertEqual(claude_action("Agent", {"prompt": "x", "description": "Revisar pruebas"}).kind, elf.AGENT)
        self.assertEqual(claude_action("NotebookEdit", {}).kind, elf.OTHER)
        self.assertEqual(claude_action("Read", "no es un objeto").path, None)

    def client(self, events):
        class ToolStream(FakeStream):
            def poll(self, _seconds):
                return self.events.pop(0) if self.events else None

            def answer(self, request_id, response):
                self.written.append({"answer_to": request_id, "response": response})
        stream = ToolStream(events=events)
        self.options = {}

        def factory(**kwargs):
            self.options = kwargs
            return stream
        client = ClaudeClient(Path(self.tmp.name) / "runtime", transport_factory=factory,
                              auth_reader=lambda: {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "accountId": "a"})
        return client, stream

    def hook(self, request_id, tool, data, key):
        return {"type": "control_request", "request_id": request_id, "request": {"subtype": "hook_callback", "callback_id": claude_client.ELF_HOOK,
                "input": {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": data, "tool_use_id": key}}}

    def ask(self, request_id, tool, data, key):
        return {"type": "control_request", "request_id": request_id, "request": {"subtype": "can_use_tool", "tool_name": tool, "input": data, "tool_use_id": key}}

    def test_the_program_asks_and_dobby_and_carlos_answer(self):
        app, secret = str(self.root / "app.py"), str(self.root / "data" / "secreto.txt")
        edit = {"file_path": app, "old_string": "hola", "new_string": "adiós"}
        events = [{"type": "system", "subtype": "init", "tools": ["Read", "Edit", "Bash"], "mcp_servers": [], "model": MODEL},
                  self.hook("h1", "Read", {"file_path": app}, "t1"),
                  {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1"}]}},
                  self.hook("h2", "Read", {"file_path": secret}, "t2"),
                  self.hook("h3", "Edit", edit, "t3"), self.ask("p3", "Edit", edit, "t3"),
                  {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t3"}]}},
                  self.hook("h4", "Bash", {"command": "git push"}, "t4"), self.ask("p4", "Bash", {"command": "git push"}, "t4"),
                  {"type": "assistant", "message": {"model": MODEL, "content": [{"type": "tool_use", "id": "t9", "name": "Read", "input": {}}, {"type": "text", "text": "Listo."}]}},
                  {"type": "result", "subtype": "success", "is_error": False, "result": "Listo.", "usage": {"input_tokens": 1, "output_tokens": 1}}]
        client, stream = self.client(events)
        session = self.shop.session("r1", "c1", provider="Claude")
        seen, thread = SessionTests.carlos(self, "r1", ["allow", "deny"])
        result = client.complete("Cambia el saludo.", [], tools=session)
        thread.join(2)
        self.assertEqual(result["answer"], "Listo.")
        self.assertEqual((self.options["tools"], self.options["workdir"]), (claude_client.ELF_TOOLS, session.workdir))
        # DOBBY's hook is the only one registered.
        self.assertEqual(stream.controls[0], ("initialize", {"hooks": {"PreToolUse": [{"matcher": None, "hookCallbackIds": [claude_client.ELF_HOOK]}]}, "sdkMcpServers": [], "skills": []}))
        answers = {item["answer_to"]: item["response"] for item in stream.written if "answer_to" in item}
        self.assertEqual(answers["h1"]["hookSpecificOutput"]["permissionDecision"], "allow")
        self.assertEqual(answers["h2"]["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(answers["h3"]["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assertEqual(answers["p3"], {"behavior": "allow", "updatedInput": edit})
        self.assertEqual((answers["p4"]["behavior"], answers["p4"]["message"]), ("deny", elf.DECLINED))
        self.assertEqual([(row["tool"], row["outcome"], row["ok"]) for row in session.public_actions()],
                         [("Read", "allowed", True), ("Read", "protected", None), ("Edit", "approved", True), ("Bash", "declined", None)])

    def test_stopping_interrupts_the_program_and_keeps_what_claude_said(self):
        events = [{"type": "system", "subtype": "init", "tools": ["Read"], "mcp_servers": [], "model": MODEL},
                  {"type": "assistant", "message": {"model": MODEL, "content": [{"type": "text", "text": "Voy a revisar app.py."}]}},
                  {"type": "result", "subtype": "error_during_execution", "is_error": True}]
        client, stream = self.client(events)
        session = self.shop.session("r1", "c1")
        self.shop.approvals.stop("r1")
        result = client.complete("Revisa.", [], tools=session)
        self.assertEqual(result["answer"], "Voy a revisar app.py.\n\nDetuviste esta respuesta antes de que terminara.")
        self.assertEqual([item["request"]["subtype"] for item in stream.written if item.get("type") == "control_request"], ["interrupt"])

    def test_a_tool_outside_the_list_or_a_foreign_hook_closes_the_connection(self):
        client, _ = self.client([{"type": "system", "subtype": "init", "tools": ["Read", "Agent"], "mcp_servers": [], "model": MODEL}])
        with self.assertRaises(ChatError):
            client.complete("x", [], tools=self.shop.session("r1", "c1"))
        foreign = {"type": "control_request", "request_id": "h", "request": {"subtype": "hook_callback", "callback_id": "otro", "input": {"hook_event_name": "PreToolUse"}}}
        client, _ = self.client([{"type": "system", "subtype": "init", "tools": ["Read"], "mcp_servers": [], "model": MODEL}, foreign])
        with self.assertRaises(ChatError):
            client.complete("x", [], tools=self.shop.session("r2", "c1"))

    def test_the_ordinary_chat_still_refuses_any_tool(self):
        events = [{"type": "system", "subtype": "init", "tools": ["Read"], "mcp_servers": [], "model": MODEL}]
        client, _ = self.client(events)
        with self.assertRaises(ChatError):
            client.complete("x", [])
        self.assertEqual(self.options, {"model": None, "effort": "default"})


class ElfClaude:
    """A connection with tools: it asks before each step, like the real program does."""
    elf_tools, auth_type, auto_destination, quota_reported = True, "claude_subscription", True, True

    def __init__(self, steps=(), fail=None):
        self.steps, self.fail, self.calls = list(steps), fail, []

    def config(self):
        return {"available": True, "provider": "Claude", "auth_type": "claude_subscription", "default_model": "claude-prueba", "message": "ok",
                "models": [{"id": "claude-prueba", "name": "Claude de prueba", "default_effort": "default", "efforts": ["default"],
                            "input_modalities": ["text", "image"], "hidden": False, "is_default": True, "tier": "normal"}]}

    def quota_state(self):
        window = {"used_percent": 10, "remaining_percent": 90, "window_minutes": 300, "resets_at": 1900000000}
        return {"account_binding": "claude", "limits": {"available": True, "connected": True, "provider": "Claude", "source": "claude", "scope": "account",
                "checked_at": "2026-11-11T12:00:00+00:00", "buckets": [{"id": "claude", "primary": window, "secondary": None}], "message": "x"}}

    def usage_limits(self):
        return self.quota_state()["limits"]

    def complete_for_account(self, prompt, history, model, effort, binding, expected_model, expected_effort, *, image_inputs=None, on_progress=None, tools=None):
        self.calls.append({"prompt": prompt, "history": history, "tools": tools})
        steps, self.steps = self.steps, []  # each step happens once; a later message finds nothing left to do
        for action, effect in steps:
            answer = tools.authorize(action)
            if answer.allowed and effect:
                effect()
                tools.finished(action.key, True)
        if self.fail:
            raise ChatError(self.fail)
        return {"answer": "Cambié el saludo.", "model": "claude-prueba", "effort": "default", "usage": None}


class ElfInChatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.base = Path(self.tmp.name).resolve()
        self.store = Store(self.base / "data" / "elf.sqlite3") if (self.base / "data").mkdir() is None else None
        self.store.seed()
        self.target = self.base / "fuera.py"
        self.target.write_text("print('hola')\n", encoding="utf-8")
        self.provider = FakeProvider()
        self.conversation = str(uuid.uuid4())

    def tearDown(self):
        self.tmp.cleanup()

    def chat(self, claude):
        self.claude = claude
        service = ChatService(self.store, providers={"ChatGPT": self.provider, "Claude": claude})
        service.elf.approvals.seconds = 3  # a test never waits a quarter of an hour for an answer
        return service

    def send(self, chat, choices, **changes):
        """Sends a message in «free mode» while «the owner» answers the questions through the same calls the screen makes."""
        request = {"project_id": 1, "conversation_id": self.conversation, "id": str(uuid.uuid4()), "task": "Cambia el saludo de fuera.py a adiós.",
                   "provider": "Automático", "persona": "elfo", **changes}
        seen, pending, done = [], list(choices), threading.Event()

        def carlos():
            while not done.is_set():
                view = (chat.progress(request["id"]).get("elf") or {}).get("permission")
                if view and pending and view["id"] not in [item["id"] for item in seen]:
                    seen.append(view)
                    chat.elf_decision({"request_id": request["id"], "permission_id": view["id"], "choice": pending.pop(0)})
                time.sleep(0.01)
        thread = threading.Thread(target=carlos, daemon=True); thread.start()
        try:
            return request, chat.send(request), seen
        finally:
            done.set(); thread.join(2)

    def edit(self):
        action = elf.Action(elf.WRITE, "Edit", path=str(self.target), old="hola", new="adiós", key="t1")
        return action, lambda: self.target.write_text("print('adiós')\n", encoding="utf-8")

    def test_an_approved_change_is_done_recorded_and_can_be_undone(self):
        chat = self.chat(ElfClaude([self.edit()]))
        request, result, seen = self.send(chat, ["allow"])
        # Auto takes «free mode» to the connection that has tools, and the turn is told what it can do.
        self.assertEqual(result["provider"], "Claude")
        prompt = self.claude.calls[0]["prompt"]
        self.assertIn("Tienes las herramientas de Claude", prompt)
        self.assertIsNotNone(self.claude.calls[0]["tools"])
        self.assertEqual((seen[0]["title"], seen[0]["target"], seen[0]["provider"]), ("Cambiar un archivo", str(self.target), "Claude"))
        self.assertEqual(self.target.read_text(encoding="utf-8"), "print('adiós')\n")
        self.assertEqual(result["actions"], [{"kind": "write", "tool": "Edit", "target": str(self.target), "outcome": "approved", "ok": True}])
        self.assertEqual(result["undo"]["available"], True)
        item = chat.history(1, self.conversation)["items"][1]
        self.assertEqual((item["actions"][0]["outcome"], item["undo"]["available"]), ("approved", True))
        # The question is gone once the answer ends.
        self.assertNotIn("elf", chat.progress(request["id"]))
        # The next turn is told what was done.
        self.send(chat, [], task="¿Qué cambiaste?")
        self.assertIn("Acciones aprobadas y hechas en este turno: Edit " + str(self.target), "\n".join(item["content"] for item in self.claude.calls[1]["history"]))
        report = chat.elf_undo({"request_id": request["id"]})
        self.assertEqual(report["restored"], [str(self.target)])
        self.assertEqual(self.target.read_text(encoding="utf-8"), "print('hola')\n")
        undone = chat.history(1, self.conversation)["items"][1]["undo"]
        self.assertEqual((undone["available"], undone["done"], undone["restored"]), (False, True, 1))
        self.assertEqual(chat.elf_undo({"request_id": request["id"]})["message"], "Esos cambios ya se deshicieron.")

    def test_a_declined_change_is_not_made(self):
        chat = self.chat(ElfClaude([self.edit()]))
        _, result, seen = self.send(chat, ["deny"])
        self.assertEqual(self.target.read_text(encoding="utf-8"), "print('hola')\n")
        self.assertEqual((result["actions"][0]["outcome"], result["undo"]["available"]), ("declined", False))

    def test_an_error_after_a_change_keeps_the_record_instead_of_losing_it(self):
        chat = self.chat(ElfClaude([self.edit()], fail="Se cortó la conexión."))
        _, result, _ = self.send(chat, ["allow"])
        self.assertIn("Claude no terminó esta respuesta: Se cortó la conexión.", result["answer"])
        self.assertEqual((result["actions"][0]["outcome"], result["undo"]["available"]), ("approved", True))
        # With nothing done, the error is an ordinary error.
        chat = self.chat(ElfClaude([], fail="Se cortó la conexión."))
        self.conversation = str(uuid.uuid4())
        with self.assertRaises(ChatError):
            self.send(chat, [])

    def test_a_connection_without_tools_gets_dobbys_hands_not_tools(self):
        chat = self.chat(ElfClaude())
        _, result, _ = self.send(chat, [], provider="ChatGPT")
        self.assertIn("Respondes por ChatGPT, que no tiene herramientas propias; en {{free_mode}} DOBBY es tus manos (modo Autónomo)", self.provider.calls[0]["prompt"])
        self.assertIsNone(result["actions"])
        # And the ordinary chat never opens a session of tools, even with a capable connection.
        self.send(chat, [], provider="Claude", persona="normal")
        self.assertIsNone(self.claude.calls[0]["tools"])

    def test_stop_and_decisions_are_checked(self):
        chat = self.chat(ElfClaude())
        with self.assertRaises(ValueError):
            chat.elf_decision({"request_id": "no-es-uuid", "permission_id": "x", "choice": "allow"})
        with self.assertRaises(ValueError):
            chat.elf_undo({"request_id": str(uuid.uuid4())})
        request = str(uuid.uuid4())
        self.assertEqual(chat.elf_decision({"request_id": request, "permission_id": "x", "choice": "allow"}), {"accepted": False})
        self.assertEqual(chat.elf_stop({"request_id": request}), {"stopping": True})


class ClosingTests(unittest.TestCase):
    def test_closing_dobby_answers_every_waiting_question_detener(self):
        approvals = elf.Approvals(seconds=2)
        results = {}
        threads = [threading.Thread(target=lambda key=key: results.__setitem__(key, approvals.wait(key, {"title": "Ejecutar"})))
                   for key in ("r1", "r2")]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 2
        while approvals.waiting() < 2 and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(approvals.waiting(), 2)
        self.assertEqual(approvals.stop_waiting(), 2)
        for thread in threads:
            thread.join(2)
        self.assertEqual(results, {"r1": "stop", "r2": "stop"})
        self.assertEqual(approvals.waiting(), 0)
        # That answer cannot be followed by a new question.
        self.assertEqual(approvals.wait("r1", {"title": "Otra"}), "stop")
        self.assertEqual(approvals.stop_waiting(), 0)


if __name__ == "__main__":
    unittest.main()
