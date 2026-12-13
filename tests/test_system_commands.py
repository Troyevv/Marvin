"""Exercise the public HTTP client, local decision and real operation worker."""

import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import uvicorn

from marvin.core.command_plan import CommandOutput, CommandStep
from marvin.core.jobs import Jobs
from marvin.core.modules import EventBus, Registry
from marvin.core.operations import Operations
from marvin.core.storage import Store
from marvin.mcp.access import LocalAccess
from marvin.mcp.probe import create_server
from marvin.system import command_uac, command_windows

GRANTS = {"system_command", "operations", "jobs"}


class CommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = root / "Команды Windows"
        self.folder.mkdir()
        self.args = dict(shell="cmd", command="echo hello", cwd=str(self.folder) if os.name == "nt" else "C:\\Test",
                         timeout=10, idempotency_key="confirmed-command")
        stores = {name: Store(root, name) for name in ("core", "system")}
        for store in stores.values():
            self.addCleanup(store.close)
        self.access = LocalAccess()
        self.access.configure(GRANTS)
        probe = SimpleNamespace(access=self.access, check=self.access.require, window=SimpleNamespace())
        self.jobs = Jobs(stores, root)
        self.ops = self.jobs.operations = Operations(stores["core"], stores["system"],
                                                    lambda epoch: probe.check("operations", epoch))
        registry = Registry(stores, EventBus(), self.access, self.jobs, probe)
        self.system = registry.modules["system"]
        await registry.change("system", True)
        self.addAsyncCleanup(self.system.stop)
        self.system.bind_operations(self.ops)
        self.listener = self.enterContext(socket.socket())
        self.listener.bind(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.gateway = create_server(probe, self.port, self.jobs, self.ops, registry)
        self.enterContext(patch("marvin.system.commands.WINDOWS", True))

    @asynccontextmanager
    async def client(self):
        server = uvicorn.Server(uvicorn.Config(self.gateway.streamable_http_app(), log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[self.listener]))
        await self.jobs.start()
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    await asyncio.sleep(0.01)
            async with streamable_http_client(f"http://127.0.0.1:{self.port}/mcp") as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 5)
            await self.jobs.stop()

    async def prepare(self, **overrides):
        reply = await self.gateway.call_tool("system_prepare_command", self.args | overrides)
        return self.ops.get(reply[1]["data"]["operation_id"])

    async def test_command_approval_over_http(self):
        with patch.object(command_windows, "run", return_value=CommandOutput(
            status="exited", exit_code=7, stdout="out", stderr="err",
        )) as run:
            async with self.client() as client:
                names = {t.name for t in (await client.list_tools()).tools}
                self.assertIn("system_prepare_command", names)
                self.assertNotIn("operations_approve", names)
                for allowed in (False, True):
                    args = self.args | {"idempotency_key": f"approval-{allowed}"}
                    reply = await client.call_tool("system_prepare_command", args)
                    self.assertFalse(reply.isError, reply)
                    data = reply.structuredContent["data"]
                    self.assertEqual(data["state"], "awaiting_approval")
                    self.assertIsNone(data["task_id"])
                    op = self.ops.pending(local_details=True)
                    self.assertEqual(op["plan"]["steps"][0]["command"], args["command"])
                    run.assert_not_called()
                    oid = data["operation_id"]
                    with self.assertRaisesRegex(ValueError, "conflict"):
                        self.ops.decide(oid, "0"*64, True)
                    self.ops.decide(oid, op["digest"], allowed)
                    self.jobs.wake.set()
                    async with asyncio.timeout(10):
                        while True:
                            reply = await client.call_tool("system_get_command_result", {"operation_id": oid})
                            self.assertFalse(reply.isError, reply)
                            result = reply.structuredContent["data"]
                            if result["state"] not in ("approved", "running"):
                                break
                            await asyncio.sleep(.02)
                    if not allowed:
                        self.assertEqual(result["state"], "cancelled")
                        run.assert_not_called()
                        continue
                    self.assertEqual(result["state"], "failed")
                    output = result["output"]
                    self.assertEqual((output["stdout"], output["stderr"], output["exit_code"]), ("out","err",7))
                    job = await client.call_tool("marvin_get_task", {"task_id": result["task_id"]})
                    self.assertEqual(job.structuredContent["data"]["result"]["exit_code"], 7)
                    self.assertNotIn("stdout", job.structuredContent["data"]["result"])
                    repeat = await client.call_tool("system_prepare_command", args)
                    self.assertEqual(repeat.structuredContent["data"]["operation_id"], oid)
                    run.assert_called_once()
                    self.assertEqual(self.ops.local_details(oid)["command_result"]["exit_code"], 7)
                    self.assertEqual(self.ops.page(0, 10, True)["items"], [])
                    self.assertEqual(self.jobs.remote_page(0, 10, True)["items"], [])
                    self.access.set_grant("system_command", False)
                    denied = await client.call_tool("system_get_command_result", {"operation_id": oid})
                    self.assertTrue(denied.isError)

    async def test_administrative_plan_over_http(self):
        admin = "system_command_admin"
        self.access.set_grant(admin, True)
        async with self.client() as client:
            for status, state in (("denied", "cancelled"), ("uac_cancelled", "cancelled"),
                                  ("exited", "succeeded"), ("needs_review", "needs_review")):
                args = dict(self.args, elevated=True, idempotency_key="admin-" + status)
                with patch.object(command_uac, "_admin", return_value=False), patch.object(
                    command_uac, "_exchange",
                    return_value=CommandOutput(status=status if status != "denied" else "exited",
                                               exit_code=0 if status == "exited" else None,
                                               stdout="Пример", stderr="err"),
                ) as launch:
                    reply = await client.call_tool("system_prepare_command", args)
                    self.assertFalse(reply.isError, reply)
                    oid = reply.structuredContent["data"]["operation_id"]
                    op = self.ops.get(oid)
                    self.assertTrue(op.plan.elevation)
                    self.assertEqual(op.plan.risk, "admin_command")
                    self.assertEqual(op.plan.steps[0].command, args["command"])
                    conflict = await client.call_tool("system_prepare_command", dict(args, elevated=False))
                    self.assertTrue(conflict.isError)
                    launch.assert_not_called()
                    self.ops.decide(oid, op.digest, status != "denied")
                    self.jobs.wake.set()
                    async with asyncio.timeout(5):
                        while self.ops.get(oid).state in ("approved", "running"):
                            await asyncio.sleep(.02)
                    result = await client.call_tool("system_get_command_result", {"operation_id": oid})
                    data = result.structuredContent["data"]
                    self.assertEqual(data["state"], state)
                    if status == "denied":
                        launch.assert_not_called()
                        continue
                    self.assertEqual(data["summary"]["status"], status)
                    if status == "exited":
                        self.assertEqual(data["output"]["stdout"], "Пример")
                        self.assertEqual(data["output"]["stderr"], "err")
                        self.assertEqual(data["output"]["exit_code"], 0)
                    repeated = await client.call_tool("system_prepare_command", args)
                    self.assertEqual(repeated.structuredContent["data"]["operation_id"], oid)
                    launch.assert_called_once()
                    self.assertEqual(launch.call_args.args[2], "admin")
                    self.access.set_grant(admin, False)
                    hidden = await client.call_tool("system_get_command_result", {"operation_id": oid})
                    self.assertTrue(hidden.isError)
                    self.access.set_grant(admin, True)

    async def test_admin_revoked_and_ordinary_routing(self):
        self.access.set_grant("system_command_admin", True)
        op = await self.prepare(elevated=True)
        self.ops.decide(op.plan.operation_id, op.digest, True)
        self.access.set_grant("system_command_admin", False)
        self.access.set_grant("system_command_admin", True)
        with patch.object(command_uac, "_exchange") as launch:
            self.ops.execute(self.ops.get(op.plan.operation_id).task_id)
            launch.assert_not_called()
        self.assertEqual(self.ops.get(op.plan.operation_id).error, "permission_denied")
        ordinary = await self.prepare(idempotency_key="limited")
        with patch.object(command_uac, "_admin", return_value=True), patch.object(
                command_uac, "_exchange") as launch, patch.object(command_windows, "run") as direct:
            for plan in (ordinary.plan, op.plan):
                with self.assertRaises(PermissionError):
                    command_uac.dispatch(plan, lambda: None)
            launch.assert_not_called()
            direct.assert_not_called()

    async def test_grants_validation_and_recovery(self):
        for grant in GRANTS:
            self.access.set_grant(grant, False)
            reply = await self.gateway.call_tool("system_prepare_command", self.args)
            self.assertTrue(reply.isError)
            self.access.set_grant(grant, True)
        for params in ({"elevated": True}, {"elevated": "true"}, {"cwd": ".."}, {"command": "echo\u202etest"},
                       {"timeout": 121}, {"command": "\x00"}, {"shell":"bash"}):
            reply = await self.gateway.call_tool("system_prepare_command", self.args | params)
            self.assertTrue(reply.isError)
        op = await self.prepare()
        for change in ({"timeout": 1}, {"shell": "powershell"}, {"command": "echo changed"}):
            reply = await self.gateway.call_tool("system_prepare_command", self.args | change)
            self.assertTrue(reply.isError)
        self.ops.decide(op.plan.operation_id, op.digest, True)
        task = self.ops.get(op.plan.operation_id).task_id
        self.ops.core.run(lambda db: db.execute("UPDATE operation_steps SET state='intent'"))
        with patch.object(command_windows, "run") as run:
            self.jobs.recover_queue()
            self.ops.execute(task)
            self.assertEqual((await self.prepare()).state, "needs_review")
            run.assert_not_called()

    async def test_guard_rejects_changed_approval_and_revocation(self):
        for key in ("changed", "revoked"):
            op = await self.prepare(idempotency_key=key)
            oid = op.plan.operation_id
            self.ops.decide(oid, op.digest, True)

            def interrupted(step, check):
                check()
                if key == "changed":
                    self.ops.core.run(lambda db: db.execute(
                        "UPDATE operations SET manifest=manifest || ' ' WHERE id=?", (oid,)))
                else:
                    self.access.set_grant("system_command", False)
                    self.access.set_grant("system_command", True)
                check()
                self.fail("stale admission accepted")

            with patch.object(command_windows, "run", side_effect=interrupted) as run:
                self.ops.execute(self.ops.get(oid).task_id)
                run.assert_called_once()
            error = self.ops.core.run(lambda db: db.execute(
                "SELECT error FROM operations WHERE id=?", (oid,)).fetchone()[0])
            self.assertEqual(error, "conflict" if key == "changed" else "permission_denied")

    async def test_expiry_retains_only_summary_and_audit(self):
        op = await self.prepare()
        oid = op.plan.operation_id
        self.ops.decide(oid, op.digest, True)
        with patch.object(command_windows, "run", return_value=CommandOutput(
                status="exited", exit_code=0, stdout="transient-output")):
            self.ops.execute(self.ops.get(oid).task_id)
        provider = self.system.commands
        self.assertEqual(provider.read(oid).output.stdout, "transient-output")
        with patch("marvin.system.commands.time.monotonic", return_value=float("inf")):
            expired = provider.read(oid)
        self.assertTrue(expired.output_expired)
        self.assertIsNone(expired.output)
        self.assertEqual((expired.state, expired.summary.exit_code), ("succeeded", 0))
        events = [e["event"] for e in self.ops.history(0, 100)["items"] if e["object_id"] == oid]
        self.assertEqual(events, ["operation.prepared", "operation.approved", "operation.running",
                                  "step.0.intent", "command.exited", "operation.succeeded"])

    async def test_native_exception_does_not_strand_worker_or_replay(self):
        op = await self.prepare()
        oid = op.plan.operation_id
        self.ops.decide(oid, op.digest, True)
        task = self.ops.get(oid).task_id
        with patch.object(command_windows, "run", side_effect=TypeError("native failure")) as run:
            self.ops.execute(task)
            self.assertEqual((await self.prepare()).state, "needs_review")
            self.ops.execute(task)
            run.assert_called_once()
        self.assertEqual(self.jobs.get(task)["state"], "interrupted")

    async def test_revoked_before_start(self):
        op = await self.prepare()
        self.ops.decide(op.plan.operation_id, op.digest, True)
        self.access.set_grant("jobs", False)
        self.access.set_grant("jobs", True)
        with patch.object(command_windows, "run") as run:
            self.ops.execute(self.ops.get(op.plan.operation_id).task_id)
            run.assert_not_called()
        self.assertEqual(self.ops.get(op.plan.operation_id).error, "permission_denied")

    @unittest.skipUnless(os.name == "nt" and os.getenv("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"), "ordinary Windows CI")
    async def test_native_shells_and_stop(self):
        import psutil
        import win32api
        import win32con
        import win32event
        import win32process

        child_pid = self.folder / "child.pid"
        child_command = ('powershell.exe -NoProfile -NonInteractive -Command '
                         '"[IO.File]::WriteAllText((Join-Path $pwd child.pid),[string]$PID); Start-Sleep 30"')
        async with self.client() as client:
            for key, shell, command, timeout in (
                ("cmd", "cmd", "echo hello & echo problem 1>&2 & exit /b 7", 10),
                ("ps", "powershell", "[Console]::Write('Привет'); [Console]::Error.Write('err'); exit 5", 20),
                ("limit", "powershell", "[Console]::Write('o'*100000); [Console]::Error.Write('e'*100000)", 20),
                ("timeout", "cmd", "ping.exe -n 20 127.0.0.1", 1),
                ("cancel", "cmd", child_command, 20),
            ):
                args = dict(self.args, shell=shell, command=command, timeout=timeout, idempotency_key=key)
                reply = await client.call_tool("system_prepare_command", args)
                self.assertFalse(reply.isError, reply)
                oid = reply.structuredContent["data"]["operation_id"]
                self.ops.decide(oid, self.ops.get(oid).digest, True)
                self.jobs.wake.set()
                if key == "cancel":
                    async with asyncio.timeout(15):
                        while not child_pid.exists() or not child_pid.stat().st_size:
                            if self.ops.get(oid).state not in ("approved", "running"):
                                self.fail(self.system.commands.read(oid))
                            await asyncio.sleep(.05)
                    child = psutil.Process(int(child_pid.read_text(encoding="utf-8-sig")))
                    # Pin this specific PowerShell across cancellation, independent
                    # of subsequent PID reuse or the state of the parent shell.
                    child_handle = win32api.OpenProcess(
                        win32con.SYNCHRONIZE | win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, child.pid
                    )
                    self.addCleanup(child_handle.Close)
                    self.assertTrue(child.is_running())
                    self.assertEqual(win32event.WaitForSingleObject(child_handle, 0), win32event.WAIT_TIMEOUT)
                    cancel = await client.call_tool("operations_cancel", {"operation_id": oid})
                    self.assertFalse(cancel.isError, cancel)
                async with asyncio.timeout(30):
                    while self.ops.get(oid).state in ("approved", "running"):
                        if self.jobs.worker.done():
                            self.jobs.worker.result()
                            self.fail("worker stopped before completing " + key)
                        await asyncio.sleep(.05)
                reply = await client.call_tool("system_get_command_result", {"operation_id": oid})
                data = reply.structuredContent["data"]
                output = data["output"]
                self.assertIsNotNone(output, data)
                if key == "limit":
                    for stream in ("stdout", "stderr"):
                        self.assertTrue(output[stream + "_truncated"])
                        self.assertEqual(len(output[stream]), command_windows.LIMIT)
                elif key in ("cmd", "ps"):
                    self.assertEqual(output["exit_code"], 7 if key == "cmd" else 5)
                    self.assertIn("hello" if key == "cmd" else "Привет", output["stdout"])
                    self.assertIn("problem" if key == "cmd" else "err", output["stderr"])
                else:
                    self.assertEqual(output["status"], "timeout" if key == "timeout" else "cancelled")
                    self.assertIsNone(output["exit_code"])
                    if key == "cancel":
                        self.assertEqual(win32event.WaitForSingleObject(child_handle, 0), win32event.WAIT_OBJECT_0)
                        self.assertEqual(win32process.GetExitCodeProcess(child_handle), 1)
                        self.assertFalse(child.is_running())


@unittest.skipUnless(os.name == "nt" and os.getenv("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"), "ordinary Windows CI")
class NativeCommandFailures(unittest.TestCase):
    @unittest.skipUnless(sys.prefix == sys.base_prefix, "packaged interpreter")
    def test_ordinary_worker_on_disposable_account(self):
        from marvin.core.command_plan import CommandPlan

        step = CommandStep(shell="cmd", command="echo limited", cwd=tempfile.gettempdir(), timeout=10)
        plan = CommandPlan(operation_id="d"*32, profile="f"*64, steps=(step,), expires=int(time.time())+60)
        result = command_uac.dispatch(plan, lambda: None)
        self.assertEqual(result.status, "exited", result)
        self.assertEqual(result.stdout.strip(), "limited")

    def test_unconfirmed_process_exit_never_reports_cancellation(self):
        import win32event
        import win32job

        step = CommandStep(shell="cmd", command="ping.exe -n 30 127.0.0.1", cwd=tempfile.gettempdir(), timeout=10)
        wait = win32event.WaitForSingleObject
        terminate = win32job.TerminateJobObject
        for failure in ("unsignalled", "late_child", "snapshot"):
            with self.subTest(failure=failure):
                query = win32job.QueryInformationJobObject

                def snapshot(job, kind):
                    if failure == "snapshot" and kind == win32job.JobObjectBasicProcessIdList:
                        raise OSError("cannot inspect job")
                    info = query(job, kind)
                    if failure == "late_child" and kind == win32job.JobObjectBasicAccountingInformation and stop.called:
                        info["TotalProcesses"] += 1
                    return info

                def observe(handle, timeout):
                    if failure == "unsignalled" and stop.called:
                        return win32event.WAIT_TIMEOUT
                    return wait(handle, timeout)

                with patch.object(win32job, "TerminateJobObject", wraps=terminate) as stop, \
                     patch.object(win32job, "QueryInformationJobObject", snapshot), \
                     patch.object(win32event, "WaitForSingleObject", observe):
                    # Cancel at the first monitor check, after ResumeThread.
                    checks = iter((None, None, ValueError("cancelled")))
                    result = command_windows.run(step, unittest.mock.Mock(side_effect=checks))
                    stop.assert_called_once()
                self.assertEqual(result.status, "termination_unverified", result)
                self.assertIsNone(result.exit_code)

    def test_resume_boundary_and_tree_cleanup(self):
        import gc
        import psutil

        owner = psutil.Process()
        step = CommandStep(shell="cmd", cwd=tempfile.gettempdir(), command="exit /b 0", timeout=10)
        self.assertEqual(command_windows.run(step, lambda: None).exit_code, 0)
        step = step.model_copy(update={"command": "ping.exe -n 30 127.0.0.1"})
        for phase in ("before", "after", "monitor"):
            with self.subTest(phase=phase):
                # Compare at equal lifetimes: psutil observers, injected exception
                # tracebacks and mocks must not contribute to the final count.
                gc.collect()
                initial = owner.num_handles()
                handles = self.exercise_failure(step, phase)
                gc.collect()
                final = owner.num_handles()
                self.assertEqual(len(set(handles)), 8)
                for handle in handles:
                    with self.assertRaises(OSError, msg=f"still open: {handle}") as failure:
                        os.get_handle_inheritable(handle)
                    self.assertEqual(failure.exception.winerror, 6)  # ERROR_INVALID_HANDLE
                self.assertLessEqual(final, initial)

    def exercise_failure(self, step, phase):
        import _winapi
        import psutil
        import pywintypes
        import win32job
        import win32process

        processes, handles = [], []
        thread = None
        error = pywintypes.error(5, phase, "injected")
        create, close, suspend = _winapi.CreateProcess, _winapi.CloseHandle, command_windows._suspended

        def capture(*args):
            result = create(*args)
            handles.extend(args[-1].lpAttributeList["handle_list"])
            processes.append(psutil.Process(result[2]))
            return result

        def suspended(*args):
            nonlocal thread
            result = suspend(*args)
            job, process, thread, pipes, _ = result
            handles.extend((job, process, thread, *pipes))
            return result

        def close_thread(handle):
            close(handle)
            if handle == thread:
                raise error

        def fail_monitor(*args):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                children = processes[0].children(recursive=True)
                # The console host can appear first or alongside ping.
                if any(child.name().lower() == "ping.exe" for child in children):
                    processes.extend(children)
                    break
                time.sleep(.02)
            raise error

        with patch.object(_winapi, "CreateProcess", capture), patch.object(command_windows, "_suspended", suspended):
            if phase == "before":
                with patch.object(win32process, "ResumeThread", side_effect=error):
                    with self.assertRaisesRegex(OSError, "launch_failed"):
                        command_windows.run(step, lambda: None)
            else:
                if phase == "after":
                    inject = patch.object(_winapi, "CloseHandle", close_thread)
                else:
                    inject = patch.object(command_windows, "_drain", fail_monitor)
                with inject, patch.object(win32job, "TerminateJobObject", wraps=win32job.TerminateJobObject) as stop:
                    result = command_windows.run(step, lambda: None)
                self.assertEqual(result.status, "needs_review")
                self.assertIsNone(result.exit_code)
                stop.assert_called_once()
        self.assertFalse(psutil.wait_procs(processes, timeout=3)[1])
        if phase == "monitor":
            self.assertGreater(len(processes), 1, "ping.exe never started")
        return handles


class CommandChannelTests(unittest.TestCase):
    def setUp(self):
        from marvin.core.command_plan import CommandPlan
        from marvin.core.operations import canonical, sha

        self.plan = CommandPlan(operation_id="a"*32, profile="b"*64, expires=int(time.time())+60,
                                elevation=True, risk="admin_command",
                                steps=(CommandStep(shell="cmd", command="echo approved", cwd="C:\\", timeout=2),))
        text = canonical(self.plan.model_dump(mode="json"))
        self.digest, self.wire = sha(text), text.encode()

    def test_exact_plan_and_revocation_across_pipe(self):
        from concurrent.futures import ThreadPoolExecutor
        from multiprocessing import Pipe

        for revoke in (False, True):
            checks = []
            def authorize():
                checks.append(True)
                if revoke and len(checks) > 1:
                    raise ValueError("permission_denied")

            parent, child = Pipe()
            with parent, child, ThreadPoolExecutor(1) as pool, patch.object(
                    command_windows, "run", return_value=CommandOutput(status="exited", exit_code=0)) as run:
                worker = pool.submit(command_uac._worker, child, "admin", self.digest)
                result = command_uac._serve(parent, self.wire, authorize, self.plan.expires)
                worker.result(timeout=5)
                if revoke:
                    self.assertEqual(result.status, "permission_denied")
                    run.assert_not_called()
                else:
                    self.assertEqual(result.status, "exited")
                    self.assertEqual(run.call_args.args[0], self.plan.steps[0])
                    self.assertTrue(run.call_args.kwargs["elevated"])

    def test_consent_after_expiry_cannot_deliver_plan(self):
        def pending(plan, check, mode):
            self.assertEqual(mode, "admin")
            check()
            with patch.object(command_uac.time, "time", return_value=plan.expires):
                check()
            self.fail("expired consent accepted")

        with patch.object(command_uac, "_admin", return_value=False), patch.object(
                command_uac, "_exchange", pending), self.assertRaisesRegex(ValueError, "expired_plan"):
            command_uac.dispatch(self.plan, lambda: None)

    def test_substitution_and_lost_result(self):
        from unittest.mock import Mock
        pipe = Mock()
        pipe.recv_bytes.return_value = self.wire.replace(b"approved", b"changed")
        with patch.object(command_windows, "run") as run, self.assertRaises(PermissionError):
            command_uac._worker(pipe, "admin", self.digest)
        run.assert_not_called()
        pipe.recv_bytes.side_effect = [b"R", EOFError()]
        result = command_uac._serve(pipe, self.wire, lambda: None, self.plan.expires)
        self.assertEqual(result.status, "needs_review")
        self.assertIsNone(result.exit_code)
