"""Local discovery only. Does not read credentials or contact a provider."""
import shutil
import sqlite3


def diagnostics():
    fts = False
    with sqlite3.connect(":memory:") as db:
        try:
            db.execute("CREATE VIRTUAL TABLE probe USING fts5(body)")
            fts = True
        except sqlite3.OperationalError:
            pass
    return {
        "sqlite_version": sqlite3.sqlite_version, "fts5_available": fts,
        "providers": [
            {"name": "ChatGPT", "cli_installed": bool(shutil.which("codex")), "connected": False, "quota": None},
            {"name": "Claude", "cli_installed": bool(shutil.which("claude")), "connected": False, "quota": None},
            {"name": "Gemini", "cli_installed": None, "connected": False, "quota": None},
            {"name": "Grok", "cli_installed": None, "connected": False, "quota": None},
        ],
    }

