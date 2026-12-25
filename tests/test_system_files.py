"""Every effect uses disposable, explicitly selected test files."""

import asyncio
import base64
from contextlib import ExitStack, contextmanager
import multiprocessing
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from marvin.core.jobs import Jobs
from marvin.core.operations import Operations
from marvin.core.storage import Store
from marvin.mcp.access import LocalAccess
from marvin.system.file_operations import Change
from marvin.system.file_service import Files
from marvin.system.file_scope import open_file


class TempProviderSelection(unittest.TestCase):
    def test_windows_provider_uses_live_win32_path_not_the_python_cache(self):
        from marvin.system import file_scope

        base = Path(tempfile.gettempdir())
        windows, cached = base / "windows-provider", base / "python-provider"
        selected = [windows]

        def query(capacity, buffer):
            buffer.value = str(selected[0]) + os.sep
            return len(buffer.value)

        with (patch.object(file_scope, "os", SimpleNamespace(name="nt", environ={})),
              patch.object(file_scope, "_temp_path_api", return_value=query),
              patch.object(tempfile, "gettempdir", return_value=str(cached)) as python_temp):
            self.assertEqual(file_scope.temp_provider_directory(windows), {".tmp": "user_temp"})
            self.assertEqual(file_scope.temp_provider_directory(cached), {})
            selected[0] = cached
            self.assertEqual(file_scope.temp_provider_directory(windows), {})
            self.assertEqual(file_scope.temp_provider_directory(cached), {".tmp": "user_temp"})
            python_temp.assert_not_called()

    def test_windows_api_failure_does_not_fall_back_to_another_provider(self):
        from marvin.system import file_scope

        fallback = Path(tempfile.gettempdir()) / "fallback"
        for length in (0, 32768):
            with (self.subTest(length=length),
                  patch.object(file_scope, "os", SimpleNamespace(name="nt", environ={})),
                  patch.object(file_scope, "_temp_path_api", return_value=lambda *args: length),
                  patch.object(tempfile, "gettempdir", return_value=str(fallback)) as python_temp):
                self.assertEqual(file_scope.temp_provider_directory(fallback), {})
                self.assertEqual(file_scope.temp_provider_directory(None), {})
                python_temp.assert_not_called()

    def test_non_windows_provider_keeps_python_selection_and_age_limit(self):
        from marvin.system import file_scope

        folder = Path(tempfile.gettempdir()) / "python-provider"
        with (patch.object(file_scope, "os", SimpleNamespace(name="posix", environ={})),
              patch.object(file_scope, "_temp_path_api") as native,
              patch.object(tempfile, "gettempdir", return_value=str(folder))):
            self.assertEqual(file_scope.temp_provider(folder / "old.TMP", 0, 9 * 86400), "user_temp")
            self.assertIsNone(file_scope.temp_provider(folder / "recent.tmp", 8 * 86400, 9 * 86400))
            self.assertIsNone(file_scope.temp_provider(folder / "notes.txt", 0, 9 * 86400))
            native.assert_not_called()


def stop_writer_at_publication(root, profile, name, after, connection):
    from marvin.system import atomic_text

    fixture = FileTests()
    fixture.bind_files(root, profile)
    op = fixture.plan(Change(method="replace_text", path=name, text="after"), key=name)
    fixture.ops.decide(op.plan.operation_id, op.digest, True)
    connection.send(op.plan.operation_id)
    connection.close()
    publish = atomic_text.publish

    def stop(*args):
        if after:
            publish(*args)
        os._exit(91)

    with patch.object(atomic_text, "publish", side_effect=stop):
        fixture.ops.execute(fixture.ops.get(op.plan.operation_id).task_id)


class FileTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        profile = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.bind_files(self.root, profile)

    def bind_files(self, root, profile):
        self.root = root
        self.stores = {n: Store(profile, n) for n in ("core", "system")}
        for store in self.stores.values():
            self.addCleanup(store.close)
        access = self.access = LocalAccess()
        self.grants = {
            "operations",
            "system_file_changes",
            "system_file_read",
            "system_file_metadata",
            "system_file_analysis",
            "jobs",
        }
        access.configure(self.grants)
        self.window = SimpleNamespace(call=lambda *a: True)
        jobs = Jobs(self.stores, profile)
        module = SimpleNamespace(
            store=self.stores["system"],
            jobs=jobs,
            state="running",
            probe=SimpleNamespace(
                check=access.require, access=access, window=self.window
            ),
        )
        self.files = Files(module)
        if os.name != "nt":
            # This fixture exercises service ownership and approved file plans,
            # not Windows enumeration/ACL correctness or native performance.
            from snapshot_fixture import FakeGuard, FakeSnapshot
            self.files.analysis.native_factory = FakeSnapshot
            self.files.analysis.guard_factory = FakeGuard
        self.addAsyncCleanup(self.files.analysis.stop)
        self.ops = jobs.operations = Operations(
            self.stores["core"],
            self.stores["system"],
            lambda e: access.require("operations", e),
        )
        self.ops.register_provider("file_changes", self.files.operations)
        self.files.scope.select(str(self.root))

    def plan(self, *changes, key="test", **kw):
        return self.files.operations.prepare(
            self.ops, key, list(changes), self.access.require("operations"), **kw
        )

    @contextmanager
    def temporary_provider(self, folder=None):
        directory = self.root if folder is None else Path(folder).resolve()
        value = str(directory)
        with (patch.dict(os.environ, {"TEMP": value, "TMP": value, "TMPDIR": value}),
              patch.object(tempfile, "tempdir", value)):
            if os.name == "nt":
                import win32api
                self.assertEqual(Path(win32api.GetTempPath()).resolve(), directory)
            yield

    def run_plan(self, op):
        self.ops.decide(op.plan.operation_id, op.digest, True)
        op = self.ops.get(op.plan.operation_id)
        self.ops.execute(op.task_id)
        done = self.ops.get(op.plan.operation_id)
        if done.state != "succeeded":
            reports = self.stores["system"].run(
                lambda db: [
                    tuple(r)
                    for r in db.execute(
                        "SELECT ordinal,outcome,reason FROM file_material WHERE operation_id=? ORDER BY ordinal",
                        (op.plan.operation_id,),
                    )
                ]
            )
            print(
                "Fixture operation",
                [s.method for s in op.plan.steps],
                done.state,
                done.error,
                reports,
                flush=True,
            )
        return done

    async def completed_scan(self, *, key="scan", directory=".", scope_id=None):
        identifier = await self.files.submit(directory, key, scope_id)
        jobs = self.files.jobs
        claimed = jobs.core.run(jobs.claim)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed[0], identifier)
        await jobs.run_provider(claimed[0], claimed[1], claimed[3])
        self.assertEqual(jobs.get(identifier)["state"], "succeeded", jobs.get(identifier))
        return identifier

    def test_qt_panel_reopens_live_manual_scan(self):
        import subprocess
        import sys

        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("system_scan_panel.py"))],
            env=os.environ | {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software",
                              "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
            capture_output=True, encoding="utf-8", timeout=40,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    async def test_panel_reconnects_to_scoped_scan_and_keeps_published_report(self):
        from marvin.core.ipc import SystemInspection
        from marvin.system.panel import inspect

        module = self.files.module
        module.files = self.files
        scope = self.files.scope.selection
        command = SystemInspection(
            op="system_inspection", panel_token="0" * 64, key="1" * 32,
            category="files", drive=str(self.root), scope_id=scope,
        )

        async def inspect_page(**updates):
            return await inspect(module, command.model_copy(update=updates))

        # Reopening reads the same RAM snapshot. A newer queued refresh remains
        # visible while the panel detaches, without a fabricated SQL progress row.
        (self.root / "reference.txt").write_text("abc")
        child = self.root / "child"
        child.mkdir()
        previous = await self.completed_scan(key="previous", scope_id=scope)
        published = await inspect_page()
        self.assertEqual((published["request_id"], published["state"]), (previous, "completed"))
        self.assertEqual(published["progress"]["files"], 1)
        self.assertTrue(published["snapshot_id"])
        self.assertTrue(published["completed_at"])
        self.assertEqual([r["path"] for r in published["items"]], ["reference.txt"])
        reopened = await inspect_page()
        self.assertEqual(reopened["snapshot_id"], published["snapshot_id"])
        self.assertEqual(reopened["created_at"], published["created_at"])
        reused = await asyncio.gather(*(
            inspect_page(action="collect", key=str(i) * 32) for i in (2, 3)
        ))
        current = reused[0]["request_id"]
        self.assertNotEqual(current, previous)
        self.assertEqual([r["request_id"] for r in reused], [current, current])
        connected = await inspect_page()
        self.assertEqual((connected["request_id"], connected["state"]), (current, "queued"))
        self.assertIsNone(connected["snapshot_id"])
        self.assertEqual((await inspect_page(job=previous))["snapshot_id"], published["snapshot_id"])
        self.assertEqual(len(module.jobs.recent()), 2)
        with self.assertRaisesRegex(ValueError, "source_unavailable"):
            await inspect_page(job="f" * 32)
        nested = self.files.scope.select(str(child))
        different = await self.files.submit(".", "nested", nested)
        self.assertEqual((await inspect_page(scope_id=nested))["request_id"], different)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await inspect_page(job=different)
        # A queued subdirectory request must not replace the root panel target.
        await self.files.submit("child", "subdirectory", scope)
        self.assertEqual((await inspect_page())["request_id"], current)
        await self.files.analysis.cancel(current, scope)
        self.assertEqual((await inspect_page(job=current))["state"], "cancelled")
        self.access.set_grant("jobs", False)
        read_only = await inspect_page(job=previous)
        self.assertEqual(read_only["snapshot_id"], published["snapshot_id"])
        self.assertEqual([r["path"] for r in read_only["items"]], ["reference.txt"])
        self.access.set_grant("jobs", True)
        # A regrant must never reuse the pre-revocation job. Simultaneous panel
        # starts have different keys but only one can create this new plan.
        fresh = await asyncio.gather(*(
            inspect_page(action="collect", key=str(i) * 32) for i in (4, 5)
        ))
        self.assertNotEqual(fresh[0]["request_id"], current)
        self.assertEqual(fresh[0]["request_id"], fresh[1]["request_id"])
        self.assertEqual(len(module.jobs.recent()), 5)
        self.files.scope.revoke(scope)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await inspect_page()

    async def test_batch_one_decision_exact_manifest_and_paging(self):
        from marvin.system import cleanup_batch

        with self.temporary_provider():
            for i in range(129):
                path = self.root / f"{i:03}.tmp"
                path.write_bytes(b"temp")
                os.utime(path, (time.time() - 9 * 86400,) * 2)
            scan = await self.completed_scan()
            op = cleanup_batch.prepare(
                self.files, self.ops, "batch", scan, self.access.require("operations")
            )
            self.assertEqual(op.plan.steps[0].target_count, 129)
            self.assertEqual(self.ops.pending(local_details=True)["cleanup_targets"]["total"], 129)
            last = self.files.operations.targets(op.plan, 125, 20)
            self.assertEqual(
                [r["ordinal"] for r in last["items"]], list(range(125, 129))
            )
            (self.root / "128.tmp").write_bytes(b"modified")
            (self.root / "new.tmp").write_bytes(b"new")
            done = self.run_plan(op)
            self.assertEqual(done.state, "partially_succeeded")
            self.assertEqual(
                self.files.operations.targets(op.plan)["counts"],
                {"applied": 128, "skipped": 1},
            )
            self.assertEqual(
                self.files.operations.report(done)[0]["estimated_removed_bytes"], 512
            )
            self.assertEqual(
                sorted(p.name for p in self.root.iterdir()), ["128.tmp", "new.tmp"]
            )
            self.ops.execute(done.task_id)
            self.assertEqual((self.root / "128.tmp").read_bytes(), b"modified")

    async def test_batch_crash_keeps_receipts_and_never_resumes_deletion(self):
        from marvin.system import cleanup_batch

        with self.temporary_provider():
            for name in ("a.tmp", "b.tmp", "c.tmp"):
                path = self.root / name
                path.write_bytes(b"temp")
                os.utime(path, (time.time() - 9 * 86400,) * 2)
            scan = await self.completed_scan()
            op = cleanup_batch.prepare(
                self.files,
                self.ops,
                "crash-batch",
                scan,
                self.access.require("operations"),
            )
            self.ops.decide(op.plan.operation_id, op.digest, True)
            task = self.ops.get(op.plan.operation_id).task_id
            remove = cleanup_batch.remove_or_move

            def stop_after_second(stream, path, destination):
                remove(stream, path, destination)
                if path.name == "b.tmp":
                    raise SystemExit(90)

            with (
                patch.object(
                    cleanup_batch, "remove_or_move", side_effect=stop_after_second
                ),
                self.assertRaises(SystemExit),
            ):
                self.ops.execute(task)
            self.ops.recover()
            done = self.ops.get(op.plan.operation_id)
            self.assertEqual(done.state, "needs_review")
            self.assertEqual(
                self.files.operations.targets(done.plan)["counts"],
                {"applied": 1, "unknown": 1, "not_started": 1},
            )
            self.assertEqual(
                self.files.operations.report(done)[0]["estimated_removed_bytes"], 4
            )
            self.ops.execute(task)
            self.assertEqual((self.root / "c.tmp").read_bytes(), b"temp")

    async def test_restart_expires_ram_snapshot_but_keeps_exact_cleanup_manifest(self):
        from marvin.system import cleanup_batch

        path = self.root / "old.tmp"
        path.write_bytes(b"retained")
        os.utime(path, (time.time() - 9 * 86400,) * 2)
        with self.temporary_provider():
            identifier = await self.completed_scan()
            operation = cleanup_batch.prepare(self.files, self.ops, "before-restart", identifier,
                                               self.access.require("operations"))
        before = self.files.operations.targets(operation.plan)
        profile = self.files.jobs.profile
        await self.files.analysis.stop()
        # A fresh owner/session reads the durable request and immutable manifest;
        # no old RAM tree, authority ticket or approval is reconstructed.
        self.bind_files(self.root, profile)
        self.ops.recover()
        self.assertFalse(self.files.analysis.snapshots)
        with self.assertRaisesRegex(ValueError, "snapshot_expired"):
            self.files.find(identifier)
        self.assertEqual(self.files.analysis.completion_receipt(identifier)["state"], "expired")
        restored = self.ops.get(operation.plan.operation_id)
        self.assertEqual(restored.state, "needs_review")
        after = self.files.operations.targets(restored.plan)
        self.assertEqual(after["manifest_hash"], before["manifest_hash"])
        self.assertEqual(after["total"], 1)
        self.assertEqual(after["items"][0]["path"], "old.tmp")
        self.assertEqual(path.read_bytes(), b"retained")

    async def test_batch_tamper_and_expired_queue_have_no_effect(self):
        from marvin.system import cleanup_batch

        path = self.root / "old.tmp"
        path.write_bytes(b"safe")
        os.utime(path, (time.time() - 9 * 86400,) * 2)
        with self.temporary_provider():
            scan = await self.completed_scan()
            for case in ("manifest", "expired"):
                op = cleanup_batch.prepare(
                    self.files, self.ops, case, scan, self.access.require("operations")
                )
                self.ops.decide(op.plan.operation_id, op.digest, True)
                task = self.ops.get(op.plan.operation_id).task_id
                if case == "manifest":
                    self.stores["system"].run(
                        lambda db: db.execute(
                            "UPDATE cleanup_targets SET bytes=0 WHERE operation_id=?",
                            (op.plan.operation_id,),
                        )
                    )
                    self.ops.execute(task)
                else:
                    with patch(
                        "marvin.core.operations.time.time",
                        return_value=op.plan.expires + 1,
                    ):
                        self.ops.execute(task)
                    self.assertEqual(
                        self.ops.get(op.plan.operation_id).state, "expired"
                    )
                self.assertEqual(path.read_bytes(), b"safe")

    def test_replace_recovery_on_both_sides_of_publication(self):
        context = multiprocessing.get_context("spawn")
        for after in (False, True):
            name = f"crash-{after}.txt"
            path = self.root / name
            path.write_bytes(b"before")
            if os.name != "nt":
                path.chmod(0o640)
            reader, writer = context.Pipe(duplex=False)
            child = context.Process(
                target=stop_writer_at_publication,
                args=(
                    self.root,
                    self.stores["system"].path.parent,
                    name,
                    after,
                    writer,
                ),
            )
            child.start()
            writer.close()
            try:
                child.join(30)
                self.assertEqual(child.exitcode, 91)
                oid = reader.recv()
            finally:
                reader.close()
                if child.is_alive():
                    child.kill()
                    child.join()
                child.close()
            task = self.ops.get(oid).task_id
            self.ops.recover()
            recovered = self.ops.get(oid)
            self.assertEqual(
                recovered.steps, ["observed_after" if after else "observed_before"]
            )
            self.assertEqual(path.read_bytes(), b"after" if after else b"before")
            self.assertFalse(list(self.root.glob(".marvin-*")))
            self.ops.execute(task)
            if after:
                rollback = self.ops.rollback(
                    oid, "restore", self.access.require("operations")
                )
                self.assertEqual(self.run_plan(rollback).state, "succeeded")
                self.assertEqual(path.read_bytes(), b"before")
            if os.name != "nt":
                self.assertEqual(path.stat().st_mode & 0o777, 0o640)

    async def test_nested_grants_do_not_reauthorize_work_bound_to_a_revoked_root(self):
        scope = self.files.scope
        parent = scope.current()[1]
        child = self.root / "documents"
        child.mkdir()
        (child / "private.txt").write_text("permission boundary")
        nested = scope.select(str(child))
        self.assertEqual(scope.select(str(child)), nested)
        scan = await self.files.submit(".", "parent-job", parent)
        op = self.plan(Change(method="delete", path="private.txt"))
        self.ops.decide(op.plan.operation_id, op.digest, True)
        scope.revoke(nested)
        self.ops.execute(self.ops.get(op.plan.operation_id).task_id)
        self.assertTrue((child / "private.txt").exists())
        self.assertNotEqual(self.ops.get(op.plan.operation_id).state, "succeeded")
        self.assertEqual(self.files.jobs.get(scan, remote=True)["state"], "queued")
        new = scope.select(str(child))
        self.assertNotEqual(nested, new)
        scope.revoke(parent)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.files.jobs.get(scan, remote=True)
        self.assertNotIn(scan, str(self.files.jobs.remote_page(0, 20, True)))
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.files.jobs.cancel(scan, remote=True)
        self.window.call = lambda *args: scope.revoke(new) or True
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.files.read("private.txt", 0, 4, scope_id=new)

    def test_confirm_fixed_checks_the_exact_set_again_before_saving(self):
        scope = self.files.scope
        a, b = self.root / "a", self.root / "b"
        a.mkdir()
        b.mkdir()
        before = scope.list()
        with patch.object(scope, "fixed_disks", return_value=[str(a)]):
            with self.assertRaisesRegex(ValueError, "stale_target"):
                scope.confirm_fixed([str(a), str(b)])
        self.assertEqual(scope.list(), before)
        with patch.object(scope, "fixed_disks", return_value=[str(a), str(b)]):
            scope.confirm_fixed([str(a), str(b)])
        from marvin.system.file_scope import FileScope
        restored = FileScope(self.files.jobs.profile, persist=True)
        self.assertEqual(restored.list(), scope.list())
        self.access.configure({"system_file_metadata"})
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.plan(Change(method="delete", path="private.txt"))

    async def test_mcp_history_requires_current_selection(self):
        from marvin.mcp.gateway import Gateway
        from marvin.mcp import operation_tools
        from marvin.system import file_tools

        probe = self.files.module.probe
        gateway = Gateway("review", probe=probe)
        file_tools.register(gateway, self.files)
        operation_tools.register(
            gateway, self.ops, SimpleNamespace(modules={}), probe, self.files.jobs
        )
        op = self.run_plan(
            self.plan(Change(method="create_text", path="historical.txt", text="safe"))
        )
        oid = op.plan.operation_id
        response = await gateway.call_tool(
            "system_get_file_report", {"operation_id": oid}
        )
        self.assertIn("historical.txt", str(response))
        from marvin.system.file_scope import FileScope
        old_id = op.plan.selection
        other = self.root / "nested"
        other.mkdir()
        nested = self.files.scope.select(str(other))
        self.assertIn("historical.txt", str(await gateway.call_tool("system_get_file_report", {"operation_id": oid})))
        restored = FileScope(self.files.jobs.profile, persist=True)
        self.assertEqual(restored.current(old_id)[0],self.root)
        self.assertEqual(restored.current(nested)[0],other)
        self.files.scope.revoke(old_id)
        self.assertEqual(self.files.scope.current(nested)[0],other)

        for tool, parameters in (
            ("system_get_file_report", {"operation_id": oid}),
            ("system_get_cleanup_targets", {"operation_id": oid}),
            ("operations_get", {"operation_id": oid}),
            ("operations_cancel", {"operation_id": oid}),
            (
                "operations_prepare_rollback",
                {"operation_id": oid, "idempotency_key": "undo"},
            ),
        ):
            with self.subTest(tool=tool):
                denied = await gateway.call_tool(tool, parameters)
                self.assertIn("permission_denied", str(denied))
                self.assertNotIn("historical.txt", str(denied))
        for tool, identifier in (
            ("operations_list", oid),
            ("marvin_list_tasks", op.task_id),
        ):
            self.assertNotIn(identifier, str(await gateway.call_tool(tool, {})))
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.files.jobs.get(
                op.task_id, True, lambda: self.access.require("operations")
            )
        self.files.scope.select(str(self.root))
        self.assertIn(
            "permission_denied",
            str(
                await gateway.call_tool("system_get_file_report", {"operation_id": oid})
            ),
        )

    @unittest.skipUnless(os.name == "nt", "requires Windows DACLs")
    async def test_native_scan_keeps_accessible_sibling_of_denied_directory(self):
        import win32security as security

        denied = self.root / "unavailable"
        denied.mkdir()
        (denied / "private.txt").write_bytes(b"fixture")
        (self.root / "visible.txt").write_bytes(b"ok")
        flags = security.DACL_SECURITY_INFORMATION
        original = security.GetFileSecurity(str(denied), flags)
        try:
            security.SetNamedSecurityInfo(
                str(denied),
                security.SE_FILE_OBJECT,
                flags | security.PROTECTED_DACL_SECURITY_INFORMATION,
                None,
                None,
                security.ACL(),
                None,
            )
            with self.assertRaises(PermissionError):
                list(denied.iterdir())
            identifier = await self.completed_scan()
            # Read while the initial denial still exists. Restoring the DACL is
            # itself a SECURITY event and intentionally revokes this old proof.
            page = self.files.find(identifier, "", 0, False, 0, 20)
            self.assertTrue(page["summary"]["partial"])
            coverage = page["coverage"]
            self.assertGreaterEqual(
                coverage["inaccessible_directories"] + coverage["inaccessible_files"], 1, coverage,
            )
            self.assertEqual([x["path"] for x in page["items"]], ["visible.txt"])
        finally:
            security.SetNamedSecurityInfo(
                str(denied),
                security.SE_FILE_OBJECT,
                flags,
                None,
                None,
                original.GetSecurityDescriptorDacl(),
                None,
            )

    @unittest.skipUnless(os.name == "nt", "requires NTFS metadata")
    def test_native_replace_preserves_named_stream_and_security(self):
        import win32security

        path = self.root / "metadata.txt"
        path.write_bytes(b"before")
        stream = Path(str(path) + ":review")
        stream.write_bytes(b"metadata")
        flags = win32security.DACL_SECURITY_INFORMATION

        def dacl():
            descriptor = win32security.GetFileSecurity(str(path), flags)
            return win32security.ConvertSecurityDescriptorToStringSecurityDescriptor(
                descriptor, 1, flags
            )

        from marvin.system import atomic_text
        import win32file

        original = dacl()
        original_id = path.stat().st_ino
        op = self.plan(Change(method="replace_text", path=path.name, text="after"))
        commit = atomic_text.publish

        def verify_isolation(*args):
            # An independent reader sees all old bytes up to the commit boundary.
            reader = win32file.CreateFile(str(path), 0x80000000, 7, None, 3, 0, None)
            try:
                self.assertEqual(win32file.ReadFile(reader, 100)[1], b"before")
            finally:
                reader.Close()
            with self.assertRaises(OSError):
                path.rename(self.root / "other.txt")
            commit(*args)

        with patch.object(atomic_text, "publish", side_effect=verify_isolation):
            self.assertEqual(self.run_plan(op).state, "succeeded")
        self.assertEqual(original_id, path.stat().st_ino)
        self.assertEqual(
            (path.read_bytes(), stream.read_bytes(), dacl()),
            (b"after", b"metadata", original),
        )

    @unittest.skipUnless(os.name == "nt", "requires Windows short-name support")
    def test_native_short_name_boundary(self):
        import win32api

        roots = [self.root]
        fixture_parent = os.environ.get("MARVIN_SHORTNAME_FIXTURE_PARENT")
        if fixture_parent:
            roots.append(
                Path(
                    self.enterContext(tempfile.TemporaryDirectory(dir=fixture_parent))
                ).resolve()
            )
        for root in roots:
            protected = root / "Protected fixture directory"
            protected.mkdir()
            target = protected / "original.txt"
            target.write_bytes(b"fixture")
            self.files.scope.protected.add(protected)
            alias = Path(win32api.GetShortPathName(str(protected))).name
            if alias.casefold() == protected.name.casefold():
                continue
            self.files.scope.select(str(root))
            with self.assertRaises(ValueError):
                self.plan(Change(method="delete", path=str(Path(alias) / target.name)))
            with self.assertRaises(ValueError):
                self.files.scope.select(str(root / alias))
            self.assertEqual(target.read_bytes(), b"fixture")
            return
        # A newly formatted test drive can disable alias allocation while the OS
        # volume still exposes an existing protected folder through a short name.
        system_folder = Path(os.environ["ProgramFiles"])
        short = Path(win32api.GetShortPathName(str(system_folder)))
        if short != system_folder:
            with self.assertRaises(ValueError):
                self.files.scope.select(str(short))
            return
        self.skipTest("tested volumes did not expose an 8.3 alias")

    @unittest.skipUnless(os.name == "nt", "full-tree enumeration requires the native Windows scanner")
    async def test_scan_publishes_last_of_more_than_fifty_thousand_entries(self):
        for i in range(50003):
            (self.root / f"{i:05}.bin").touch()
        scan = await self.completed_scan()
        first = self.files.find(scan, "", 0, False, 0, 2)
        result = self.files.find(scan, "", 0, False, 50002, 2, revision=first["revision"])
        self.assertEqual(result["progress"]["files"], 50003)
        self.assertEqual(result["total_matches"], 50003)
        self.assertEqual(len(result["items"]), 1)
        self.assertIsNone(result["next_offset"])
        last_created = self.files.find(scan, "50002.bin", 0, False, 0, 2)
        self.assertEqual([item["path"] for item in last_created["items"]], ["50002.bin"])

    def test_create_copy_move_restore_and_retry(self):
        created = self.plan(Change(method="create_text", path="a.txt", text="данные"))
        self.assertFalse((self.root / "a.txt").exists())
        self.assertEqual(self.run_plan(created).state, "succeeded")
        self.assertEqual(
            self.plan(Change(method="create_text", path="a.txt", text="данные")).plan,
            created.plan,
        )
        for method, dest in (("copy", "b.txt"), ("move", "c.txt")):
            op = self.plan(
                Change(method=method, path="a.txt", destination=dest), key=method
            )
            self.assertEqual(self.run_plan(op).state, "succeeded")
            undo = self.ops.rollback(
                op.plan.operation_id,
                method + "-undo",
                self.access.require("operations"),
            )
            self.assertEqual(self.run_plan(undo).state, "succeeded")
            self.assertFalse((self.root / dest).exists())
        self.assertEqual((self.root / "a.txt").read_text(encoding="utf8"), "данные")

    @unittest.skipUnless(os.name == "nt", "requires Windows FILE_ADD_FILE")
    async def test_mcp_creation_denied_before_approval_and_after_acl_change(self):
        import win32security as security
        from marvin.mcp.gateway import Gateway
        from marvin.system import file_tools

        gateway = Gateway("review", probe=self.files.module.probe)
        file_tools.register(gateway, self.files)
        folder = self.root / "restricted"
        folder.mkdir()
        path = folder / "test.txt"
        change = Change(method="create_text", path="restricted/test.txt", text="sample")
        planned = self.plan(change)
        flags = security.DACL_SECURITY_INFORMATION
        original = security.GetFileSecurity(str(folder), flags)
        acl = security.ACL()
        everyone = security.CreateWellKnownSid(security.WinWorldSid, None)
        acl.AddAccessDeniedAce(security.ACL_REVISION, 0x02, everyone)  # FILE_ADD_FILE
        acl.AddAccessAllowedAce(security.ACL_REVISION, 0x1200a9, everyone)  # read and traverse
        try:
            security.SetNamedSecurityInfo(str(folder), security.SE_FILE_OBJECT,
                flags | security.PROTECTED_DACL_SECURITY_INFORMATION, None, None, acl, None)
            done = self.run_plan(planned)
            self.assertEqual((done.state, done.steps), ("failed", ["skipped"]))
            report = await gateway.call_tool("system_get_file_report", dict(operation_id=done.plan.operation_id))
            self.assertEqual(report[1]["data"][0]["reason"], "filesystem_access_denied")
            denied = await gateway.call_tool("system_prepare_file_changes",
                dict(changes=[change.model_dump()], idempotency_key="new"))
            self.assertEqual(denied.structuredContent["code"], "permission_denied")
            self.assertIn("FILE_ADD_FILE", denied.structuredContent["message"])
            self.assertNotIn("restricted", str(denied))
            self.assertFalse(path.exists())
            self.assertIsNone(self.ops.pending())
        finally:
            security.SetNamedSecurityInfo(str(folder), security.SE_FILE_OBJECT, flags,
                None, None, original.GetSecurityDescriptorDacl(), None)

    def test_created_file_still_needs_review_if_write_fails(self):
        created = self.root / "created.txt"
        op = self.plan(Change(method="create_text", path=created.name, text="new"))
        with patch("marvin.system.file_operations.os.fsync", side_effect=PermissionError()):
            done = self.run_plan(op)
        self.assertTrue(created.exists())
        self.assertEqual(done.state, "needs_review")
        self.assertEqual(self.files.operations.report(done)[0]["outcome"], "error")

    async def test_mcp_delete_denial_identifies_change_without_disclosing_paths(self):
        from marvin.mcp.gateway import Gateway
        from marvin.system import file_tools

        gateway = Gateway("review", probe=self.files.module.probe)
        file_tools.register(gateway, self.files)
        good = self.root / "regular.txt"
        good.write_bytes(b"keep")
        (self.root / ".private").write_bytes(b"hidden")
        folder = self.root / "folder"
        folder.mkdir()
        (folder / ".private").write_bytes(b"hidden")
        alias = self.root / "alias"
        alias.write_bytes(b"linked")
        os.link(alias, self.root / "other")
        for path, reason in ((".private", "защищает"), ("folder", "защищает"), ("alias", "жёстких")):
            args = dict(idempotency_key="test", scope_id=self.files.scope.selection,
                        changes=[dict(method="delete", path=good.name), dict(method="recycle", path=path)])
            reply = await gateway.call_tool("system_prepare_file_changes", args)
            self.assertEqual(reply.structuredContent["code"], "permission_denied")
            message = reply.structuredContent["message"]
            self.assertIn("changes[1]", message)
            self.assertIn(reason, message)
            self.assertNotIn(path, message)
            self.assertNotIn(good.name, message)
            self.assertIsNone(self.ops.pending())
        self.access.configure(self.grants - {"operations"})
        denied = await gateway.call_tool("system_prepare_file_changes", args)
        self.assertEqual(denied.structuredContent["code"], "permission_denied")
        self.assertNotIn("changes[1]", denied.structuredContent["message"])
        self.assertEqual(good.read_bytes(), b"keep")

    def test_partial_stale_no_replay_and_updated_rollback(self):
        a, b = self.root / "a.txt", self.root / "b.txt"
        a.write_text("before")
        b.write_text("old")
        op = self.plan(
            Change(method="delete", path="b.txt"),
            Change(method="replace_text", path="a.txt", text="after"),
        )
        b.write_text("changed since approval")
        done = self.run_plan(op)
        self.assertEqual(done.steps, ["skipped", "applied"])
        self.assertEqual(done.state, "partially_succeeded")
        self.ops.execute(done.task_id)
        self.assertEqual(b.read_text(), "changed since approval")
        a.write_text("subsequent change")
        with self.assertRaisesRegex(ValueError, "stale_target"):
            self.ops.rollback(
                op.plan.operation_id, "rollback", self.access.require("operations")
            )

    def test_recovery_after_effect_and_revocation(self):
        a = self.root / "a.txt"
        a.write_text("some")
        op = self.plan(Change(method="delete", path="a.txt"))
        self.ops.decide(op.plan.operation_id, op.digest, True)

        def interrupt(*args):
            a.unlink()
            raise KeyboardInterrupt

        with (
            patch.object(self.files.operations, "apply", side_effect=interrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.ops.execute(self.ops.get(op.plan.operation_id).task_id)
        self.ops.recover()
        self.assertEqual(self.ops.get(op.plan.operation_id).state, "needs_review")
        a.write_text("new")
        self.ops.execute(self.ops.get(op.plan.operation_id).task_id)
        self.assertEqual(a.read_text(), "new")
        denied = self.plan(Change(method="delete", path="a.txt"), key="denied")
        self.ops.decide(denied.plan.operation_id, denied.digest, False)
        self.assertEqual(self.ops.get(denied.plan.operation_id).state, "cancelled")

    async def test_range_consent_each_transfer_substitution_and_denial(self):
        path = self.root / "text.txt"
        path.write_bytes(b"abcdef")
        calls = []
        self.window.call = lambda *args: calls.append(args) or True
        for _ in range(2):
            data = await self.files.read("text.txt", 2, 3)
            self.assertEqual(base64.b64decode(data["data"]), b"cde")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][-1]["file"], str(path))
        self.window.call = lambda *a: False
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.files.read("text.txt", 0, 3)

        def swap(*args):
            path.rename(self.root / "saved.txt")
            path.write_text("replacement")
            return True

        self.window.call = swap
        with self.assertRaisesRegex(ValueError, "stale_target"):
            await self.files.read("text.txt", 0, 3)
        self.window.call = lambda *a: self.access.configure(set()) or True
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.files.read("text.txt", 0, 3)

    async def test_mcp_prepare_cleanup_requires_a_verified_snapshot_and_approval(self):
        from marvin.mcp.gateway import Gateway
        from marvin.system import file_tools

        gateway = Gateway("analysis", probe=self.files.module.probe)
        file_tools.register(gateway, self.files)
        old = self.root / "old.tmp"
        old.write_bytes(b"temp")
        os.utime(old, (time.time() - 9 * 86400,) * 2)
        with self.temporary_provider():
            identifier = await self.completed_scan()
            analysis = self.files.analysis
            snapshot = analysis.snapshots[analysis.requests[identifier]]
            args = dict(mode="all_scan_candidates", paths=[], scan_id=identifier, idempotency_key="batch")
            with patch.object(snapshot.guard, "revalidate_rows",
                              side_effect=lambda page: dict(page, items=[])):
                denied = await gateway.call_tool("system_prepare_cleanup", args)
            self.assertEqual(denied.structuredContent["code"], "stale_target")
            self.assertTrue(old.exists())
            for mode, paths in (("temporary", ["old.tmp"]), ("all_scan_candidates", [])):
                reply = await gateway.call_tool("system_prepare_cleanup",
                    dict(args, paths=paths, mode=mode, idempotency_key=mode))
                self.assertIsInstance(reply, tuple, str(reply))
                data = reply[1]["data"]
                self.assertEqual(data["state"], "awaiting_approval")
                self.assertEqual(data["plan"]["steps"][0]["bytes"], 4)
                self.assertFalse(data["plan"]["elevation"])
                self.assertTrue(old.exists())
                self.ops.decide(data["plan"]["operation_id"], data["digest"], False)

    async def test_mcp_cleanup_stays_in_scan_scope_when_default_differs(self):
        from marvin.mcp.gateway import Gateway
        from marvin.system import file_tools

        gateway = Gateway("analysis", probe=self.files.module.probe)
        file_tools.register(gateway, self.files)
        scope = self.files.scope
        selected = scope.selection
        other = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        default = scope.select(other)
        (other / "old.tmp").write_bytes(b"keep this one")
        target = self.root / "old.tmp"
        target.write_bytes(b"temp")
        os.utime(target, (time.time() - 9 * 86400,) * 2)
        with self.temporary_provider():
            scan = await self.completed_scan(scope_id=selected)
            for mode, paths in (("temporary", ["old.tmp"]), ("all_scan_candidates", [])):
                args = dict(mode=mode, paths=paths, scan_id=scan, idempotency_key=mode)
                wrong = await gateway.call_tool("system_prepare_cleanup", dict(args, scope_id=default))
                self.assertEqual(wrong.structuredContent["code"], "permission_denied")
                reply = await gateway.call_tool("system_prepare_cleanup", args)
                self.assertIsInstance(reply, tuple, str(reply))
                data = reply[1]["data"]
                self.assertEqual(data["state"], "awaiting_approval")
                self.assertEqual(data["plan"]["selection"], selected)
                self.assertEqual(data["plan"]["steps"][0]["bytes"], 4)
                retry = await gateway.call_tool("system_prepare_cleanup", dict(args, scope_id=selected))
                self.assertEqual(retry[1]["data"]["digest"], data["digest"])
                self.ops.decide(data["plan"]["operation_id"], data["digest"], False)
            scope.revoke(selected)
            denied = await gateway.call_tool("system_prepare_cleanup", args)
            self.assertEqual(denied.structuredContent["code"], "permission_denied")
        self.assertEqual(scope.selection, default)
        self.assertEqual(target.read_bytes(), b"temp")
        self.assertEqual((other / "old.tmp").read_bytes(), b"keep this one")

    async def test_scan_cleanup_and_exclusions(self):
        old = self.root / "old.tmp"
        old.write_bytes(b"temp")
        os.utime(old, (time.time() - 9 * 86400,) * 2)
        (self.root / "notes.txt").write_bytes(b"private" * 100)
        with self.temporary_provider():
            identifier = await self.completed_scan()
            page = self.files.find(identifier, "", 0, False, 0, 20)
            self.assertEqual(page["summary"]["logical_bytes"], 704)
            self.assertEqual(
                [x["path"] for x in page["items"] if x["temporary_candidate"]], ["old.tmp"]
            )
            plan = self.plan(Change(method="delete", path="old.tmp"), scan=identifier)
            self.assertFalse(plan.plan.reversible)
            self.assertEqual(self.run_plan(plan).state, "succeeded")
            self.assertTrue((self.root / "notes.txt").is_file())
            with self.assertRaises(ValueError):
                self.plan(
                    Change(method="delete", path="notes.txt"),
                    scan=identifier,
                    key="bad",
                )

    @unittest.skipUnless(os.name == "nt", "Win32 temp provider and native cleanup")
    async def test_windows_native_and_cleanup_share_one_provider_when_temp_variables_differ(self):
        import win32api
        from marvin.system import cleanup_batch, file_scope

        roots = {name: self.root / name.lower() for name in ("TMP", "TEMP", "TMPDIR")}
        for directory in roots.values():
            directory.mkdir()
            path = directory / "old.tmp"
            path.write_bytes(b"temp")
            os.utime(path, (time.time() - 9 * 86400,) * 2)
        (roots["TMP"] / "recent.tmp").write_bytes(b"keep")
        shared = roots["TMP"] / "shared.tmp"
        shared.write_bytes(b"keep")
        os.utime(shared, (time.time() - 9 * 86400,) * 2)
        os.link(shared, roots["TMP"] / "shared-alias.tmp")
        with (patch.dict(os.environ, {name: str(path) for name, path in roots.items()}),
              patch.object(tempfile, "tempdir", None)):
            self.assertEqual(Path(win32api.GetTempPath()).resolve(), roots["TMP"])
            self.assertEqual(Path(tempfile.gettempdir()), roots["TMPDIR"])
            for name, directory in roots.items():
                self.assertEqual(file_scope.temp_provider_directory(directory),
                                 {".tmp": "user_temp"} if name == "TMP" else {})
            identifier = await self.completed_scan()
            candidates = self.files.find(identifier, "", 0, True, 0, 20)
            self.assertEqual([row["path"] for row in candidates["items"]], [str(Path("tmp/old.tmp"))])
            self.assertEqual(candidates["summary"]["category_bytes"]["temporary"], 4)
            operation = cleanup_batch.prepare(self.files, self.ops, "one-provider", identifier,
                                               self.access.require("operations"))
            self.assertEqual(operation.plan.steps[0].target_count, 1)
            self.assertEqual(self.run_plan(operation).state, "succeeded")
            self.assertFalse((roots["TMP"] / "old.tmp").exists())
            for path in (roots["TEMP"] / "old.tmp", roots["TMPDIR"] / "old.tmp",
                         roots["TMP"] / "recent.tmp", shared, roots["TMP"] / "shared-alias.tmp"):
                self.assertTrue(path.is_file(), path)

    def test_boundary_and_hardlinks(self):
        for name in (
            "../outside.txt",
            "/absolute.txt",
            "C:evil",
            "test:stream",
            "CON",
            "trailing.",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.plan(Change(method="create_text", path=name, text="x"))
        p = self.root / "original.txt"
        p.write_text("keep")
        os.link(p, self.root / "hard.txt")
        with self.assertRaises(ValueError):
            self.plan(Change(method="delete", path="hard.txt"))
        if os.name != "nt":
            (self.root / "link").symlink_to(self.root, target_is_directory=True)
            with self.assertRaises(ValueError):
                self.plan(Change(method="create_text", path="link/new.txt", text="x"))

    def test_selected_tree_and_new_entries(self):
        src = self.root / "source"
        src.mkdir()
        (src / "nested").mkdir()
        (src / "nested" / "x.txt").write_text("data")
        for action in ("copy", "move"):
            op = self.plan(
                Change(method=action, path="source", destination="dest"), key=action
            )
            done = self.run_plan(op)
            self.assertEqual(done.state, "succeeded", done)
            self.assertEqual(
                (self.root / "dest" / "nested" / "x.txt").read_text(), "data"
            )
            undo = self.ops.rollback(
                op.plan.operation_id,
                action + "-undo",
                self.access.require("operations"),
            )
            self.assertEqual(self.run_plan(undo).state, "succeeded")
            self.assertTrue((src / "nested" / "x.txt").is_file())
            self.assertFalse((self.root / "dest").exists())
        op = self.plan(Change(method="delete", path="source"), key="delete-tree")
        (src / "new.txt").write_text("keep")
        self.assertEqual(self.run_plan(op).state, "partially_succeeded")
        self.assertEqual((src / "new.txt").read_text(), "keep")

    def test_cancel_before_second_step_and_preview_binding(self):
        op = self.plan(
            Change(method="create_text", path="a.txt", text="first"),
            Change(method="create_text", path="b.txt", text="second"),
        )
        self.assertNotIn("file_preview", self.ops.pending())
        self.assertEqual(self.ops.pending(local_details=True)["file_preview"], ["first", "second"])
        self.assertNotIn("first", self.ops.get(op.plan.operation_id).model_dump_json())
        actual = self.files.operations.apply

        def stop(plan, index, authorize):
            outcome = actual(plan, index, authorize)
            self.ops.cancel(plan.operation_id)
            return outcome

        with patch.object(self.files.operations, "apply", side_effect=stop):
            result = self.run_plan(op)
        self.assertEqual(result.steps, ["applied", "pending"])
        self.assertFalse((self.root / "b.txt").exists())

    async def test_unavailable_expired_read_and_revoked_scope(self):
        (self.root / "a.txt").write_text("data")
        for error in ("timeout", "source_unavailable"):

            def denied(*args):
                raise ValueError(error)

            self.window.call = denied
            with patch(
                "marvin.system.file_service.open_file",
                side_effect=AssertionError("premature content read"),
            ):
                with self.assertRaisesRegex(ValueError, error):
                    await self.files.read("a.txt", 0, 4)
        op = self.plan(Change(method="delete", path="a.txt"))
        self.files.scope.select(None)
        with self.assertRaisesRegex(ValueError, "stale_target"):
            self.ops.decide(op.plan.operation_id, op.digest, True)
        self.assertTrue((self.root / "a.txt").exists())

    async def test_expired_reply_and_protected_profile(self):
        (self.root / "test.txt").write_text("private")
        clock = SimpleNamespace(value=10.0)

        def late(*args):
            clock.value += 31
            return True

        self.window.call = late
        with patch(
            "marvin.system.file_service.time",
            SimpleNamespace(monotonic=lambda: clock.value),
        ):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                await self.files.read("test.txt", 0, 2)
        other = self.root / "other"
        other.mkdir()
        (other / "core.sqlite").touch()
        (other / "system.sqlite").touch()
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.plan(Change(method="delete", path="other/system.sqlite"))
        self.files.scope.select(str(self.stores["core"].path.parent.parent))
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.plan(
                Change(
                    method="delete",
                    path=str(
                        self.stores["core"].path.relative_to(self.files.scope.root)
                    ),
                )
            )

    def test_replaced_parent_after_approval(self):
        parent = self.root / "folder"
        parent.mkdir()
        op = self.plan(
            Change(method="create_text", path="folder/note.txt", text="private")
        )
        self.ops.decide(op.plan.operation_id, op.digest, True)
        task = self.ops.get(op.plan.operation_id).task_id
        parent.rename(self.root / "moved")
        parent.mkdir()
        self.ops.execute(task)
        self.assertEqual(self.ops.get(op.plan.operation_id).steps, ["skipped"])
        self.assertFalse((parent / "note.txt").exists())

    async def test_cancel_during_snapshot_open_releases_native_without_publishing_results(self):
        from threading import Event

        (self.root / "fixture.txt").write_text("cancellation fixture")
        entered, release, closed = Event(), Event(), Event()
        analysis = self.files.analysis
        original_open, original_factory = analysis._open, analysis.native_factory
        opening = {}

        def observed_open(identifier, request, abandoned=None):
            opening["abandoned"] = abandoned
            return original_open(identifier, request, abandoned)

        def waiting(*args, **options):
            entered.set()
            if not release.wait(5):
                raise AssertionError("test did not release the pending native open")
            native = original_factory(*args, **options)
            close = native.close

            def observed_close():
                close()
                closed.set()

            native.close = observed_close
            return native

        jobs = self.files.jobs
        with patch.object(analysis, "_open", side_effect=observed_open), \
                patch.object(analysis, "native_factory", side_effect=waiting):
            await jobs.start()
            try:
                identifier = await self.files.submit(".", "cancel-scan")
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                jobs.cancel(identifier)
                # Observe actual cancellation delivery, not an arbitrary sleep.
                self.assertTrue(await asyncio.to_thread(opening["abandoned"].wait, 5))
                release.set()
                self.assertTrue(await asyncio.to_thread(closed.wait, 5))
                async with asyncio.timeout(6):
                    while jobs.get(identifier)["state"] not in ("cancelled", "failed"):
                        await asyncio.sleep(0.05)
                self.assertEqual(jobs.get(identifier)["state"], "cancelled")
                self.assertFalse(analysis.snapshots)
                result = self.files.find(identifier, "", 0, False, 0, 10)
                self.assertEqual(result["state"], "cancelled")
                self.assertIsNone(result["snapshot_id"])
                self.assertEqual(result["items"], [])
            finally:
                release.set()
                await jobs.stop()

    def test_upgrade_v4_snapshot_and_recovery_tables(self):
        from contextlib import closing
        import pysqlite3
        from marvin.system.descriptor import SYSTEM_SCHEMA

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            with closing(pysqlite3.connect(path / "system.sqlite")) as db, db:
                for migration in SYSTEM_SCHEMA[1][:4]:
                    for statement in migration:
                        db.execute(statement)
                db.execute(f"PRAGMA application_id={SYSTEM_SCHEMA[0]}")
                db.execute("PRAGMA user_version=4")
                db.execute("INSERT INTO marker_recovery VALUES('fixture','hash','A',1)")
            with closing(Store(path, "system")) as upgraded:
                self.assertEqual(
                    upgraded.db.execute("PRAGMA user_version").fetchone()[0], len(SYSTEM_SCHEMA[1])
                )
                self.assertEqual(upgraded.db.execute("SELECT count(*) FROM process_minutes").fetchone()[0], 0)
                self.assertEqual(
                    upgraded.db.execute("SELECT slot FROM marker_recovery").fetchone()[
                        0
                    ],
                    "A",
                )
                self.assertEqual(
                    upgraded.db.execute(
                        "SELECT COUNT(*) FROM file_material"
                    ).fetchone()[0],
                    0,
                )
            with closing(
                pysqlite3.connect(path / "backups/before-v4/system.sqlite")
            ) as backup:
                self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 4)

    @unittest.skipUnless(os.name == "nt", "requires Windows junctions")
    async def test_junction_outside_and_directory_cycle(self):
        import subprocess

        outside = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (outside / "keep.txt").write_text("keep")
        for name, target in (("elsewhere", outside), ("loop", self.root)):
            subprocess.run(
                ["cmd", "/d", "/c", "mklink", "/J", str(self.root / name), str(target)],
                check=True,
                capture_output=True,
            )
            self.addCleanup(os.rmdir, self.root / name)
        with self.assertRaises(ValueError):
            self.plan(Change(method="delete", path="elsewhere/keep.txt"))
        identifier = await self.completed_scan()
        result = self.files.find(identifier, "", 0, False, 0, 20)
        self.assertFalse(result["items"])
        self.assertEqual(result["coverage"]["reparse_excluded"], 2)
        self.assertTrue((outside / "keep.txt").exists())

    @unittest.skipUnless(os.name == "nt", "requires the Windows Shell Recycle Bin")
    def test_native_large_bin_manifest_preserves_later_entry(self):
        from win32com.shell import shell, shellcon
        from marvin.system import recycling

        def recycle_fixture(names):
            paths = [self.root / name for name in names]
            for p in paths:
                p.write_bytes(b"temp")
            flags = (
                shellcon.FOF_ALLOWUNDO
                | shellcon.FOF_NOCONFIRMATION
                | shellcon.FOF_NOERRORUI
                | shellcon.FOF_SILENT
            )
            result, aborted = shell.SHFileOperation(
                (
                    0,
                    shellcon.FO_DELETE,
                    "\0".join(str(p) for p in paths),
                    None,
                    flags,
                    None,
                    None,
                )
            )
            self.assertEqual((result, aborted), (0, False))

        names = [f"bin-{i:02}.tmp" for i in range(35)]
        recycle_fixture(names)
        op = self.plan(key="bin-batch", empty=True)
        self.assertEqual(op.plan.steps[0].target_count, 35)
        self.assertEqual(self.files.operations.targets(op.plan, 33, 5)["total"], 35)
        recycle_fixture(["later.tmp"])
        done = self.run_plan(op)
        self.assertEqual(done.state, "succeeded")
        self.assertEqual(
            self.files.operations.targets(op.plan)["counts"], {"applied": 35}
        )
        with recycling.apartment():
            self.assertEqual(
                [original.name for original, _, _ in recycling.contents(self.root)],
                ["later.tmp"],
            )
        final = self.plan(key="dispose-fixture", empty=True, bin_paths=["later.tmp"])
        self.assertEqual(self.run_plan(final).state, "succeeded")

    @unittest.skipUnless(
        os.name == "nt", "requires Windows shell and sharing semantics"
    )
    def test_real_recycle_scoped_empty_and_locked_target(self):
        from marvin.system import recycling
        import traceback

        native_delete = recycling.delete_shell

        def checked_delete(*args):
            try:
                return native_delete(*args)
            except Exception:
                traceback.print_exc()
                raise

        self.enterContext(patch.object(recycling, "delete_shell", checked_delete))
        a = self.root / "r32-test.txt"
        a.write_text("fixture")
        with open_file(a, write=True):
            op = self.plan(Change(method="delete", path=a.name), key="lock")
            self.assertEqual(self.run_plan(op).steps, ["skipped"])
        op = self.plan(Change(method="recycle", path=a.name), key="recycle")
        self.assertEqual(self.run_plan(op).state, "succeeded")
        self.assertFalse(a.exists())
        empty = self.plan(key="empty", empty=True)
        self.assertEqual([s.path for s in empty.plan.steps], [a.name])
        self.assertEqual(self.run_plan(empty).state, "succeeded")
