"""Does this message need the internet? Local rules, plus the local model when it answered.

Pedido de the owner (21 nov 2026): DOBBY no supo qué era Muse, de Meta, porque la IA contestó
de memoria. Lo que es nuevo, cambia con el tiempo o se pide buscar debe ir a una conexión
que pueda buscar en la web (hoy ChatGPT, con la misma búsqueda que ya usa Empleo).

Nothing here calls a plan: the words are read by these rules, and the local model (Ollama)
already gives its «web» answer in the same reading that chooses the kind of task.
"""
from __future__ import annotations

import re
import unicodedata


def plain(text):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    return " ".join(text.lower().split())


# the owner asks for it in so many words: always searched.
EXPLICIT = re.compile(
    r"\b(busca|buscame|buscalo|buscala|buscar|investiga|investigalo|googlea|checa|revisa|consulta)\b[^.?!]{0,40}"
    r"\b(internet|la web|google(?! drive| docs| sheets)|en linea|online)\b|\ben (internet|la web)\b|\bhttps?://|\bwww\.", re.I)
# A search about the owner's own things stays local: his imported chats, memories or files.
LOCAL = re.compile(r"\b(mis|tus) (chats|memorias|notas|archivos|carpetas|conversaciones)\b|\ben (chatgpt|claude) (le |te )?(dije|pregunte|hable)", re.I)
# Signals that the answer depends on the present, or on something the AI may not know.
CURRENT = re.compile(
    r"\b(noticias?|ahora mismo|actualmente|esta semana|en este momento|recientes?|recientemente|"
    r"nuev[oa]s? (modelo|version|iphone|consola|lanzamiento)|lanzamiento|lanzaron|anunci(o|aron)|"
    r"precio|cuanto cuesta|cuanto vale|cotizacion|tipo de cambio|clima|pronostico|marcador|quien gano|resultados? del|"
    r"ubicas|has oido|20(2[6-9]|3\d))\b", re.I)


def explicit(task):
    return bool(EXPLICIT.search(plain(task)))


def rule(task):
    """The rule reading alone: 'explicit', 'current' or None."""
    text = plain(task)
    if EXPLICIT.search(text):
        return "explicit"
    if LOCAL.search(text):
        return None
    return "current" if CURRENT.search(text) else None


def decide(task, mode, local=None):
    """Return (needs_web, reason). Asking for it always counts; then the local model; then the rules.

    Programming needs the internet only when asked or when the local model sees it (a new library,
    an API, a current version): the word rules alone are too loose for code.
    """
    found = rule(task)
    if found == "explicit":
        return True, "lo pediste"
    if LOCAL.search(plain(task)):
        return False, None  # His own chats, memories and files are not searched on the internet.
    if local is not None and isinstance(local.get("web"), bool):
        return (True, f"el modelo local ({local.get('model')}) vio que depende de información actual") if local["web"] else (False, None)
    if found == "current" and mode != "Desarrollo":
        return True, "habla de algo actual o reciente"
    return False, None


# Goes before the message when the connection that answers cannot search.
NO_WEB_NOTE = ("[Nota de DOBBY: este mensaje parece necesitar información actual de internet y esta conexión no puede buscar ahora. "
               "Si no lo sabes con seguridad o puede haber cambiado, dilo claramente y no inventes; no supongas otra cosa en su lugar.]")


# First half of a message divided in two (search, then program): what the connection that searches is asked.
HELPER_PROMPT = ("Otra IA ({coder}) va a programar esta tarea de {{{{owner}}}} y no puede buscar en internet. Busca lo que necesite saber "
                 "y que pueda haber cambiado: versiones, documentación oficial, APIs, límites, precios o ejemplos actuales. "
                 "No programes la solución completa. Responde con los datos encontrados, breves y ordenados, y la fuente de cada uno.\n\n"
                 "Tarea de {{{{owner}}}}:\n{task}")
HELPER_LIMIT = 6000  # Characters of findings handed to the connection that programs.
