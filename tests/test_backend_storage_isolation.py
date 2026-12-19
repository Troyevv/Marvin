"""Fault injection at SQLite's WAL negotiation, through the real bootstrap/IPC."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication
import pysqlite3 as sql
from marvin.core import ipc


class StorageIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def launch(self, fault):
        profile = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="marvin-store-fault-")))
        log = self.enterContext((profile / "launcher.log").open("w+b"))
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", ELITE_JOURNAL_DIR=str(profile))
        env.pop("CONTROL_PLANE_API_KEY", None)
        if fault == "system":
            from contextlib import closing
            from marvin.core.storage import Store
            with closing(Store(profile, "system")) as store:
                store.run(lambda db: db.execute(
                    "INSERT INTO module_health VALUES ('audit-sentinel','2026-12-17T00:00:00+00:00')"))
        import socket
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        process = subprocess.Popen([sys.executable, __file__, "--child", fault,
                                    "--dev", "--headless", "--profile", str(profile), "--port", str(port)],
                                   env=env, stdout=log, stderr=subprocess.STDOUT)

        def stop():
            if process.poll() is None:
                try:
                    ipc.request(profile, "shutdown")
                    process.wait(20)
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    process.kill()
                    process.wait(5)
        self.addCleanup(stop)
        return profile, log, process

    def test_optional_wal_refusal_preserves_runtime_and_existing_data(self):
        from marvin.core.storage import Store
        from contextlib import closing
        # Existing history must survive the failed open and next healthy launch.
        profile, log, process = self.launch("system")
        until = time.monotonic() + 20
        status = None
        while process.poll() is None and time.monotonic() < until:
            try:
                status = ipc.request(profile, "status")
                break
            except (OSError, ValueError):
                time.sleep(.05)
        log.seek(0)
        self.assertIsNotNone(status, log.read().decode(errors="replace"))
        modules = {row["name"]: row for row in status["modules"]}
        self.assertEqual(modules["system"]["state"], "degraded")
        self.assertEqual(modules["edgpt"]["state"], "running")
        self.assertEqual(status["mcp"], "listening")
        ipc.request(profile, "shutdown")
        process.wait(20)
        self.assertEqual(process.returncode, 0)
        self.assertTrue((profile / "system.sqlite").is_file())
        with closing(Store(profile, "system")) as store:
            store.verify()
            self.assertEqual(store.run(lambda db: db.execute(
                "SELECT module FROM module_health WHERE module='audit-sentinel'").fetchone()[0]), "audit-sentinel")

    def test_core_wal_refusal_is_fatal(self):
        profile, log, process = self.launch("core")
        self.assertNotEqual(process.wait(20), 0)
        self.assertFalse((profile / "instance.json").exists())
        log.seek(0)
        self.assertIn("WAL", log.read().decode(errors="replace"))

    def test_global_sqlite_incompatibility_is_fatal(self):
        profile, log, process = self.launch("sqlite-version")
        self.assertNotEqual(process.wait(20), 0)
        self.assertFalse((profile / "instance.json").exists())
        log.seek(0)
        self.assertIn("SQLite 3.51.3+", log.read().decode(errors="replace"))


def child(fault):
    from marvin.runtime import main
    connect = sql.connect

    class RefuseWal(sql.Connection):
        def execute(self, statement, *args, **kwargs):
            if statement.lower() == "pragma journal_mode=wal":
                return super().execute("SELECT 'delete'")
            return super().execute(statement, *args, **kwargs)

    def connection(database, *args, **kwargs):
        if Path(database).name == fault + ".sqlite":
            kwargs["factory"] = RefuseWal
        return connect(database, *args, **kwargs)

    sys.argv = [sys.argv[0], *sys.argv[3:]]
    if fault == "sqlite-version":
        with patch.object(sql, "sqlite_version_info", (3, 51, 2)):
            main()
    else:
        with patch.object(sql, "connect", connection):
            main()


if __name__ == "__main__":
    if "--child" in sys.argv:
        child(sys.argv[2])
    else:
        unittest.main()
