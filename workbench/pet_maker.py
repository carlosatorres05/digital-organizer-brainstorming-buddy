"""Make another pet for DOBBY from a photo or a description (pedido de the owner, 24 nov 2026).

This file is only the local logic, no model is called here:
- `build_prompt` writes the text that an image AI (today only ChatGPT draws in DOBBY) gets, so the
  result is a sprite sheet that `static/dobby-mascota.js` can animate as it is: 6 columns x 4 rows.
- `save_sheet` checks what the AI returned, turns its flat magenta background into transparency
  and keeps it in `<base>/<id>/` with a small `pet.json`.
Rows, top to bottom, are the four states of the component: appearing, working, success, idle.
"""
from __future__ import annotations

import base64
import io
import json
import re
import time
import unicodedata
from pathlib import Path

COLUMNS, ROWS, CELL = 6, 4, 256          # 1536 x 1024: a 3:2 image, which the image models support.
SIZE = (COLUMNS * CELL, ROWS * CELL)
KEY = (255, 0, 255)                      # The flat background we ask for; it becomes transparent.
STATES = ("appearing", "working", "success", "idle")
MAX_BYTES = 12 * 1024 * 1024
PNG = b"\x89PNG\r\n\x1a\n"


class PetError(ValueError):
    """A problem the owner can read: it explains what failed in plain Spanish."""


def slug(name):
    text = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "mascota"


def build_prompt(description="", *, name="", has_photo=False):
    """The text for the image AI. With a photo, the pet looks like it; with a description, like that."""
    description = " ".join(str(description or "").split())[:1200]
    if not description and not has_photo:
        raise PetError("Dime cómo es la mascota (una descripción) o sube una foto.")
    who = f"Se llama «{name.strip()[:40]}». " if str(name or "").strip() else ""
    source = ("Usa la foto adjunta como referencia: conserva su forma, colores y rasgos que la hacen reconocible, "
              "pero dibújala como personaje de caricatura limpia (no pegues la foto)."
              if has_photo else "")
    wanted = f"Descripción de {{{{owner}}}}: {description}" if description else ""
    states = ("Fila 1 · APARECIENDO: la mascota aparece entre destellos y saluda (6 cuadros).\n"
              "Fila 2 · TRABAJANDO: ocupada, concentrada, con un movimiento que se repite (6 cuadros).\n"
              "Fila 3 · CELEBRANDO: salta o levanta los brazos de alegría (6 cuadros).\n"
              "Fila 4 · EN ESPERA: quieta, respirando y parpadeando con calma (6 cuadros).")
    return (f"Crea UNA sola imagen: una hoja de sprites para animar una mascota. {who}\n{source}\n{wanted}\n\n"
            f"Formato obligatorio:\n"
            f"- Imagen horizontal de {SIZE[0]}x{SIZE[1]} píxeles dividida en una cuadrícula exacta de {COLUMNS} columnas por {ROWS} filas "
            f"(24 cuadros iguales y cuadrados de {CELL}x{CELL}). Sin líneas, marcos, números ni texto.\n"
            f"- Cada fila es una animación de izquierda a derecha:\n{states}\n"
            f"- El MISMO personaje en los 24 cuadros: mismo tamaño, proporciones, colores y estilo; centrado en su cuadro, "
            f"con la cabeza y los pies siempre en el mismo lugar, y sin tocar los bordes del cuadro.\n"
            f"- Fondo: un color plano magenta puro (#FF00FF) en toda la imagen, sin degradados, sombras en el suelo ni luces que lo manchen; "
            f"el personaje no debe usar ese magenta.\n"
            f"- Contorno limpio y estilo consistente; sin marcas de agua.").strip()


def process(data):
    """PNG/JPEG/WebP bytes from the AI -> PNG bytes of exactly SIZE with the magenta turned transparent."""
    if not isinstance(data, (bytes, bytearray)) or not data or len(data) > MAX_BYTES:
        raise PetError("La imagen está vacía o es demasiado grande (máximo 12 MB).")
    try:
        from PIL import Image
    except ImportError:
        raise PetError("Falta Pillow para preparar la hoja. Instálalo con «python -m pip install pillow».") from None
    try:
        image = Image.open(io.BytesIO(bytes(data)))
        image.load()
    except Exception:
        raise PetError("No pude leer la imagen: está dañada o no es PNG, JPEG ni WebP.") from None
    image = image.convert("RGB")
    width, height = image.size
    if width < COLUMNS * 64 or height < ROWS * 64 or abs(width / height - SIZE[0] / SIZE[1]) > 0.08:
        raise PetError(f"La hoja debe ser horizontal 3:2 (6 columnas por 4 filas); esta mide {width}x{height}. Pide otra.")
    image = image.resize(SIZE, Image.LANCZOS).convert("RGBA")
    pixels = image.load()
    cleared = 0
    for y in range(SIZE[1]):
        for x in range(SIZE[0]):
            r, g, b, _ = pixels[x, y]
            # Magenta: lots of red and blue, little green. Soft edges fade out instead of leaving a pink halo.
            closeness = min(r, b) - g
            if closeness > 150:
                pixels[x, y] = (0, 0, 0, 0)
                cleared += 1
            elif closeness > 70:
                alpha = int(255 * (150 - closeness) / 80)
                pixels[x, y] = (min(r, g + 40), g, min(b, g + 40), alpha)
    if cleared < SIZE[0] * SIZE[1] * 0.25:
        raise PetError("No encontré el fondo magenta liso. Pide otra hoja con el fondo #FF00FF sin degradados.")
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def save_sheet(base, name, data, *, description="", source="descripción"):
    """Keep a finished pet under `base`/<id>/. Returns its record. Never overwrites another pet: -2, -3…"""
    base = Path(base)
    png = process(data)
    identifier, number = slug(name), 1
    while (base / identifier).exists():
        number += 1
        identifier = f"{slug(name)}-{number}"
    folder = base / identifier
    folder.mkdir(parents=True)
    (folder / "sheet.png").write_bytes(png)
    record = {"id": identifier, "name": str(name or "Mascota").strip()[:40] or "Mascota", "source": source,
              "description": " ".join(str(description or "").split())[:1200], "made": time.strftime("%Y-%m-%d %H:%M"),
              "columns": COLUMNS, "rows": ROWS, "states": list(STATES)}
    (folder / "pet.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record


def from_base64(text):
    try:
        return base64.b64decode(text, validate=True)
    except (ValueError, TypeError):
        raise PetError("Los datos de la imagen no son válidos.") from None


def list_pets(base):
    """Every saved pet (newest last). A folder without a readable pet.json or sheet.png is ignored."""
    pets = []
    base = Path(base)
    if base.is_dir():
        for folder in sorted(base.iterdir()):
            try:
                record = json.loads((folder / "pet.json").read_text(encoding="utf-8"))
                if (folder / "sheet.png").is_file() and record.get("id") == folder.name:
                    pets.append(record)
            except (OSError, ValueError):
                continue
    return pets
