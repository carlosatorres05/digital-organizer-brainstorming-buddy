import base64
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from workbench.chat import ChatError, auto_model  # noqa: E402
from workbench.gemini_client import AcpProcess, GeminiClient, acp_environment, acp_usage, catalog, session_settings  # noqa: E402

AGENT = str(Path(__file__).resolve().parent / "fake_acp_agent.py")


def picture():
    from PIL import Image
    stream = io.BytesIO()
    Image.new("RGB", (3, 2), "teal").save(stream, format="PNG")
    return stream.getvalue()


class GeminiClientTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = Path(self.tmp.name) / "sent.jsonl"
        self.runtime = Path(self.tmp.name) / "runtime"

    def client(self, mode="normal", start=None):
        values = {"FAKE_ACP_MODE": mode, "FAKE_ACP_LOG": str(self.log)}
        if start:
            values["FAKE_ACP_START"] = start
        environment = patch.dict(os.environ, values)
        environment.start()
        self.addCleanup(environment.stop)
        return GeminiClient(self.runtime, transport_factory=lambda: AcpProcess(self.runtime, command=[sys.executable, AGENT]))

    def sent(self):
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def test_effort_variants_become_one_model_with_its_efforts(self):
        config = self.client().config()
        self.assertTrue(config["available"])
        self.assertEqual(config["auth_type"], "google_ai_subscription")
        rows = {row["id"]: row for row in config["models"]}
        self.assertEqual(rows["gemini-3.8-flash"]["name"], "Gemini 3.8 Flash")
        self.assertEqual(rows["gemini-3.8-flash"]["efforts"], ["low", "medium", "high"])
        self.assertEqual(rows["gemini-3.8-flash"]["default_effort"], "medium")
        self.assertEqual(rows["gemini-3.1-pro"]["efforts"], ["low", "high"])
        self.assertEqual(rows["gemini-3.1-pro"]["default_effort"], "low")
        self.assertEqual(rows["gemini-3.8-flash-lite"]["efforts"], ["default"])
        self.assertEqual(config["default_model"], "gemini-3.8-flash")
        self.assertEqual([rows[key]["tier"] for key in ("gemini-3.8-flash-lite", "gemini-3.8-flash", "gemini-3.1-pro")], ["light", "normal", "heavy"])

    def test_the_session_offers_no_files_terminal_or_servers(self):
        self.client().config()
        initialize, new = self.sent()[:2]
        self.assertEqual(initialize["params"]["clientCapabilities"], {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False})
        self.assertEqual(new["params"]["mcpServers"], [])
        self.assertEqual(new["params"]["cwd"], str(self.runtime.resolve()))

    def test_an_answer_streams_thinking_and_refuses_every_tool(self):
        seen = []
        result = self.client().complete("Hola", [{"role": "user", "content": "antes"}], on_progress=lambda text, thought=None: seen.append(text))
        self.assertEqual(result["answer"], "Hola desde Gemini.")
        self.assertEqual((result["model"], result["effort"]), ("gemini-3.8-flash", "medium"))
        self.assertEqual(result["thought"], "**Revisando la pregunta**\nPienso en la respuesta.")
        self.assertIn("Gemini está pensando: Revisando la pregunta", seen)
        self.assertIn("Gemini pidió usar una herramienta; DOBBY no lo permite.", seen)
        self.assertEqual(result["usage"], {"totalTokens": 1300, "inputTokens": 1200, "outputTokens": 60,
                                           "reasoningOutputTokens": 40, "cachedInputTokens": 900})
        messages = self.sent()
        permission = next(item for item in messages if item.get("id") == 900)
        self.assertEqual(permission["result"], {"outcome": {"outcome": "selected", "optionId": "no"}})
        files = next(item for item in messages if item.get("id") == 901)
        self.assertEqual(files["error"]["code"], -32601)
        prompt = next(item for item in messages if item.get("method") == "session/prompt")["params"]["prompt"][0]["text"]
        self.assertIn("Responde únicamente con texto", prompt)
        self.assertIn('"antes"', prompt)
        self.assertNotIn("set_config_option", [item.get("method") for item in messages])

    def test_a_chosen_model_and_effort_are_set_and_confirmed(self):
        result = self.client().complete("Hola", [], "gemini-3.1-pro", "high")
        self.assertEqual((result["model"], result["effort"]), ("gemini-3.1-pro", "high"))
        change = next(item for item in self.sent() if item.get("method") == "session/set_config_option")
        self.assertEqual(change["params"], {"sessionId": "s1", "configId": "model", "value": "gemini-3.1-pro-high"})

    def test_an_unknown_model_or_effort_is_never_replaced(self):
        client = self.client()
        with self.assertRaises(ChatError):
            client.complete("Hola", [], "gemini-9-ultra", "Automático")
        with self.assertRaises(ChatError):
            client.complete("Hola", [], "gemini-3.1-pro", "medium")
        self.assertNotIn("session/prompt", [item.get("method") for item in self.sent()])

    def test_a_separate_thinking_setting_is_used_as_the_effort(self):
        client = self.client("thinking")
        rows = {row["id"]: row for row in client.config()["models"]}
        self.assertEqual(rows["gemini-x-pro"]["efforts"], ["low", "medium", "high"])
        result = client.complete("Hola", [], "gemini-x-flash", "high")
        self.assertEqual((result["model"], result["effort"]), ("gemini-x-flash", "high"))
        changes = [item["params"] for item in self.sent() if item.get("method") == "session/set_config_option"]
        self.assertEqual([(item["configId"], item["value"]) for item in changes], [("model", "gemini-x-flash"), ("thinking", "high")])

    def test_a_model_change_during_the_answer_is_not_presented(self):
        with self.assertRaises(ChatError) as caught:
            self.client("switch").complete("Hola", [])
        self.assertIn("cambió de modelo", str(caught.exception))

    def test_without_sign_in_it_asks_to_log_in(self):
        config = self.client("auth").config()
        self.assertFalse(config["available"])
        self.assertTrue(config["needs_login"])
        self.assertIn("instalar-gemini.cmd", config["message"])

    def test_reaching_the_limit_says_so(self):
        with self.assertRaises(ChatError) as caught:
            self.client("quota").complete("Hola", [])
        self.assertEqual(caught.exception.status, 429)

    def test_the_older_models_field_is_understood(self):
        config = self.client("legacy").config()
        self.assertEqual([row["id"] for row in config["models"]], ["gemini-old"])
        answer = self.client("legacy").complete("Hola", [])
        self.assertEqual(answer["model"], "gemini-old")
        self.assertIsNone(answer["usage"])  # Without a token report it stays unknown, not zero.

    def test_invalid_images_never_start_the_agent(self):
        for inputs in ([{"id": "x"}], [{"type": "image", "url": "https://example.com/a.png"}], [{"type": "image", "url": "data:image/png;base64,***"}]):
            with self.assertRaises(ChatError) as caught:
                self.client().complete("Hola", [], image_inputs=inputs)
            self.assertEqual(caught.exception.status, 400)
        self.assertFalse(self.log.exists())

    def test_attached_images_travel_as_acp_image_blocks_when_the_agent_accepts_them(self):
        self.assertTrue(all(row["input_modalities"] == ["text", "image"] for row in self.client().config()["models"]))
        self.log.unlink()
        raw = picture()
        seen = []
        answer = self.client().complete("Describe la captura.", [], on_progress=lambda text, thought=None: seen.append(text),
                                        image_inputs=[{"type": "image", "url": "data:image/png;base64," + base64.b64encode(raw).decode()}])
        self.assertEqual(answer["answer"], "Hola desde Gemini.")
        prompt = next(item for item in self.sent() if item.get("method") == "session/prompt")["params"]["prompt"]
        self.assertEqual([block["type"] for block in prompt], ["text", "image"])
        self.assertTrue(prompt[0]["text"].endswith("Describe la captura."))
        self.assertEqual(prompt[1], {"type": "image", "mimeType": "image/png", "data": base64.b64encode(raw).decode()})
        self.assertEqual(seen[0], "Gemini está mirando tus imágenes…")

    def test_an_agent_that_does_not_announce_images_never_receives_them(self):
        self.assertTrue(all(row["input_modalities"] == ["text"] for row in self.client("textonly").config()["models"]))
        self.log.unlink()
        with self.assertRaises(ChatError) as caught:
            self.client("textonly").complete("Hola", [], image_inputs=[{"type": "image", "url": "data:image/png;base64," + base64.b64encode(picture()).decode()}])
        self.assertEqual(caught.exception.status, 400)
        self.assertFalse(any(item.get("method") == "session/prompt" for item in self.sent()))
        self.assertEqual(self.client("textonly").complete("Hola", [])["answer"], "Hola desde Gemini.")

    def test_without_the_program_it_says_how_to_install(self):
        client = GeminiClient(self.runtime)
        with patch("workbench.gemini_client.shutil.which", return_value=None), patch("pathlib.Path.is_file", return_value=False):
            config = client.config()
        self.assertFalse(config["available"])
        self.assertFalse(config["installed"])

    def test_the_plan_usage_is_reported_as_unknown_not_zero(self):
        limits = self.client().usage_limits()
        self.assertFalse(limits["available"])
        self.assertEqual(limits["buckets"], [])
        self.assertIn("/usage", limits["message"])

    def test_only_the_personal_sign_in_reaches_the_program(self):
        environment = acp_environment({"PATH": "x", "GEMINI_API_KEY": "k", "GOOGLE_API_KEY": "k", "AGY_ADC_AUTH": "true", "GOOGLE_APPLICATION_CREDENTIALS": "f"})
        self.assertEqual(environment, {"PATH": "x"})

    def test_only_gemini_models_are_offered_as_in_the_real_session(self):
        config = self.client("antigravity").config()
        rows = {row["id"]: row for row in config["models"]}
        self.assertEqual(list(rows), ["gemini-4-argon", "gemini-3.8-flash"])  # Claude and GPT-OSS stay out.
        self.assertEqual(config["default_model"], "gemini-4-argon")
        self.assertEqual((rows["gemini-4-argon"]["tier"], rows["gemini-3.8-flash"]["tier"]), ("heavy", "normal"))
        self.assertEqual(rows["gemini-4-argon"]["efforts"], ["low", "medium", "high"])
        result = self.client("antigravity").complete("Hola", [], "gemini-3.8-flash", "low")
        self.assertEqual((result["model"], result["effort"]), ("gemini-3.8-flash", "low"))
        changes = [(item["params"]["configId"], item["params"]["value"]) for item in self.sent() if item.get("method") == "session/set_config_option"]
        self.assertEqual(changes, [("model", "gemini-3.8-flash"), ("thought_level", "low")])

    def test_a_claude_model_left_in_antigravity_is_not_used(self):
        client = self.client("antigravity", start="claude-opus-5-5")
        self.assertEqual(client.config()["default_model"], "gemini-4-argon")
        self.assertEqual(client.complete("Hola", [])["model"], "gemini-4-argon")
        self.assertIn(("model", "gemini-4-argon"), [(item["params"]["configId"], item["params"]["value"])
                                                   for item in self.sent() if item.get("method") == "session/set_config_option"])

    def test_auto_picks_the_closest_level_and_never_jumps_to_the_largest(self):
        gemini = {"default_model": "gemini-4-argon", "models": [{"id": "gemini-4-argon", "tier": "heavy"}, {"id": "gemini-3.8-flash", "tier": "normal"}]}
        self.assertEqual([auto_model(gemini, weight) for weight in ("light", "normal", "heavy")], ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-4-argon"])
        untiered = {"default_model": "gpt", "models": [{"id": "gpt", "tier": None}]}
        self.assertEqual(auto_model(untiered, "heavy"), "gpt")

    def test_incomplete_token_reports_are_not_shown(self):
        self.assertIsNone(acp_usage({"inputTokens": 5}))
        self.assertIsNone(acp_usage({"totalTokens": -1}))
        self.assertEqual(acp_usage({"totalTokens": 7, "outputTokens": "3"}), {"totalTokens": 7})

    def test_settings_without_models_are_rejected(self):
        self.assertIsNone(session_settings({"configOptions": [{"id": "mode", "category": "mode", "options": []}]}))
        models, default, _ = catalog({"values": [{"value": "a", "name": "A"}], "current": "b", "thinking": None})
        self.assertIsNone(default)


if __name__ == "__main__":
    unittest.main()
