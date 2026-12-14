"""Conexiones · Herramientas: el catálogo también enciende y apaga, y DOBBY obedece."""
import unittest
import uuid

from test_image_need import DrawingGPT
from test_provider_registry import AutoFixture, FakeClassifier
from workbench import capabilities, claude_client
from workbench.chat import ChatService


class BoardTests(AutoFixture, unittest.TestCase):
    def test_defaults_are_how_dobby_already_worked(self):
        board = {entry["provider"]: {item["id"]: item for item in entry["features"]} for entry in capabilities.board(self.store)["connections"]}
        self.assertEqual(set(board), {"ChatGPT", "Claude", "Gemini", "DOBBY"})
        self.assertTrue(board["ChatGPT"]["web_chat"]["on"] and board["ChatGPT"]["image_chat"]["on"])
        self.assertEqual((board["ChatGPT"]["apps"]["state"], board["ChatGPT"]["apps"]["on"]), ("later", False))
        self.assertIn("plugins", board["ChatGPT"]["apps"]["later"])
        self.assertEqual(board["Claude"]["elf_files"]["state"], "fixed")
        self.assertEqual(capabilities.claude_tools(self.store), claude_client.ELF_TOOLS)

    def test_a_switch_is_kept_shown_as_changed_and_can_go_back(self):
        board = capabilities.set_switch(self.store, "Claude", "elf_commands", False)
        row = next(item for entry in board["connections"] if entry["provider"] == "Claude" for item in entry["features"] if item["id"] == "elf_commands")
        self.assertEqual((row["on"], row["changed"]), (False, True))
        self.assertEqual(capabilities.claude_tools(self.store), ("Read", "Glob", "Grep", "Edit", "Write", "WebFetch", "WebSearch"))
        capabilities.reset(self.store, "Claude")
        self.assertTrue(capabilities.switched_on(self.store, "Claude", "elf_commands"))

    def test_only_real_switches_can_be_changed(self):
        for provider, feature, value in (("ChatGPT", "apps", True), ("Claude", "elf_files", False), ("Nadie", "x", True), ("ChatGPT", "web_chat", "sí")):
            with self.assertRaises(ValueError):
                capabilities.set_switch(self.store, provider, feature, value)


class ObeyTests(AutoFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.gpt = DrawingGPT()
        self.reader = FakeClassifier("General", "light")
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt, "Claude": self.claude}, classifier=self.reader)

    def test_images_switched_off_are_not_made_and_the_card_says_who_turned_them_off(self):
        capabilities.set_switch(self.store, "ChatGPT", "image_chat", False)
        result = self.chat.send(self.spec("genera una imagen de un elfo con laptop"))
        self.assertFalse(self.gpt.calls[-1]["image_generation"])
        self.assertIn("generar imágenes ({{owner}} lo apagó)", self.gpt.calls[-1]["prompt"])
        self.assertIn("apagaste «Crear imágenes» de ChatGPT en Conexiones", result["image"]["missing"])

    def test_turning_off_the_automatic_detection_leaves_only_asking_in_words(self):
        capabilities.set_switch(self.store, "DOBBY", "auto_web", False)
        self.reader.web = True
        self.chat.send(self.spec("¿ubicas Muse, la IA de Meta?"))
        self.assertFalse(self.gpt.calls[-1]["web_search"])
        self.chat.send(self.spec("busca en internet qué es Muse de Meta"))
        self.assertTrue(self.gpt.calls[-1]["web_search"])

    def test_without_auto_image_nothing_is_drawn(self):
        capabilities.set_switch(self.store, "DOBBY", "auto_image", False)
        self.chat.send(self.spec("genera una imagen de un elfo con laptop"))
        self.assertFalse(self.gpt.calls[-1]["image_generation"])

    def test_the_card_says_how_much_quota_is_left_and_whether_ollama_is_on(self):
        self.reader.status = lambda: "apagado"
        self.chat.send(self.spec("hola, ¿qué tal?"))
        self.assertRegex(self.gpt.calls[-1]["prompt"], r"Ahora mismo: a ChatGPT le queda \d+ % de su cuota; el modelo local \(Ollama\) que lee los mensajes está apagado; DOBBY usa reglas de palabras\.")


class ClaudeToolsTests(unittest.TestCase):
    def test_the_program_gets_only_the_tools_left_on(self):
        args = claude_client.cli_arguments("claude.exe", tools=("Read", "Glob", "Grep", "Edit", "Write", "Rm"))
        self.assertEqual(args[args.index("--tools") + 1], "Read,Glob,Grep,Edit,Write")
        self.assertEqual(claude_client.cli_arguments("claude.exe", tools=True)[claude_client.cli_arguments("claude.exe", tools=True).index("--tools") + 1],
                         ",".join(claude_client.ELF_TOOLS))


class RatingTests(AutoFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.chat = ChatService(self.store, providers={"ChatGPT": DrawingGPT(), "Claude": self.claude}, classifier=FakeClassifier("General", "light"))

    def test_a_rating_is_kept_with_the_answer_and_counted_per_connection(self):
        result = self.chat.send(self.spec("dame una idea de nombre"))
        answer = self.chat.history(1, result["conversation_id"])["items"][-1]
        self.assertIsNone(answer["rating"])
        self.chat.rate({"project_id": 1, "message_id": answer["id"], "rating": "down", "should_be": "Claude"})
        answer = self.chat.history(1, result["conversation_id"])["items"][-1]
        self.assertEqual(answer["rating"], {"value": "down", "should_be": "Claude"})
        self.assertEqual(self.chat.app_usage()["by_provider"]["ChatGPT"]["ratings"], {"up": 0, "down": 1, "should_be": {"Claude": 1}})
        self.chat.rate({"project_id": 1, "message_id": answer["id"], "rating": None})
        self.assertIsNone(self.chat.history(1, result["conversation_id"])["items"][-1]["rating"])

    def test_bad_ratings_are_refused(self):
        result = self.chat.send(self.spec("dame una idea de nombre"))
        items = self.chat.history(1, result["conversation_id"])["items"]
        for data in ({"project_id": 1, "message_id": items[-1]["id"], "rating": "up", "should_be": "Claude"},
                     {"project_id": 1, "message_id": items[-1]["id"], "rating": "meh"}):
            with self.assertRaises(ValueError):
                self.chat.rate(data)
        with self.assertRaises(Exception):
            self.chat.rate({"project_id": 1, "message_id": items[0]["id"], "rating": "up"})  # Your own message is not rated.


if __name__ == "__main__":
    unittest.main()
