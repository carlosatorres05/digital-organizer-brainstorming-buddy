# Rules for AIs that edit this project

- Read the latest entries of `CAMBIOS.md` before editing and add yours at the top when you finish
  (date, who, files, what changed, tests).
- Re-read each file from disk before editing it. Never overwrite another AI's work.
- Run the tests before and after: `python -m unittest discover -s tests -p "test_*.py" -q` and
  `node --test tests/test_frontend.cjs`.
- If you change code or the interface, bump `VERSION.json` and add a release at the top of `releases`.
- Never delete, move or replace anything in `data/` (chats, memory, the database).
- Never read, write or show `.env`: the owner pastes API keys in the app and they stay there.
- Never write API keys, passwords or tokens in the code.
- Do not turn on paid APIs. A paid key is only used if its owner pasted it in the app.
- Texts use `{{owner}}`, `{{assistant}}` and `{{free_mode}}`: the app puts in the names the owner chose
  (`workbench/identity.py`). Do not write a real person's name in the code.
- In `static/style.css` use CSS variables for colours (run `python tools/colores.py`).
- Do not present simulated results as real.
