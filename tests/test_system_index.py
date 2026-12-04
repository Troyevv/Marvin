"""Operate the index on actual permitted directories, without an MCP client or visible window."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest

from marvin.system.file_index import FileIndex
from marvin.system.file_scope import FileScope
from marvin.mcp.access import LocalAccess


class FileIndexScenario(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        lab = self.enterContext(
            tempfile.TemporaryDirectory(dir=os.environ.get("MARVIN_TEST_NTFS_ROOT"))
        )
        self.root = Path(lab)
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.scope = FileScope(self.profile, persist=True)
        self.token = self.scope.select(self.root)
        self.access = LocalAccess()
        self.access.module("system", True)
        self.access.configure({"system_file_metadata"})
        self.module = SimpleNamespace(
            files=SimpleNamespace(scope=self.scope),
            jobs=SimpleNamespace(profile=self.profile),
            probe=SimpleNamespace(access=self.access),
            state="running",
            monitor=SimpleNamespace(hardware={}),
        )
        self.index = FileIndex(self.module)
        self.addAsyncCleanup(self.index.stop)

    async def wait(self, check, token=None):
        end = time.monotonic() + 22
        result = {}
        while time.monotonic() < end:
            result = await asyncio.to_thread(self.index.report, token or self.token, 24)
            if check(result):
                return result
            await asyncio.sleep(0.08)
        self.fail(f"Timed out: {result}")

    async def test_real_hardlinks_offline_move_and_independent_revocation(self):
        nested = self.root / "nest"
        nested.mkdir()
        (nested / "one.bin").write_bytes(os.urandom(16384))
        os.link(nested / "one.bin", self.root / "another.bin")
        nested_id = self.scope.select(nested)
        self.index.start()
        report = await self.wait(lambda r: r["state"] == "ready")
        self.assertEqual(sum(r["bytes"] for r in report["categories"]), 32768)
        single = await self.wait(lambda r: r["state"] == "ready", nested_id)
        self.assertEqual(report["physical"], single["physical"])
        await self.index.stop()
        (nested / "one.bin").rename(nested / "second.bin")
        (nested / "second.bin").write_bytes(b"0123456789")
        self.index.start()

        def caught(r):
            return (
                r["state"] == "ready"
                and sum(v["bytes"] for v in r["categories"]) == 20
                and any(v["path"].endswith("second.bin") for v in r["files"])
            )

        report = await self.wait(caught)
        if os.name == "nt" and os.environ.get("MARVIN_TEST_NTFS_ROOT"):
            self.assertEqual(report["mechanism"], "usn")
        self.scope.revoke(self.token)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.index.report(self.token, 24)
        remaining = await self.wait(
            lambda r: r["state"] == "ready" and r["files"][0]["bytes"] == 10, nested_id
        )
        self.assertEqual([r["path"] for r in remaining["files"]], ["second.bin"])

    async def test_pause_resume_and_metadata_permission(self):
        (self.root / "first.txt").write_bytes(b"abc")
        self.index.start()
        await self.wait(lambda r: r["state"] == "ready")
        self.index.command(self.token, "pause")
        await self.wait(lambda r: r["state"] == "pause")
        (self.root / "more.txt").write_bytes(b"12345")
        self.index.command(self.token, "reconcile")
        await self.wait(lambda r: r["state"] == "ready" and len(r["files"]) == 2)
        self.access.set_grant("system_file_metadata", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.index.report(self.token, 24)

    async def test_real_ntfs_incremental_burst(self):
        if not os.environ.get("MARVIN_TEST_NTFS_ROOT"):
            self.skipTest("Disposable NTFS benchmark volume required")
        self.index.start()
        before = await self.wait(lambda r: r["state"] == "ready")
        self.assertEqual(before["mechanism"], "usn")
        start = time.perf_counter()
        folder = self.root / "batch"
        folder.mkdir()
        for i in range(500):
            (folder / f"{i}.txt").write_bytes(b"payload")
        report = await self.wait(
            lambda r: (
                r["state"] == "ready"
                and sum(c["count"] for c in r["categories"]) == 500
            )
        )
        updated = time.perf_counter()
        folder.rename(self.root / "renamed")
        for p in (self.root / "renamed").iterdir():
            p.unlink()
        await self.wait(lambda r: r["state"] == "ready" and not r["files"])
        print(
            "INDEX_BURST",
            json.dumps(
                dict(
                    files=500,
                    create_seconds=updated - start,
                    rename_delete_seconds=time.perf_counter() - updated,
                    bytes=report["physical"]["bytes"],
                    db_bytes=self.index.path.stat().st_size,
                )
            ),
            flush=True,
        )
