# Digital Organizer & Brainstorming Buddy for You

A personal AI workbench that runs on your own computer. It brings ChatGPT, Claude and Gemini together in one
window, keeps your chats, projects and memory **locally**, picks the right AI for each task, and helps with a
job search. Everything stays on your machine: there is no server in the cloud and no account to create.

> The app's interface is in Spanish first (English, Italian and Turkish are partly translated in
> Settings → Appearance → Language).

## What it does

- **One chat, several AIs.** Write once; *Auto* picks ChatGPT, Claude or Gemini by the kind of task and how much
  of your plan is left, or you choose one. Every answer says which AI wrote it.
- **Projects and memory.** Group chats in projects (with instructions and files), and let the assistant remember
  what matters to you. All of it is stored in a local SQLite database in `data/`.
- **Free mode.** An optional mode where an AI can read and change files on your computer — always asking your
  permission first, with an undo for every file it changes. You choose its name.
- **Job search (Empleo).** Finds vacancies (UK job APIs and web search), rates how well they fit you, drafts CVs
  and cover letters, and never sends anything without your confirmation.
- **Streak and coins.** A small game that rewards each application you send.
- **Phone app (optional).** A companion page for your phone that syncs through your own Google Drive.

## Requirements

- **Windows 10 or 11** (the launch scripts are `.cmd`; the core also runs on macOS/Linux with `python app.py`).
- **Python 3.11 or newer** — https://www.python.org/downloads/ (tick *“Add python.exe to PATH”* when installing).
- **At least one AI**, in any of these ways (you can mix them):

| AI | With your account (no extra cost) | With an API key |
|---|---|---|
| ChatGPT | Install the **Codex** app and sign in with your ChatGPT account | OpenAI key — **paid per message** |
| Claude | Install **Claude Code** and sign in with your Claude plan (`instalar-claude.cmd`) | Anthropic key — **paid per message** |
| Gemini | Install **Antigravity CLI** and sign in with Google (`instalar-gemini.cmd`) | Google key — **free tier** with a daily limit |

- Optional: **Node.js 18+** only to run the interface tests, and **Ollama** (`instalar-ollama.cmd`) so the app can
  make small decisions on your computer without spending messages.

## Install and run

1. **Download** this repository: the green **Code** button → **Download ZIP**, and unzip it in a folder of
   your own (for example `Documents\digital-organizer-brainstorming-buddy`). Or, with Git:
   ```
   git clone https://github.com/carlosatorres05/digital-organizer-brainstorming-buddy.git
   ```
2. **Open it:** double-click **`abrir-dobby.cmd`**. It starts the app in the background and opens it in your
   browser at http://127.0.0.1:8765/.
   - If nothing opens, double-click **`start.cmd`** instead: it shows a window with any error (for example, if
     Python is missing). Keep that window open and go to http://127.0.0.1:8765/ in your browser.
   - On macOS or Linux: run `python3 app.py` in the folder and open that address.
3. **Follow the setup screen** that appears the first time. It has four short steps:
   1. your name and the app's language;
   2. the assistant's name and the name of the free mode (keep the defaults or choose your own);
   3. **connect your AIs** (next section);
   4. done.

Nothing in these steps asks you to edit files or code.

## Adding your keys (or your accounts)

In step 3 of the setup — and later, any time, in **Settings (Ajustes) → Connections (Conexiones)** — each AI has
three options:

- **With your account** (*Con tu cuenta*): uses the official program of that AI with your own plan, like its own
  app does. Install the program, sign in once, and the assistant finds it by itself.
- **With an API key** (*Con clave de API*):
  1. Click the link to get a key from that company (Google's is free).
  2. Paste it in the box.
  3. Press **Test connection** (*Probar conexión*). This only asks for the list of models, so it sends no
     message and costs nothing.
  4. If it works, press **Save and use** (*Guardar y usar*).
- **Off** (*Apagada*): that AI is not used.

You can test, change or remove a key at any time from the same place.

**Where do keys go?** Only into a file called `.env` in the app's folder, on your computer. `.env` is listed in
`.gitignore`, so it is never uploaded to GitHub. The page never shows a saved key again: you only see its last
four characters. The AIs in free mode are not allowed to open `.env`. See `.env.example` for the variable names.

**About costs:** OpenAI and Anthropic charge every message to the owner of the key. Signing in with your account
uses the plan you already pay for instead. The Google key has a free tier.

## Your data

- Chats, projects, memory and job search data: `data/` (SQLite and JSON). Never uploaded — it is in `.gitignore`.
- API keys: `.env`. Never uploaded.
- To back up, copy the `data/` folder (or use `respaldar-dobby.cmd`, which copies it to Google Drive).

## Tests

```
python -m unittest discover -s tests -p "test_*.py" -q
node --test tests/test_frontend.cjs
```

## Notes

- The mascot artwork of the original project is not included: the app shows the assistant's state as text
  instead. You can add your own sprite sheets as `static/dobby-sprites.png` and `static/dobby-espera.png`.
- Version 0.1.103. See `VERSION.json`.

## License and saying hi

MIT — see `LICENSE`. You can use, change and share it; keep the copyright notice.
The app never sends anything about you to anyone. If you want the author to know you use it, the last step of the
setup has an optional button that opens a GitHub issue where you write what you like, or just give the repository
a ⭐.
