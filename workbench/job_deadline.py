"""Fecha límite de una vacante: la que da la fuente y la que dice el propio anuncio.

Reed da `expirationDate`, que es cuando caduca el anuncio en Reed, no siempre el plazo de la
empresa: un anuncio puede decir «Closing date: Sunday 1st November 2026» y Reed seguir con el
30 de noviembre. Aquí se lee el texto del anuncio y se usa la fecha más temprana de las dos.

Solo reglas locales: no abre páginas ni consulta modelos. Lo que no tiene fecha clara no se adivina.
"""
from __future__ import annotations

from datetime import date
import re

MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4, "may": 5,
    "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9, "sept": 9, "sep": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
    "enero": 1, "ene": 1, "febrero": 2, "marzo": 3, "abril": 4, "abr": 4, "mayo": 5, "junio": 6, "julio": 7,
    "agosto": 8, "ago": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12, "dic": 12,
}
_MONTH = r"(?P<month>" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\.?"
_DAY = r"(?P<day>[0-3]?\d)(?:st|nd|rd|th|º|°)?"
_YEAR = r"(?P<year>(?:19|20)\d{2})"
_WEEKDAY = (r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?|lunes|martes|mi[ée]rcoles|jueves|viernes|"
            r"s[áa]bado|domingo)\.?,?\s+")
DATE_FORMS = (
    re.compile(r"(?<!\d)" + _YEAR + r"-(?P<month>[01]?\d)-(?P<day>[0-3]?\d)(?!\d)"),                       # 2026-11-01
    re.compile(r"(?<![\d/])(?P<day>[0-3]?\d)[/.-](?P<month>[01]?\d)[/.-](?P<year>(?:20)?\d{2})(?![\d/]|[.-]\d)"),  # 01/11/2026 (día primero, como en Reino Unido)
    re.compile(r"(?<!\w)(?:" + _WEEKDAY + r")?" + _DAY + r"(?:\s+of|\s+de)?\s+" + _MONTH + r"(?:,?\s+(?:de\s+|del\s+)?" + _YEAR + r")?(?!\w)", re.I),
    re.compile(r"(?<!\w)(?:" + _WEEKDAY + r")?" + _MONTH + r"\s+" + _DAY + r"(?:,?\s+" + _YEAR + r")?(?!\w)", re.I),  # November 1st, 2026
)
# Words that introduce the deadline for applying. «Closing» alone is not enough: «closing the accounts».
DEADLINE = re.compile(
    r"\b(?:closing\s+date|closes|closing\s+on|close\s+on|deadline(?!s)|apply\s+(?:by|before|no\s+later\s+than)|"
    r"applications?\s+(?:will\s+)?(?:close|closes|closing|must\s+be\s+(?:received|submitted)\s+by|by)|"
    r"(?:advert|vacancy|job|listing|posting)\s+(?:expiry|expires|end)(?:\s+date)?|expiry\s+date|"
    r"fecha\s+l[ií]mite|fecha\s+de\s+cierre|cierre\s+de\s+(?:la\s+)?(?:convocatoria|candidaturas|inscripciones|solicitudes)|"
    r"cierra\s+el|plazo\s+(?:de\s+(?:inscripci[oó]n|solicitud|presentaci[oó]n)\s+)?hasta)\b", re.I)
# Between those words and the date: «: », « at midnight on ». Not another sentence or another label.
BREAK = re.compile(r"[.!?;](?:\s|$)|[|•\n]|\b(?:start|starting|interview|posted|published|inicio|entrevista|publicad)", re.I)
NOT_CLOSED_AFTER = r"(?![\s-]*(?:loop|circuit|system|source|caption|cell|book))"
# The advert itself says it is closed. Same phrases the link checker reads on the page, plus Spanish.
CLOSED = re.compile(
    r"no\s+longer\s+(?:accepting|available|advertised)|"
    r"(?:job|vacancy|position|role|advert)\s+(?:has\s+)?(?:now\s+)?(?:expired|closed" + NOT_CLOSED_AFTER + r"|been\s+filled)|"
    r"applications?\s+(?:are\s+|is\s+|have\s+|has\s+)?(?:now\s+)?closed" + NOT_CLOSED_AFTER + r"|"
    r"(?:oferta|vacante|convocatoria)\s+(?:ya\s+)?(?:est[áa]\s+)?(?:cerrada|caducada|vencida|expirada)|"
    r"ya\s+no\s+(?:acepta|se\s+aceptan|admite|se\s+admiten)\s+(?:candidaturas|solicitudes)", re.I)
# «If you have not heard from us, assume the position has been filled» does not close anything.
CONDITIONAL = re.compile(r"\b(?:if|assume|unless|may|might|once|when|until|otherwise|should|si|cuando|hasta\s+que|puede)\b", re.I)
WINDOW = 45  # How far after those words the date may start: «closes at midnight on 30th November».


def _build(year, month, day):
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _from_match(match, reference=None):
    parts = match.groupdict()
    month = parts["month"]
    month = int(month) if month.isdigit() else MONTHS.get(month.lower().rstrip("."))
    day = int(parts["day"])
    if not month or not 1 <= day <= 31:
        return None
    if parts.get("year"):
        year = int(parts["year"])
        return _build(year + 2000 if year < 100 else year, month, day)
    # Without a year: the first such day on or after the advert was published. Without that, nothing.
    if reference is None:
        return None
    found = _build(reference.year, month, day)
    if found is None or found < reference:
        found = _build(reference.year + 1, month, day)
    return found


def parse_date(value, reference=None):
    """A single date written by a source or an AI: ISO, 01/11/2026, «1st November 2026», «1 de noviembre de 2026»."""
    text = str(value or "").strip()
    if not text:
        return None
    for form in DATE_FORMS:
        match = form.search(text)
        if match:
            return _from_match(match, reference)
    return None


def iso(value, reference=None):
    found = parse_date(value, reference)
    return found.isoformat() if found else None


def from_text(text, reference=None):
    """The deadline the advert states. With several, the latest: an early-interview date is not the end."""
    text = re.sub(r"\s+", " ", str(text or ""))
    dates = []
    for cue in DEADLINE.finditer(text):
        window = text[cue.end():cue.end() + WINDOW + 40]
        # A deadline phrase with no date («closing date: ongoing», «may close early») gives nothing.
        best = None
        for form in DATE_FORMS:
            match = form.search(window)
            if match and match.start() <= WINDOW and (best is None or match.start() < best.start()):
                best = match
        if best is None or BREAK.search(window[:best.start()]):
            continue
        found = _from_match(best, reference)
        if found:
            dates.append(found)
    return max(dates) if dates else None


def says_closed(text):
    """The advert says it no longer takes applications, outside an «if…» sentence."""
    text = re.sub(r"\s+", " ", str(text or ""))
    for match in CLOSED.finditer(text):
        start = max(text.rfind(mark, 0, match.start()) for mark in (". ", "! ", "? ", "; ", "\n"))
        if not CONDITIONAL.search(text[start + 1:match.start()]):
            return True
    return False


def reference_day(vacancy, fallback=None):
    """When the advert was published; failing that, when DOBBY first saw it."""
    for key in ("posted", "first_seen"):
        found = parse_date(str(vacancy.get(key) or "")[:10])
        if found:
            return found
    return fallback


def effective(vacancy, fallback=None):
    """(date, source): the earliest of the source's closing date and the one the advert states.

    source is «fuente» or «anuncio». Neither present: (None, None)."""
    reference = reference_day(vacancy, fallback)
    listed = parse_date(vacancy.get("closing"), reference)
    stated = from_text(vacancy.get("description"), reference)
    if stated and (listed is None or stated < listed):
        return stated, "anuncio"
    return (listed, "fuente") if listed else (None, None)
