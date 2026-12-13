"""Exercise inventory → approval → observed result through the real Core and gateway."""

import asyncio
from contextlib import closing
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from marvin.core.jobs import Jobs
from marvin.core.modules import EventBus, Registry
from marvin.core.operations import Operations
from marvin.core.storage import Store
from marvin.mcp.access import LocalAccess
from marvin.mcp.gateway import Gateway
from marvin.system import lifecycle_msi as msi_provider
from marvin.system import lifecycle_windows as native
from marvin.system.lifecycle_inventory import target


class LifecycleScenarios(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        stores = {name: Store(self.profile, name) for name in ("core", "system")}
        for store in stores.values():
            self.addCleanup(store.close)
        self.access = LocalAccess()
        self.access.configure(
            {"system_app_inventory", "system_app_control", "operations", "jobs"}
        )
        probe = SimpleNamespace(
            access=self.access, check=self.access.require, window=SimpleNamespace()
        )
        self.jobs = Jobs(stores, self.profile)
        self.ops = self.jobs.operations = Operations(
            stores["core"],
            stores["system"],
            lambda epoch: probe.check("operations", epoch),
        )
        registry = Registry(stores, EventBus(), self.access, self.jobs, probe)
        self.module = registry.modules["system"]
        await registry.change("system", True)
        self.addAsyncCleanup(self.module.stop)
        self.module.bind_operations(self.ops)
        self.gateway = Gateway("lifecycle-test", probe=probe)
        registry.register_tools(self.gateway)

    def simulate(self, method="terminate"):
        row = target(
            name="Studio",
            identity="41/444",
            source="Win32",
            pid=41,
            created_ticks="444",
            executable="C:/Studio/app.exe",
            actions=[method],
        )
        self.enterContext(patch.object(native, "inventory", return_value=([row], [])))
        self.enterContext(patch.object(native, "verify"))
        return row

    async def prepare(self, method="terminate"):
        page = await self.gateway.call_tool(
            "system_list_control_targets", {"kind": "processes"}
        )
        row = page[1]["data"]["items"][0]
        args = {
            "method": method,
            "target_id": row["target_id"],
            "idempotency_key": "one-click",
        }
        response = await self.gateway.call_tool("system_prepare_lifecycle", args)
        return self.ops.get(response[1]["data"]["plan"]["operation_id"]), args

    async def test_legacy_inventory_grant_and_revoked_inflight_snapshot(self):
        started, release = asyncio.Event(), asyncio.Event()
        # This scenario explicitly exercises foreground enumeration. An independent
        # background application inventory must not consume its controlled latch.
        self.module.monitor.configure("applications", False)

        async def collect(kind, roots):
            started.set()
            await release.wait()
            return [], []

        self.access.configure({"system_inventory"})
        with patch.object(native, "inventory", side_effect=collect) as inventory:
            denied = await self.gateway.call_tool(
                "system_list_control_targets", {"kind": "processes"}
            )
            self.assertTrue(denied.isError)
            inventory.assert_not_called()
            self.access.set_grant("system_app_inventory", True)
            service = self.module.lifecycle
            pending = await service.page("processes", panel=True)
            await asyncio.wait_for(started.wait(), 2)
            self.assertEqual(await service.page("processes", panel=True), pending)
            self.access.set_grant("system_app_inventory", False)
            release.set()
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                await service.page("processes", snapshot=pending["collecting"])
            self.access.set_grant("system_app_inventory", True)
            with self.assertRaisesRegex(ValueError, "stale_target"):
                await service.page("processes", snapshot=pending["collecting"])
            self.assertEqual([call.args[0] for call in inventory.await_args_list],["processes"])

    async def test_process_history_retains_busy_child_after_exit_with_panel_closed(self):
        import time
        monitor=self.module.monitor
        async def until(predicate):
            async with asyncio.timeout(30):
                while not predicate():
                    await asyncio.sleep(.2)
        await until(lambda: monitor.last_process)
        # On Windows sys.executable can be a venv launcher delegating to another PID.
        # Have the process that owns the committed pages identify itself and exit on stdin.
        child = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-c",
            "import os, sys, threading\n"
            "block = bytearray(b'x') * (32 * 1024**2)\n"
            "stop = threading.Event()\n"
            "threading.Thread(target=lambda: (sys.stdin.buffer.read(1), stop.set()), daemon=True).start()\n"
            "print(os.getpid(), flush=True)\n"
            "while not stop.is_set(): sum(range(5000))",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        )
        try:
            workload_pid = int(await asyncio.wait_for(child.stdout.readline(), 15))
            await until(lambda: any(pid == workload_pid and (row["cpu"] or 0) > 0
                                    for (pid,_), row in monitor.rows.items()))
            live = next(row for (pid,_),row in monitor.rows.items() if pid == workload_pid)
        finally:
            child.stdin.close()
            await asyncio.wait_for(child.wait(), 10)
        await until(lambda: not any(pid == workload_pid for pid,_ in monitor.rows))
        await self.module.stop()
        await self.module.start()
        report=await monitor.history(3600,live["name"])
        instance = [r for r in report["peaks"] if (r["pid"],r["born"]) == (workload_pid,live["born"])]
        self.assertTrue(instance)
        self.assertGreater(instance[0]["ram"],16*1024**2)
        self.assertTrue(any(r["pid"]==workload_pid and r["kind"]=="ended" for r in report["events"]))
        self.access.set_grant("system_app_inventory",False)
        with self.assertRaisesRegex(ValueError,"permission_denied"):
            await monitor.history(3600,live["name"])

    async def test_decline_repeat_and_launch_parameter_smuggling(self):
        row = self.simulate()
        op, args = await self.prepare()
        self.assertEqual(op.state, "awaiting_approval")
        self.assertIsNone(op.task_id)
        self.assertEqual(op.plan.risk, "unsaved_data_loss")
        self.ops.decide(op.plan.operation_id, op.digest, False)
        again = await self.gateway.call_tool("system_prepare_lifecycle", args)
        self.assertEqual(again[1]["data"]["state"], "cancelled")
        for extra in (
            {"arguments": ["/c", "whoami"]},
            {"uri": "file:///test"},
            {"executable": "cmd.exe"},
        ):
            reply = await self.gateway.call_tool(
                "system_prepare_lifecycle", {**args, **extra, "method": "launch"}
            )
            self.assertTrue(reply.isError)
            self.assertIn("invalid_argument", reply.content[0].text)
        with self.assertRaisesRegex(ValueError, "unsupported"):
            self.module.lifecycle.prepare("another", "close", row.target_id)
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.module.lifecycle.prepare("one-click", "close", row.target_id)
        with self.assertRaisesRegex(ValueError, "stale_target"):
            self.module.lifecycle.prepare("changed", "terminate", "0" * 64)

    async def test_revocation_after_confirmation_blocks_effect_and_remote_task(self):
        self.simulate()
        op, _ = await self.prepare()
        self.ops.decide(op.plan.operation_id, op.digest, True)
        task = self.ops.get(op.plan.operation_id).task_id
        self.access.set_grant("system_app_control", False)
        with patch.object(native, "apply") as action:
            self.ops.execute(task)
            action.assert_not_called()
        self.assertEqual(self.ops.get(op.plan.operation_id).error, "permission_denied")
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.ops.get(op.plan.operation_id, remote=True)
        self.assertEqual(self.jobs.remote_page(0, 10, True)["items"], [])

    async def test_open_document_requires_local_inspection_without_force_or_replay(
        self,
    ):
        self.simulate("close")
        op, _ = await self.prepare("close")
        self.ops.decide(op.plan.operation_id, op.digest, True)
        task = self.ops.get(op.plan.operation_id).task_id
        with patch.object(
            native, "apply", side_effect=ValueError("local_action_required")
        ) as action:
            self.ops.execute(task)
            self.ops.execute(task)
            action.assert_called_once()
            self.assertEqual(action.call_args.args[0].method, "close")
        result = self.ops.get(op.plan.operation_id)
        self.assertEqual(
            (result.state, result.error), ("needs_review", "local_action_required")
        )
        self.assertEqual(self.jobs.get(task)["state"], "interrupted")
        self.assertIn(
            "operation.needs_review",
            [r["event"] for r in self.ops.history(0, 100)["items"]],
        )
        with self.assertRaisesRegex(ValueError, "unsupported"):
            self.ops.rollback(
                op.plan.operation_id, "undo", self.access.require("operations")
            )

    async def test_uninstaller_checks_actual_state_partial_uac_and_timeout(self):
        row = target(
            name="Fixture",
            identity="{00000000-0000-0000-0000-000000000001}",
            source="Windows Installer · HKCU",
            actions=["uninstall"],
        )
        self.enterContext(patch.object(native, "inventory", return_value=([row], [])))
        self.enterContext(patch.object(native, "verify"))
        self.enterContext(
            patch.object(
                native,
                "apply",
                side_effect=lambda step, roots, auth: msi_provider.uninstall(
                    step, auth
                ),
            )
        )
        self.enterContext(patch.object(msi_provider, "registration", return_value=row))
        await self.module.lifecycle.page("applications")
        for code, registered, arp, state, reason in [
            (0, True, True, "needs_review", "needs_review"),
            (0, False, True, "partially_succeeded", None),
            (1223, True, True, "cancelled", "cancelled"),
            (1625, True, True, "needs_review", "local_action_required"),
            (3010, False, False, "needs_review", "restart_required"),
            (None, True, True, "needs_review", "verification_timeout"),
            (0, False, False, "succeeded", None),
        ]:
            with self.subTest(code=code, registered=registered, arp=arp):
                key = uuid4().hex
                service = self.module.lifecycle
                op = service.prepare(key, "uninstall", row.target_id)
                self.ops.decide(op.plan.operation_id, op.digest, True)
                with (
                    patch.object(msi_provider, "arp_present", side_effect=[True, arp]),
                    patch.object(
                        msi_provider,
                        "property_value",
                        return_value="5" if registered else None,
                    ),
                    patch.object(msi_provider, "start_uninstall") as start,
                ):
                    if code is None:
                        start.return_value.wait.side_effect = subprocess.TimeoutExpired(
                            "msiexec", 90
                        )
                    else:
                        start.return_value.wait.return_value = code
                    self.ops.execute(self.ops.get(op.plan.operation_id).task_id)
                    result = service.prepare(key, "uninstall", row.target_id)
                    self.assertEqual((result.state, result.error), (state, reason))
                    start.assert_called_once()

    @unittest.skipUnless(
        sys.platform == "win32"
        and (os.getenv("GITHUB_ACTIONS") or os.getenv("MARVIN_TEST_LIFECYCLE")),
        "Uses disposable Windows GUI processes on the acceptance host",
    )
    async def test_native_launch_reused_identity_close_and_terminate(self):
        import win32api
        import win32event
        import win32security

        create = native.create_process
        children = []

        def track_creation(*args):
            result = create(*args)
            with closing(win32security.OpenProcessToken(result[0], 8)) as token:
                sid, _ = win32security.GetTokenInformation(token, win32security.TokenIntegrityLevel)
                self.assertLessEqual(sid.GetSubAuthority(sid.GetSubAuthorityCount()-1), 0x2000)
            this = win32api.GetCurrentProcess()
            duplicate = win32api.DuplicateHandle(this, result[0], this, 0, False, 2)
            children.append((result[2], duplicate))
            return result

        def cleanup():
            for _, handle in children:
                with closing(handle):
                    if win32event.WaitForSingleObject(handle, 0) == 258:
                        win32api.TerminateProcess(handle, 1)

        self.addCleanup(cleanup)
        service = self.module.lifecycle
        # Some Windows Server images omit Character Map. Prefer it when installed.
        path = next(
            (
                p
                for p in native.launch_catalog()
                if p.name in native.INBOX and p.is_file()
            ),
            None,
        )
        self.assertIsNotNone(path, "Missing both inbox GUI utilities")
        with native.executable(path) as discovered:
            page = await service.page("applications", discovered.name)
        self.assertIn(discovered, page.items, page.limitations)
        app = discovered
        for method in ("close", "terminate"):
            launch = service.prepare("launch-" + method, "launch", app.target_id)
            self.ops.decide(launch.plan.operation_id, launch.digest, True)
            with patch.object(
                native, "create_process", side_effect=track_creation
            ):
                self.ops.execute(self.ops.get(launch.plan.operation_id).task_id)
            self.assertEqual(self.ops.get(launch.plan.operation_id).state, "succeeded")
            pid, handle = children[-1]
            async with asyncio.timeout(12):
                while True:
                    page = await service.page("processes", str(pid))
                    row = next(
                        (r for r in page.items if r.pid == pid and method in r.actions),
                        None,
                    )
                    if row:
                        break
                    await asyncio.sleep(0.2)
            stale = row.step(method).model_copy(
                update={"created_ticks": str(int(row.created_ticks) + 1)}
            )
            with self.assertRaisesRegex(ValueError, "stale_target"):
                native.apply(stale, set(), lambda: None)
            self.assertEqual(win32event.WaitForSingleObject(handle, 0), 258)
            op = service.prepare(method, method, row.target_id)
            self.ops.decide(op.plan.operation_id, op.digest, True)
            self.ops.execute(self.ops.get(op.plan.operation_id).task_id)
            self.assertEqual(self.ops.get(op.plan.operation_id).state, "succeeded")
            self.assertEqual(win32event.WaitForSingleObject(handle, 0), 0)

    @unittest.skipUnless(
        sys.platform == "win32"
        and (os.getenv("GITHUB_ACTIONS") or os.getenv("MARVIN_TEST_LIFECYCLE")),
        "Creates and removes a unique per-user MSI test product",
    )
    async def test_native_uninstall_disposable_user_product(self):
        import msilib as msi
        from msilib import schema, sequence
        import winreg

        product = "{" + str(uuid4()).upper() + "}"
        fixture = "Lifecycle Acceptance " + product[1:9]
        package = self.profile / "fixture.msi"
        db = msi.init_database(
            str(package), schema, fixture, product, "1.0", "Acceptance"
        )
        # This fixture writes only HKCU. Mark installation as limited privilege.
        summary = db.GetSummaryInformation(1)
        summary.SetProperty(msi.PID_WORDCOUNT, 10)
        summary.Persist()
        del summary
        regpath = "Software\\LifecycleAcceptance\\" + product
        msi.add_data(
            db,
            "Directory",
            [
                ("TARGETDIR", None, "SourceDir"),
                ("LocalAppDataFolder", "TARGETDIR", "."),
            ],
        )
        msi.add_data(db, "Feature", [("Main", None, fixture, None, 1, 1, None, 0)])
        msi.add_data(
            db,
            "Component",
            [("Fixture", msi.gen_uuid(), "LocalAppDataFolder", 4, None, "TestKey")],
        )
        msi.add_data(db, "FeatureComponents", [("Main", "Fixture")])
        msi.add_data(
            db, "Registry", [("TestKey", 1, regpath, "Installed", "1", "Fixture")]
        )
        msi.add_data(db, "InstallExecuteSequence", sequence.InstallExecuteSequence)
        db.Commit()
        del db
        exe = str(native.system_directory() / "msiexec.exe")
        self.addCleanup(
            subprocess.run, [exe, "/x", product, "/qn", "/norestart"], timeout=60
        )
        install = subprocess.run(
            [exe, "/i", str(package), "/qn", "/norestart"], timeout=60
        )
        if install.returncode == 1625 and os.getenv(
            "MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"
        ):
            # Windows Server can prohibit all unmanaged installs for standard users.
            # The regular Windows matrix exercises this same real product end to end.
            self.assertIsNone(msi_provider.registration(product))
            self.skipTest(
                "Windows Installer policy denied creation of the user fixture (1625)"
            )
        install.check_returncode()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, regpath) as key:
            self.assertEqual(winreg.QueryValueEx(key, "Installed")[0], "1")
        service = self.module.lifecycle
        page = await service.page("applications", fixture)
        registration = msi_provider.registration(product)
        self.assertIsNotNone(
            registration,
            (
                page,
                [
                    msi_provider.property_value(product, ctx, "State")
                    for ctx in (1, 2, 4)
                ],
            ),
        )
        self.assertIn(registration, page.items, page.limitations)
        row = registration
        self.assertEqual(row.identity, product)
        op = service.prepare("remove-fixture", "uninstall", row.target_id)
        self.ops.decide(op.plan.operation_id, op.digest, True)
        from marvin.core.ordinary import OrdinaryChild
        wait = OrdinaryChild.wait
        exits = []

        def observe(child, timeout=None):
            status = wait(child, timeout)
            if timeout == 90:
                exits.append(status)
            return status

        with patch.object(OrdinaryChild, "wait", observe):
            self.ops.execute(self.ops.get(op.plan.operation_id).task_id)
        result = self.ops.get(op.plan.operation_id)
        print("User MSI uninstall", exits, result.state, result.error, flush=True)
        if exits == [1625]:
            # Windows Server may forbid unmanaged MSI for the ordinary token.
            # Verify the real refusal, unchanged HKCU and no privileged retry.
            self.assertEqual((result.state, result.error), ("needs_review", "local_action_required"))
            self.assertEqual(msi_provider.registration(product), registration)
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, regpath) as key:
                self.assertEqual(winreg.QueryValueEx(key, "Installed")[0], "1")
            return
        self.assertEqual(result.state, "succeeded", result.error)
        with self.assertRaises(FileNotFoundError):
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, regpath) as key:
                winreg.QueryValueEx(key, "Installed")
        self.assertEqual((await service.page("applications", fixture)).items, [])
