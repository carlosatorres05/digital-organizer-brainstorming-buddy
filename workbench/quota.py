"""Conservative quota policy and short-lived, server-issued consent proofs."""
from __future__ import annotations

import hashlib
import json
import math
import secrets
import time

from workbench.core import AUTOMATIC, now

THRESHOLD = 10
TTL_SECONDS = 300
QUALITY_NOTE = "Auto elige con reglas locales y la cuota disponible; no compara la calidad entre proveedores. Cambiar entre modelos de una cuenta no crea una cuota independiente."
USAGE_NOTE = "Cuota compartida de la cuenta. La variación puede incluir otros usos y el redondeo del proveedor; no es el consumo exacto de esta respuesta."


def numeric(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def public_window(window):
    if not isinstance(window, dict):
        return None
    return {"bucket_id": window.get("bucket_id"), "window": window.get("window"),
            "used_percent": numeric(window.get("used_percent")), "remaining_percent": numeric(window.get("remaining_percent")),
            "window_minutes": window.get("window_minutes") if type(window.get("window_minutes")) is int else None,
            "resets_at": window.get("resets_at") if type(window.get("resets_at")) is int else None}


def applicable_windows(limits, provider):
    """Windows that limit this connection, with the remaining share kept in range."""
    windows = []
    for bucket in (limits or {}).get("buckets", []):
        if not isinstance(bucket, dict) or not isinstance(bucket.get("id"), str) or (provider == "ChatGPT" and bucket["id"] != "codex"):
            continue
        for name in ("primary", "secondary"):
            window = bucket.get(name)
            if not isinstance(window, dict):
                continue
            remaining = window.get("remaining_percent")
            if type(remaining) not in (int, float) or not math.isfinite(remaining):
                remaining = None
            else:
                remaining = max(0, min(100, remaining))
            windows.append({"bucket_id": bucket["id"], "window": name, "used_percent": window.get("used_percent"),
                            "remaining_percent": remaining, "window_minutes": window.get("window_minutes"),
                            "resets_at": window.get("resets_at")})
    return windows


def minimum_remaining(limits, provider):
    """The smallest remaining share, or None unless every window is known."""
    windows = applicable_windows(limits, provider)
    known = [window["remaining_percent"] for window in windows if window["remaining_percent"] is not None]
    if not windows or len(known) != len(windows) or not (limits or {}).get("connected"):
        return None
    return min(known)


def quota_snapshot(value, phase, *, limits=False):
    if not isinstance(value, dict):
        return None
    provider = value.get("provider") or "ChatGPT"
    source = value.get("source") or ("codex" if provider == "ChatGPT" else "claude_code" if provider == "Claude" else None)
    windows = []
    if limits:
        for bucket in value.get("buckets", []):
            if isinstance(bucket, dict) and isinstance(bucket.get("id"), str) and (provider != "ChatGPT" or bucket["id"] == "codex"):
                for name in ("primary", "secondary"):
                    if isinstance(bucket.get(name), dict):
                        windows.append(public_window({**bucket[name], "bucket_id": bucket["id"], "window": name}))
    else:
        windows = [public_window(window) for window in value.get("windows", []) if isinstance(window, dict)]
    known = [window for window in windows if window["used_percent"] is not None]
    selected = max(known, key=lambda window: window["used_percent"]) if known else None
    available = bool(selected) and (not limits or value.get("connected") is True)
    return {"provider": provider, "scope": "account", "source": source, "phase": phase,
            "checked_at": value.get("checked_at"), "available": available, "windows": windows,
            "selected_window": selected if available else None,
            "used_percent": selected["used_percent"] if available else None,
            "remaining_percent": selected["remaining_percent"] if available else None}


def observed_delta(before, after, before_binding, after_binding):
    result = {"comparable": False, "used_percentage_points": None, "windows": [], "reason_code": "before_unavailable"}
    if not after or not after.get("available"):
        return {**result, "reason_code": "after_unavailable"}
    if not before or not before.get("available"):
        return result
    if not before_binding or not after_binding:
        return {**result, "reason_code": "account_unverified"}
    if before_binding != after_binding:
        return {**result, "reason_code": "account_changed"}
    if any(before.get(key) != after.get(key) for key in ("provider", "scope", "source")):
        return {**result, "reason_code": "measurement_scope_changed"}
    def key(window):
        return tuple(window.get(name) for name in ("bucket_id", "window", "window_minutes", "resets_at"))
    def started_by_this_action(window):
        # An unused window reads 0 with no reset time; the first message starts it.
        if window.get("resets_at") is not None or window.get("used_percent") != 0:
            return window
        current = next((item for item in after["windows"] if all(item.get(name) == window.get(name) for name in ("bucket_id", "window", "window_minutes"))), None)
        return {**window, "resets_at": current.get("resets_at")} if current else window
    before = {**before, "windows": [started_by_this_action(window) for window in before["windows"]]}
    if any(window.get("resets_at") is None or window.get("window_minutes") is None or window["window_minutes"] <= 0
           for snapshot in (before, after) for window in snapshot["windows"]):
        return {**result, "reason_code": "window_identity_unknown"}
    old = {key(window): window for window in before["windows"]}
    new = {key(window): window for window in after["windows"]}
    if not old or old.keys() != new.keys() or len(old) != len(before["windows"]) or len(new) != len(after["windows"]):
        return {**result, "reason_code": "window_changed"}
    windows = []
    for identity, current in new.items():
        previous = old[identity]
        if previous["used_percent"] is None or current["used_percent"] is None:
            return {**result, "reason_code": "percent_unknown"}
        if current["used_percent"] < previous["used_percent"]:
            return {**result, "reason_code": "counter_decreased"}
        windows.append({"bucket_id": current["bucket_id"], "window": current["window"], "window_minutes": current["window_minutes"],
                        "resets_at": current["resets_at"], "used_percent_before": previous["used_percent"],
                        "used_percent_after": current["used_percent"], "used_percentage_points": current["used_percent"] - previous["used_percent"]})
    selected = next(window for window in windows if key(window) == key(after["selected_window"]))
    return {"comparable": True, "used_percentage_points": selected["used_percentage_points"], "windows": windows, "reason_code": "observed_account_change"}


def quota_usage(before, after=None, *, before_binding=None, after_binding=None, pending=False, requested_at=None):
    changed_account = bool(before_binding and after_binding and before_binding != after_binding)
    comparison = observed_delta(before, after, before_binding, after_binding)
    if pending:
        comparison = {"comparable": False, "used_percentage_points": None, "windows": [], "reason_code": "post_read_pending"}
    unverified_account = bool(before is not None and after and after.get("available") and (not before_binding or not after_binding))
    if changed_account or unverified_account:
        # A different account's meter must not be attached to the earlier answer.
        after = None
        if unverified_account:
            comparison = {"comparable": False, "used_percentage_points": None, "windows": [], "reason_code": "account_unverified"}
    selected = after if after and after.get("available") else before if before and before.get("available") else None
    identity = before or after or {}
    return {"provider": identity.get("provider") or "ChatGPT", "scope": "account", "source": identity.get("source") or "codex", "before": before, "after": after,
            "display_source": "after" if selected is after and selected else "before" if selected else None,
            "used_percent": selected["used_percent"] if selected else None, "remaining_percent": selected["remaining_percent"] if selected else None,
            "checked_at": selected["checked_at"] if selected else None, "windows": selected["windows"] if selected else [],
            "selected_window": selected["selected_window"] if selected else None,
            "observed_delta": comparison, "after_pending": pending, "after_requested_at": requested_at, "note": USAGE_NOTE}


def public_quota_usage(value):
    """Whitelist historical/public metadata; private account bindings never leave the service."""
    if not isinstance(value, dict):
        return None
    result = {key: value.get(key) for key in ("provider", "scope", "source", "display_source", "used_percent", "remaining_percent",
                                             "checked_at", "after_pending", "after_requested_at", "note")}
    for name in ("before", "after"):
        snapshot = value.get(name)
        if isinstance(snapshot, dict):
            result[name] = {key: snapshot.get(key) for key in ("provider", "scope", "source", "phase", "checked_at", "available", "used_percent", "remaining_percent")}
            result[name]["windows"] = [public_window(window) for window in snapshot.get("windows", []) if isinstance(window, dict)]
            result[name]["selected_window"] = public_window(snapshot.get("selected_window"))
        else:
            result[name] = None
    result["windows"] = [public_window(window) for window in value.get("windows", []) if isinstance(window, dict)]
    result["selected_window"] = public_window(value.get("selected_window"))
    delta = value.get("observed_delta") or {}
    result["observed_delta"] = {key: delta.get(key) for key in ("comparable", "used_percentage_points", "reason_code")}
    result["observed_delta"]["windows"] = [{key: window.get(key) for key in ("bucket_id", "window", "window_minutes", "resets_at", "used_percent_before", "used_percent_after", "used_percentage_points")}
                                                  for window in delta.get("windows", []) if isinstance(window, dict)]
    return result


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


class QuotaAccountUnverified(Exception):
    pass


class QuotaPolicy:
    def __init__(self, store, clock=None):
        self.store, self.clock = store, clock or time.time
        with store.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS chat_quota_confirmations (
                token_hash TEXT PRIMARY KEY, request_id TEXT NOT NULL, project_id INTEGER NOT NULL,
                conversation_id TEXT NOT NULL, fingerprint TEXT NOT NULL, account_binding TEXT NOT NULL,
                bucket_binding TEXT NOT NULL, expires_at REAL NOT NULL, consumed_at REAL
            )""")

    def assess(self, request, prompt, configuration, state):
        limits = state.get("limits", {}) if isinstance(state, dict) else {}
        account_binding = state.get("account_binding") if isinstance(state, dict) else None
        provider = configuration.get("provider") or ("ChatGPT" if request["provider"] == AUTOMATIC else request["provider"])
        source = limits.get("source") or ("codex" if provider == "ChatGPT" else "claude_code" if provider == "Claude" else None)
        windows = applicable_windows(limits, provider)
        minimum = minimum_remaining(limits, provider)
        unknown = minimum is None
        # Gemini cannot report its quota at all; the owner chose to send anyway and retry elsewhere on failure.
        unreported = unknown and limits.get("reported") is False
        low = minimum is not None and minimum < THRESHOLD
        auto = request["provider"] == AUTOMATIC
        required = auto and (low or (unknown and not unreported))
        code = ("manual_provider" if not auto else "quota_low" if low else "quota_unreported" if unreported
                else "quota_unknown" if unknown else "quota_ready")
        if code == "quota_unreported":
            reason = f"{provider} no informa a DOBBY cuánta cuota queda. Si no responde, Auto intenta con otra IA."
        elif code == "quota_low":
            reason = f"A {provider} le queda menos del {THRESHOLD} % en una ventana aplicable. No hay otra conexión con cuota suficiente; confirma si quieres utilizarla."
        elif code == "quota_unknown":
            reason = f"No se pudo verificar la cuota aplicable de {provider}. Confirma si quieres enviar con la cuota desconocida."
        elif code == "manual_provider":
            reason = f"{provider} está elegido manualmente. DOBBY respeta esa elección y no redirige el mensaje; el umbral automático no se aplica."
        else:
            reason = f"Las ventanas aplicables de {provider} tienen al menos un {THRESHOLD} % restante. No se necesita confirmación por cuota."
        fingerprint = digest({"request": request, "prompt": prompt, "model": configuration["model"], "effort": configuration["effort"]})
        quota = {"provider": provider, "threshold_percent": THRESHOLD, "remaining_percent": None if unknown else minimum, "windows": windows,
                 "checked_at": limits.get("checked_at") or now(), "source": source,
                 "reason_code": code, "applies": auto}
        plan = {"decision": "confirmation_required" if required else "ready", "provider": provider,
                "model": configuration["model"], "effort": configuration["effort"], "reason": reason,
                "quota": quota, "alternatives": [], "quality_note": QUALITY_NOTE, "request_fingerprint": fingerprint}
        # Percentages and check timestamps must not invalidate consent as usage changes.
        bucket_binding = digest({"provider": provider, "source": quota["source"], "windows": [
            {key: window[key] for key in ("bucket_id", "window", "window_minutes", "resets_at")} for window in windows]})
        proof = {"request_id": request["id"], "project_id": request["project_id"], "conversation_id": request["conversation_id"],
                 "fingerprint": fingerprint, "account_binding": account_binding, "bucket_binding": bucket_binding}
        if required and not account_binding:
            raise QuotaAccountUnverified("No se pudo verificar la identidad de la cuenta para confirmar este envío. Actualiza la conexión y vuelve a intentarlo; la tarea no se ha enviado.")
        return plan, proof

    def issue(self, plan, proof, db=None):
        if db is None:
            with self.store.connection() as connection:
                return self.issue(plan, proof, connection)
        token = secrets.token_urlsafe(32)
        stamp = self.clock()
        db.execute("DELETE FROM chat_quota_confirmations WHERE expires_at<=?", (stamp,))
        db.execute("INSERT INTO chat_quota_confirmations VALUES(?,?,?,?,?,?,?,?,NULL)",
                   (hashlib.sha256(token.encode()).hexdigest(), proof["request_id"], proof["project_id"], proof["conversation_id"],
                    proof["fingerprint"], proof["account_binding"], proof["bucket_binding"], stamp + TTL_SECONDS))
        return {**plan, "confirmation_token": token, "confirmation_expires_in_seconds": TTL_SECONDS}

    def consume(self, db, token, proof):
        if not isinstance(token, str) or not 20 <= len(token) <= 256:
            return False
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        row = db.execute("SELECT * FROM chat_quota_confirmations WHERE token_hash=?", (token_hash,)).fetchone()
        if row is None or row["consumed_at"] is not None or row["expires_at"] <= self.clock():
            return False
        for name in ("request_id", "project_id", "conversation_id", "fingerprint", "account_binding", "bucket_binding"):
            if row[name] != proof[name]:
                return False
        return db.execute("UPDATE chat_quota_confirmations SET consumed_at=? WHERE token_hash=? AND consumed_at IS NULL",
                          (self.clock(), token_hash)).rowcount == 1
