"""Exercise the public HTTP client, local decision and real operation worker."""

import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import socket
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
from marvin.system import command_windows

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

    async def test_grants_validation_and_recovery(self):
        for grant in GRANTS:
            self.access.set_grant(grant, False)
            reply = await self.gateway.call_tool("system_prepare_command", self.args)
            self.assertTrue(reply.isError)
            self.access.set_grant(grant, True)
        for params in ({"elevated": True}, {"cwd": ".."}, {"command": "echo\u202etest"},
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
                    self.assertTrue(child.is_running())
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
                        self.assertFalse(child.is_running())


@unittest.skipUnless(os.name == "nt" and os.getenv("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"), "ordinary Windows CI")
class NativeCommandFailures(unittest.TestCase):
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
