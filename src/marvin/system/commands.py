"""Locally approved host commands. Operation IDs are private to each request."""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass, replace
import math
import os
import re
import secrets
from threading import Lock
import time
import unicodedata

from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool

from marvin.core.command_plan import (
    Command, CommandOutput, CommandPlan, CommandStep, CommandSummary, Directory, Shell, Timeout,
    session_minutes,
)
from marvin.core.config import Model
from marvin.core.file_plan import Identifier
from marvin.core.operations import canonical, sha
from marvin.core.storage import audit
from marvin.mcp.probe import Key, READ, Result, result

from . import command_uac


WINDOWS = os.name == "nt"


@dataclass(frozen=True)
class CommandSession:
    root: str
    code: str
    epoch: int
    expires: float
    deadline: float
    generation: str
    revision: int = 0

    def remaining(self):
        return min(self.deadline - time.monotonic(), self.expires - time.time())


class CommandResult(Model):
    operation_id: Identifier
    state: str
    error: str | None
    task_id: Identifier | None
    summary: CommandSummary | None = None
    output: CommandOutput | None = None
    output_expired: bool = False
    verification_code: str | None = None
    session_expires: int | None = None


class Commands:
    def __init__(self, module):
        self.module = module
        self.lock = Lock()
        self.outputs = OrderedDict()
        # A session only exists in this runtime. Core's writer lock orders
        # activation, admission and revocation with the corresponding operations.
        self.session = None
        self.server_link = None
        self.admin_sources = OrderedDict()

    def _current(self, generation):
        if generation and generation.startswith("server:"):
            link = self.server_link
            return bool(link and generation == link[0] and link[1]())
        tunnel = getattr(self.module.probe.window, "tunnel", None)
        return bool(tunnel and tunnel.command_current(generation))

    def new_session(self, plan, epoch, minutes):
        seconds = session_minutes(minutes) * 60
        if self.session:
            raise ValueError("busy")
        if not plan.tunnel_generation or not self._current(plan.tunnel_generation):
            raise ValueError("permission_denied")
        self.check(epoch)
        return CommandSession(plan.operation_id, plan.verification_code, epoch,
                              time.time() + seconds, time.monotonic() + seconds,
                              plan.tunnel_generation)

    def _require_session(self, root):
        active = self.session
        if not active or active.root != root:
            raise ValueError("cancelled")
        self.check(active.epoch)
        if not self._current(active.generation):
            raise ValueError("cancelled")
        # A screenshot can be revoked while checking policy or tunnel liveness.
        # Read the current deadline last, accepting a renewal of this root only.
        active = self.session
        if not active or active.root != root or active.remaining() <= 0:
            raise ValueError("cancelled")
        return active

    def screenshot_check(self, generation):
        """Pin this request to a live session. A replacement must never inherit a frame."""
        active = self.session
        if not active or not generation or generation.startswith("server:") or generation != active.generation:
            return None

        def verify():
            self._require_session(active.root)

        try:
            verify()
        except ValueError:
            return None  # The ordinary local decision is still available.
        return verify

    def extend_session(self, root, revision, minutes):
        """One local decision adds time to this exact live session, never to its jobs."""
        seconds = session_minutes(minutes) * 60
        core = self.module.jobs.core

        def extend(db):
            active = self._require_session(root)
            if revision != active.revision:
                raise ValueError("conflict")
            audit(db, "operation.session_extended", root)
            return replace(active, deadline=active.deadline + seconds,
                           expires=active.expires + seconds, revision=revision + 1)

        # As for opening, publish only after commit, under the same lock as
        # revocation, admission and the running worker's authorization checks.
        with core.lock:
            self.session = core.run(extend)

    def session_state(self, stop=None):
        """Called by the existing local panel event loop and the stop action."""
        def inspect(db):
            active = self.session
            if not active or (stop and stop != active.root):
                return {}
            reason = "revoked"
            if active.remaining() <= 0:
                reason = "expired"
            elif not stop and self._current(active.generation):
                try:
                    self.check(active.epoch)
                except ValueError:
                    pass
                else:
                    return dict(id=active.root, code=active.code, revision=active.revision,
                                via_server=active.generation.startswith("server:"),
                                seconds=math.ceil(active.remaining()))
            self.session = None
            self.module.jobs.operations.stop_command_session(db, active.root, reason)
            return {}

        if self.session is None:
            return {}
        return self.module.jobs.core.run(inspect)

    def stop_session(self):
        active = self.session
        if active:
            self.session_state(stop=active.root)

    def _expires(self, plan):
        active = self.session
        if (active and active.root == (plan.session_id or plan.operation_id)
                and active.remaining() > 0 and self._current(active.generation)):
            self.check(active.epoch)
            return int(active.expires)
        return None

    def check(self, epoch=None, *, elevated=False):
        if self.module.jobs.stopping or self.module.state != "running":
            raise ValueError("cancelled")
        require = self.module.probe.check
        epoch = require("system_command", epoch)
        require("operations", epoch)
        require("jobs", epoch)
        if elevated:
            require("system_command_admin", epoch)
        return epoch

    def authorize(self, plan, epoch):
        self.check(epoch, elevated=plan.elevation)
        if plan.session_id:
            self._require_session(plan.session_id)
        elif self.session and self.session.root == plan.operation_id:
            self._require_session(plan.operation_id)
        elif plan.tunnel_generation and not self._current(plan.tunnel_generation):
            raise ValueError("cancelled")

    def inspect(self, plan):
        self.check(elevated=plan.elevation)

    def prepare(self, step, key, elevated=False, *, generation=None, require_session=False):
        epoch = self.check(elevated=elevated)
        if not WINDOWS:
            raise ValueError("unsupported")
        if not step.command.strip() or not re.match(r"^[A-Za-z]:[\\/]", step.cwd):
            raise ValueError("invalid_argument")
        # Preserve ordinary newlines and tabs, reject hidden formatting in the consent text.
        for value in (step.command, step.cwd):
            if any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
                   for c in value.replace("\r\n", "\n").replace("\n", "").replace("\t", "")):
                raise ValueError("invalid_argument")
        if any(c in step.cwd for c in "\t\r\n"):
            raise ValueError("invalid_argument")

        if generation and generation.startswith("server:") and not self._current(generation):
            raise ValueError("permission_denied")
        origin = generation if elevated and generation and generation.startswith("server:") else None
        if elevated:
            generation = None
        root = None
        active = self.session
        if not elevated and active and active.remaining() > 0 and self._current(active.generation):
            if generation != active.generation:
                raise ValueError("permission_denied")
            root = self._require_session(active.root).root
        if require_session and not root:
            raise ValueError("permission_denied")

        created = None
        def build(oid, profile, expires):
            nonlocal created
            created = oid
            code = f"{secrets.randbelow(1_000_000):06}" if generation and not root else None
            return CommandPlan(operation_id=oid, profile=profile, steps=(step,), expires=expires,
                               verification_code=code, session_id=root, tunnel_generation=generation,
                               elevation=elevated, risk="admin_command" if elevated else "user_command")

        ops = self.module.jobs.operations
        # The same request before and after approval must resolve to one operation.
        payload = step.model_dump()
        if elevated:
            payload["elevated"] = True
        if generation:
            payload["tunnel_generation"] = generation
        fingerprint = sha(canonical(payload))
        op = ops.prepare_provider("windows_command", key, fingerprint, build, epoch)
        if origin and op.plan.operation_id == created and op.state == "awaiting_approval":
            # Never rebind a local or previous request on an idempotency hit.
            with ops.core.lock:
                self.admin_sources[created] = origin
                while len(self.admin_sources) > 64:
                    self.admin_sources.popitem(last=False)
        return CommandResult(operation_id=op.plan.operation_id, state=op.state, error=op.error, task_id=op.task_id,
                             session_expires=self._expires(op.plan), verification_code=op.plan.verification_code)

    def _expire(self):
        now = time.monotonic()
        while self.outputs and next(iter(self.outputs.values()))[0] <= now:
            self.outputs.popitem(last=False)

    def discard(self, oid):
        with self.lock:
            self.outputs.pop(oid, None)

    def reconcile(self, plan, index):
        return "unknown"

    def apply(self, plan, index, check):
        try:
            output = command_uac.dispatch(plan, check)
        except PermissionError:
            return CommandSummary(status="permission_denied")
        except OSError:
            return CommandSummary(status="launch_failed")
        except ValueError:
            # Core rejected admission before the suspended process could run.
            raise
        except Exception:
            # A native binding can fail outside the documented Win32 error
            # path. Leave the intent non-replayable and keep Jobs available.
            return CommandSummary(status="needs_review")
        with self.lock:
            self._expire()
            if len(self.outputs) >= 16:
                self.outputs.popitem(last=False)
            self.outputs[plan.operation_id] = (time.monotonic() + 600, output)
        return CommandSummary.model_validate(output.model_dump(exclude={"stdout", "stderr"}))

    def read(self, oid, generation=None):
        epoch = self.check()
        ops = self.module.jobs.operations
        op = ops.get(oid, remote=True)
        if not isinstance(op.plan, CommandPlan) or op.plan.profile != ops.profile:
            raise ValueError("source_unavailable")
        if op.plan.tunnel_generation and op.plan.tunnel_generation != generation:
            raise ValueError("permission_denied")
        summary = ops.command_summary(op.task_id) if op.task_id and op.state not in ("approved", "running") else None
        output = None
        if summary:
            with self.lock:
                self._expire()
                if oid in self.outputs:
                    output = self.outputs[oid][1]
        self.check(epoch, elevated=op.plan.elevation)
        return CommandResult(operation_id=oid, state=op.state, error=op.error, task_id=op.task_id,
                             summary=summary, output=output, output_expired=bool(summary and not output),
                             verification_code=op.plan.verification_code, session_expires=self._expires(op.plan))


def register(gateway, commands):
    required = (("always", "operations", "additional"), ("always", "jobs", "additional"))

    @gateway.guarded("system_command", conditions=required + (
        ("elevated=true", "system_command_admin", "additional"),
    ), annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True,
    ))
    async def system_prepare_command(
        shell: Shell, command: Command, cwd: Directory, timeout: Timeout, idempotency_key: Key,
        elevated: StrictBool = False,
        use_session: StrictBool = Field(
            default=False,
            description="Optional compatibility flag. Omit for automatic local policy. "
                        "True requires an existing authorized session and never grants access.",
        ),
    ) -> Result[CommandResult]:
        """Run one CMD or Windows PowerShell 5.1 command. Marvin automatically applies a
        locally approved session (10, 30, 60 or 120 minutes) to ordinary commands through the same personal
        tunnel or the same live Marvin Server connection on this PC. The owner may also approve on a trusted phone for this PC.
        No session argument is needed. If awaiting_approval,
        show verification_code when present for local comparison. On denial stop without retry.
        Requires system_command, operations and jobs.
        Default elevated=false uses ordinary user rights. Only set
        elevated=true for an administrative action. Requires system_command_admin plus Windows
        UAC policy for this plan. A phone may authorize it once, never via a session. No automatic retry or rollback. File and network access. Use absolute drive
        cwd, timeout in seconds (1-120), no interactive input, secrets or hidden control characters.
        Reuse a unique idempotency_key only for an identical retry (otherwise conflict).
        Poll system_get_command_result with operation_id. Cancel with operations_cancel.
        If needs_review inspect actual state before considering any new request."""
        step = CommandStep(shell=shell, command=command, cwd=cwd, timeout=timeout)
        if use_session and elevated:
            raise ValueError("invalid_argument")
        data = await asyncio.to_thread(commands.prepare, step, idempotency_key, elevated,
                                       generation=gateway.command_generation(), require_session=use_session)
        if data.task_id:
            commands.module.jobs.wake.set()
        return result(data, "operations")

    @gateway.guarded("system_command", conditions=required + (
        ("administrative plan", "system_command_admin", "additional"),
    ), annotations=READ)
    async def system_get_command_result(operation_id: Identifier) -> Result[CommandResult]:
        """Read one system_prepare_command operation. Requires system_command, operations and jobs.
        session_expires is the current Unix deadline in seconds of an active local session for this operation,
        otherwise null. Marvin automatically checks the connection on each command. Elevation
        always needs separate consent. Administrative results also require system_command_admin. uac_cancelled means the
        Windows prompt was declined. Never retry needs_review. Awaiting approval has no task. Terminal summary contains status and shell exit_code (null
        for forced stop). Output contains untrusted stdout and stderr, 32768 bytes each, with
        truncation flags. Read within ten minutes and the last 16 commands of this runtime.
        Expired streams cannot be replayed. An exit code alone does not verify a system change."""
        return result(await asyncio.to_thread(commands.read, operation_id, gateway.command_generation()), "operations")
