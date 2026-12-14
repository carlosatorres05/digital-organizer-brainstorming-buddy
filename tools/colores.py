"""Temas de DOBBY: convierte los colores fijos de static/style.css en variables y genera static/themes.css.

Uso (desde la carpeta de DOBBY):  python tools/colores.py

Qué hace, sin consultar ninguna IA:
1. Cada color escrito en style.css (por ejemplo `#111111`) pasa a una variable según dónde se usa:
   fondo (`--bg-…`), texto (`--fg-…`), borde (`--bd-…`) o sombra (`--sh-…`). Así el mismo color
   puede aclararse distinto si es un fondo o un texto. Cada variable lleva su color original de reserva,
   `var(--bg-111111,#111111)`: si themes.css no llega (por ejemplo, un servidor viejo aún abierto), se ve el tema oscuro.
2. Genera themes.css con el tema oscuro original, el tema claro y los colores verde, azul y gris.
   - Claro: los fondos oscuros pasan a casi blancos; los textos claros, a oscuros; los bordes, a grises medios.
   - Azul y gris: solo cambian los colores verdosos (el acento de DOBBY). Rojos y ámbar (avisos) no cambian.
3. Desde 0.1.63, un juego completo de colores por combinación (oscuro o claro, con verde, azul o gris) que se
   aplica a una sola parte de la página con `data-scope="light-blue"` (o `dark-green`, `dark-gray`…). Así cada
   sección puede tener su propio estilo entero: fondo, textos, bordes y botones, sin mezclarse con el resto.

Si añades un color nuevo en style.css, vuelve a correr este archivo. Se puede repetir sin problemas.
"""
from __future__ import annotations

import colorsys
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
STYLE, THEMES = ROOT / "static" / "style.css", ROOT / "static" / "themes.css"
HEX = re.compile(r"#([0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{4}|[0-9a-fA-F]{3})\b")
VAR = re.compile(r"var\(--(bg|fg|bd|sh)-([0-9a-f]{6}(?:[0-9a-f]{2})?)(?:,#[0-9a-f]+)?\)")
# A variable written without its fallback colour (older runs of this tool).
BARE = re.compile(r"var\(--(bg|fg|bd|sh)-([0-9a-f]{6}(?:[0-9a-f]{2})?)\)")
# The semantic variables of the first :root rule, and what each one is.
ROOT_ROLES = {"--bg": "bg", "--surface": "bg", "--surface-raised": "bg", "--soft": "bg", "--ink": "fg", "--muted": "fg", "--accent": "fg", "--line": "bd"}
BLUE_HUE = 212 / 360


def role(prop):
    prop = prop.strip().lower()
    if prop.startswith("background") or prop == "--file-color":
        return "bg"
    if prop.startswith(("border", "outline", "column-rule", "scrollbar")):
        return "bd"
    if prop in ("box-shadow", "text-shadow", "filter"):
        return "sh"
    return "fg"


def expand(value):
    value = value.lower()
    if len(value) in (3, 4):
        value = "".join(char * 2 for char in value)
    return value


def convert(css):
    """Replace every fixed colour outside the first :root rule with its variable (and the colour as fallback)."""
    start = css.index(":root{")
    end = css.index("}", start) + 1
    head, body = css[:end], BARE.sub(lambda match: f"var(--{match.group(1)}-{match.group(2)},#{match.group(2)})", css[end:])
    pieces, last = [], 0
    for match in HEX.finditer(body):
        before = body[:match.start()]
        if re.search(r"var\(--(?:bg|fg|bd|sh)-[0-9a-f]+,$", before):
            continue  # Already the fallback of its variable.
        cut = max(before.rfind("{"), before.rfind(";"), before.rfind("}"))
        declaration = before[cut + 1:]
        if cut < 0 or body[cut] == "}" or ":" not in declaration:
            continue  # A selector such as #add, not a colour.
        prop, value = declaration.split(":", 1)[0], expand(match.group(1))
        pieces.append(body[last:match.start()])
        pieces.append(f"var(--{role(prop)}-{value},#{value})")
        last = match.end()
    pieces.append(body[last:])
    return head + "".join(pieces)


def parts(value):
    value = expand(value)
    r, g, b = (int(value[index:index + 2], 16) / 255 for index in (0, 2, 4))
    alpha = value[6:8] if len(value) == 8 else ""
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    return hue, light, sat, alpha


def text(hue, light, sat, alpha=""):
    r, g, b = colorsys.hls_to_rgb(hue, min(max(light, 0), 1), min(max(sat, 0), 1))
    return "#" + "".join(f"{round(channel * 255):02x}" for channel in (r, g, b)) + alpha


def clamp(value, low, high):
    return min(max(value, low), high)


def to_light(kind, hue, light, sat, alpha):
    if kind == "bg":
        light = clamp(0.985 - (light - 0.06) * 0.6, 0.72, 0.99) if light < 0.5 else clamp(1 - light, 0.18, 0.45)
    elif kind == "fg":
        light = min(1 - light, 0.40) if light >= 0.5 else max(1 - light, 0.92)
    elif kind == "bd":
        light = clamp(1 - light, 0.55, 0.86)
    else:  # Shadows stay dark and softer; a light glow becomes a soft shadow.
        light = min(light, 0.1)
        alpha = f"{max(1, int(int(alpha or 'ff', 16) * 0.45)):02x}"
    return hue, light, sat, alpha


def is_accent(hue, sat):
    return 75 / 360 <= hue <= 185 / 360 and sat >= 0.05


def to_accent(accent, kind, theme, hue, light, sat, alpha):
    if accent == "blue":
        # Clear accents get a recognisable blue; the faint tints of greys stay faint.
        return BLUE_HUE, light, min(max(sat * 1.6, 0.42), 0.75) if sat >= 0.15 else sat * 1.35, alpha
    # Gray or white: no tint; in the dark theme the accent texts become almost white.
    if kind == "fg" and theme == "dark" and light > 0.55:
        light = min(light + 0.12, 0.93)
    return hue, light, 0, alpha


def blocks(variables):
    """themes.css: dark (original), light, and the blue and gray accents of each."""
    rows = {"dark": [], "light": [], ("dark", "blue"): [], ("dark", "gray"): [], ("light", "blue"): [], ("light", "gray"): []}
    for name, kind, value in variables:
        hue, light, sat, alpha = parts(value)
        rows["dark"].append((name, text(hue, light, sat, alpha)))
        lighter = to_light(kind, hue, light, sat, alpha)
        rows["light"].append((name, text(*lighter)))
        if is_accent(hue, sat):
            for accent in ("blue", "gray"):
                rows[("dark", accent)].append((name, text(*to_accent(accent, kind, "dark", hue, light, sat, alpha))))
                rows[("light", accent)].append((name, text(*to_accent(accent, kind, "light", *lighter))))
    selectors = {"dark": ":root", "light": ':root[data-theme="light"]', ("dark", "blue"): ':root[data-accent="blue"]',
                 ("dark", "gray"): ':root[data-accent="gray"]', ("light", "blue"): ':root[data-theme="light"][data-accent="blue"]',
                 ("light", "gray"): ':root[data-theme="light"][data-accent="gray"]'}
    out = ["/* Generado por tools/colores.py a partir de style.css. No lo edites a mano: cambia style.css y vuelve a correrlo.",
           "   Oscuro es el tema original; claro y los colores azul y gris se calculan con reglas fijas (ver tools/colores.py). */"]
    for key, selector in selectors.items():
        extra = "color-scheme:light;" if key == "light" else ""
        out.append(selector + "{" + extra + "".join(f"{name}:{value};" for name, value in rows[key]) + "}")
    # One section with its own style (0.1.63): the whole set, so nothing of the rest of the page leaks in.
    for theme in ("dark", "light"):
        for accent in ("green", "blue", "gray"):
            values = dict(rows[theme])
            if accent != "green":
                values.update(rows[(theme, accent)])
            out.append(f'[data-scope="{theme}-{accent}"]' + "{color-scheme:" + theme + ";"
                       + "".join(f"{name}:{value};" for name, value in values.items()) + "}")
    return "\n".join(out) + "\n"


def main():
    raw = STYLE.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    css = convert(raw.replace("\r\n", "\n"))
    root = css[css.index(":root{"):css.index("}", css.index(":root{"))]
    variables = [(name, ROOT_ROLES[name], value) for name, value in re.findall(r"(--[a-z-]+):#([0-9a-fA-F]{3,8})\b", root) if name in ROOT_ROLES]
    used = sorted(set(VAR.findall(css)))
    variables += [(f"--{kind}-{value}", kind, value) for kind, value in used]
    STYLE.write_bytes(css.replace("\n", newline).encode("utf-8"))
    THEMES.write_bytes(blocks(variables).replace("\n", newline).encode("utf-8"))
    print(f"{len(variables)} colores con tema claro; {sum(1 for _, _, value in variables if is_accent(*[parts(value)[i] for i in (0, 2)]))} cambian con el color de acento.")


if __name__ == "__main__":
    sys.exit(main())
