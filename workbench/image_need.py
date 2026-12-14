"""Does this message ask DOBBY to make an image? Local rules only, no model.

Pedido de the owner (21 nov 2026): activar la generación de imágenes de ChatGPT solo cuando
se pide una imagen (fotos para posts de LinkedIn, bocetos para los juegos). Hablar de una
imagen, mirar una adjunta o pedir el código de un dibujo no cuenta.
"""
from __future__ import annotations

import re

from workbench.web_need import plain

MAKE = (r"(genera|generame|generar|crea|creame|crear|haz|hazme|hacer|dibuja|dibujame|dibujar|disena|disename|disenar|ilustra|"
        r"pinta|pintame|quiero|necesito|ocupo|dame|make|create|draw|generate|design)")
PICTURE = (r"(imagen(es)?|foto(s|grafia)?|ilustracion(es)?|dibujo(s)?|logo(tipo)?s?|icono(s)?|portada(s)?|banner(s)?|poster(s)?|"
           r"fondo de pantalla|wallpaper|avatar(es)?|sprite(s)?|concept art|arte conceptual|boceto(s)? visual(es)?|picture|image|illustration|drawing)")
ASKS = re.compile(r"\b" + MAKE + r"\b(?:\s+\S+){0,4}?\s+(una?|unas?|unos?|el|la|los|las|mi|me|otra|otro|\d+)?\s*" + PICTURE + r"\b", re.I)
# Not a request to draw: looking at an attached image, code that draws, or editing an existing file.
NOT_ASKED = re.compile(r"\b(adjunt[ao]s?|esta imagen|esta foto|la imagen que|la foto que|en la imagen|de la imagen|"
                       r"codigo|svg|css|html|canvas|script|funcion|carpeta|archivo|redimensiona|recorta|comprime|"
                       r"ideas?|texto|titulo|frase|describe|descripcion|prompt)\b", re.I)
# «dibuja un gato», «píntame un paisaje»: these verbs alone already mean a picture.
DRAW = re.compile(r"\b(dibuja|dibujame|pinta|pintame|ilustra|ilustrame|draw)\b\s+(un|una|unos|unas|el|la|los|las|mi|a|an|the|\d+)\b", re.I)


def asks(task):
    text = plain(task)
    return bool(ASKS.search(text) or DRAW.search(text)) and not NOT_ASKED.search(text)


# Goes before the message when the connection that answers cannot draw.
NO_IMAGE_NOTE = ("[Nota de DOBBY: este mensaje pide una imagen y esta conexión no puede generarla ahora. "
                 "Dilo claramente; puedes describirla o escribir el texto (prompt) para generarla, pero no digas que la creaste.]")
