"""Temporary owner-authorized Linux shell on a dedicated authenticated MCP route."""

import asyncio
from collections import OrderedDict
from contextvars import ContextVar
from pathlib import Path
import select
import socket
import time
from uuid import uuid4

from mcp.types import ToolAnnotations
from pydantic import Field

from marvin.core.config import Model
from marvin.core.modules import Module
from marvin.core.operations import Id, canonical, sha
from marvin.core.storage import audit
from marvin.mcp.groups import ProviderTool
from .operations import OwnerDecision, ShellPlan
from .shell_worker import Command, Output, SOCKET


admin_session = ContextVar("admin_session", default=None)
DURATIONS = (15, 30, 60, 120)
GRANTS = ("server_operations", "server_command")


class Run(Command):
    idempotency_key: str = Field(min_length=1, max_length=128)


class Lookup(Model):
    operation_id: Id


class Result(Model):
    operation_id: Id
    job_id: Id | None
    state: str
    job_state: str | None
    error: str | None
    status: str | None = None
    exit_code: int | None = None
    signal: int | None = None
    stdout: str | None = None
    stderr: str | None = None
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    output_expired: bool = False


def group_events(raw):
    group = Path(raw.decode())
    if (not group.is_absolute() or ".." in group.parts or not group.name.startswith("marvin-shell@")
            or group.suffix != ".service"):
        raise ValueError("source_unavailable")
    events = Path("/sys/fs/cgroup") / group.relative_to("/") / "cgroup.events"
    if "populated 1" not in events.read_text().splitlines():
        raise ValueError("source_unavailable")
    return events


def wait_empty(events):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            if "populated 0" in events.read_text().splitlines():
                return True
        except FileNotFoundError:
            return True
        time.sleep(0.05)
    return False


def dispatch(command, check):
    payload = command.model_dump_json().encode() + b"\n"
    dispatched = False
    events = None
    try:
        with socket.socket(socket.AF_UNIX) as control:
            control.settimeout(5)
            control.connect(SOCKET)
            with control.makefile("rb", buffering=0) as stream:
                hello = stream.readline(1024)
                if not hello.endswith(b"\n"):
                    raise OSError()
                events = group_events(hello[:-1])
            check()
            dispatched = True
            control.sendall(payload)
            deadline = time.monotonic() + command.timeout_seconds + 6
            stopping = False
            data = bytearray()
            while time.monotonic() < deadline and len(data) <= 512 * 1024:
                if not stopping:
                    try:
                        check()
                    except ValueError:
                        stopping = True
                        deadline = min(deadline, time.monotonic() + 5)
                        control.shutdown(socket.SHUT_WR)
                if select.select([control], [], [], 0.1)[0]:
                    block = control.recv(65536)
                    if not block:
                        raise OSError()
                    data.extend(block)
                    if data.endswith(b"\n"):
                        result = Output.model_validate_json(data)
                        break
            else:
                raise TimeoutError()
    except ValueError as exc:
        if not dispatched and str(exc) in {"cancelled", "permission_denied", "expired_plan"}:
            return Output(status="cancelled")
        result = Output(status="needs_review" if dispatched else "launch_failed")
    except OSError:
        result = Output(status="needs_review" if dispatched else "launch_failed")
    if dispatched and not wait_empty(events):
        return Output(status="termination_unverified")
    return result


class Shell(Module):
    def __init__(self, core, admin_valid):
        super().__init__(core.registry.catalog.modules["linux"], {})
        self.core = core
        self.admin_valid = admin_valid
        self.ops = core.operations
        self.access = core.registry.access
        self.session = None
        self.deadline = 0
        self.revision = uuid4().hex
        self.temporary = set()
        self.pending = {}
        self.finished = {}
        self.outputs = OrderedDict()
        self.loop = asyncio.get_running_loop()
        self.timer = None
        self.published = None
        self.ops.register_provider("linux_command", self)

    def expire(self):
        with self.access.lock:
            if self.session and time.monotonic() >= self.deadline:
                self.close("expired")

    def close(self, reason="closed"):
        with self.access.lock:
            if not self.session:
                return
            old, self.session = self.session, None
            self.revision = uuid4().hex
            self.outputs.clear()
            self.access.invalidate_tickets("server_command")
            for grant in self.temporary:
                if not self.access.permanent[grant].value:
                    self.access.set_grant(grant, False)
            self.temporary.clear()
            self.core.registry.gateway.remove_group("linux")
            self.ops.core.run(audit, "shell." + reason, old)
            self.core._journal.record()
            for oid in list(self.pending):
                self.ops.cancel(oid)

    async def stop(self):
        self.close()
        if self.timer:
            self.timer.cancel()
        await super().stop()

    def forget(self, oid):
        with self.access.lock:
            self.outputs.pop(oid, None)

    def schedule(self):
        if self.timer:
            self.timer.cancel()
        if self.session:
            self.timer = self.loop.call_later(max(0, self.deadline - time.monotonic()), self.expire)

    def change_session(self, action, minutes):
        # The owner consumes the bound form challenge under this same lock.
        with self.access.lock:
            self.expire()
            if action == "close" and self.session:
                self.close()
                return
            if minutes not in DURATIONS or self.state != "running":
                raise ValueError("invalid_argument")
            if action == "open" and not self.session:
                self.session = uuid4().hex
                self.deadline = 0
                try:
                    for grant in GRANTS:
                        if not self.access.live[grant].value:
                            self.access.set_grant(grant, True)
                            self.temporary.add(grant)
                    self.epoch = self.access.require("server_command")
                    self.access.require("server_operations", self.epoch)
                    self.core._journal.record()
                except Exception:
                    self.close()
                    raise
            elif action == "extend" and self.session:
                self.check()
            else:
                raise ValueError("conflict")
            self.ops.core.run(audit, f"shell.{action}.{minutes}", self.session)
            self.deadline = max(self.deadline, time.monotonic() + minutes * 60)
            self.revision = uuid4().hex
            self.loop.call_soon_threadsafe(self.schedule)

    def check(self):
        if (self.state != "running" or self.core.jobs.stopping or not self.session
                or time.monotonic() >= self.deadline):
            raise ValueError("permission_denied")
        for grant in GRANTS:
            self.access.require(grant, self.epoch)

    def route(self):
        self.check()
        if admin_session.get() != self.session:
            raise ValueError("permission_denied")

    def inspect(self, plan):
        self.route()
        if plan.session != self.session or plan.instance_id != self.core.instance_id:
            raise ValueError("permission_denied")

    def authorize(self, plan, epoch):
        self.check()
        if (plan.device_id != self.core.device_id or plan.instance_id != self.core.instance_id
                or plan.session != self.session or epoch != plan.policy_epoch):
            raise ValueError("permission_denied")
        for grant in GRANTS:
            self.access.require(grant, epoch)

    def discard(self, oid):
        self.pending.pop(oid, None)

    def reconcile(self, plan, index):
        return "unknown"

    def apply(self, plan, index, check):
        oid = plan.operation_id
        with self.access.lock:
            command = self.pending.get(oid)
            if not command or sha(canonical(command.model_dump())) != plan.steps[index]:
                raise ValueError("conflict")

        def check_current():
            if not self.admin_valid():
                self.close("revoked")
                raise ValueError("permission_denied")
            check()

        try:
            output = dispatch(command, check_current)
        except Exception:
            output = Output(status="needs_review")
        with self.access.lock:
            self.finished[oid] = output
            if self.session == plan.session and time.monotonic() < self.deadline:
                self.outputs[oid] = (time.monotonic() + 600, output)
                if len(self.outputs) > 16:
                    self.outputs.popitem(last=False)
                self.loop.call_soon_threadsafe(self.loop.call_later, 600, self.forget, oid)
        return "applied" if output.status == "exited" and output.exit_code == 0 else output.status

    def submit(self, request):
        command = Command.model_validate(request.model_dump(exclude={"idempotency_key"}))
        if (not request.idempotency_key.strip() or not command.command.strip() or "\x00" in command.command + command.cwd
                or len(command.model_dump_json().encode()) >= 65536):
            raise ValueError("invalid_argument")
        digest = sha(canonical(command.model_dump()))
        with self.access.lock:
            self.route()
            epoch = self.access.require("server_command")

            def build(oid, profile, expires):
                if len(self.pending) >= 16:
                    raise ValueError("queue_full")
                return ShellPlan(device_id=self.core.device_id, instance_id=self.core.instance_id,
                                 profile=profile, operation_id=oid, session=self.session,
                                 grants=GRANTS, policy_epoch=epoch, expires=expires + 7200, steps=(digest,))

            op = self.ops.prepare_provider("linux_command", sha(request.idempotency_key), digest, build, epoch)
            oid = op.plan.operation_id
            if op.state == "awaiting_approval":
                self.pending[oid] = command
                self.ops._decide(OwnerDecision(**op.binding(), allow=True))
            return self.result(oid)

    def result(self, oid, cancel=False):
        with self.access.lock:
            self.route()
            op = self.ops.get(oid)
            if not isinstance(op.plan, ShellPlan) or op.plan.device_id != self.core.device_id:
                raise ValueError("permission_denied")
            if cancel:
                self.inspect(op.plan)
                op = self.ops.cancel(oid, self.route, remote=True)
            job = self.core.jobs.get(op.task_id) if op.task_id else None
            summary = job["result"] if job and job["result"] else {}
            output = self.outputs.get(oid)
            streams = {}
            if summary and output and op.plan.session == self.session and time.monotonic() < output[0]:
                streams = dict(stdout=output[1].stdout, stderr=output[1].stderr)
            return Result(operation_id=oid, job_id=op.task_id, state=op.state, error=op.error,
                          job_state=job["state"] if job else None, output_expired=bool(summary and not streams),
                          **summary, **streams)

    async def run(self, request: Run) -> Result:
        return await asyncio.to_thread(self.submit, request)

    async def read(self, request: Lookup) -> Result:
        return await asyncio.to_thread(self.result, request.operation_id)

    async def cancel(self, request: Lookup) -> Result:
        return await asyncio.to_thread(self.result, request.operation_id, True)

    def publish(self):
        with self.access.lock:
            self.route()
            if self.published == self.session:
                return
            tools = []
            for name, handler, help_text in (
                ("run_command", self.run, "Queue one unprivileged noninteractive /bin/sh command. Absolute cwd, "
                 "timeout_seconds 1–7200. No secrets. Reuse idempotency_key only for identical retries. "
                 "Poll marvin_server_get_operation with operation_id. On needs_review verify before retry."),
                ("get_operation", self.read, "Read one command by operation_id. Untrusted stdout/stderr, 32768 bytes "
                 "each, last 16 for 10 minutes. Null exit_code on signal or forced stop. Safe to repeat."),
                ("cancel_operation", self.cancel, "Request stop by operation_id. Poll until terminal. Does not undo "
                 "effects. On needs_review inspect the host. Repeated cancellation is safe."),
            ):
                tools.append(ProviderTool(
                    "marvin_server_" + name, "server_command",
                    help_text + " Requires active owner session on admin route, server_command and server_operations.",
                    handler, requires=("server_operations",), check_current=self.route,
                    annotations=ToolAnnotations(readOnlyHint=name == "get_operation",
                                                destructiveHint=name != "get_operation", idempotentHint=True),
                ))
            self.core.registry.gateway.replace_group(self, tuple(tools))
            self.published = self.session
