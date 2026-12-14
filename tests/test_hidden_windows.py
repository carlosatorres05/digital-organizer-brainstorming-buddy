"""Ningún programa que DOBBY abre por su cuenta debe mostrar una terminal en Windows."""
import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
# Buttons that open a terminal on purpose, for the owner to sign in or see his quota.
VISIBLE_ON_PURPOSE = {("claude_client.py", "open_login"), ("gemini_client.py", "open_usage")}


class HiddenWindowTests(unittest.TestCase):
    def test_every_program_dobby_starts_has_no_window(self):
        missing = []
        for path in sorted((ROOT / "workbench").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for function in [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]:
                for call in [node for node in ast.walk(function) if isinstance(node, ast.Call)]:
                    name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
                    owner = getattr(call.func.value, "id", "") if isinstance(call.func, ast.Attribute) else ""
                    if owner != "subprocess" or name not in ("Popen", "run", "call", "check_call", "check_output"):
                        continue
                    source = ast.get_source_segment(path.read_text(encoding="utf-8"), call)
                    self.assertNotIn("DETACHED_PROCESS", source, f"{path.name}:{call.lineno} sin consola: sus ayudantes abren terminales")
                    if "CREATE_NO_WINDOW" not in source and (path.name, function.name) not in VISIBLE_ON_PURPOSE:
                        missing.append(f"{path.name}:{call.lineno}")
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
