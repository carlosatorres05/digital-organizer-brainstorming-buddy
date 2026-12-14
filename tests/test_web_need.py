"""Mensajes que necesitan internet: reglas locales, modelo local y destino con búsqueda web."""
import unittest

from test_provider_registry import AutoFixture, FakeClassifier
from test_chat import FakeProvider
from workbench import web_need
from workbench.chat import ChatService


class SearchingGPT(FakeProvider):
    web_chat = True

    def complete(self, prompt, history, model, effort, *, image_inputs=None, web_search=False, web_purpose="empleo", **ignored):
        answer = super().complete(prompt, history, model, effort, image_inputs=image_inputs)
        self.calls[-1].update(web_search=web_search, web_purpose=web_purpose)
        if web_search:
            answer.update(web_searches=2, web_queries=["Meta Muse", "Muse Spark Meta"])
        return answer


class WebClassifier(FakeClassifier):
    def __init__(self, web):
        super().__init__("General", "light")
        self.web = web

    def classify(self, text):
        result = super().classify(text)
        if result is not None and self.web is not None:
            result["web"] = self.web
        return result


class RuleTests(unittest.TestCase):
    def test_asking_to_search_always_counts(self):
        for text in ("busca en internet qué es Muse", "checa en google si abre mañana", "https://meta.ai qué es esto"):
            self.assertEqual(web_need.decide(text, "General", {"web": False, "model": "m"}), (True, "lo pediste"))

    def test_the_local_model_decides_when_nobody_asked(self):
        self.assertTrue(web_need.decide("¿te suena Muse?", "General", {"web": True, "model": "m"})[0])
        self.assertFalse(web_need.decide("¿ubicas Muse?", "General", {"web": False, "model": "m"})[0])

    def test_without_the_model_the_words_decide(self):
        self.assertTrue(web_need.decide("o sea pero ubicas muse o no??", "General")[0])
        self.assertTrue(web_need.decide("cuánto cuesta el iphone 18", "General")[0])
        for text in ("explícame la fotosíntesis", "hola qué tal", "qué es Gemini de Google", "sube esto a google drive"):
            self.assertFalse(web_need.decide(text, "General")[0], text)

    def test_his_own_chats_code_and_files_are_not_searched_online(self):
        self.assertFalse(web_need.decide("busca en mis chats lo de muse", "General", {"web": True, "model": "m"})[0])
        self.assertFalse(web_need.decide("arregla el precio que sale mal en mi código", "Desarrollo")[0])


class RoutingTests(AutoFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.gpt = SearchingGPT()
        self.reader = WebClassifier(True)
        self.chat = ChatService(self.store, providers={"ChatGPT": self.gpt, "Claude": self.claude}, classifier=self.reader)

    def test_a_question_about_something_new_goes_to_chatgpt_with_web_search(self):
        result = self.chat.send(self.spec("oye ¿ubicas Muse, la IA de Meta?"))
        self.assertEqual(result["provider"], "ChatGPT")
        self.assertIn("para buscar en internet", result["reason"])
        self.assertEqual((self.gpt.calls[-1]["web_search"], self.gpt.calls[-1]["web_purpose"]), (True, "chat"))
        self.assertEqual(result["web"]["searches"], 2)
        self.assertIn("modelo local", result["web"]["reason"])
        history = self.chat.history(1, result["conversation_id"])["items"][-1]
        self.assertEqual(history["web"]["queries"], ["Meta Muse", "Muse Spark Meta"])

    def test_a_stable_question_does_not_search(self):
        self.reader.web = False
        self.chat.send(self.spec("explícame cómo funciona la memoria RAM"))
        self.assertFalse(self.gpt.calls[-1]["web_search"] if self.gpt.calls else False)

    def test_without_room_on_chatgpt_the_ai_is_told_it_cannot_search(self):
        self.low_gpt()
        result = self.chat.send(self.spec("busca en internet qué es Muse de Meta"))
        self.assertEqual(result["provider"], "Claude")
        self.assertIn("Nota de DOBBY", self.claude.calls[-1]["prompt"])
        self.assertIn("menos del 10 %", result["web"]["missing"])

    def test_a_connection_chosen_by_hand_is_respected(self):
        result = self.chat.send(self.spec("busca en internet qué es Muse de Meta", provider="Claude"))
        self.assertEqual(result["provider"], "Claude")
        self.assertIn("elegiste Claude a mano", result["web"]["missing"])

    def test_a_short_follow_up_after_a_search_keeps_searching(self):
        first = self.spec("oye ¿ubicas Muse, la IA de Meta?")
        self.chat.send(first)
        self.reader.web = None
        result = self.chat.send(self.spec("y eso cuánto sale", conversation_id=first["conversation_id"]))
        self.assertEqual(result["web"]["reason"], "continúa una respuesta que buscó en internet")
        self.assertTrue(self.gpt.calls[-1]["web_search"])

    def test_programming_that_needs_the_internet_is_divided_in_two(self):
        self.reader.mode = "Desarrollo"
        result = self.chat.send(self.spec("haz un script que publique en Instagram con su API actual"))
        self.assertEqual(result["provider"], "Claude")
        self.assertIn("Dividido en dos: ChatGPT busca en internet y Claude programa", result["reason"])
        self.assertEqual((self.gpt.calls[-1]["web_search"], self.gpt.calls[-1]["web_purpose"]), (True, "chat"))
        self.assertIn("Claude", self.gpt.calls[-1]["prompt"])
        self.assertIn("Lo que ChatGPT encontró en internet", self.claude.calls[-1]["prompt"])
        self.assertEqual((result["web"]["helper"]["provider"], result["web"]["searches"], result["web"]["missing"]), ("ChatGPT", 2, None))
        history = self.chat.history(1, result["conversation_id"])["items"][-1]
        self.assertEqual(history["web"]["helper"]["provider"], "ChatGPT")

    def test_without_room_on_claude_chatgpt_searches_and_programs_in_one_answer(self):
        self.reader.mode = "Desarrollo"
        self.claude.usage_limits = lambda: __import__("test_provider_registry").claude_limits(5, 5)
        result = self.chat.send(self.spec("haz un script que publique en Instagram con su API actual"))
        self.assertEqual(result["provider"], "ChatGPT")
        self.assertIn("puede buscar y programar", result["reason"])
        self.assertTrue(self.gpt.calls[-1]["web_search"])
        self.assertEqual(self.claude.calls, [])

    def test_a_failed_search_does_not_stop_the_programming(self):
        self.reader.mode = "Desarrollo"
        def broken(*args, **kwargs):
            raise RuntimeError("sin red")
        self.gpt.complete = broken
        result = self.chat.send(self.spec("haz un script que publique en Instagram con su API actual"))
        self.assertEqual(result["provider"], "Claude")
        self.assertIn("Nota de DOBBY", self.claude.calls[-1]["prompt"])
        self.assertIn("falló", result["web"]["missing"])

    def test_programming_without_internet_is_not_divided(self):
        self.reader.mode, self.reader.web = "Desarrollo", False
        result = self.chat.send(self.spec("arregla el error de esta función de Python"))
        self.assertEqual(result["provider"], "Claude")
        self.assertIsNone(result["web"])
        self.assertEqual(self.gpt.calls, [])

    def test_elfo_libre_keeps_its_own_routing(self):
        packet = self.chat._prepare_request(self.chat._request(self.spec("busca en internet qué es Muse", persona="elfo")))
        self.assertNotIn("web", packet)


if __name__ == "__main__":
    unittest.main()
