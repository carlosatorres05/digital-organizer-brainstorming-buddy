"""Conexiones: what DOBBY spent with each connection, and Antigravity's own quota window."""
from pathlib import Path
import sys
import tempfile
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from workbench.chat import ChatError, ChatService
from workbench.core import Store
from workbench.gemini_client import USAGE_SCRIPT, open_usage
from test_chat import FakeProvider

ROOT = Path(__file__).resolve().parent.parent


class SpentTests(unittest.TestCase):
    def test_usage_is_counted_per_connection(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
            store = Store(Path(folder) / "uso.sqlite3"); store.seed()
            provider = FakeProvider()
            chat = ChatService(store, provider)
            for usage in ({"inputTokens": 900, "outputTokens": 100, "totalTokens": 1000}, None):
                provider.usage = usage
                chat.send({"project_id": 1, "conversation_id": str(uuid.uuid4()), "id": str(uuid.uuid4()),
                           "task": "Explícame algo corto.", "provider": "Automático"})
            self.assertEqual(chat.app_usage()["by_provider"], {"ChatGPT": {"requests": 2, "total_tokens": 1000, "unknown": 1}})


class QuotaWindowTests(unittest.TestCase):
    def test_opens_antigravity_only_on_windows_with_the_fixed_script(self):
        calls = []
        self.assertEqual(open_usage(ROOT, popen=lambda *args, **kwargs: calls.append((args, kwargs)), system="nt"), {"opened": True})
        self.assertEqual(calls[0][0][0], ["cmd.exe", "/c", str(ROOT / USAGE_SCRIPT)])
        with self.assertRaises(ChatError):
            open_usage(ROOT, popen=lambda *args, **kwargs: calls.append(args), system="posix")
        self.assertEqual(len(calls), 1)

    def test_the_script_opens_antigravity_interactively_outside_dobby(self):
        text = (ROOT / USAGE_SCRIPT).read_text(encoding="utf-8")
        self.assertIn('\n"%AGY_EXE%"\n', text)  # Interactive Antigravity: the owner types /usage himself.
        self.assertNotIn(" -p", text)  # Never headless prompts from DOBBY (Google's rule for personal plans).
        self.assertNotIn(" acp", text)
        self.assertIn('cd /d "%TEMP%\\dobby-agy"', text)  # A neutral, empty folder, not DOBBY's.


if __name__ == "__main__":
    unittest.main()
