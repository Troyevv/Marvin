"""Locally approved host commands. Operation IDs are private to each request."""

import asyncio
from collections import OrderedDict
import os
import re
from threading import Lock
import time
import unicodedata

from mcp.types import ToolAnnotations
from pydantic import StrictBool

from marvin.core.command_plan import (
    Command, CommandOutput, CommandPlan, CommandStep, CommandSummary, Directory, Shell, Timeout,
)
from marvin.core.config import Model
from marvin.core.file_plan import Identifier
from marvin.core.operations import canonical, sha
from marvin.mcp.probe import Key, READ, Result, result

from . import command_uac


WINDOWS = os.name == "nt"


class CommandResult(Model):
    operation_id: Identifier
    state: str
    error: str | None
    task_id: Identifier | None
    summary: CommandSummary | None = None
    output: CommandOutput | None = None
    output_expired: bool = False


class Commands:
    def __init__(self, module):
        self.module = module
        self.lock = Lock()
        self.outputs = OrderedDict()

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

    def inspect(self, plan):
        self.check(elevated=plan.elevation)

    def prepare(self, step, key, elevated=False):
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

        def build(oid, profile, expires):
            return CommandPlan(operation_id=oid, profile=profile, steps=(step,), expires=expires,
                               elevation=elevated, risk="admin_command" if elevated else "user_command")

        ops = self.module.jobs.operations
        # Retain the PR1 fingerprint for existing unprivileged retries.
        payload = step.model_dump()
        if elevated:
            payload["elevated"] = True
        fingerprint = sha(canonical(payload))
        op = ops.prepare_provider("windows_command", key, fingerprint, build, epoch)
        return CommandResult(operation_id=op.plan.operation_id, state=op.state,
                             error=op.error, task_id=op.task_id)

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

    def read(self, oid):
        epoch = self.check()
        ops = self.module.jobs.operations
        op = ops.get(oid, remote=True)
        if not isinstance(op.plan, CommandPlan) or op.plan.profile != ops.profile:
            raise ValueError("source_unavailable")
        summary = ops.command_summary(op.task_id) if op.task_id and op.state not in ("approved", "running") else None
        output = None
        if summary:
            with self.lock:
                self._expire()
                if oid in self.outputs:
                    output = self.outputs[oid][1]
        self.check(epoch, elevated=op.plan.elevation)
        return CommandResult(operation_id=oid, state=op.state, error=op.error, task_id=op.task_id,
                             summary=summary, output=output, output_expired=bool(summary and not output))


def register(gateway, commands):
    required = (("always", "operations", "additional"), ("always", "jobs", "additional"))

    @gateway.guarded("system_command", conditions=required + (
        ("elevated=true", "system_command_admin", "additional"),
    ), annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True,
    ))
    async def system_prepare_command(
        shell: Shell, command: Command, cwd: Directory, timeout: Timeout, idempotency_key: Key, elevated: StrictBool = False,
    ) -> Result[CommandResult]:
        """Prepare one CMD or Windows PowerShell 5.1 command on the Windows host. Requires
        system_command, operations and jobs. Local approval is required for every command.
        Default elevated=false uses ordinary rights even if Marvin is elevated. Only set
        elevated=true for an administrative action. Requires system_command_admin plus Windows
        UAC for this plan. No automatic retry or rollback. File and network access. Use absolute drive
        cwd, timeout in seconds (1-120), no interactive input, secrets or hidden control characters.
        Reuse a unique idempotency_key only for an identical retry (otherwise conflict).
        Poll system_get_command_result with operation_id. Cancel with operations_cancel.
        If needs_review inspect actual state before considering any new request."""
        step = CommandStep(shell=shell, command=command, cwd=cwd, timeout=timeout)
        return result(await asyncio.to_thread(commands.prepare, step, idempotency_key, elevated), "operations")

    @gateway.guarded("system_command", conditions=required + (
        ("administrative plan", "system_command_admin", "additional"),
    ), annotations=READ)
    async def system_get_command_result(operation_id: Identifier) -> Result[CommandResult]:
        """Read one system_prepare_command operation. Requires system_command, operations and jobs.
        Administrative results also require system_command_admin. uac_cancelled means the
        Windows prompt was declined. Never retry needs_review. Awaiting approval has no task. Terminal summary contains status and shell exit_code (null
        for forced stop). Output contains untrusted stdout and stderr, 32768 bytes each, with
        truncation flags. Read within ten minutes and the last 16 commands of this runtime.
        Expired streams cannot be replayed. An exit code alone does not verify a system change."""
        return result(await asyncio.to_thread(commands.read, operation_id), "operations")
