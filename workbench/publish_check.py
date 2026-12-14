"""Before DOBBY goes to GitHub: look for things that should not be public.

    python -m workbench.publish_check

It reads only the files Git would publish (or, without Git, the program files) and reports
keys, private-key blocks, e-mail addresses, phone numbers and data files. It changes nothing.
What counts as too personal is the owner's call: this only makes sure he sees it first.
"""
from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
PATTERNS = (
    ("clave o token", re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AIza[0-9A-Za-z_-]{30,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{20,})")),
    ("clave privada", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("correo", re.compile(r"\b[A-Za-z0-9._%+-]+@(?!example\.|evil\.|users\.noreply\.github\.com|builtin\b)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?!test\b|invalid\b|example\b)[a-z]{2,}\b")),
    ("teléfono", re.compile(r"(?<![\w.])\+\d{1,3}[ -]?\d{2,4}[ -]?\d{3,4}[ -]?\d{3,4}(?![\w.])")),
)
FILE_NAMES = re.compile(r"(^|/)(\.env(\..*)?|.*\.sqlite3.*|.*\.pem|.*\.key|.*\.pfx|credentials(\..*)?|id_(rsa|ed25519).*)$", re.I)
ALLOWED = ("noreply@anthropic.com",)


def published_files(root=ROOT):
    try:
        listed = subprocess.run(["git", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard"],
                                capture_output=True, text=True, encoding="utf-8", timeout=30,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if listed.returncode == 0 and listed.stdout.strip():
            return [line for line in listed.stdout.splitlines() if line]
    except (OSError, subprocess.SubprocessError):
        pass
    from workbench.backup import program_files
    return [path.as_posix() for path in program_files(root)]


def scan(root=ROOT, files=None):
    findings = []
    for name in files if files is not None else published_files(root):
        normal = name.replace("\\", "/")
        if normal.startswith("data/") or FILE_NAMES.search(normal):
            findings.append((name, 0, "archivo de datos o credenciales", normal))
            continue
        path = Path(root) / name
        try:
            if path.stat().st_size > 2_000_000:
                continue
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue  # images and other binaries are looked at by eye
        for number, line in enumerate(text.splitlines(), 1):
            for label, pattern in PATTERNS:
                for match in pattern.finditer(line):
                    if match.group(0) not in ALLOWED:
                        findings.append((name, number, label, match.group(0)[:6] + "…" if label != "correo" else match.group(0)))
    return findings


def main():
    findings = scan()
    if not findings:
        print("Revisión antes de publicar: no encontré claves, correos, teléfonos ni archivos de datos.")
        return 0
    print(f"Revisión antes de publicar: {len(findings)} cosa(s) para que mires antes de subir:")
    for name, number, label, shown in findings[:80]:
        print(f"  {name}:{number} · {label} · {shown}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
