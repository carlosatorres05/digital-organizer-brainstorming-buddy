"""A chat stays together when the owner answers what an AI asked, or another AI takes over (0.1.60)."""
import unittest
import uuid

from test_provider_registry import AutoFixture
from workbench.chat import reply_note, waiting_on_carlos, who_answered


class ThreadTests(AutoFixture, unittest.TestCase):
    def gpt_says(self, text):
        original = self.gpt.complete
        def answer(*args, **kwargs):
            return {**original(*args, **kwargs), "answer": text}
        self.gpt.complete = answer

    def test_answering_what_the_ai_asked_stays_with_that_ai_and_it_is_told_what_it_answers(self):
        self.gpt_says("Te dejo dos ideas.\n\n¿Quieres que te lo programe en Python?")
        chat = str(uuid.uuid4())
        self.assertEqual(self.chat.send(self.spec("Dame dos ideas para organizar mis notas.", conversation_id=chat))["provider"], "ChatGPT")
        # «Escribe la función» alone would go to Claude (Desarrollo), but it answers ChatGPT's question.
        reply = self.chat.send(self.spec("Sí, escribe la función en Python", conversation_id=chat))
        self.assertEqual(reply["provider"], "ChatGPT")
        self.assertIn("Sigue ChatGPT porque le respondes a lo que te preguntó.", reply["reason"])
        prompt = self.gpt.calls[-1]["prompt"]
        self.assertIn("la respuesta anterior de este chat la dio ChatGPT y terminó esperando a {{owner}}: «¿Quieres que te lo programe en Python?»", prompt)

    def test_a_new_task_goes_where_auto_says_and_that_ai_reads_who_wrote_each_answer(self):
        chat = str(uuid.uuid4())
        self.chat.send(self.spec("Dame dos ideas para organizar mis notas.", conversation_id=chat))
        reply = self.chat.send(self.spec("Escribe una función en Python para sumar valores.", conversation_id=chat))
        self.assertEqual(reply["provider"], "Claude")
        history = self.claude.calls[-1]["history"]
        self.assertEqual([(item["role"], item.get("respondió")) for item in history], [("user", None), ("assistant", "ChatGPT")])
        self.assertNotIn("Contexto de DOBBY", self.claude.calls[-1]["prompt"])

    def test_older_turns_still_reach_the_ai_in_one_line_each(self):
        chat = str(uuid.uuid4())
        for index in range(7):
            self.chat.send(self.spec(f"Mensaje número {index} sobre mis notas.", conversation_id=chat, provider="ChatGPT"))
        history = self.gpt.calls[-1]["history"]
        self.assertEqual(len(history), 11)  # One line per older message, then the ten latest in full.
        self.assertEqual(history[0]["role"], "resumen")
        self.assertIn("{{owner}}: Mensaje número 0 sobre mis notas.\nChatGPT: Respuesta de prueba", history[0]["content"])
        self.assertNotIn("Mensaje número 1", history[0]["content"])
        self.assertEqual([item["role"] for item in history[1:3]], ["user", "assistant"])

    def test_what_counts_as_waiting_for_carlos_and_what_the_next_ai_is_told(self):
        self.assertTrue(waiting_on_carlos({"answer": "Dejé la primera pieza.\n\nDime si sigo con ChatGPT como generador."}))
        self.assertTrue(waiting_on_carlos({"answer": "Me detengo aquí.", "actions": [{"tool": "Bash", "target": "python -m unittest", "outcome": "unanswered"}]}))
        self.assertFalse(waiting_on_carlos({"answer": "¿Qué es una función? Un bloque con nombre.\n\nListo, ya quedó."}))
        self.assertFalse(waiting_on_carlos({}))
        self.assertEqual(who_answered({"provider": "Gemini"}), "Gemini")
        note = reply_note({"provider": "Claude", "persona": "elfo", "answer": "Dejé la primera pieza.\n\nDime si sigo con ChatGPT.",
                           "actions": [{"tool": "Bash", "target": "python -m unittest tests.test_pet_maker", "outcome": "unanswered"},
                                       {"tool": "Edit", "target": "app.py", "outcome": "approved"}]})
        self.assertIn("la dio Claude en {{free_mode}} y terminó esperando a {{owner}}: «Dime si sigo con ChatGPT.»", note)
        self.assertIn("Pidió permiso para esto y no se hizo: Bash python -m unittest tests.test_pet_maker.", note)
        self.assertNotIn("app.py", note)


if __name__ == "__main__":
    unittest.main()
