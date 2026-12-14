"""Modos personalizados (0.1.75): formas de trabajar que the owner escribe él mismo.

Un modo es un nombre, un icono y unas reglas en sus palabras. Sale en «Modo de DOBBY», junto a Normal y free mode.
Con un modo elegido, sus reglas van en cada mensaje en lugar de la forma de trabajar de siempre y mandan sobre ella
(por ejemplo «Aprender»: solo pistas; «Harto»: la respuesta completa de una vez). Conversan como Normal: un modo no
toca archivos de la PC.

Cada proyecto puede tener un modo de inicio (`projects.default_mode`, «mode:<id>»): al entrar al proyecto se elige
solo. Un subproyecto sin modo propio usa el de su proyecto de arriba. Nada de esto llama a una IA.

Grupos (0.1.82, como en Grok): los modos se juntan por tema. «📚 Estudio» trae Aprender y Harto; the owner crea otros
(💪 Fitness/Salud…). En la barrita del chat se elige el grupo y, al lado, unos botoncitos cambian entre sus modos.
Un modo sin grupo sale solo. El mensaje sigue llevando el modo («custom_mode»), no el grupo.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re

MAX_MODES = 20
MAX_NAME = 40
MAX_RULES = 4000
MAX_ICON = 8
MAX_GROUPS = 10
MAX_GROUP_NAME = 30
STUDY = ("Estudio", "📚", ("aprender", "harto"))  # The group the two first modes go in, once.
MODE_VALUE = re.compile(r"^mode:([1-9][0-9]{0,8})$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS custom_modes (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, icon TEXT NOT NULL DEFAULT '', rules TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, group_id INTEGER
);
CREATE TABLE IF NOT EXISTS mode_groups (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, icon TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
"""

# The two the owner asked for. Only on the first start with this version; he edits or deletes them like any other.
STARTERS = (
    ("Aprender", "📚", "Quiero aprender, no que me lo resuelvas.\n"
     "- Dame pistas y preguntas, un paso a la vez. No me des la solución completa ni el código final.\n"
     "- Si me equivoco, dime dónde mirar, no la respuesta.\n"
     "- Al final de cada respuesta, una pregunta para que yo siga.\n"
     "- Si te pido la respuesta con todas sus letras, dámela."),
    ("Harto", "😤", "Ya me harté: dame la respuesta completa y directa de una vez.\n"
     "- Sin pistas ni preguntas de vuelta.\n"
     "- Primero el resultado (la solución, el código o el texto final, completo).\n"
     "- Después, en 2 o 3 líneas, por qué es así."),
)


class ModeError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def public(row):
    return {"id": row["id"], "name": row["name"], "icon": row["icon"], "rules": row["rules"], "updated_at": row["updated_at"],
            "group_id": row["group_id"] if "group_id" in row.keys() else None}


KEEP = object()  # save(): leave the mode in the group it is in.


def mode_id(value):
    """The id in «mode:3»; None for Normal ('' or None)."""
    if value in (None, ""):
        return None
    match = MODE_VALUE.match(value) if isinstance(value, str) else None
    if not match:
        raise ModeError("El modo no es válido.")
    return int(match.group(1))


def seed(db):
    stamp = _now()
    db.executemany("INSERT INTO custom_modes(name,icon,rules,created_at,updated_at) VALUES(?,?,?,?,?)",
                   [(name, icon, rules, stamp, stamp) for name, icon, rules in STARTERS])
    study(db)


def study(db):
    """«📚 Estudio» with Aprender and Harto inside, if they are still there. Only when groups arrive."""
    name, icon, members = STUDY
    found = [row[0] for row in db.execute("SELECT id FROM custom_modes WHERE group_id IS NULL AND lower(name) IN (?,?) ORDER BY id", members)]
    if not found:
        return
    stamp = _now()
    group = db.execute("INSERT INTO mode_groups(name,icon,created_at,updated_at) VALUES(?,?,?,?)", (name, icon, stamp, stamp)).lastrowid
    db.executemany("UPDATE custom_modes SET group_id=? WHERE id=?", [(group, identifier) for identifier in found])


def migrate(db):
    """0.1.82: a database of 0.1.75–0.1.81 gets the groups once; Aprender and Harto go into Estudio."""
    if "group_id" not in {row[1] for row in db.execute("PRAGMA table_info(custom_modes)")}:
        db.execute("ALTER TABLE custom_modes ADD COLUMN group_id INTEGER")
        study(db)


class CustomModes:
    def __init__(self, store):
        self.store = store

    def list(self):
        with self.store.connection() as db:
            return [public(row) for row in db.execute("SELECT * FROM custom_modes ORDER BY id")]

    def groups(self):
        """Each group with its modes (ids, in order). A group with no modes still shows in Ajustes, not in the chat."""
        with self.store.connection() as db:
            groups = [{"id": row["id"], "name": row["name"], "icon": row["icon"], "modes": []} for row in db.execute("SELECT * FROM mode_groups ORDER BY id")]
            members = list(db.execute("SELECT id,group_id FROM custom_modes WHERE group_id IS NOT NULL ORDER BY id"))
        for group in groups:
            group["modes"] = [row["id"] for row in members if row["group_id"] == group["id"]]
        return groups

    def save_group(self, name, icon="", identifier=None):
        if not isinstance(name, str) or not isinstance(icon, str):
            raise ModeError("Escribe el nombre del grupo.")
        name, icon = " ".join(name.split()), icon.strip()
        if not name:
            raise ModeError("Escribe el nombre del grupo.")
        if len(name) > MAX_GROUP_NAME or len(icon) > MAX_ICON:
            raise ModeError(f"El nombre del grupo admite {MAX_GROUP_NAME} caracteres y el icono un emoji.")
        if name.casefold() in ("normal", "elfo libre"):
            raise ModeError("Normal y {{free_mode}} ya existen: ponle otro nombre al grupo.")
        with self.store.connection() as db:
            if db.execute("SELECT 1 FROM mode_groups WHERE lower(name)=lower(?) AND id IS NOT ?", (name, identifier)).fetchone():
                raise ModeError(f"Ya tienes un grupo «{name}».")
            if identifier is None:
                if db.execute("SELECT COUNT(*) FROM mode_groups").fetchone()[0] >= MAX_GROUPS:
                    raise ModeError(f"Caben {MAX_GROUPS} grupos. Borra uno que ya no uses.")
                identifier = db.execute("INSERT INTO mode_groups(name,icon,created_at,updated_at) VALUES(?,?,?,?)", (name, icon, _now(), _now())).lastrowid
            elif type(identifier) is not int or db.execute("UPDATE mode_groups SET name=?,icon=?,updated_at=? WHERE id=?",
                                                           (name, icon, _now(), identifier)).rowcount != 1:
                raise ModeError("Ese grupo ya no existe.")
        return next(group for group in self.groups() if group["id"] == identifier)

    def delete_group(self, identifier):
        """Deletes the group; its modes stay, without a group."""
        with self.store.connection() as db:
            if type(identifier) is not int or db.execute("DELETE FROM mode_groups WHERE id=?", (identifier,)).rowcount != 1:
                raise ModeError("Ese grupo ya no existe.")
            freed = db.execute("UPDATE custom_modes SET group_id=NULL WHERE group_id=?", (identifier,)).rowcount
        return {"id": identifier, "deleted": True, "modes": freed}

    def _group(self, db, group_id):
        if group_id is None:
            return None
        if type(group_id) is not int or not db.execute("SELECT 1 FROM mode_groups WHERE id=?", (group_id,)).fetchone():
            raise ModeError("Ese grupo ya no existe.")
        return group_id

    def get(self, identifier):
        if type(identifier) is not int:
            raise ModeError("El modo no es válido.")
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM custom_modes WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise ModeError("Ese modo ya no existe. Elige otro en «Modo de DOBBY».")
        return public(row)

    def save(self, name, rules, icon="", identifier=None, group_id=KEEP):
        if not isinstance(name, str) or not isinstance(rules, str) or not isinstance(icon, str):
            raise ModeError("Escribe el nombre y las reglas del modo.")
        name, rules, icon = " ".join(name.split()), rules.strip(), icon.strip()
        if not name or not rules:
            raise ModeError("Escribe el nombre y las reglas del modo.")
        if len(name) > MAX_NAME or len(rules) > MAX_RULES or len(icon) > MAX_ICON:
            raise ModeError(f"El nombre admite {MAX_NAME} caracteres, las reglas {MAX_RULES:,} y el icono un emoji.".replace(",", "."))
        if name.casefold() in ("normal", "elfo libre"):
            raise ModeError("Normal y {{free_mode}} ya existen: ponle otro nombre a tu modo.")
        with self.store.connection() as db:
            same = db.execute("SELECT id FROM custom_modes WHERE lower(name)=lower(?) AND id IS NOT ?", (name, identifier)).fetchone()
            if same:
                raise ModeError(f"Ya tienes un modo «{name}».")
            group = None if group_id is KEEP else self._group(db, group_id)
            if identifier is None:
                if db.execute("SELECT COUNT(*) FROM custom_modes").fetchone()[0] >= MAX_MODES:
                    raise ModeError(f"Caben {MAX_MODES} modos. Borra uno que ya no uses.")
                identifier = db.execute("INSERT INTO custom_modes(name,icon,rules,created_at,updated_at,group_id) VALUES(?,?,?,?,?,?)",
                                        (name, icon, rules, _now(), _now(), group)).lastrowid
            else:
                if type(identifier) is not int or db.execute("UPDATE custom_modes SET name=?,icon=?,rules=?,updated_at=? WHERE id=?",
                                                             (name, icon, rules, _now(), identifier)).rowcount != 1:
                    raise ModeError("Ese modo ya no existe.")
                if group_id is not KEEP:
                    db.execute("UPDATE custom_modes SET group_id=? WHERE id=?", (group, identifier))
        return self.get(identifier)

    def delete(self, identifier):
        """Deletes the mode; the projects that started with it start in Normal again."""
        self.get(identifier)
        with self.store.connection() as db:
            db.execute("DELETE FROM custom_modes WHERE id=?", (identifier,))
            freed = db.execute("UPDATE projects SET default_mode='' WHERE default_mode=?", (f"mode:{identifier}",)).rowcount
        return {"id": identifier, "deleted": True, "projects": freed}
