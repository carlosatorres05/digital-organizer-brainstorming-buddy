"""What each connection can do inside DOBBY, what the owner switched on or off, and why the rest is off.

One place for it (pedidos de the owner, 21 nov 2026):
- The short card of every message reads it, so the AI that answers knows what it can do now.
- Since 0.1.35 it is also the switchboard: Conexiones shows each connection's tools with a switch,
  `chat.py` asks `switched_on` before using one, and the owner's choices are kept in SQLite.
  The defaults are how DOBBY already worked. A tool DOBBY cannot run safely yet is listed as
  «todavía no» with its reason, so it is visible for later (plugins, subagents…).

A switch can only turn off something the connection has, never give it something it lacks:
`chat.py` still checks the connection itself (`web_chat`, `image_chat`, `elf_tools`).
Nothing here calls a model.
"""
from __future__ import annotations

DOBBY_HAS = ("chats por proyecto (cada proyecto con instrucciones y archivos que van con sus mensajes; un chat se puede mover de proyecto "
             "o usar como referencia en otro); memoria (lista y árbol); Empleo (vacantes, LinkedIn y posts); racha y monedas con tareas propias de {{owner}} y premios que se gana; "
             "apps en la Mesa que también se abren solas (Empleo, Racha, Tareas, Chats, Memoria); avisos por urgencia al abrirlo "
             "(con copia en Drive para que Muse se los mande a {{owner}} por WhatsApp); importación de los chats de {{owner}} en ChatGPT y Claude; "
             "{{free_mode}} (cambiar archivos con aprobación de {{owner}}); búsqueda en internet (ChatGPT o Claude) e imágenes con ChatGPT cuando el mensaje lo pide; "
             "pasar un encargo a otra de sus IA (con su permiso); modos agrupados")

PROGRAMS = {"ChatGPT": "Codex (app-server), con el plan de ChatGPT de {{owner}}",
            "Claude": "Claude Code, con el plan de Claude de {{owner}}",
            "Gemini": "Antigravity (agy acp), con el plan Google AI Pro de {{owner}}",
            "DOBBY": "Lo que decide DOBBY antes de mandar un mensaje"}

# Each tool: where it acts, what it does, the program's own name for it, and either a switch
# (`default`) or the reason it cannot be switched on yet (`later`).
FEATURES = {
    "ChatGPT": (
        {"id": "text", "name": "Responder con texto", "where": "chat", "fixed": True, "says": "responder con texto"},
        {"id": "vision", "name": "Ver imágenes adjuntas", "where": "chat", "fixed": True, "says": "ver las imágenes adjuntas"},
        {"id": "web_chat", "name": "Buscar en internet", "where": "chat", "default": True, "program": "web_search", "says": "buscar en internet",
         "what": "Solo cuando DOBBY ve que el mensaje lo necesita."},
        {"id": "image_chat", "name": "Crear imágenes", "where": "chat", "default": True, "program": "image_generation", "says": "generar imágenes",
         "what": "Solo cuando el mensaje pide una imagen."},
        {"id": "elf_tools", "name": "Archivos en {{free_mode}}", "where": "elfo", "default": True, "program": "herramientas dobby_*",
         "says": "usar las herramientas de archivos de DOBBY (listar, buscar, leer, crear y editar)",
         "what": "Apagado, ChatGPT pide cada paso y DOBBY lo hace por él (modo Autónomo)."},
        {"id": "shell", "name": "Comandos", "where": "elfo", "program": "shell_tool, unified_exec", "says": "ejecutar comandos",
         "later": "En DOBBY solo Claude los ejecuta, con la aprobación de {{owner}}."},
        {"id": "view_image", "name": "Ver imágenes de carpetas", "where": "elfo", "program": "view_image", "says": "ver imágenes de carpetas",
         "later": "Falta que DOBBY muestre qué imagen abre y lo pida."},
        {"id": "computer", "name": "Usar tu computadora (Computer Use)", "where": "elfo", "default": True, "program": "computer_use (plugin de la app de Codex)",
         "says": "usar tu computadora con Computer Use: abrir apps y páginas, ver la pantalla, hacer clic y escribir (te pide permiso por cada app)",
         "what": "Desde 0.1.83, solo en {{free_mode}}: antes de usar cada app te pide permiso en el chat, cada paso queda en Acciones y «Detener» lo para. "
                 "En Windows toma el mouse y el teclado mientras trabaja. Hace falta encenderlo una vez en la app de Codex: Configuración → Computer use → Any App."},
        {"id": "browser", "name": "Navegador integrado de Codex", "where": "chat", "program": "browser_use", "says": "usar el navegador integrado de Codex",
         "later": "Es el navegador de la app de Codex; en DOBBY ChatGPT usa tu computadora con Computer Use ({{free_mode}})."},
        {"id": "subagents", "name": "Subagentes", "where": "chat", "program": "multi_agent", "says": "repartir el trabajo en subagentes",
         "later": "Gastan varias veces la cuota; esperan al presupuesto por proyecto."},
        {"id": "apps", "name": "Apps y plugins (Gmail, Drive, Notion…)", "where": "chat", "program": "apps, plugins", "says": "usar apps conectadas o plugins",
         "later": "Falta conectarlos a DOBBY y que pidan permiso; es el siguiente paso para usar plugins."},
        {"id": "goals", "name": "Objetivos largos", "where": "chat", "program": "goals", "says": "trabajar en objetivos largos por su cuenta",
         "later": "Espera a las tareas con estado de la visión."},
        {"id": "app_memory", "name": "Memoria e historial de la app", "where": "chat", "program": "—", "says": "leer la memoria o el historial de la app de ChatGPT",
         "later": "Codex no los da; DOBBY importa las exportaciones mensuales."},
    ),
    "Claude": (
        {"id": "text", "name": "Responder con texto", "where": "chat", "fixed": True, "says": "responder con texto"},
        {"id": "vision", "name": "Ver imágenes adjuntas", "where": "chat", "fixed": True, "says": "ver las imágenes adjuntas"},
        {"id": "elf_files", "name": "Leer y cambiar archivos", "where": "elfo", "fixed": True, "program": "Read, Glob, Grep, Edit, Write",
         "says": "leer, buscar y cambiar archivos"},
        {"id": "elf_commands", "name": "Comandos", "where": "elfo", "default": True, "program": "Bash, PowerShell", "says": "ejecutar comandos",
         "what": "Cada comando sigue esperando tu aprobación."},
        {"id": "elf_web", "name": "Buscar y abrir páginas web", "where": "elfo", "default": True, "program": "WebSearch, WebFetch", "says": "buscar y abrir páginas web"},
        {"id": "web_chat", "name": "Buscar en internet en el chat normal", "where": "chat", "default": True, "program": "WebSearch, WebFetch", "says": "buscar en internet",
         "what": "Desde 0.1.36: solo cuando DOBBY ve que el mensaje lo necesita. Si además hay que programar, Claude hace las dos cosas sin dividir."},
        {"id": "subagents", "name": "Subagentes", "where": "elfo", "default": True, "program": "Agent", "says": "lanzar subagentes",
         "what": "Desde 0.1.37: solo en {{free_mode}} y solo si fijas un tope de cuota en el mensaje. Cada subagente espera tu aprobación y DOBBY detiene a Claude al llegar al tope."},
        {"id": "plugins", "name": "Conectores, skills, plugins y comandos con /", "where": "elfo", "program": "MCP, skills, plugins, slash commands",
         "says": "usar conectores, skills o plugins", "later": "Cargarían cosas ajenas a DOBBY; falta elegir cuáles y que pidan permiso."},
        {"id": "chrome", "name": "Chrome", "where": "elfo", "program": "--chrome", "says": "usar Chrome", "later": "No se ha decidido usarlo."},
        {"id": "session", "name": "Continuar la sesión", "where": "chat", "program": "--resume", "says": "continuar la sesión anterior",
         "later": "Cada mensaje es una sesión nueva y DOBBY reenvía el historial; falta medir si continuar gasta menos."},
        {"id": "app_memory", "name": "Memoria e historial de la app", "where": "chat", "program": "—", "says": "leer la memoria o el historial de la app de Claude",
         "later": "Claude Code no los da; DOBBY importa las exportaciones mensuales."},
    ),
    "Gemini": (
        {"id": "text", "name": "Responder con texto", "where": "chat", "fixed": True, "says": "responder con texto"},
        {"id": "vision", "name": "Ver imágenes adjuntas", "where": "chat", "fixed": True, "says": "ver las imágenes adjuntas"},
        {"id": "elf_hands", "name": "Modo Autónomo en {{free_mode}}", "where": "elfo", "default": True, "program": "manos de DOBBY",
         "says": "pedir pasos de archivos que DOBBY hace por ti (sin comandos ni web)", "what": "Apagado, en {{free_mode}} Gemini solo responde con texto."},
        {"id": "own_tools", "name": "Herramientas propias de Antigravity", "where": "elfo", "program": "permisos de agy acp", "says": "usar las herramientas de Antigravity",
         "later": "DOBBY las rechaza todas; falta ver cuáles hay y cómo pedir permiso."},
        {"id": "quota", "name": "Leer la cuota", "where": "chat", "program": "—", "says": "conocer su cuota", "later": "Antigravity no la informa a DOBBY."},
    ),
    "DOBBY": (
        {"id": "auto_web", "name": "Detectar cuándo hace falta internet", "where": "auto", "default": True,
         "what": "Con Ollama y reglas de palabras; si lo apagas, solo se busca cuando lo pides con palabras («busca en internet…»)."},
        {"id": "auto_split", "name": "Dividir programar y buscar", "where": "auto", "default": True,
         "what": "ChatGPT busca y Claude programa con lo encontrado; apagado, Claude programa sin buscar y avisa."},
        {"id": "auto_image", "name": "Detectar pedidos de imagen", "where": "auto", "default": True,
         "what": "Apagado, ningún mensaje crea imágenes."},
    ),
}


def features(provider):
    return FEATURES.get(provider, FEATURES["Gemini"][:2])


def feature(provider, identifier):
    return next((item for item in features(provider) if item["id"] == identifier), None)


def switchable(item):
    return item is not None and "default" in item


# the owner's choices -------------------------------------------------------------------------------
TABLE = "CREATE TABLE IF NOT EXISTS connection_switches (provider TEXT NOT NULL, feature TEXT NOT NULL, enabled INTEGER NOT NULL, PRIMARY KEY(provider, feature))"


def choices(store):
    if store is None:
        return {}
    with store.connection() as db:
        db.execute(TABLE)
        return {(row[0], row[1]): bool(row[2]) for row in db.execute("SELECT provider, feature, enabled FROM connection_switches")}


def switched_on(store, provider, identifier, saved=None):
    """Is this tool on? the owner's choice if he made one, else the default. Fixed tools are always on; «todavía no» never."""
    item = feature(provider, identifier)
    if item is None or "later" in item:
        return False
    if item.get("fixed"):
        return True
    saved = choices(store) if saved is None else saved
    return saved.get((provider, identifier), item["default"])


def set_switch(store, provider, identifier, enabled):
    item = feature(provider, identifier) if provider in FEATURES else None
    if not switchable(item) or type(enabled) is not bool:
        raise ValueError("Esa herramienta no se puede encender ni apagar desde DOBBY.")
    with store.connection() as db:
        db.execute(TABLE)
        if enabled == item["default"]:
            db.execute("DELETE FROM connection_switches WHERE provider=? AND feature=?", (provider, identifier))  # Back to the default.
        else:
            db.execute("INSERT INTO connection_switches(provider, feature, enabled) VALUES(?,?,?) ON CONFLICT(provider, feature) DO UPDATE SET enabled=excluded.enabled",
                       (provider, identifier, int(enabled)))
    return board(store)


def reset(store, provider=None):
    with store.connection() as db:
        db.execute(TABLE)
        db.execute("DELETE FROM connection_switches" + (" WHERE provider=?" if provider else ""), (provider,) if provider else ())
    return board(store)


def board(store):
    """What Conexiones shows: every tool of every connection, with its switch, default and reason."""
    saved = choices(store)
    result = []
    for provider, items in FEATURES.items():
        rows = []
        for item in items:
            state = "fixed" if item.get("fixed") else "later" if "later" in item else "switch"
            on = switched_on(store, provider, item["id"], saved)
            rows.append({"id": item["id"], "name": item["name"], "where": item["where"], "state": state, "on": on,
                         "default": item.get("default", state == "fixed"), "changed": state == "switch" and on != item["default"],
                         "program": item.get("program"), "what": item.get("what"), "later": item.get("later")})
        result.append({"provider": provider, "program": PROGRAMS[provider], "features": rows})
    return {"connections": result}


def claude_tools(store, saved=None, budget=0):
    """The Claude Code tools for free mode, without the ones the owner switched off; subagents only with a quota cap."""
    tools = ["Read", "Glob", "Grep", "Edit", "Write"]
    if switched_on(store, "Claude", "elf_commands", saved):
        tools += ["Bash", "PowerShell"]
    if switched_on(store, "Claude", "elf_web", saved):
        tools += ["WebFetch", "WebSearch"]
    if budget and switched_on(store, "Claude", "subagents", saved):
        tools.append("Agent")
    return tuple(tools)


# The card -----------------------------------------------------------------------------------------
def this_message(provider, *, elfo=False, tools=False, web=False, image=False, actions=False, store=None):
    """(what this answer can do, what it cannot) for the exact message being sent."""
    saved = choices(store)
    can, cannot = [], []
    for item in features(provider):
        on = switched_on(store, provider, item["id"], saved)
        if item["id"] in ("web_chat", "image_chat"):
            active = web if item["id"] == "web_chat" else image
            if active:
                can.append(item["says"] + " (DOBBY ya lo activó para este mensaje)")
            else:
                cannot.append(item["says"] + ("" if on or "later" in item else " ({{owner}} lo apagó)"))
            continue
        if item["where"] == "elfo" and not elfo:
            continue
        if item["where"] == "elfo" and item["id"] != "elf_files" and not tools and provider != "Gemini" and on:
            continue  # No tools in this turn: the free mode line below already says it.
        if "later" in item:
            cannot.append(item["says"])
        elif on:
            can.append(item["says"])
        else:
            cannot.append(item["says"] + " ({{owner}} lo apagó)")
    if provider == "Claude" and elfo and tools and switched_on(store, "Claude", "elf_web", saved):
        cannot = [item for item in cannot if item != "buscar en internet"]
    if actions:
        can.append("usar las Acciones de DOBBY (pendientes de LinkedIn y proponer memorias)")
    if not elfo:
        cannot.insert(min(2, len(cannot)), "abrir archivos, ver carpetas, ejecutar comandos o cambiar el código (eso es {{free_mode}})")
    return can, cannot


def off_text(provider):
    """What cannot be switched on yet for this connection, with the reason: for when the owner asks why."""
    return "; ".join(f"{item['name']}: {item['later']}" for item in features(provider) if "later" in item)
