"""What DOBBY knows about itself.

Since 0.1.34 every message carries a short card (`short_card`): who is answering, what DOBBY
has and what this exact message can and cannot do (from `capabilities.py`). «free mode» gets
a longer one (`self_card`): its real state, its connections and an index of where to read more,
because there the AI can open the files itself. Building a card only reads DOBBY's own program
files (never `data/`), calls no model and changes nothing.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re

from workbench import capabilities
from workbench.core import PREFERRED

ROOT = Path(__file__).resolve().parent.parent
PERSONAS = ("normal", "elfo")
ELF_NAME = "{{free_mode}}"
STAGE = 2  # 1: knows itself. 2: uses the tools of a connection, each action approved by the owner.
MAX_CARD = 4500  # The free mode card with «Qué puedes hacer»; it no longer lists every file.
MAX_SHORT = 1600  # The card of every ordinary message.
# Where to read more, instead of listing every file: with tools the AI opens what it needs.
INDEX = (
    "- Código: app.py (servidor y rutas), workbench/ (la lógica: chat.py envía y decide Auto, core.py proyectos y memoria, "
    "codex_client.py/claude_client.py/gemini_client.py las conexiones, capabilities.py qué puede cada una, jobs.py Empleo), "
    "static/ (interfaz: app.js, index.html, style.css) y tests/.",
    "- Para saber más, lee: AGENTS.md (reglas para cambiarte y qué hace cada archivo), docs/manual.md (todas las funciones y cómo decide Auto), "
    "CAMBIOS.md (bitácora de quién cambió qué) y VERSION.json (todas las versiones).",
    "- data/ guarda los chats y la memoria de {{owner}}: nunca se lee ni se lista.",
)
# What each file is for: the card no longer lists them, but «¿qué hace este archivo?» still has an answer here.
ROLES = {
    "workbench/draft_edits.py": "cambiar un borrador de Empleo a mano o con un comentario de {{owner}} a una IA (Gemini, luego ChatGPT o Claude), sin inventar logros; cada cambio se puede deshacer y nada se publica",
    "static/vendor/pdfjs/": "PDF.js de Mozilla (Apache-2.0, sin cambios): en «Añadir fotos» convierte las páginas de un PDF en imágenes PNG dentro de la PC, sin internet ni IA",
    "workbench/post_materials.py": "material de posts: Auto compara miniaturas y propone fotos; aplicación confirmada de texto e imágenes, sin publicar",
    "workbench/search_assistant.py": "propuestas explícitas de criterios: una consulta y revisión antes de guardar",
    "app.py": "servidor local: rutas y protecciones",
    "workbench/chat.py": "envíos, Auto, historial, progreso y uso por mensaje; mover un chat a otro proyecto",
    "workbench/core.py": "proyectos (crear y renombrar), notas, tipo de tarea y lo exigente que es",
    "workbench/codex_client.py": "conexión de ChatGPT (Codex app-server)",
    "workbench/claude_client.py": "conexión de Claude (Claude Code)",
    "workbench/gemini_client.py": "conexión de Gemini (agy acp)",
    "workbench/local_model.py": "clasificador local con Ollama (tipo, dificultad y si necesita internet)",
    "workbench/web_need.py": "si un mensaje necesita internet",
    "workbench/quota.py": "cuota de los planes y aviso de reserva",
    "workbench/attachments.py": "archivos e imágenes adjuntos",
    "workbench/project_knowledge.py": "instrucciones y archivos de cada proyecto (su página en Chats y proyectos): qué va completo o en partes en cada mensaje, sin IA; un proyecto dentro de otro usa también lo de los de arriba",
    "workbench/chat_references.py": "otro chat (o unos párrafos) como referencia de un mensaje: el servidor arma el texto desde la base",
    "workbench/memory.py": "memoria desde el chat",
    "workbench/memory_review.py": "calendario mensual y propuestas locales de memoria, sin consultas IA ni historiales externos",
    "workbench/memory_context.py": "subgrupos y recuperación local por tarea/prioridad de proyecto, con límites de contexto",
    "workbench/stats.py": "cifras semanales por modelo",
    "workbench/jobs.py": "sección Empleo y LinkedIn",
    "workbench/mobile.py": "DOBBY en el celular: deja la app y los datos en una carpeta de Google Drive, aplica lo que hiciste en el celular y contesta sus recados con el chat Normal (con búsqueda en internet si la pide); guarda sus temas en Chats y le deja tus chats recientes",
    "static/movil/": "la app del celular (chat con Gemini gratis y recados a la PC, tus chats de la PC, Racha y monedas, Vacantes, Registrar CV, Estilo) y el código de Google Apps Script",
    "workbench/job_game.py": "Racha y monedas de todo DOBBY: monedas por CV, por post de LinkedIn y por tareas propias (cada día, semana o una vez), racha semanal con meta que sube, racha de días seguidos, tienda (premios con lo que falta para ganarlos) y canje; se cuenta igual en el celular",
    "workbench/apps.py": "Las apps de DOBBY: abrir una sola (Empleo, Racha y monedas, Tareas, Chats, Memoria) en su propia ventana de Chrome o Edge y crear su acceso directo en el Escritorio",
    "workbench/modes.py": "Modos tuyos (Ajustes → Modos): nombre, icono y reglas que {{owner}} escribe (como Aprender o Harto); con uno elegido sus reglas van en cada mensaje en lugar de la forma de trabajar; cada proyecto puede empezar en uno",
    "workbench/notices.py": "Avisos de DOBBY: lo que conviene atender (vacantes que cierran, buscar empleos, racha, seguimientos, posts, LinkedIn), por urgencia, y el archivo «Avisos de DOBBY.txt» que Muse lee en Drive",
    "workbench/job_deadline.py": "fecha límite de cada vacante (la de la fuente o la que dice el anuncio, la primera) y si el anuncio dice que ya cerró",
    "workbench/self_knowledge.py": "las fichas: la corta de cada mensaje y la de {{free_mode}}",
    "workbench/capabilities.py": "qué puede cada conexión en DOBBY y qué está apagado y por qué",
    "workbench/backup.py": "respaldo a Google Drive (respaldar-dobby.cmd)",
    "workbench/publish_check.py": "revisión de datos privados antes de subir a GitHub",
    "workbench/version.py": "versión y aviso de actualización",
    "static/app.js": "comportamiento de la interfaz",
    "static/index.html": "estructura de la pantalla",
    "static/racha.css": "el estilo de juego de Racha y monedas (llama, semana en bolitas, botones gorditos); sus colores no cambian con el tema",
    "static/dobby-mascota.js": "la mascota animada (componente de {{owner}}); app.js le dice el estado según las tareas de IA en curso",
    "static/dobby-espera.png": "lo que hace Dobby mientras espera en el chat (hoja de {{owner}}): pasear, sentarse, dormir y asomarse al borde; lo anima app.js",
    "static/esquina.html": "Dobby en la esquina (con esquina.js y esquina.css): actividad de las IA, chat rápido y voz",
    "workbench/window.py": "la ventana propia de DOBBY: barra de título, tamaño y su icono en la barra de tareas",
    "workbench/corner.py": "la ventanita de Dobby en la esquina: dónde vive Dobby (chat, esquina u oculto), forma recortada, siempre encima, Ctrl+Alt+D y dictado",
    "workbench/dictado.ps1": "dictado de la esquina con el reconocimiento de voz de Windows, sin abrir su panel",
    "workbench/console_watch.py": "vigía de terminales: apunta en logs/terminales.log qué programa abrió cada terminal que aparece",
    "workbench/activity.py": "lo que hacen ahora las IA (trabajando, te necesita, falló, listo), solo en memoria, para Dobby en la esquina",
    "static/style.css": "aspecto visual; los colores son variables: tras añadir un color con #, corre tools/colores.py",
    "static/themes.css": "colores de los temas oscuro/claro y verde/azul/gris; lo genera tools/colores.py, no se edita a mano",
    "static/theme.js": "Ajustes · Apariencia: tema Auto/Claro/Oscuro y color, guardados en el navegador",
    "tools/colores.py": "convierte los colores de style.css en variables y genera themes.css",
    "docs/manual.md": "manual de los controles",
    "workbench/elf.py": "permisos de {{free_mode}}: qué es libre, qué está prohibido y qué aprueba {{owner}}",
    "workbench/dobby_actions.py": "Acciones de DOBBY: pendientes de LinkedIn y memorias pedidas por la IA, con tarjeta y Deshacer",
    "workbench/topic_materials.py": "archivos adjuntos guardados con un pendiente de LinkedIn; pasan al material de su borrador",
    "workbench/chat_imports.py": "tus chats de ChatGPT y Claude: importa sus exportaciones desde Descargas, búsqueda local y revisión mensual con propuestas",
    "workbench/elf_hands.py": "modo Autónomo de {{free_mode}}: DOBBY hace los pasos de archivos que pide una IA sin herramientas (Gemini)",
    "workbench/local_files.py": "herramientas acotadas de archivos locales para ChatGPT en {{free_mode}}",
    "docs/elfo-libre.md": "diseño y etapas de {{free_mode}}",
    "CAMBIOS.md": "bitácora compartida entre las IA que editan el código",
    "AGENTS.md": "reglas para las IA que editan el código",
    "VERSION.json": "versión e historial de versiones",
}


def persona(value):
    """Accept only the two known modes; anything else is a request error."""
    if value is None:
        return "normal"
    if value not in PERSONAS:
        raise ValueError("El modo de DOBBY no es válido.")
    return value


def _releases(root, limit=3):
    try:
        manifest = json.loads((root / "VERSION.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None, []
    releases = [item for item in manifest.get("releases", []) if isinstance(item, dict)][:limit]
    return manifest.get("version"), releases


def _recent_log(root, limit=4):
    """Only the headings of the shared log: who changed something and when."""
    try:
        text = (root / "CAMBIOS.md").read_text(encoding="utf-8-sig")
    except OSError:
        return []
    headings = [line[3:].strip() for line in text.splitlines() if re.match(r"## \d{4}-\d{2}-\d{2}", line)]
    return headings[:limit]


def _connections(connections):
    lines = []
    for item in connections or []:
        name = item.get("provider")
        if not isinstance(name, str):
            continue
        if not item.get("available"):
            # Configuration errors can include account identifiers. The model only needs
            # a fixed diagnostic category, never the raw account/program output.
            reason=str(item.get("message") or "").casefold()
            if "claude auth login" in reason:
                detail=" Inicia sesión con «claude auth login» en Claude Code. La sesión de la app Claude es independiente."
            elif any(value in reason for value in ("sin sesión","inicia sesión","iniciar sesión","not logged in","not authenticated")):
                detail=" Falta iniciar sesión o renovarla en el programa oficial."
            elif any(value in reason for value in ("no está instalado","no se encontró","no encuentro","not installed")):
                detail=" DOBBY no pudo localizar el programa oficial."
            else:
                detail=" Consulta el motivo comprobado en Conexiones; no implica que el servicio esté caído."
            lines.append(f"- {name}: no disponible ahora."+detail)
            continue
        models = [model for model in item.get("models", []) if isinstance(model, dict) and not model.get("hidden")]
        names = ", ".join(str(model.get("name") or model.get("id")) + (" (requiere créditos)" if model.get("needs_credits") else "") for model in models)
        images = any("image" in model.get("input_modalities", []) for model in models)
        lines.append(f"- {name}: disponible. Modelos: {names or 'sin catálogo'}. " + ("Acepta imágenes." if images else "Solo texto."))
    return lines


def self_card(connections=None, root=ROOT, projects=None, notes=None, powers=True):
    """The card of «free mode»: real facts and where to read more. Unknown values are left out."""
    root = Path(root)
    version, releases = _releases(root, limit=1)
    lines = [
        "# Quién eres (modo {{free_mode}})",
        "Eres DOBBY (Digital Organizer & Brainstorming Buddy for You), la mesa de trabajo personal de {{owner}}. "
        "No eres un modelo propio: en cada mensaje hablas a través de una de las IA conectadas, y DOBBY te entrega el proyecto, "
        "la memoria elegida, el historial reciente y esta ficha. Lo que no esté aquí, en el mensaje o en tus archivos no lo sabes: dilo en vez de suponerlo.",
        "",
        "## Tu estado real",
        f"- Versión: {version or 'no disponible'}. Carpeta del programa: {root}",
        "- App web local para Windows: servidor de Python en http://127.0.0.1:8765, interfaz HTML/CSS/JavaScript y base SQLite en data/.",
        "- Tienes: " + capabilities.DOBBY_HAS + ".",
    ]
    if projects is not None:
        lines.append("- Proyectos de {{owner}}: " + (", ".join(projects) or "ninguno") + ".")
    if notes is not None:
        lines.append(f"- Notas de memoria aprobadas: {notes}.")
    rows = _connections(connections)
    if rows:
        lines += ["", "## Tus conexiones ahora", *rows]
    lines += ["", "## Cómo decide Auto (resumen; el detalle está en docs/manual.md)",
              "- Por tipo de tarea: " + ", ".join(f"{mode} → {name}" for mode, name in PREFERRED.items()) + "; lo demás → ChatGPT. "
              "Si a la elegida le queda menos del 10 % o no puede, usa otra. Internet e imágenes → ChatGPT; programar con internet → ChatGPT busca y Claude programa. "
              "Lo que {{owner}} fija a mano se respeta siempre."]
    lines += ["", "## Dónde está cada cosa", *INDEX]
    if releases:
        item = releases[0]
        changes = " ".join(str(change) for change in item.get("changes", [])[:2])
        lines += ["", "## Tu última versión", f"- {item.get('version')} ({item.get('date')}) · {item.get('title')}: {changes}"]
    log = _recent_log(root, limit=2)
    if log:
        lines += ["", "## Últimas entradas de tu bitácora (CAMBIOS.md)", *("- " + heading for heading in log)]
    text = "\n".join(lines)
    # A message carries the section of its own turn (see powers); the card shown to the owner explains both.
    return text + "\n\n" + GENERAL_POWERS if powers else text


def short_card(provider, model_name, effort, reason="", *, can=(), cannot=(), root=ROOT, remaining=None, local=None):
    """The card of every ordinary message: who answers, what DOBBY has, what this message can and cannot do."""
    version, _ = _releases(Path(root), limit=1)
    detail = f" {reason.strip()}" if reason and reason.strip() else ""
    lines = [
        "# Quién eres",
        f"Eres DOBBY, la mesa de trabajo personal de {{{{owner}}}}" + (f" (versión {version})" if version else "") + ". No eres un modelo propio: "
        f"este mensaje lo respondes a través de {provider} · {model_name} · esfuerzo {effort}.{detail}",
        "- DOBBY tiene: " + capabilities.DOBBY_HAS + ".",
    ]
    live = []
    if type(remaining) in (int, float):
        live.append(f"a {provider} le queda {round(remaining)} % de su cuota")
    if local:
        live.append("el modelo local (Ollama) que lee los mensajes está " + local + ("" if local == "encendido" else "; DOBBY usa reglas de palabras"))
    if live:
        lines.append("- Ahora mismo: " + "; ".join(live) + ".")
    if can:
        lines.append("- En este mensaje puedes: " + "; ".join(can) + ".")
    if cannot:
        lines.append("- En este mensaje no puedes: " + "; ".join(cannot) + ". Si hace falta, dilo y explica dónde sí se puede.")
    lines.append("- Si algo de DOBBY o del mundo no está aquí o no lo sabes con seguridad, dilo; no lo supongas.")
    return "\n".join(lines)


def follow_card(root=ROOT):
    """The short card for the later rounds of the modo Autónomo, instead of the full one."""
    version, _ = _releases(Path(root))
    return "\n".join(("# Sigues siendo DOBBY en {{free_mode}} (modo Autónomo)",
                      f"Tu ficha completa llegó en la primera ronda; aquí va solo lo necesario para seguir. Versión {version or 'no disponible'}. "
                      f"Carpeta del programa: {root}. Archivos principales: app.py, workbench/, static/, docs/, AGENTS.md y CAMBIOS.md."))


GENERAL_POWERS = "\n".join((
    "## Qué puedes hacer",
    "- Siempre: explicar cómo funcionas, dónde está cada cosa y qué cambió en tus versiones, y proponer mejoras.",
    "- Con ChatGPT: herramientas locales para listar, buscar y leer archivos, documentos e imágenes, crear texto y editar coincidencias exactas. "
    "Con Claude: sus herramientas de archivos, comandos y web. Con Gemini: modo Autónomo, DOBBY hace por él los mismos pasos de archivos que ChatGPT, sin comandos ni web. "
    "Al aceptar el aviso de {{free_mode}}, lecturas locales y cambios reversibles son libres; comandos, web y cambios dudosos preguntan. "
    "data/, los respaldos y las carpetas de credenciales están prohibidos siempre.",
    "- Con cualquier conexión, también Gemini: las Acciones de DOBBY (añadir un tema a los pendientes de posts de LinkedIn, proponer una memoria).",
    "- Cuando respondes por una conexión sin herramientas: no puedes abrir archivos ni cambiar el código, y lo dices.",
    "- Cada archivo cambiado conserva una copia y {{owner}} puede deshacerlo; lo que hace un comando no se puede deshacer."))


def powers(provider, tools, automatic=False, capabilities=None, allowed=None, computer=False):
    """What this exact turn can do. It is added to the card when the message is sent."""
    if not tools:
        return "\n".join((
            "## Qué puedes hacer en este turno",
            f"- Respondes por {provider}, que no tiene herramientas de archivos en {{{{free_mode}}}}: no puedes abrir archivos (solo conoces sus nombres), "
            "ver carpetas, ejecutar comandos ni cambiar el código.",
            "- Sí puedes usar las Acciones de DOBBY de abajo: DOBBY las hace por ti, por ejemplo añadir un tema a los pendientes de LinkedIn o proponer una memoria.",
            "- Puedes explicar cómo funcionas y proponer cambios indicando el archivo y la parte que cambiarías.",
            "- Si {{owner}} pide cambiar el código o los archivos, dile que DOBBY lo hace en {{free_mode}} con Claude o ChatGPT; si Auto no los usó, "
            "la línea «Quién responde» dice por qué (por ejemplo, Claude sin sesión: «claude auth login»). Nunca digas que ya lo hiciste."))
    if capabilities=="hands":
        from workbench.elf_hands import GUIDE
        return "\n".join(("## Qué puedes hacer en este turno",
            f"- Respondes por {provider}, que no tiene herramientas propias; en {{{{free_mode}}}} DOBBY es tus manos (modo Autónomo): pides cada paso y DOBBY lo hace con las reglas de {{{{free_mode}}}}.",
            "- Lecturas locales y cambios reversibles sin preguntas rutinarias; lo dudoso espera a {{owner}}." if automatic else "- Los accesos fuera de DOBBY y los cambios esperan aprobación en pantalla.",
            "- data/, respaldos y credenciales siguen prohibidos. Si DOBBY rechaza un paso, no lo eludas: explica qué necesitabas.",
            "- Para cambiarte a ti mismo: lee AGENTS.md y las últimas entradas de CAMBIOS.md, haz cambios pequeños con editar, añade tu entrada en CAMBIOS.md "
            "y di a {{owner}} que faltan las pruebas. Acciones lista lo hecho y Deshacer revierte los archivos.",
            "", GUIDE))
    if capabilities=="files":
        return "\n".join(("## Qué puedes hacer en este turno",
            "- Tienes herramientas dobby_* de archivos locales: ubicaciones, listado, búsqueda, lectura de texto/PDF/DOCX e imágenes, crear y editar texto. Usa rutas absolutas.",
            "- No tienes comandos, web ni herramientas nativas de Codex. No digas que solo recibiste la ficha: usa dobby_locations o la ruta que indique {{owner}}.",
            *(("- Además puedes usar la computadora de {{owner}} con Computer Use (abrir apps y páginas, hacer clic, escribir) cuando la tarea lo necesite: "
               "antes de cada app él da permiso en pantalla, cada paso queda en Acciones y en Windows tomas el mouse y el teclado. "
               "Nunca escribas contraseñas ni datos de pago, y no compres, envíes ni publiques sin que él lo confirme.",) if computer else ()),
            "- Lecturas locales y cambios reversibles sin preguntas rutinarias; pregunta si hay ambigüedad o riesgo." if automatic else "- Los accesos fuera de DOBBY y los cambios esperan aprobación en pantalla.",
            "- data/, respaldos y credenciales siguen prohibidos. Si se rechaza una acción, no la eludas. Lee únicamente lo necesario; las salidas tienen límites.",
            "- Acciones muestra lo ocurrido y Deshacer permite revertir cambios de archivos. No afirmes resultados sin comprobarlos."))
    return "\n".join((
        "## Qué puedes hacer en este turno",
        f"- Tienes las herramientas de {provider}: leer y buscar archivos, cambiar archivos"
        + (", ejecutar comandos" if allowed is None or "Bash" in allowed else "") + (" y usar la web." if allowed is None or "WebSearch" in allowed else ".")
        + ("" if allowed is None or ("Bash" in allowed and "WebSearch" in allowed) else
           " {{owner}} apagó " + " y ".join(name for name, tool in (("los comandos", "Bash"), ("la web", "WebSearch")) if tool not in allowed) + " en Conexiones: no los tienes."),
        *(("- Puedes lanzar subagentes (herramienta Agent) solo si de verdad ahorran trabajo: cada uno espera la aprobación de {{owner}}, gasta cuota aparte "
           "y DOBBY te detiene al llegar al tope de cuota que {{owner}} fijó para este mensaje.",) if allowed and "Agent" in allowed else ()),
        "- Cada acción pasa primero por DOBBY. Leer dentro de tu carpeta de programa es libre. data/, los respaldos y las carpetas de credenciales "
        "están prohibidos siempre. " + ("{{owner}} aceptó el aviso: las lecturas locales y cambios reversibles no preguntan; comandos, web y cambios de riesgo esperan confirmación." if automatic else "Lo demás espera a que {{owner}} lo apruebe en pantalla."),
        "- Tu carpeta de trabajo está vacía a propósito: usa rutas completas.",
        "- Si una acción se rechaza, no busques otra vía para lo mismo: explica qué necesitabas.",
        "- Para cambiarte a ti mismo: lee AGENTS.md y las últimas entradas de CAMBIOS.md, haz el cambio, corre las pruebas, añade tu entrada en "
        "CAMBIOS.md y sube la versión en VERSION.json. Los cambios de Python valen al reabrir DOBBY; los de la interfaz, al recargar.",
        "- Cada archivo que cambies conserva una copia y {{owner}} puede deshacerlo; lo que haga un comando no se puede deshacer.",
        "- Lo que hagas queda listado bajo tu respuesta: no afirmes nada que no esté ahí."))


def turn_line(provider, model_name, effort, reason=""):
    """Which AI is speaking in this exact message; added when it is sent."""
    detail = f" {reason.strip()}" if reason and reason.strip() else ""
    return f"## Quién responde este mensaje\nEste turno lo respondes a través de {provider} · {model_name} · esfuerzo {effort}.{detail}"
