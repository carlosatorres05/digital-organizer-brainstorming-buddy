"""Local calendar and game display preferences. Stored instants always use UTC."""
from datetime import datetime, timezone
from functools import lru_cache
import json
import os
from pathlib import Path
import threading
import time
from zipfile import ZipFile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULTS = {"zone": "auto", "currency": "GBP", "rate": 20, "updated_at": ""}
LEGACY = "Europe/London"


@lru_cache(maxsize=64)
def timezone_for(name):
    if not isinstance(name, str) or not name or len(name) > 100:
        raise ValueError("Zona horaria desconocida.")
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        # Standard Windows Python can lack a system IANA database.
        with ZipFile(Path(__file__).with_name("zonas.zip")) as data:
            try:
                with data.open(name) as stream:
                    return ZoneInfo.from_file(stream, key=name)
            except KeyError:
                raise ValueError("Zona horaria desconocida.") from None


def system_zone():
    return _system_zone(int(time.monotonic() // 30))


@lru_cache(maxsize=2)
def _system_zone(interval):
    if os.name == "nt":
        import ctypes
        buf, error = ctypes.create_unicode_buffer(160), ctypes.c_int()
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation") as key:
                windows_id = winreg.QueryValueEx(key, "TimeZoneKeyName")[0].rstrip("\0")
            icu = ctypes.WinDLL("icu.dll", winmode=0x800)
            icu.ucal_getTimeZoneIDForWindowsID(windows_id, -1, None, buf, len(buf), ctypes.byref(error))
            if error.value <= 0 and buf.value:
                return timezone_for(buf.value).key
        except (OSError, AttributeError, ValueError):
            pass
    for name in (os.environ.get("TZ"), str(Path("/etc/localtime").resolve()).partition("/zoneinfo/")[2]):
        if name:
            try:
                return timezone_for(name).key
            except ValueError:
                pass
    return "UTC"


def to_local(moment, name):
    return moment.astimezone(timezone_for(name)).replace(tzinfo=None)


def candidates(local, name):
    zone = timezone_for(name)
    instants = {local.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc) for fold in (0, 1)}
    return sorted(t for t in instants if to_local(t, name) == local)


def at_wall(local, name):
    options = candidates(local, name)
    if options:
        return options[0]
    # A clock jump skipped the requested time. Move forward across the gap.
    return local.replace(tzinfo=timezone_for(name), fold=0).astimezone(timezone.utc)


class Region:
    def __init__(self, store=None):
        self.store = store
        self.lock = threading.Lock()
        self.prefs = dict(DEFAULTS)
        if store is not None:
            with store.connection() as db:
                db.execute("CREATE TABLE IF NOT EXISTS regional_preferences (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
                row = db.execute("SELECT value FROM regional_preferences WHERE id=1").fetchone()
                if row:
                    self.prefs = json.loads(row[0])
        else:
            self.prefs["zone"] = LEGACY

    @property
    def zone(self):
        return system_zone() if self.prefs["zone"] == "auto" else self.prefs["zone"]

    def local(self, moment):
        return to_local(moment, self.zone)

    def day_text(self, text):
        if not text or len(text) <= 10:
            return text or ""
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return (self.local(moment) if moment.tzinfo else moment).date().isoformat()

    def save(self, data):
        zone, currency, rate = (data.get(k) for k in ("zone", "currency", "rate"))
        if zone != "auto":
            timezone_for(zone)
        if currency not in ("GBP", "MXN") or type(rate) not in (int, float) or not 0.01 <= rate <= 10000:
            raise ValueError("Revisa la moneda y los pesos por libra.")
        stamp = datetime.fromisoformat(str(data.get("updated_at")).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError("Falta la fecha del cambio de región.")
        value = {"zone": zone, "currency": currency, "rate": round(rate, 2),
                 "updated_at": stamp.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")}
        with self.lock:
            if value["updated_at"] > self.prefs["updated_at"]:
                if self.store:
                    with self.store.connection() as db:
                        db.execute("INSERT OR REPLACE INTO regional_preferences VALUES(1,?)", (json.dumps(value),))
                self.prefs = value
            return self.prefs


legacy = Region()


def of(store):
    return getattr(store, "region", legacy)
