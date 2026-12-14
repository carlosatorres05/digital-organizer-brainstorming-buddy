"""The copy for Google Drive and the check before publishing: what travels and what never does."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench import backup, publish_check


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        base = Path(self.tmp.name)
        self.root, self.drive = base / "ai-workbench", base / "Mi unidad"
        for folder in (self.root / "workbench" / "__pycache__", self.root / "data" / "estadisticas", self.root / "logs", self.drive):
            folder.mkdir(parents=True)
        (self.root / "app.py").write_text("print('dobby')\n", encoding="utf-8")
        (self.root / "workbench" / "chat.py").write_text("x = 1\n", encoding="utf-8")
        (self.root / "workbench" / "__pycache__" / "chat.pyc").write_bytes(b"\0")
        (self.root / "logs" / "dobby.log").write_text("log\n", encoding="utf-8")
        (self.root / ".env").write_text("CLAVE=1\n", encoding="utf-8")
        (self.root / "data" / "estadisticas" / "resumen.json").write_text("{}", encoding="utf-8")
        with closing(sqlite3.connect(self.root / "data" / "workbench.sqlite3")) as db, db:
            db.execute("CREATE TABLE job_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.executemany("INSERT INTO job_settings VALUES(?,?)", [("reed_key", "SECRETO-REED"), ("linkedin_client_secret", "SECRETO-LI"),
                           ("linkedin_access_token", "SECRETO-TOKEN"), ("search_preferences", '{"city":"Hull"}')])
            db.execute("CREATE TABLE chat_messages (content TEXT)")
            db.execute("INSERT INTO chat_messages VALUES('hola')")

    def tearDown(self):
        self.tmp.cleanup()

    def run_backup(self, moment, destination=True):
        return backup.run(str(self.drive) if destination else None, root=self.root, now=moment, home=self.tmp.name)

    def test_the_program_and_a_copy_of_the_base_travel_and_the_keys_do_not(self):
        report = self.run_backup(datetime(2026, 11, 11, 16, 0, 0))
        home = self.drive / "DOBBY-respaldo"
        self.assertEqual(sorted(path.relative_to(home / "programa").as_posix() for path in (home / "programa").rglob("*") if path.is_file()),
                         ["app.py", "workbench/chat.py"])  # no data, logs, caches or .env
        copy = home / "datos" / "2026-11-11_160000" / "workbench.sqlite3"
        with closing(sqlite3.connect(copy)) as db, db:
            self.assertEqual([row[0] for row in db.execute("SELECT key FROM job_settings")], ["search_preferences"])
            self.assertEqual(db.execute("SELECT content FROM chat_messages").fetchone()[0], "hola")
        self.assertNotIn(b"SECRETO", copy.read_bytes())  # not even in the file's free pages
        self.assertEqual((report["files"], report["keys_removed"], report["database"]), (2, 3, True))
        self.assertTrue((home / "datos" / "2026-11-11_160000" / "estadisticas" / "resumen.json").is_file())
        # The live base keeps its keys.
        with closing(sqlite3.connect(self.root / "data" / "workbench.sqlite3")) as db, db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM job_settings").fetchone()[0], 4)

    def test_sqlite_never_opens_the_synced_destination_while_cleaning_private_settings(self):
        connect = sqlite3.connect
        with mock.patch.object(backup.sqlite3, "connect", wraps=connect) as connections:
            self.run_backup(datetime(2026, 11, 11, 16, 0, 0))
        for call in connections.call_args_list:
            self.assertNotIn(str(self.drive), str(call.args[0]))
            self.assertNotIn(self.drive.as_uri(), str(call.args[0]))
        self.assertEqual(list((self.root / "data").glob(".respaldo-local-*")), [])

    def test_private_mode_keeps_only_the_finished_archive_and_statistics_in_the_snapshot(self):
        data = self.root / "data"
        executable = data / "seven"
        executable.write_bytes(b"fake binary")
        key = data / "recovery.txt"
        key.write_text("k" * 40, encoding="ascii")
        (data / "respaldo-privado.json").write_text(json.dumps({"seven_zip": str(executable),
            "sha256": hashlib.sha256(executable.read_bytes()).hexdigest(), "key_file": str(key)}), encoding="utf-8")
        (data / "empleo").mkdir()
        (data / "empleo/perfil.json").write_text("{}", encoding="utf-8")
        managed = self.drive / backup.NAME
        (managed / "programa").mkdir(parents=True)
        (managed / backup.MARK).touch()
        (managed / "programa/extra.txt").write_text("mío", encoding="utf-8")
        for stamp in ["vacaciones", *[f"2025-10-{day:02d}_130000" for day in range(1,13)]]:
            (managed / "datos" / stamp).mkdir(parents=True)
        def packed(command, *, cwd, input, **kwargs):
            self.assertTrue(cwd.is_relative_to(data))
            self.assertNotIn("k" * 40, str(command))
            if command[1] == "a":
                self.assertIn("empleo/perfil.json", command)
                self.assertNotIn(b"SECRETO", (cwd / "workbench.sqlite3").read_bytes())
                (cwd / "Datos privados.7z").write_bytes(b"checked archive")
            return mock.Mock(returncode=0)
        with mock.patch.object(backup.subprocess, "run", side_effect=packed) as process:
            self.run_backup(datetime(2026, 11, 11, 16, 0, 0))
        self.assertEqual(process.call_count, 2)
        snapshot = self.drive / backup.NAME / "datos/2026-11-11_160000"
        self.assertEqual({p.name for p in snapshot.iterdir()}, {"Datos privados.7z", "estadisticas", "huellas-del-programa.json"})
        fingerprints = json.loads((snapshot/"huellas-del-programa.json").read_text(encoding="utf-8"))
        self.assertEqual(fingerprints["app.py"]["md5"], hashlib.md5((self.root/"app.py").read_bytes()).hexdigest())
        self.assertNotIn("extra.txt", fingerprints)
        self.assertTrue((managed / "programa/extra.txt").is_file())
        self.assertEqual(len(list((managed/"datos").iterdir())), 14)
        self.assertEqual(list(data.glob(".respaldo-local-*")), [])

    def test_automatic_or_previously_private_backup_requires_the_encryption_setup(self):
        with self.assertRaises(SystemExit):
            backup.run(self.drive, root=self.root, require_private=True)
        self.assertEqual(list(self.drive.iterdir()), [])
        self.run_backup(datetime(2026, 11, 11, 16, 0, 0))
        stamp = self.drive / backup.NAME / "datos/2026-11-11_160000"
        (stamp / "Datos privados.7z").touch()
        with self.assertRaises(SystemExit):
            self.run_backup(datetime(2026, 11, 12, 16, 0, 0))
        self.assertEqual(len(list(stamp.parent.iterdir())), 1)

    def test_a_second_run_follows_the_program_and_remembers_the_folder(self):
        self.run_backup(datetime(2026, 11, 11, 16, 0, 0))
        (self.root / "workbench" / "chat.py").unlink()
        (self.root / "workbench" / "elf.py").write_text("y = 2\n", encoding="utf-8")
        report = self.run_backup(datetime(2026, 11, 12, 9, 0, 0), destination=False)  # the folder is remembered
        program = self.drive / "DOBBY-respaldo" / "programa"
        self.assertEqual(sorted(path.name for path in program.rglob("*") if path.is_file()), ["app.py", "elf.py"])
        self.assertEqual((report["copied"], report["removed"], report["snapshots"]), (1, 1, 2))

    def test_only_the_newest_copies_of_the_data_are_kept(self):
        for day in range(1, 14):
            self.run_backup(datetime(2026, 11, day, 9, 0, 0))
        names = sorted(path.name for path in (self.drive / "DOBBY-respaldo" / "datos").iterdir())
        self.assertEqual((len(names), names[0], names[-1]), (10, "2026-11-04_090000", "2026-11-13_090000"))

    def test_it_never_writes_into_a_folder_that_is_not_its_own(self):
        other = self.drive / "DOBBY-respaldo"
        other.mkdir()
        (other / "mis-fotos.txt").write_text("no tocar\n", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.run_backup(datetime(2026, 11, 11, 16, 0, 0))
        self.assertEqual(sorted(path.name for path in other.iterdir()), ["mis-fotos.txt"])
        with self.assertRaises(SystemExit):
            backup.run(str(self.root / "workbench"), root=self.root, home=self.tmp.name)  # not inside DOBBY itself
        with self.assertRaises(SystemExit):
            backup.run(str(self.drive / "no-existe"), root=self.root, home=self.tmp.name)

    def test_google_drive_is_found_by_its_folder(self):
        self.assertEqual(backup.find_drive(self.tmp.name, letters=""), self.drive)
        self.assertIsNone(backup.find_drive(self.root, letters=""))


class PublishCheckTests(unittest.TestCase):
    def test_keys_addresses_phones_and_data_files_are_pointed_out(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
            root = Path(folder)
            (root / "limpio.py").write_text("correo = 'persona@example.com'\nprueba = 'a@privado.test'\nfirma = '1+usuario@users.noreply.github.com'\nversion = '+1.2.3'\n", encoding="utf-8")
            (root / "sucio.md").write_text("Escríbeme a carlos.real@" + "gmail.com\nMi teléfono es +44 7700 " + "900123\nclave sk-" + "a" * 30 + "\n-----BEGIN OPENSSH " + "PRIVATE KEY-----\n", encoding="utf-8")
            (root / "data").mkdir()
            (root / "data" / "workbench.sqlite3").write_bytes(b"x")
            (root / "foto.png").write_bytes(b"\x89PNG\x00\xff")
            findings = publish_check.scan(root, ["limpio.py", "sucio.md", "data/workbench.sqlite3", ".env", "foto.png"])
        self.assertEqual(sorted((name, label) for name, _, label, _ in findings),
                         [(".env", "archivo de datos o credenciales"), ("data/workbench.sqlite3", "archivo de datos o credenciales"),
                          ("sucio.md", "clave o token"), ("sucio.md", "clave privada"), ("sucio.md", "correo"), ("sucio.md", "teléfono")])
        # A key is never printed whole.
        self.assertTrue(all(len(shown) <= 7 for _, _, label, shown in findings if label == "clave o token"))


if __name__ == "__main__":
    unittest.main()
