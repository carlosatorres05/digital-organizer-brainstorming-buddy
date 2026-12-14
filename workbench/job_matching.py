"""Comparación conservadora y local de ofertas; no consulta IA ni interpreta permisos."""
from __future__ import annotations

from datetime import date
import html
import re
from workbench import job_deadline
from workbench.search_preferences import excluded_match


def text(value, limit=1200):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))).strip()[:limit]


def weekly_hours(value):
    # Both ends matter: 8–40 h is not an eight-hour vacancy.
    matches = re.findall(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*(?:(?:[-–—]|\bto\b)\s*(\d{1,3}(?:\.\d+)?))?\s*"
                         r"(?:hours?|hrs?|horas?|h)\b\s*(?:(?:per|a|/|each)\s*week|pw\b|p/w\b|semanales|por semana)", str(value or ""), re.I)
    return max(float(number) for match in matches for number in match if number) if matches else None


SKILLS = {
    "Python": r"\bpython\b", "C++": r"\bc\+\+", "C": r"\bc/c\+\+|\bc programming\b", "JavaScript": r"\bjavascript\b",
    "TypeScript": r"\btypescript\b", "React": r"\breact\b", "SQL": r"\bsql\b", "Excel": r"\bexcel\b",
    "MATLAB": r"\bmatlab\b", "OpenCV": r"\bopencv\b", "SOLIDWORKS": r"\bsolidworks\b",
    "AutoCAD": r"\bautocad\b", "CAD": r"\bcad\b", "PLC": r"\bplcs?\b",
    "SCADA": r"\bscada\b", "HMI": r"\bhmi\b", "TIA Portal": r"\btia portal\b", "STM32": r"\bstm32\b",
    "PID": r"\bpid\b", "Lean": r"\blean\b", "Six Sigma": r"six sigma", "DMAIC": r"\bdmaic\b", "Git": r"\bgit\b",
}
CUE = re.compile(r"requir|essential|desirable|must\b|need\b|knowledge|proficien|experience|skilled|skills|"
                 r"qualification|licen[cs]e|bachelor|degree|ability|familiar|competenc|conocim|experiencia|dominio|indispensable|deseable", re.I)
NEGATIVE = re.compile(r"\bno (?:prior |previous )?(?:experience|knowledge|degree|qualification)|not (?:required|essential|necessary)|"
                      r"without (?:experience|a degree)|sin experiencia|no se requiere|no es necesario", re.I)
LEVEL = re.compile(r"\d+\s*\+?\s*(?:years?|años)|commercial|experience|experiencia|professional|industry experience|industrial experience|expert|"
                   r"advanced|intermediate|intermedio|fluency|fluent|mastery|proficien|strong|excellent|extensive|certif|professional|profesional|avanzad", re.I)


def excerpt(vacancy, limit=550):
    description = text(vacancy.get("description"), 4000)
    parts = re.split(r"(?<=[.!?;])\s+", description)
    important = [part for part in parts if CUE.search(part) or weekly_hours(part) is not None or re.search(r"full[- ]time|part[- ]time", part, re.I)]
    return " ".join(dict.fromkeys([*important, *parts]))[:limit]


def skill_evidence(profile):
    """Only explicit professional facts; never contacts, notes, raw chats or other memories."""
    facts = []
    for item in (profile or {}).get("skills") or []:
        scope = text(str(item.get("area") or "") + ": " + ", ".join(map(str, item.get("items") or [])), 450)
        evidence = text(item.get("evidence"), 450)
        if evidence:
            facts.append((scope, scope + "; " + evidence))
    for item in (profile or {}).get("projects") or []:
        scope = text(", ".join(map(str, item.get("technologies") or item.get("tools") or [])), 450)
        if scope:
            facts.append((scope, text("Proyecto " + str(item.get("title") or "") + " (" + str(item.get("status") or "") + "): " + scope, 450)))
    negative = re.compile(r"sin experiencia|sin conocimientos|no experience|no knowledge|not proficient|not familiar|not learned|not used|"
                          r"never|nunca|haven.t|not yet|no he|no sé|no conozco|no tengo|sin acreditar|sin evidencia|unconfirmed|por confirmar|"
                          r"aprendiendo|learning|planned|planificado|previsto|pendiente|quiero aprender|to learn|estudiando", re.I)
    return {name: next((fact for scope, fact in facts if re.search(pattern, scope, re.I) and not negative.search(fact)), "") for name, pattern in SKILLS.items()}


def requirements(vacancy, profile, criteria):
    description = text(vacancy.get("description"), 4000)
    full = " ".join(text(vacancy.get(key), 4000) for key in ("description", "hours", "contract"))
    items, known = [], skill_evidence(profile)

    def add(requirement, offer, status, evidence, importance="No especificado"):
        items.append({"requirement": text(requirement, 220), "offer_evidence": text(offer, 320),
                      "status": status, "profile_evidence": text(evidence, 450), "importance": importance})

    hours = weekly_hours(full)
    if hours is not None:
        ok = hours <= criteria["max_hours"]
        ranges = re.findall(r"(\d{1,2}(?:\.\d+)?)\s*(?:[-–—]|to)\s*(\d{1,2}(?:\.\d+)?)\s*(?:hours?|hrs?|h)\b", full, re.I)
        negotiable = any(float(low) <= criteria["max_hours"] < float(high) for low, high in ranges) or bool(re.search(r"negotiable|flexible hours|horas negociables", full, re.I))
        status = "cumple" if ok else "por_confirmar" if negotiable else "no_cumple"
        add(f"Jornada de hasta {hours:g} h por semana", text(vacancy.get("hours")) or full[:320],
            status, f"Tu máximo semanal declarado es {criteria['max_hours']} h por semana." +
            (" Confirma si aceptan una jornada dentro de ese máximo." if negotiable and not ok else ""), "Condición")
    elif re.search(r"full[- ]time|tiempo completo", full, re.I):
        add("Jornada a tiempo completo", "full-time / tiempo completo", "por_confirmar",
            f"Tu máximo declarado es {criteria['max_hours']} h; confirma las horas concretas del anuncio.", "Condición")

    # Keep the source excerpt beside every comparison. Missing evidence remains unknown.
    sentences = re.split(r"(?<=[.!?;])\s+|[\r\n•]+|\bbut\b|\bpero\b", description)
    for sentence in sentences:
        if not CUE.search(sentence) or NEGATIVE.search(sentence):
            continue
        importance = "Deseable" if re.search(r"desirable|preferred|nice to have|deseable", sentence, re.I) else (
            "Obligatorio" if re.search(r"essential|must\b|required|indispensable|obligatorio", sentence, re.I) else "No especificado")
        matched = False
        for name, pattern in SKILLS.items():
            if not re.search(pattern, sentence, re.I):
                continue
            matched = True
            evidence = known.get(name)
            proven = bool(evidence) and not LEVEL.search(sentence)
            add(name + (" · nivel o experiencia exigidos" if LEVEL.search(sentence) else " · conocimientos"), sentence,
                "cumple" if proven else "por_confirmar",
                evidence + (" No acredita por sí solo el nivel o los años exigidos." if not proven else "") if evidence
                else "No hay evidencia de este conocimiento en tu perfil guardado.", importance)
        if re.search(r"degree|bachelor|título universitario|titulad", sentence, re.I):
            matched = True
            education = (profile or {}).get("education") or []
            ongoing = bool(education) and all(str(item.get("status") or "").lower() in
                                           ("in_progress", "in progress", "ongoing", "en curso") for item in education)
            finished = bool(re.search(r"completed|graduate(?:d)?\b|degree[- ]qualified|must have|degree (?:is )?required", sentence, re.I))
            add("Título universitario terminado" if finished else "Formación universitaria", sentence,
                "no_cumple" if ongoing and finished and importance == "Obligatorio" and not re.search(r"or equivalent|or experience|equivalent experience|o equivalente", sentence, re.I) else "por_confirmar",
                "Tus estudios registrados están en curso; no acreditan un título terminado." if ongoing else
                "Revisa la especialidad y el estado de los estudios: no se confirma equivalencia automáticamente.", importance)
        if not matched:
            # Open-ended qualifications, licences, languages and experience cannot be inferred from keywords.
            add(sentence[:220], sentence, "por_confirmar", "Este requisito necesita comprobarse con tu evidencia y la oferta completa.", importance)

    if excluded_match(full,criteria):
        add("Tipo de trabajo excluido en tus criterios", full[:320], "no_cumple", "Lo excluiste de tus criterios de búsqueda.", "Condición")
    add("Permiso para este puesto, horario y fechas", "No verificado por DOBBY", "por_confirmar",
        "Debe comprobarse con la oferta y tu documentación; el encaje técnico no acredita permiso de trabajo.", "Por verificar")
    return {"items": items, "limited": True,
            "note": "Comparación con el resumen guardado y tu perfil. Puede faltar información: revisa la oferta completa."}


def eligible(vacancy, comparison, today=None):
    """Exclude explicit conflicts from recommendations; keep them in the full inbox."""
    today = today or date.today()
    if vacancy.get("state") in ("descartada", "caducada", "enviada", "seguimiento") or vacancy.get("link_status") in ("no_existe", "parece_cerrada"):
        return False
    # The earlier of the source's closing date and the one the advert states; an advert that says it closed is out.
    deadline, _ = job_deadline.effective(vacancy)
    if deadline and deadline < today or job_deadline.says_closed(vacancy.get("description")):
        return False
    if any(item["status"] == "no_cumple" and item["importance"] != "Deseable" for item in comparison["items"]):
        return False
    # Full-time and clearly distant roles are kept as alternatives, not sold as the best fit.
    return not any(re.search(r"tiempo completo|fuera de |modalidad excluida|autónomo|Parece un puesto sénior|No se ve relación clara", str(gap), re.I)
                   for gap in vacancy.get("gaps") or [])


def local_order(vacancies, profile, criteria, today=None):
    matches = []
    for item in vacancies:
        comparison = requirements(item, profile, criteria)
        if eligible(item, comparison, today) and float(item.get("score") or 0) > 0:
            proven = sum(row["status"] == "cumple" for row in comparison["items"])
            matches.append((float(item.get("score") or 0) + proven * 4, str(item.get("id") or item.get("title") or ""), item))
    return [item for _, _, item in sorted(matches, key=lambda row: (-row[0], row[1]))]
