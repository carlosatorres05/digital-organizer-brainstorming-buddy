"""Configuración que expone búsqueda web sin reactivar las otras herramientas."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_chat import FakeRpc
from workbench.chat import ChatError
from workbench.codex_client import CodexClient, DISABLED_FEATURES, JsonRpcProcess


class SearchRpc(FakeRpc):
    def call(self, method, params, timeout=None):
        result = super().call(method, params, timeout)
        if method == "turn/start":
            self.events[:0] = [{"method": "item/started", "params": {"threadId": "test-thread", "turnId": "test-turn",
                                "item": {"id": "web", "type": "webSearch", "query": "PLC Hull"}}}]
        return result


PNG = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


class ImageRpc(FakeRpc):
    def call(self, method, params, timeout=None):
        result = super().call(method, params, timeout)
        if method == "turn/start":
            ids = {"threadId": "test-thread", "turnId": "test-turn"}
            self.events[:0] = [{"method": "item/started", "params": {**ids, "item": {"id": "img", "type": "imageGeneration", "status": "in_progress"}}},
                               {"method": "item/completed", "params": {**ids, "item": {"id": "img", "type": "imageGeneration", "status": "completed",
                                "result": PNG, "revisedPrompt": "Un elfo con laptop"}}}]
        return result


class ImageConfigurationTests(unittest.TestCase):
    def test_an_image_message_turns_on_only_image_generation_and_returns_the_picture(self):
        from workbench.codex_client import IMAGE_INSTRUCTIONS
        rpc = ImageRpc()
        result = CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: rpc).complete("Dibuja", [], image_generation=True)
        thread = next(params for method, params in rpc.calls if method == "thread/start")
        self.assertEqual(set(thread["config"]["features"]), set(DISABLED_FEATURES) - {"image_generation"})
        self.assertEqual((thread["baseInstructions"], thread["config"]["web_search"]), (IMAGE_INSTRUCTIONS, "disabled"))
        self.assertEqual([(item["mime_type"], item["data"], item["revised_prompt"]) for item in result["generated_images"]], [("image/png", PNG, "Un elfo con laptop")])

    def test_an_image_in_an_ordinary_message_is_refused(self):
        with self.assertRaises(ChatError):
            CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: ImageRpc()).complete("Hola", [])

    def test_only_real_pictures_are_kept(self):
        from workbench.codex_client import generated_picture
        self.assertIsNone(generated_picture({"type": "imageGeneration", "status": "completed", "result": "bm8gZXMgdW5hIGltYWdlbg=="}))
        self.assertIsNone(generated_picture({"type": "imageGeneration", "status": "failed", "result": PNG}))
        self.assertEqual(generated_picture({"type": "imageGeneration", "result": "data:image/png;base64," + PNG})["suffix"], ".png")

    def test_the_image_process_leaves_only_image_generation_on(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as folder:
            with patch("workbench.codex_client.subprocess.Popen") as launch, patch("workbench.codex_client.threading.Thread"):
                with JsonRpcProcess(folder, executable="fake-codex.exe", images=True):
                    pass
            args = launch.call_args.args[0]
            disabled = {args[index + 1] for index, value in enumerate(args[:-1]) if value == "--disable"}
            self.assertEqual(disabled, set(DISABLED_FEATURES) - {"image_generation"})


class WebConfigurationTests(unittest.TestCase):
    def test_job_search_keeps_code_mode_surface_but_restricts_every_other_tool(self):
        rpc = SearchRpc()
        result = CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: rpc).complete("Busca", [], web_search=True)
        thread = next(params for method, params in rpc.calls if method == "thread/start")
        self.assertEqual(result["web_searches"], 1)
        self.assertEqual(thread["config"]["web_search"], "live")
        self.assertEqual(set(thread["config"]["features"]), set(DISABLED_FEATURES) - {"code_mode", "code_mode_host"})
        self.assertTrue(all(value is False for value in thread["config"]["features"].values()))
        self.assertEqual(thread["config"]["mcp_servers"], {"inherited": {"enabled": False}})
        self.assertEqual(thread["sandbox"], "read-only")
        self.assertEqual(thread["approvalPolicy"], "never")
        self.assertEqual(thread["environments"], [])

    def test_the_chat_search_uses_chat_instructions_and_the_job_search_keeps_its_own(self):
        from workbench.codex_client import CHAT_SEARCH_INSTRUCTIONS, SEARCH_INSTRUCTIONS
        for purpose, expected in (("chat", CHAT_SEARCH_INSTRUCTIONS), ("empleo", SEARCH_INSTRUCTIONS)):
            rpc = SearchRpc()
            CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: rpc).complete("Busca", [], web_search=True, web_purpose=purpose)
            thread = next(params for method, params in rpc.calls if method == "thread/start")
            self.assertEqual((thread["baseInstructions"], thread["config"]["web_search"]), (expected, "live"))

    def test_normal_chat_still_disables_code_mode_and_web(self):
        rpc = FakeRpc()
        CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: rpc).complete("Hola", [])
        thread = next(params for method, params in rpc.calls if method == "thread/start")
        self.assertEqual(thread["config"]["web_search"], "disabled")
        self.assertEqual(set(thread["config"]["features"]), set(DISABLED_FEATURES))
        self.assertTrue(all(value is False for value in thread["config"]["features"].values()))

    def test_process_flags_match_the_thread_configuration_for_both_modes(self):
        for mode in ("disabled", "live"):
            with self.subTest(mode=mode), TemporaryDirectory(dir=Path(__file__).parent) as folder:
                with patch("workbench.codex_client.subprocess.Popen") as launch, patch("workbench.codex_client.threading.Thread"):
                    with JsonRpcProcess(folder, executable="fake-codex.exe", web_search=mode):
                        pass
                args = launch.call_args.args[0]
                disabled = {args[index + 1] for index, value in enumerate(args[:-1]) if value == "--disable"}
                expected = set(DISABLED_FEATURES) - ({"code_mode", "code_mode_host"} if mode == "live" else set())
                self.assertEqual(disabled, expected)
                self.assertIn('web_search="' + mode + '"', args)
                self.assertIn('sandbox_mode="read-only"', args)
                self.assertFalse(launch.call_args.kwargs["shell"])
                self.assertNotIn("--strict-config", args)
                self.assertIn("computer_use", disabled)

    def test_computer_use_requires_the_cli_to_recognize_the_desktop_settings(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as folder:
            with patch("workbench.codex_client.subprocess.Popen") as launch, patch("workbench.codex_client.threading.Thread"):
                with JsonRpcProcess(folder, executable="fake-codex.exe", file_tools=True, computer=True):
                    pass
            args = launch.call_args.args[0]
            self.assertIn("--strict-config", args)
            self.assertIn('approval_policy="on-request"', args)
            self.assertIn('sandbox_mode="read-only"', args)

    def test_web_mode_still_rejects_a_non_web_execution_event(self):
        rpc = FakeRpc(tool=True)
        with self.assertRaises(ChatError):
            CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: rpc).complete("Busca", [], web_search=True)
        self.assertTrue(rpc.closed)


if __name__ == "__main__":
    unittest.main()
