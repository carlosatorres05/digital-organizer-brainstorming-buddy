"""Criterios públicos de empleo: validación y comparación local, sin red ni IA."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata

MODES = {"onsite": "presencial", "hybrid": "híbrido", "remote": "remoto"}


def normal(value):
    return "".join(c for c in unicodedata.normalize("NFKD", str(value).casefold()) if not unicodedata.combining(c))


def is_uk(country):
    return normal(country).strip() in ("gb", "uk", "reino unido", "united kingdom", "great britain")


def revision(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def validate(value):
    if not isinstance(value, dict):
        raise ValueError("Revisa los criterios de búsqueda.")
    fields = {"country", "city", "ideal_min", "ideal_max", "max_hours", "leave_by", "work_modes", "areas", "adjacent", "excluded", "sites", "keywords", "notes", "exclude_senior", "profile_description"}
    if set(value) not in (fields, fields-{"profile_description"}):
        raise ValueError("Faltan criterios o hay campos no admitidos. Vuelve a abrir el editor.")
    value={"profile_description":"",**value}
    result = {}
    for key, limit, required in (("country", 80, True), ("city", 100, True), ("leave_by", 7, False), ("notes", 600, False), ("profile_description",600,False)):
        text = value[key]
        if not isinstance(text, str) or len(text) > limit or any(ord(c) < 32 and c not in "\n\t" for c in text) or required and not text.strip():
            raise ValueError("Revisa país, ciudad, fecha y disponibilidad.")
        result[key] = text.strip()
    if result["leave_by"] and not re.fullmatch(r"[12]\d{3}-(?:0[1-9]|1[0-2])", result["leave_by"]):
        raise ValueError("Disponible hasta debe ser un mes válido, o quedar vacío.")
    for key in ("ideal_min", "ideal_max", "max_hours"):
        if type(value[key]) is not int or not 1 <= value[key] <= 80:
            raise ValueError("Las horas semanales deben ser enteros entre 1 y 80.")
        result[key] = value[key]
    if not result["ideal_min"] <= result["ideal_max"] <= result["max_hours"]:
        raise ValueError("El mínimo ideal no puede superar al máximo ideal ni al límite semanal.")
    for key, maximum, required in (("work_modes", 3, True), ("areas", 24, True), ("adjacent", 24, False), ("excluded", 24, False), ("sites", 20, True), ("keywords", 12, True)):
        items = value[key]
        if not isinstance(items, list) or len(items) > maximum or any(not isinstance(item, str) or not item.strip() or len(item) > 100 or any(ord(c) < 32 for c in item) for item in items):
            raise ValueError("Revisa las listas: hasta 24 áreas/exclusiones, 12 términos y 20 fuentes, 100 caracteres por elemento.")
        result[key] = list(dict.fromkeys(item.strip() for item in items))
        if required and not result[key] or key == "work_modes" and any(item not in MODES for item in result[key]):
            raise ValueError("Elige alguna modalidad, área, término y fuente válidos.")
    if type(value["exclude_senior"]) is not bool:
        raise ValueError("Revisa la preferencia de nivel sénior.")
    result["exclude_senior"] = value["exclude_senior"]
    return result


def to_form(criteria):
    return {"country": criteria.get("country", "Reino Unido"), "city": criteria["city"], "ideal_min": criteria["ideal_hours"][0],
            "ideal_max": criteria["ideal_hours"][1], "max_hours": criteria["max_hours"], "leave_by": criteria.get("leave_by") or "",
            "work_modes": criteria.get("work_modes", list(MODES)), "areas": criteria["areas"], "adjacent": criteria["adjacent"],
            "excluded": criteria["excluded"], "sites": criteria["sites"], "keywords": criteria["keywords"],
            "notes": criteria.get("notes", ""), "profile_description":criteria.get("profile_description", ""), "exclude_senior": criteria.get("exclude_senior", True)}


def apply(criteria, form):
    return {**criteria, **{key: form[key] for key in ("country", "city", "max_hours", "leave_by", "work_modes", "areas", "adjacent", "excluded", "sites", "keywords", "notes", "exclude_senior", "profile_description")},
            "ideal_hours": (form["ideal_min"], form["ideal_max"]), "configured": True}


def area_patterns(terms, aliases):
    patterns = {}
    for term in terms:
        normalized = normal(term)
        known = [pattern for label, pattern in aliases.items() if normal(label) == normalized or re.search(pattern, normalized, re.I)]
        patterns[term] = "|".join([*known, r"(?<!\w)" + re.escape(normalized) + r"(?!\w)"])
    return patterns


def excluded_matches(text, criteria):
    value = normal(text)
    matches=[]
    categories = ((r"self[- ]employed|autonom", r"self[- ]employed|autonom"),
                  (r"freelance|independent contractor|contratista", r"freelance|independent contractor|contratista"),
                  (r"commission|comision", r"commission[- ]only|commission[- ]based|comision"))
    for term in criteria.get("excluded", []):
        term = normal(term)
        pattern = next((pattern for cue, pattern in categories if re.search(cue, term)), r"(?<!\w)" + re.escape(term) + r"(?!\w)")
        if re.search(pattern, value):
            label="trabajo por comisión" if re.search(r"commission|comision",term) else "trabajo autónomo" if re.search(r"self[- ]employed|autonom",term) else term
            matches.append(label)
    return matches


def excluded_match(text, criteria):
    return bool(excluded_matches(text,criteria))
