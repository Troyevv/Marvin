import asyncio
import os
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pysqlite3 as sql

from marvin.core import ipc
from marvin.core.config import (
    Route,
    Settings,
    load,
    prepare_profile,
    read_key,
    remember_key,
    save,
)
from marvin.core.jobs import Jobs
from marvin.core.modules import EventBus, Registry
from marvin.core.storage import SCHEMAS, Outbox, Store
from marvin.core.tunnel import launch_spec


class ProfileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name)
        prepare_profile(self.profile)

    @unittest.skipUnless(os.name == "nt", "Windows file sharing")
    def test_shutdown_removes_endpoint_after_concurrent_reader_closes(self):
        endpoint = self.profile / "instance.json"
        endpoint.write_bytes(b"{}")
        with endpoint.open("rb") as reader:
            # Release the real Windows handle only after unlink encounters it.
            with patch.object(ipc.time, "sleep", side_effect=lambda _: reader.close()) as retry:
                ipc.remove_endpoint(endpoint)
        retry.assert_called_once()
        self.assertFalse(endpoint.exists())

    def test_config_and_child_environment(self):
        for mode in ("direct", "http", "socks5"):
            settings = Settings(
                tunnel_id="tunnel_test", route=Route(mode=mode, host="::1", port=1234)
            )
            save(self.profile, settings)
            self.assertEqual(settings, load(self.profile))
            with patch.dict(
                os.environ,
                {
                    "https_proxy": "old",
                    "ALL_PROXY": "old",
                    "NO_PROXY": "*",
                    "TUNNEL_CLIENT_PROFILE": "old",
                    "CONTROL_PLANE_HTTP_PROXY": "old",
                    "MCP_HTTP_PROXY": "old",
                },
            ):
                args, env = launch_spec(
                    settings,
                    "client",
                    "sample",
                    self.profile / "health",
                    self.profile / "tunnel-profiles",
                )
                self.assertNotIn("old", env.values())
                self.assertNotIn("sample", args)
                self.assertEqual(
                    args[:6],
                    [
                        "client",
                        "run",
                        "--profile",
                        "marvin",
                        "--health.listen-addr",
                        "127.0.0.1:0",
                    ],
                )
                self.assertEqual(
                    env["TUNNEL_CLIENT_PROFILE_DIR"],
                    str(self.profile / "tunnel-profiles"),
                )
                self.assertEqual("--control-plane.http-proxy" in args, mode == "http")
                self.assertEqual(
                    env.get("HTTPS_PROXY"),
                    "socks5://[::1]:1234" if mode == "socks5" else None,
                )
                if mode == "http":
                    self.assertIn("http://[::1]:1234", args)
        path = self.profile / "settings.json"
        path.write_text('{"version":1}')
        self.assertEqual(load(self.profile).route.mode, "direct")
        for bad in (
            '{"version":2}',
            '{"route":{"port":0}}',
            '{"route":{"host":"a/b"}}',
            "{",
        ):
            path.write_text(bad)
            with self.assertRaises(ValueError):
                load(self.profile)
            self.assertEqual(path.read_text(), bad)

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_key_and_profile_acl(self):
        import win32api
        import win32con
        import win32security as sec

        sid = sec.GetTokenInformation(
            sec.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY),
            sec.TokenUser,
        )[0]
        acl = sec.GetNamedSecurityInfo(
            str(self.profile), sec.SE_FILE_OBJECT, sec.DACL_SECURITY_INFORMATION
        ).GetSecurityDescriptorDacl()
        self.assertEqual([acl.GetAce(i)[-1] for i in range(acl.GetAceCount())], [sid])
        remember_key(self.profile, "tunnel_a", "synthetic-test-key")
        self.assertNotIn(
            b"synthetic-test-key", next(self.profile.glob("*.dpapi")).read_bytes()
        )
        self.assertEqual(read_key(self.profile, "tunnel_a", ""), "synthetic-test-key")
        with self.assertRaises(ValueError):
            read_key(self.profile, "tunnel_b", "")

    def test_migration_wal_backup_restore(self):
        ident, versions = SCHEMAS["core"]
        path = self.profile / "core.sqlite"
        with closing(sql.connect(path)) as old, old:
            for statement in versions[0]:
                old.execute(statement)
            old.execute(f"pragma application_id={ident}")
            old.execute("pragma user_version=1")
            old.execute("INSERT INTO messages VALUES ('old','{}','queued')")
        with closing(Store(self.profile, "core")) as store:
            self.assertEqual(
                store.db.execute("pragma user_version").fetchone()[0], len(versions)
            )
            self.assertTrue((self.profile / "backups/before-v1/core.sqlite").is_file())
            box = Outbox(store)
            box.acknowledge("old")
            backup = self.profile / "backup.sqlite"
            self.assertGreater(Path(str(path) + "-wal").stat().st_size, 0)
            store.backup(backup)
            store.run(lambda db: db.execute("DELETE FROM messages"))
            store.restore(backup)
            self.assertEqual(box.status("old").delivery, "displayed")
            store.restore(self.profile / "backups/before-v1/core.sqlite")
            self.assertEqual(box.status("old").delivery, "queued")
            box.acknowledge("old")
            backup.write_bytes(b"corrupt")
            with self.assertRaises((ValueError, sql.DatabaseError)):
                store.restore(backup)
            self.assertEqual(box.status("old").delivery, "displayed")

    def test_migration_rolls_back(self):
        with closing(Store(self.profile, "core")) as store:
            store.run(lambda db: db.execute("pragma user_version=1"))
            Outbox(store).accept("keep", "{}", lambda: True)
        with self.assertRaises(sql.OperationalError):
            Store(self.profile, "core")
        with closing(sql.connect(self.profile / "core.sqlite")) as db:
            self.assertEqual(db.execute("pragma user_version").fetchone()[0], 1)
            self.assertEqual(
                db.execute("SELECT id FROM messages").fetchone()[0], "keep"
            )


class ServicesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name)
        self.stores = {name: Store(self.profile, name) for name in SCHEMAS}
        for store in self.stores.values():
            self.addCleanup(store.close)
        self.jobs = Jobs(self.stores, self.profile)

    def test_dashboard_primary_is_running_and_profile_scoped(self):
        oldest = self.jobs.submit("backup", "oldest")
        next_job = self.jobs.submit("verify_storage", "next")
        self.jobs.submit("verify_storage", "queued")
        other = Jobs(self.stores, self.profile / "other").submit("backup", "other")
        core = self.jobs.core
        core.run(lambda db: db.execute(
            "UPDATE jobs SET state='running' WHERE id IN (?,?,?)", (oldest, next_job, other)
        ))
        self.assertEqual(self.jobs.dashboard_counts(), {
            "active": 3, "running": 2, "finished": 0, "primary_kind": "backup", "primary_category": None
        })
        core.run(lambda db: db.execute("UPDATE jobs SET state='succeeded' WHERE id=?", (oldest,)))
        self.assertEqual(self.jobs.dashboard_counts()["primary_kind"], "verify_storage")
        core.run(lambda db: db.execute("UPDATE jobs SET state='cancelled' WHERE id=?", (next_job,)))
        self.assertIsNone(self.jobs.dashboard_counts()["primary_kind"])

    async def test_recovery_and_result(self):
        safe = self.jobs.submit("verify_storage", "mcp-safe")
        uncertain = self.jobs.submit("backup", "local")
        self.assertEqual(self.jobs.submit("verify_storage", "mcp-safe"), safe)
        with self.assertRaises(ValueError):
            self.jobs.submit("backup", "mcp-safe")
        self.stores["core"].run(
            lambda db: db.execute("UPDATE jobs SET state='running',checkpoint=1")
        )
        with self.assertRaises(ValueError):
            self.jobs.get(uncertain, True)
        cancelled = self.jobs.submit("backup", "cancelled")
        self.jobs.cancel(cancelled)
        backup = self.jobs.submit("backup", "copy")
        await self.jobs.start()
        try:
            for _ in range(100):
                if self.jobs.get(backup)["state"] == "succeeded":
                    break
                await asyncio.sleep(0.03)
        finally:
            await self.jobs.stop()
        self.assertEqual(
            Jobs(self.stores, self.profile).get(safe, True)["result"]["verified"],
            list(self.jobs.databases),
        )
        self.assertEqual(self.jobs.get(uncertain)["state"], "interrupted")
        self.assertEqual(self.jobs.get(uncertain)["error"], "needs_review")
        self.assertEqual(self.jobs.get(cancelled)["state"], "cancelled")
        self.assertEqual(self.jobs.get(backup)["result"]["backup_id"], backup)
        self.assertEqual(
            {p.stem for p in (self.profile / "backups" / backup).glob("*.sqlite")},
            {"core", "system", "codex", "edgpt", "dot", "media", "steam", "gaming"}
        )

    async def test_media_delete_keeps_earlier_backup_intact(self):
        from marvin.media import history
        from marvin.media.service import Media
        store = self.stores["media"]
        track = dict(title="Песня",artist="Группа",album="Альбом",cover="a"*64,jpeg=b"cover")
        observer = history.Observer()
        observer.observe(store,track,True,0,1000)
        self.assertTrue(observer.observe(store,track,True,2000,3000))
        backup = self.jobs.submit("backup","copy")
        await self.jobs.start()
        try:
            async with asyncio.timeout(10):
                while self.jobs.get(backup)["state"] in {"queued","running"}:
                    await asyncio.sleep(.03)
        finally:
            await self.jobs.stop()
        self.assertEqual(self.jobs.get(backup)["state"],"succeeded")
        folder = self.profile / "backups" / backup
        def snapshot():
            return {f.name:f.read_bytes() for f in folder.iterdir() if f.is_file()}
        before = snapshot()
        service = Media(store)
        service.wake, service.lock = asyncio.Event(), asyncio.Lock()
        await service.command(ipc.MediaRequest(op="media",action="delete",panel_token="a"*64))
        def counts(db):
            return [db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                    for table in ("plays","spans","artwork")]
        self.assertEqual(store.run(counts),[0,0,0])
        self.assertEqual(history.report(store,"all")["ms"],0)
        self.assertEqual(snapshot(),before)
        uri = (folder/"media.sqlite").as_uri()+"?mode=ro&immutable=1"
        with closing(sql.connect(uri,uri=True)) as db:
            self.assertEqual(counts(db),[1,1,1])

    async def test_cancel_running_at_checkpoint(self):
        entered = threading.Event()
        release = threading.Event()

        def slow_read():
            entered.set()
            if not release.wait(6):
                raise ValueError("test timeout")

        with patch.object(self.stores["system"], "verify", side_effect=slow_read):
            job = self.jobs.submit("verify_storage", "local-only")
            await self.jobs.start()
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                self.assertEqual(self.jobs.get(job)["checkpoint"], 1)
                with self.assertRaises(ValueError):
                    self.jobs.cancel(job, True)
                self.assertEqual(self.jobs.cancel(job)["state"], "running")
                release.set()
                for _ in range(80):
                    if self.jobs.get(job)["state"] == "cancelled":
                        break
                    await asyncio.sleep(0.02)
                self.assertEqual(self.jobs.get(job)["checkpoint"], 2)
                self.assertEqual(self.jobs.get(job)["state"], "cancelled")
            finally:
                release.set()
                await self.jobs.stop()

    async def test_bounded_queue_and_collector(self):
        for i in range(16):
            self.jobs.submit("verify_storage", str(i))
        with self.assertRaisesRegex(ValueError, "queue_full"):
            self.jobs.submit("backup", "overflow")
        bus = EventBus()
        queue = bus.subscribe()
        for i in range(100):
            bus.publish("test", i)
        self.assertEqual(queue.qsize(), 64)
        self.assertEqual(queue.get_nowait(), ("test", 36))
        with patch.dict(os.environ, {"ELITE_JOURNAL_DIR": str(self.profile)}):
            registry = Registry(self.stores, bus)
        module = registry.modules["edgpt"]
        module.settings["interval"] = 0.02
        module.source.write_text("{}")
        for _ in range(2):
            await registry.change("edgpt", True)
        await asyncio.sleep(0.08)
        # Observe the collector worker completing its scan, including on busy CI machines.
        async def wait_state(expected):
            async with asyncio.timeout(3):
                while module.health()["state"] != expected:
                    await asyncio.sleep(.02)

        with patch.object(module, "observe", side_effect=PermissionError):
            await wait_state("degraded")
            self.assertEqual(
                (await registry.change("system", True))["state"], "running"
            )
        await wait_state("running")
        for _ in range(2):
            await registry.change("edgpt", False)
        self.assertIsNone(module.task)
