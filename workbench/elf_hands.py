"""Modo Autónomo de free mode: DOBBY hace los pasos que pide una IA sin herramientas propias.

Hoy es Gemini: `agy acp` no tiene herramientas de archivos en DOBBY. La IA no toca nada; escribe

    ```dobby-archivo
    {"herramienta": "leer", "argumentos": {"path": "C:/Users/.../workbench/chat.py"}}
    ```

DOBBY ejecuta cada paso con las mismas herramientas acotadas que usa ChatGPT (`local_files.py`)
y las mismas reglas, preguntas y copias para Deshacer de free mode (`elf.py`). Después le
devuelve los resultados en una consulta nueva, hasta que la IA responde sin pedir pasos o se
llega al límite de rondas. Cada ronda usa el plan de esa IA: por eso hay límites.
"""
from __future__ import annotations

import json
import re

from workbench.dobby_actions import BLOCK as ACTION_BLOCK
from workbench.local_files import TOOLS

MAX_ROUNDS = 5
MAX_PER_ROUND = 6
OLD_RESULT = 1200  # Results of earlier rounds are resent shortened; the latest round goes whole.
BLOCK = re.compile(r"```[ \t]*dobby[-_ ]archivo[ \t]*\r?\n(.*?)\r?\n?```[ \t]*", re.S | re.I)
NAMES = {spec["name"] for spec in TOOLS}
ALIASES = {"ubicaciones": "dobby_locations", "listar": "dobby_list_directory", "leer": "dobby_read_file",
           "buscar": "dobby_search_files", "editar": "dobby_edit_file", "crear": "dobby_create_file"}
SHORT = {value: key for key, value in ALIASES.items()}

GUIDE = "\n".join((
    "## Manos de DOBBY (modo Autónomo)",
    "No tienes herramientas propias, pero DOBBY hace los pasos por ti. Para pedir uno, escribe un bloque así y termina tu mensaje:",
    "```dobby-archivo",
    '{"herramienta": "leer", "argumentos": {"path": "C:/Users/ana/Projects/ai-workbench/workbench/chat.py", "offset": 0, "limit": 6000}}',
    "```",
    "- ubicaciones {} · listar {path, offset?, limit?} · buscar {path, query, contents?} · leer {path, offset?, limit?}",
    "- editar {path, old, new}: old debe aparecer exactamente una vez; lee el archivo antes. crear {path, content}: solo archivos nuevos.",
    "- Rutas absolutas; usa / en vez de \\ para que el JSON sea válido.",
    f"- Hasta {MAX_PER_ROUND} bloques por mensaje y {MAX_ROUNDS} rondas por respuesta. DOBBY te devuelve los resultados en el siguiente mensaje. "
    "Cada ronda es una consulta nueva a tu plan: pide solo lo necesario y lee por partes.",
    "- No hay comandos ni web: no puedes correr las pruebas. Si cambias el código, díselo a {{owner}} y anota en CAMBIOS.md que faltan las pruebas.",
    "- Cuando termines, responde a {{owner}} sin bloques dobby-archivo (las Acciones de DOBBY sí pueden ir al final). No afirmes cambios que DOBBY no confirmó.",
))


def _json(body):
    try:
        return json.loads(body)
    except ValueError:
        # A Windows path written with single backslashes is not valid JSON. Only the path is mended,
        # so the text of an edit is never changed.
        mended = re.sub(r'("path"\s*:\s*")([^"]*)(")', lambda match: match.group(1) + match.group(2).replace("\\", "/") + match.group(3), body)
        try:
            return json.loads(mended)
        except ValueError:
            return None


def requests(text):
    """The steps an answer asks for, the problems with the ones DOBBY cannot read, and the rest of the text."""
    calls, problems = [], []
    for match in BLOCK.finditer(text or ""):
        value = _json(match.group(1).strip())
        if not isinstance(value, dict):
            problems.append("Un bloque dobby-archivo no era JSON válido; no se hizo nada con él.")
            continue
        name = str(value.get("herramienta") or value.get("tool") or "").strip()
        name = ALIASES.get(name.casefold(), name)
        arguments = value.get("argumentos", value.get("arguments", {}))
        if name not in NAMES or not isinstance(arguments, dict):
            problems.append(f"«{str(value.get('herramienta') or value.get('tool') or '')[:40]}» no es una herramienta de DOBBY; no se hizo nada.")
            continue
        calls.append({"tool": name, "arguments": arguments})
    return BLOCK.sub("", text or "").strip(), calls, problems


def _usage(total, usage):
    if isinstance(usage, dict):
        for key, value in usage.items():
            if type(value) is int and value >= 0:
                total[key] = total.get(key, 0) + value
    return total


def _result_text(result):
    return "\n".join(item.get("text", "") for item in result.get("contentItems", []) if isinstance(item, dict) and item.get("type") == "inputText")


def run(ask, prompt, files, report=lambda text: None, rounds=MAX_ROUNDS, follow=None):
    """Ask, do the steps, ask again with the results. `ask(text, first)` returns an answer dict.

    `follow` is the shorter prompt for the later rounds: the AI already read the full one.
    """
    history, usage, thoughts, kept_actions = [], {}, [], []
    answer = None
    for number in range(1, rounds + 1):
        if number > 1:
            report(f"Autónomo · ronda {number} de {rounds}…")
        text = prompt if not history else "\n\n".join((follow or prompt, "# Lo que ya pediste y lo que DOBBY hizo", *history,
                                                         f"# Ronda {number} de {rounds}", "Sigue con la tarea. Pide más pasos solo si hacen falta; si ya terminaste, responde a {{owner}}."))
        answer = ask(text, number == 1)
        _usage(usage, answer.get("usage"))
        if isinstance(answer.get("thought"), str) and answer["thought"].strip():
            thoughts.append((f"— Ronda {number} —\n" if rounds > 1 else "") + answer["thought"].strip())
        clean, calls, problems = requests(answer.get("answer"))
        if not calls and not problems:
            answer["answer"] = clean
            break
        if number == rounds or files.session.stop_requested():
            note = "DOBBY detuvo el modo Autónomo" + (" porque {{owner}} lo pidió" if files.session.stop_requested() else f" al llegar a {rounds} rondas")
            answer["answer"] = (clean + "\n\n" if clean else "") + f"({note}; lo hecho está en Acciones.)"
            break
        # Acciones de DOBBY written along the way are kept for the final answer.
        kept_actions += [match.group(0) for match in ACTION_BLOCK.finditer(clean)]
        clean = ACTION_BLOCK.sub("", clean).strip()
        results = []
        for index, call in enumerate(calls[:MAX_PER_ROUND]):
            report(f"Autónomo · ronda {number}: {SHORT.get(call['tool'], call['tool'])} {str(call['arguments'].get('path', ''))[-60:]}".rstrip())
            result = files.call({"callId": f"{number}-{index}", "tool": call["tool"], "arguments": call["arguments"]})
            arguments = json.dumps(call["arguments"], ensure_ascii=False)
            arguments = arguments if len(arguments) <= 300 else arguments[:300] + "…"
            results.append(f"### {SHORT.get(call['tool'], call['tool'])} {arguments}\n" + ("Hecho" if result.get("success") else "No se hizo") + ":\n" + _result_text(result))
        if len(calls) > MAX_PER_ROUND:
            problems.append(f"Solo se hicieron los primeros {MAX_PER_ROUND} pasos de este mensaje.")
        # Older rounds are shortened so each new query does not keep growing.
        history = [item if len(item) <= OLD_RESULT else item[:OLD_RESULT] + "\n[…resultado anterior acortado; vuelve a pedirlo si lo necesitas]" for item in history]
        history.append("\n".join((f"## Ronda {number}", "Tu mensaje:", clean[:2000] or "(solo pasos)", "", "Resultados de DOBBY:", *results, *problems)))
    if kept_actions:
        answer["answer"] = (answer["answer"] + "\n\n" + "\n\n".join(kept_actions)).strip()
    answer["usage"] = usage or answer.get("usage")
    if thoughts:
        answer["thought"] = "\n\n".join(thoughts)
    answer["rounds"] = number
    return answer
