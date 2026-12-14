"""Weekly figures per model, kept by DOBBY to study which AI suits each kind of task.

Every attempt is one row: the answers, the failures and the retries on another AI. The
weekly summary is rebuilt from those rows into data/estadisticas, as CSV files that open
in Excel and a JSON file for the study. Only measured values are summed; a value that a
connection does not report stays empty, never zero.
"""
from __future__ import annotations

from workbench import region
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS model_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL, at TEXT NOT NULL, week TEXT NOT NULL,
    provider TEXT NOT NULL, model TEXT, effort TEXT, mode TEXT, weight TEXT,
    auto_provider INTEGER, auto_model INTEGER, outcome TEXT NOT NULL, error_status INTEGER, error TEXT,
    fallback_from TEXT, seconds INTEGER, input_tokens INTEGER, output_tokens INTEGER, reasoning_tokens INTEGER,
    cached_tokens INTEGER, total_tokens INTEGER, quota_points_5h REAL, quota_points_7d REAL,
    UNIQUE(request_id, provider, outcome)
);
CREATE INDEX IF NOT EXISTS model_attempts_week ON model_attempts(week, provider, model);
"""
TOKENS = {"input_tokens": "inputTokens", "output_tokens": "outputTokens", "reasoning_tokens": "reasoningOutputTokens",
          "cached_tokens": "cachedInputTokens", "total_tokens": "totalTokens"}
WINDOWS = {300: "quota_points_5h", 10080: "quota_points_7d"}
BY_MODEL = ["semana", "desde", "ia", "modelo", "intentos", "respondidos", "fallidos", "rescates_hechos", "segundos_promedio",
            "con_tokens", "tokens_entrada", "tokens_salida", "tokens_razonamiento", "tokens_total", "tokens_total_promedio",
            "con_cuota_5h", "puntos_cuota_5h", "con_cuota_7d", "puntos_cuota_7d"]
BY_TASK = ["semana", "desde", "forma_de_trabajar", "dificultad", "ia", "modelo", "respondidos", "fallidos",
           "segundos_promedio", "tokens_total_promedio"]


def ensure(db):
    db.executescript(SCHEMA)


def week_of(stamp, zone="UTC"):
    moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    year, week, _ = region.to_local(moment, zone).isocalendar()
    return f"{year}-W{week:02d}"


def week_start(week):
    return datetime.fromisocalendar(int(week[:4]), int(week[6:]), 1).date().isoformat()


def counted(value):
    return value if type(value) is int and value >= 0 else None


def quota_points(info):
    """Percentage points the plan meter moved for this answer, per window, when comparable."""
    delta = (info or {}).get("observed_delta") if isinstance(info, dict) else None
    points = {}
    if isinstance(delta, dict) and delta.get("comparable") is True:
        for window in delta.get("windows") or []:
            column = WINDOWS.get(window.get("window_minutes")) if isinstance(window, dict) else None
            value = window.get("used_percentage_points") if column else None
            if column and type(value) in (int, float):
                points[column] = value
    return points


def record(db, request_id, at, provider, outcome, *, model=None, effort=None, mode=None, weight=None, auto_provider=None,
           auto_model=None, error_status=None, error=None, fallback_from=None, seconds=None, usage=None, quota=None):
    usage = usage if isinstance(usage, dict) else {}
    zone = "UTC"
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='regional_preferences'").fetchone():
        row = db.execute("SELECT value FROM regional_preferences WHERE id=1").fetchone()
        zone = json.loads(row[0])["zone"] if row else "auto"
        if zone == "auto":
            zone = region.system_zone()
    values = {"request_id": request_id, "at": at, "week": week_of(at, zone), "provider": provider, "model": model, "effort": effort,
              "mode": mode, "weight": weight, "auto_provider": None if auto_provider is None else int(bool(auto_provider)),
              "auto_model": None if auto_model is None else int(bool(auto_model)), "outcome": outcome,
              "error_status": error_status, "error": (str(error)[:300] if error else None), "fallback_from": fallback_from,
              "seconds": counted(seconds), **{column: counted(usage.get(key)) for column, key in TOKENS.items()},
              "quota_points_5h": None, "quota_points_7d": None, **quota_points(quota)}
    columns = ",".join(values)
    db.execute(f"INSERT OR IGNORE INTO model_attempts({columns}) VALUES({','.join('?' * len(values))})", tuple(values.values()))


def record_quota(db, request_id, provider, info):
    points = quota_points(info)
    if points:
        assignments = ",".join(f"{column}=?" for column in points)
        db.execute(f"UPDATE model_attempts SET {assignments} WHERE request_id=? AND provider=? AND outcome='ok'",
                   (*points.values(), request_id, provider))


def backfill(db):
    """Answers saved before this table existed also count, so the study starts with the history."""
    rows = db.execute("""SELECT r.id, r.updated_at, r.result FROM chat_requests r WHERE r.status='complete'
                         AND NOT EXISTS (SELECT 1 FROM model_attempts a WHERE a.request_id=r.id AND a.outcome='ok')""").fetchall()
    for row in rows:
        try:
            result = json.loads(row["result"] or "{}")
        except ValueError:
            continue
        if not isinstance(result, dict) or not isinstance(result.get("provider"), str):
            continue
        fallback = result.get("fallback") if isinstance(result.get("fallback"), dict) else {}
        record(db, row["id"], row["updated_at"], result["provider"], "ok", model=result.get("model"), effort=result.get("effort"),
               mode=result.get("mode"), weight=result.get("task_weight"), auto_provider=result.get("auto_provider"),
               auto_model=result.get("auto_model"), fallback_from=fallback.get("from"), seconds=result.get("response_seconds"),
               usage=result.get("usage"), quota=result.get("quota_usage"))


def _average(total, count):
    return round(total / count, 1) if count else None


def weekly(db):
    attempts = [dict(row) for row in db.execute("SELECT * FROM model_attempts ORDER BY week, provider, model")]
    by_model, by_task = {}, {}
    for item in attempts:
        model_key = (item["week"], item["provider"], item["model"] or "")
        row = by_model.setdefault(model_key, {"semana": item["week"], "desde": week_start(item["week"]), "ia": item["provider"],
                                              "modelo": item["model"] or "", **{name: 0 for name in BY_MODEL[4:]}, "_seconds": [0, 0]})
        row["intentos"] += 1
        ok = item["outcome"] == "ok"
        row["respondidos" if ok else "fallidos"] += 1
        if ok and item["fallback_from"]:
            row["rescates_hechos"] += 1
        if ok and item["seconds"] is not None:
            row["_seconds"][0] += item["seconds"]
            row["_seconds"][1] += 1
        if ok and item["total_tokens"] is not None:
            row["con_tokens"] += 1
            for column, name in (("input_tokens", "tokens_entrada"), ("output_tokens", "tokens_salida"),
                                 ("reasoning_tokens", "tokens_razonamiento"), ("total_tokens", "tokens_total")):
                row[name] += item[column] or 0
        for column, count, total in (("quota_points_5h", "con_cuota_5h", "puntos_cuota_5h"), ("quota_points_7d", "con_cuota_7d", "puntos_cuota_7d")):
            if ok and item[column] is not None:
                row[count] += 1
                row[total] += item[column]
        task_key = (item["week"], item["mode"] or "", item["weight"] or "", item["provider"], item["model"] or "")
        task = by_task.setdefault(task_key, {"semana": item["week"], "desde": week_start(item["week"]), "forma_de_trabajar": item["mode"] or "",
                                             "dificultad": item["weight"] or "", "ia": item["provider"], "modelo": item["model"] or "",
                                             "respondidos": 0, "fallidos": 0, "_seconds": [0, 0], "_tokens": [0, 0]})
        task["respondidos" if ok else "fallidos"] += 1
        if ok and item["seconds"] is not None:
            task["_seconds"][0] += item["seconds"]
            task["_seconds"][1] += 1
        if ok and item["total_tokens"] is not None:
            task["_tokens"][0] += item["total_tokens"]
            task["_tokens"][1] += 1
    for row in by_model.values():
        row["segundos_promedio"] = _average(*row.pop("_seconds"))
        row["tokens_total_promedio"] = _average(row["tokens_total"], row["con_tokens"])
        for count, names in (("con_tokens", ("tokens_entrada", "tokens_salida", "tokens_razonamiento", "tokens_total")),
                             ("con_cuota_5h", ("puntos_cuota_5h",)), ("con_cuota_7d", ("puntos_cuota_7d",))):
            if not row[count]:
                for name in names:
                    row[name] = None  # Not measured is empty, not zero.
    for task in by_task.values():
        task["segundos_promedio"] = _average(*task.pop("_seconds"))
        task["tokens_total_promedio"] = _average(*task.pop("_tokens"))
    return {"por_modelo": list(by_model.values()), "por_tarea": list(by_task.values()), "intentos": len(attempts)}


def _replace(path, write):
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8-sig" if path.suffix == ".csv" else "utf-8", newline="") as handle:
        write(handle)
    os.replace(temporary, path)


def write_files(db, folder):
    """Rebuild the weekly files from the recorded attempts."""
    summary = weekly(db)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name, columns, rows in (("semanas-por-modelo.csv", BY_MODEL, summary["por_modelo"]), ("semanas-por-tarea.csv", BY_TASK, summary["por_tarea"])):
        def write(handle, columns=columns, rows=rows):
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
        _replace(folder / name, write)
    report = {"generado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "nota": "Cifras medidas por DOBBY en esta computadora. Vacío significa que la conexión no lo informa, no cero. "
                      "Los puntos de cuota son el cambio observado del medidor del plan y pueden incluir otros usos de la cuenta.",
              **summary}
    _replace(folder / "resumen.json", lambda handle: json.dump(report, handle, ensure_ascii=False, indent=1))
    return summary
