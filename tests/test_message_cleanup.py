import unittest

from workbench.message_cleanup import MAX_CHARACTERS, clean_message


class MessageCleanupTests(unittest.TestCase):
    def assert_contract(self, original, expected):
        result = clean_message(original)
        self.assertEqual(result["original"], original)
        self.assertEqual(result["cleaned"], expected)
        self.assertEqual(result["changed"], original != expected)
        self.assertEqual(result["original_characters"], len(original))
        self.assertEqual(result["cleaned_characters"], len(expected))
        self.assertEqual(result["removed_characters"], len(original) - len(expected))
        self.assertEqual(bool(result["reasons"]), result["changed"])
        self.assertEqual(clean_message(expected)["cleaned"], expected)
        return result

    def test_delimited_introduction_and_prose_spaces_are_removed(self):
        original = "  Bueno, o sea, pues, necesito   un resumen en español, sin perder la fecha 28/10/2026. "
        result = self.assert_contract(original, "necesito un resumen en español, sin perder la fecha 28/10/2026.")
        self.assertEqual(len(result["reasons"]), 3)
        self.assert_contract("A ver, compara  estas dos opciones.", "compara estas dos opciones.")
        self.assert_contract("BUENO,  O SEA,   necesito ayuda.", "necesito ayuda.")

    def test_real_ramblings_are_not_summarized_or_dropped(self):
        original = ("Bueno, o sea, pues, quiero   que prepares un correo para Ana María. "
                    "Me he explicado fatal, lo pienso otra vez, quizá no sea posible. "
                    "No cambies los 3 plazos (el segundo vence el 29/10/2026), "
                    "no sé si usar inglés o español y quiero conservar esta duda. "
                    "Además, esto es otra cosa: incluye la referencia DOBBY-42.")
        expected = original.removeprefix("Bueno, o sea, pues, ").replace("quiero   que", "quiero que")
        self.assert_contract(original, expected)

    def test_negation_uncertainty_names_numbers_parentheses_and_repetition_stay(self):
        for text in ("No, no lo borres. No lo borres.", "Este es mi caso, no sé de que se trata.",
                     "Quizá sea mejor no cambiar nada (incluidos estos detalles).",
                     "Ana María y Bueno necesitan 1  000,50 euros, no 100 euros.",
                     "Bueno, malo y regular.", "Bueno, bueno, prepara el mensaje.",
                     "Pues si hay dudas, no envíes nada.", "A ver si funciona.",
                     "Bueno, necesito ayuda.", "O sea, el dato depende del anterior."):
            with self.subTest(text=text):
                self.assert_contract(text, text)

    def test_filler_is_only_removed_at_the_message_start_and_needs_content(self):
        for text in ("Necesito ayuda. Bueno, o sea, pues, es esto.",
                     "Hola\nA ver, explica esto.", "Bueno, o sea, pues, ", "A ver, ...",
                     "A ver,", "Bueno, o sea,\nNecesito ayuda.", "Bueno, o sea, bueno, explica esto.",
                     "A ver, - conserva esta lista", "A ver, ```python\nx  =  1\n```"):
            with self.subTest(text=text):
                # Trailing ASCII space at the end may be trimmed, not the words.
                self.assert_contract(text, text.rstrip(" "))

    def test_fenced_code_and_unclosed_fences_are_literal(self):
        for fence in ("```", "~~~~"):
            code = f"{fence}python\nBueno, o sea, pues, a  =  1  \n    print('a  b')\n{fence}"
            self.assert_contract(code, code)
            message = "Explica   este código:\n" + code + "\nY conserva   la salida."
            self.assert_contract(message, message.replace("Explica   este", "Explica este").replace("conserva   la", "conserva la"))
        unclosed = "```python\nx  =  1\nA ver, no cambies   nada."
        self.assert_contract(unclosed, unclosed)

    def test_markdown_structure_indent_tables_tabs_and_hardbreaks_stay(self):
        for text in ("    Bueno, o sea, pues, x  =  1\n    y  =  2",
                     "# Título   literal\n- No   borrar\n  continuación   alineada\n1. Otro   paso",
                     "Nombre | Valor\n--- | ---\nAna  María | 1  000",
                     "> Bueno, o sea, pues, no   cambies esto.\n> Sigue   la cita.",
                     "Primera  línea  \nSegunda  línea  \n",
                     "nombre\t   valor\ntexto\t  alineado",
                     "<pre>\nBueno, o sea, pues, x  =  1\n</pre>",
                     "[enlace con   título](https://example.test/x)"):
            with self.subTest(text=text):
                if text.startswith("Primera"):
                    self.assert_contract(text, "Primera línea  \nSegunda línea  \n")
                else:
                    self.assert_contract(text, text)

    def test_inline_code_quotes_urls_and_unclosed_literals_are_preserved(self):
        cases = [
            ('Explica   `x  =  1` sin   ejecutarlo.', 'Explica `x  =  1` sin ejecutarlo.'),
            ('Traduce   "Bueno, o sea, pues, no  sé" sin   cambiar nombres.', 'Traduce "Bueno, o sea, pues, no  sé" sin cambiar nombres.'),
            ("Conserva   «Ana  María\ny  Juan» y   coméntalo.", "Conserva «Ana  María\ny  Juan» y coméntalo."),
            ("Explica   https://example.test/A//B?q=Bueno,%20o%20sea&n=1 y   no visites la URL.", "Explica https://example.test/A//B?q=Bueno,%20o%20sea&n=1 y no visites la URL."),
            ('Texto   "cita sin cerrar   y\nA ver, no   modificar.', 'Texto "cita sin cerrar   y\nA ver, no   modificar.'),
            ('Texto   `código sin cerrar  x', 'Texto `código sin cerrar  x'),
            ("No   cambies 'Ana  María'.", "No cambies 'Ana  María'."),
            ("I'm   unsure, don't   remove my doubt.", "I'm unsure, don't remove my doubt."),
        ]
        for original, expected in cases:
            with self.subTest(original=original):
                self.assert_contract(original, expected)
        quoted = '"Bueno, o sea, pues, necesito   ayuda"'
        self.assert_contract(quoted, quoted)

    def test_lazy_blockquote_continuation_and_inline_html_code_stay_literal(self):
        quote = "> No  cambies esta cita.\nContinúa  exactamente así."
        self.assert_contract(quote, quote)
        self.assert_contract(quote + "\n\nProsa   normal.", quote + "\n\nProsa normal.")
        self.assert_contract("Explica   <code>x  =  1</code> sin   ejecutarlo.",
                             "Explica <code>x  =  1</code> sin ejecutarlo.")
        self.assert_contract("Texto   <code>sin cierre   aquí", "Texto <code>sin cierre   aquí")

    def test_crlf_unicode_spacing_and_line_boundaries_are_preserved(self):
        self.assert_contract("A ver, necesito   esto.\r\n\r\nSin   borrar la duda.  \r\n",
                             "necesito esto.\r\n\r\nSin borrar la duda.  \r\n")
        text = "Ana\u00a0\u00a0María\u2003\u2003no\u202f\u202fquiere cambios."
        self.assert_contract(text, text)
        self.assert_contract("\n\nHola\n\n", "\n\nHola\n\n")

    def test_empty_whitespace_and_noop_results_are_honest(self):
        self.assert_contract("", "")
        self.assert_contract("   ", "")
        self.assert_contract("Texto normal.", "Texto normal.")
        self.assert_contract("A ver, \"No, no cambies los 42 nombres\".", '\"No, no cambies los 42 nombres\".')

    def test_only_deletions_are_made_and_result_is_idempotent(self):
        original = " Bueno, o sea, pues, prepara   el informe para José; quizá no haya 1  000 casos. "
        result = clean_message(original)
        iterator = iter(original)
        self.assertTrue(all(any(char == candidate for candidate in iterator) for char in result["cleaned"]))
        again = clean_message(result["cleaned"])
        self.assertFalse(again["changed"])
        self.assertEqual(again["reasons"], [])
        self.assertNotIn("tokens", result)
        self.assertNotIn("percentage", result)

    def test_type_and_character_limit(self):
        for invalid in (None, 12, True, [], {}, b"text"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                clean_message(invalid)
        self.assert_contract("x" * MAX_CHARACTERS, "x" * MAX_CHARACTERS)
        with self.assertRaises(ValueError):
            clean_message("x" * (MAX_CHARACTERS + 1))


if __name__ == "__main__":
    unittest.main()
