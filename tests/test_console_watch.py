"""Vigía de terminales (0.1.54): qué programa abrió cada terminal que aparece sola. Sin Windows real."""
import tempfile
import unittest
from types import SimpleNamespace

from workbench import console_watch


class ConsoleWatchTests(unittest.TestCase):
    def test_a_line_names_the_program_and_who_opened_it_never_more(self):
        line = console_watch.line("consola", "C:\\Users\\ana\\AppData\\Local\\Programs\\Ollama\\ollama.exe",
                                  "C:\\Users\\ana\\AppData\\Local\\Programs\\Ollama\\ollama.exe", ["ollama.exe", "python.exe"])
        self.assertEqual(line, "consola · «C:\\Users\\ana\\AppData\\Local\\Programs\\Ollama\\ollama.exe» · ollama.exe · abierto por ollama.exe ← python.exe")
        self.assertEqual(console_watch.line("Windows Terminal", "", "", []), "Windows Terminal · «(sin título)» · ? · abierto por ?")

    def test_the_chain_of_programs_stops_at_loops_and_unknown_parents(self):
        table = {10: ("node.exe", 9), 9: ("cmd.exe", 8), 8: ("python.exe", 1), 1: ("explorer.exe", 0)}
        self.assertEqual(console_watch.ancestry(10, table), ["cmd.exe", "python.exe", "explorer.exe"])
        self.assertEqual(console_watch.ancestry(10, table, depth=1), ["cmd.exe"])
        self.assertEqual(console_watch.ancestry(5, {5: ("a.exe", 6), 6: ("b.exe", 5)}), ["b.exe", "a.exe"])
        self.assertEqual(console_watch.ancestry(99, table), [])

    def test_it_only_watches_on_windows(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertFalse(console_watch.start(folder, system="posix"))

    def test_only_windows_really_on_screen_count(self):
        def user32(visible, width, height):
            def rect(hwnd, ref):
                ref._obj.left, ref._obj.top, ref._obj.right, ref._obj.bottom = 0, 0, width, height
                return 1
            return SimpleNamespace(IsWindowVisible=lambda hwnd: visible, GetWindowRect=rect)
        self.assertTrue(console_watch.seen_on_screen(1, user32(True, 800, 500)))
        self.assertFalse(console_watch.seen_on_screen(1, user32(False, 800, 500)))
        self.assertFalse(console_watch.seen_on_screen(1, user32(True, 0, 0)))  # A console's hidden helper window.

    def test_each_terminal_is_told_to_whoever_listens_and_one_failure_stops_nobody(self):
        heard = []
        def broken(*_):
            raise RuntimeError("roto")
        with self.assertLogs("dobby.terminales", "INFO"):
            console_watch.tell("t", "llama-server.exe", ["ollama.exe"], [broken, lambda *terminal: heard.append(terminal)])
        self.assertEqual(heard, [("t", "llama-server.exe", ["ollama.exe"])])

    def test_dobby_restarts_ollama_only_for_its_own_terminals(self):
        import app
        calls = []
        chat = SimpleNamespace(classifier=SimpleNamespace(repair=lambda why: calls.append(why)))
        app.ollama_terminal(chat, "(sin título)", "llama-server.exe", ["ollama.exe"])
        app.ollama_terminal(chat, "C:\\Windows\\System32\\cmd.exe", "cmd.exe", ["explorer.exe"])
        app.ollama_terminal(SimpleNamespace(classifier=None), "x", "llama-server.exe", ["ollama.exe"])  # Without the local model.
        self.assertEqual(calls, ["abría terminales al cargar el modelo"])


if __name__ == "__main__":
    unittest.main()
