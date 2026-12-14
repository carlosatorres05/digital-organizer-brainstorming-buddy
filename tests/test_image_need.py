"""Mensajes que piden una imagen: reglas locales, ChatGPT la crea y DOBBY la guarda en el chat."""
import unittest

from test_codex_web_configuration import PNG
from test_provider_registry import AutoFixture, FakeClassifier
from test_web_need import SearchingGPT
from workbench import image_need
from workbench.chat import ChatService


class DrawingGPT(SearchingGPT):
    image_chat = True

    def complete(self, prompt, history, model, effort, *, image_generation=False, **options):
        answer = super().complete(prompt, history, model, effort, **options)
        self.calls[-1]["image_generation"] = image_generation
        if image_generation:
            answer.update(answer="Listo, un elfo con laptop.", generated_images=[{"data": PNG, "mime_type": "image/png", "suffix": ".png", "revised_prompt": "{{free_mode}}"}])
        return answer


class RuleTests(unittest.TestCase):
    def test_asking_for_a_picture_counts(self):
        for text in ("genera una imagen de un elfo con laptop", "hazme una foto para mi post del Green Belt", "crea un logo para Rhythm Runner", "dibuja un gato"):
            self.assertTrue(image_need.asks(text), text)

    def test_talking_about_a_picture_does_not(self):
        for text in ("qué ves en esta imagen adjunta", "haz un svg de un círculo", "explícame qué es una imagen vectorial",
                     "crea el código para mostrar una imagen", "dame ideas para la portada"):
            self.assertFalse(image_need.asks(text), text)


class RoutingTests(AutoFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.gpt = DrawingGPT()
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt, "Claude": self.claude}, classifier=FakeClassifier("Escritura", "light"))

    def test_chatgpt_draws_it_and_the_picture_is_kept_with_the_answer(self):
        result = self.chat.send(self.spec("genera una imagen de un elfo con laptop para mi post"))
        self.assertEqual(result["provider"], "ChatGPT")
        self.assertIn("para crear la imagen", result["reason"])
        call = self.gpt.calls[-1]
        self.assertEqual((call["image_generation"], call["web_search"]), (True, False))
        self.assertIn("generar imágenes (DOBBY ya lo activó para este mensaje)", call["prompt"])
        saved = self.chat.history(1, result["conversation_id"])["items"][-1]
        self.assertEqual(saved["image"]["made"], 1)
        self.assertEqual(saved["images"][0]["mime_type"], "image/png")
        self.assertIn("/content?project_id=1", saved["images"][0]["content_url"])

    def test_without_room_on_chatgpt_the_ai_says_it_cannot_draw(self):
        self.low_gpt()
        result = self.chat.send(self.spec("genera una imagen de un elfo con laptop"))
        self.assertNotEqual(result["provider"], "ChatGPT")
        self.assertIn("Nota de DOBBY: este mensaje pide una imagen", self.claude.calls[-1]["prompt"])
        self.assertIn("menos del 10 %", result["image"]["missing"])
        self.assertEqual(result["images"], [])

    def test_an_ordinary_message_draws_nothing(self):
        self.chat.send(self.spec("redacta un correo para avisar que llegaré tarde"))
        self.assertFalse(self.gpt.calls[-1]["image_generation"])
        self.assertIn("En este mensaje no puedes: buscar en internet; generar imágenes", self.gpt.calls[-1]["prompt"])


if __name__ == "__main__":
    unittest.main()
