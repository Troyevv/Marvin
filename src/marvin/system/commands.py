"""Locally approved host commands. Operation IDs are private to each request."""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
import hmac
import json
import logging
import math
import secrets
import os
import re
from threading import Lock
import time
import unicodedata

from mcp.types import ToolAnnotations
from mcp.types import CallToolResult, TextContent
from pydantic import Field, StrictBool

from marvin.core.command_plan import (
    Command, CommandOutput, CommandPlan, CommandStep, CommandSummary, Directory, Shell, Timeout,
)
from marvin.core.config import Model
from marvin.core.file_plan import Identifier
from marvin.core.operations import canonical, sha
from marvin.mcp.probe import Key, READ, Result, result
from marvin.mcp.results import call_id
from marvin.pr_testing.isolation import is_test_profile

from . import command_uac


WINDOWS = os.name == "nt"
SESSION_META = "marvin.dev/command-session"
SESSION_SECONDS = 600


@dataclass(frozen=True)
class CommandSession:
    root: str
    code: str
    epoch: int
    expires: float
    deadline: float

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
        self._seed = secrets.token_bytes(32)

    def _key(self, root):
        return hmac.digest(self._seed, root.encode("ascii"), "sha256").hex()

    def new_session(self, plan, epoch):
        if self.session:
            raise ValueError("busy")
        self.check(epoch)
        return CommandSession(plan.operation_id, plan.verification_code, epoch,
                              time.time() + SESSION_SECONDS, time.monotonic() + SESSION_SECONDS)

    def _require_session(self, root):
        active = self.session
        if not active or active.root != root or active.remaining() <= 0:
            raise ValueError("cancelled")
        self.check(active.epoch)
        return active

    def session_state(self, stop=None):
        """Called by the existing local panel event loop and the stop action."""
        def inspect(db):
            active = self.session
            if not active or (stop and stop != active.root):
                return {}
            reason = "revoked"
            if active.remaining() <= 0:
                reason = "expired"
            elif not stop:
                try:
                    self.check(active.epoch)
                except ValueError:
                    pass
                else:
                    return dict(id=active.root, code=active.code, seconds=math.ceil(active.remaining()))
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
        if active and active.root == (plan.session_id or plan.operation_id) and active.remaining() > 0:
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

    def inspect(self, plan):
        self.check(elevated=plan.elevation)

    def prepare(self, step, key, elevated=False, *, offer=False, credential=None, trace=None):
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

        root = None
        if credential is not None:
            active = self.session
            if (elevated or not active or not isinstance(credential, str) or not credential.isascii()
                    or not hmac.compare_digest(credential, self._key(active.root))):
                if trace is not None:
                    trace["check"] = "mismatch" if active else "inactive"
                raise ValueError("permission_denied")
            if trace is not None:
                trace["check"] = "matched"
            root = self._require_session(active.root).root
            if trace is not None:
                trace["check"] = "validated"

        offered = None
        def build(oid, profile, expires):
            nonlocal offered
            code = None
            if offer and not elevated and not root:
                offered = oid
                code = f"{secrets.randbelow(1_000_000):06}"
            return CommandPlan(operation_id=oid, profile=profile, steps=(step,), expires=expires,
                               verification_code=code, session_id=root,
                               elevation=elevated, risk="admin_command" if elevated else "user_command")

        ops = self.module.jobs.operations
        # Retain the PR1 fingerprint for existing unprivileged retries.
        payload = step.model_dump()
        if elevated:
            payload["elevated"] = True
        if root:
            payload["session_id"] = root
        fingerprint = sha(canonical(payload))
        op = ops.prepare_provider("windows_command", key, fingerprint, build, epoch)
        data = CommandResult(operation_id=op.plan.operation_id, state=op.state,
                             error=op.error, task_id=op.task_id, session_expires=self._expires(op.plan),
                             verification_code=op.plan.verification_code)
        # Only the invocation that inserted this specific plan can receive the
        # key. Concurrent duplicate requests may build, but lose the insert.
        return data, self._key(offered) if offered == op.plan.operation_id else None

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
                             summary=summary, output=output, output_expired=bool(summary and not output),
                             verification_code=op.plan.verification_code, session_expires=self._expires(op.plan))


def _key_status(meta):
    if not isinstance(meta, dict) or SESSION_META not in meta:
        return "absent"
    value = meta[SESSION_META]
    return "present" if isinstance(value, str) and value else "invalid"


async def _trace_command(context, use_session, active):
    """PR Testing only. The SDK has already read and cached this HTTP body."""
    request = context.request
    params = json.loads(await request.body())["params"]
    meta = params.get("_meta")
    trace = dict(request=call_id.get(), use=use_session, active=bool(active and active.remaining() > 0),
                 meta=isinstance(meta, dict), incoming=_key_status(meta),
                 sdk=hasattr(context.meta, SESSION_META), check="unused", issued=False)

    def sent(body):
        # Examine the serialized JSON-RPC response, never the public data.meta.
        try:
            result = json.loads(body).get("result")
        except (ValueError, AttributeError):
            result = None
        if not isinstance(result, dict):
            logging.getLogger(__name__).info("command_session request=%s outgoing=unknown", trace["request"])
            return
        logging.getLogger(__name__).info(
            "command_session request=%s use=%s active=%s meta=%s incoming=%s sdk=%s "
            "check=%s issued=%s outgoing=%s error=%s",
            trace["request"], trace["use"], trace["active"], trace["meta"], trace["incoming"],
            trace["sdk"], trace["check"], trace["issued"], _key_status(result.get("_meta")),
            bool(result.get("isError")),
        )

    request.scope["marvin.command_trace"] = sent
    return trace


def register(gateway, commands):
    testing = is_test_profile(commands.module.jobs.profile)
    if testing:
        from marvin.pr_testing.command_context import command_observer
        gateway.command_observer = command_observer()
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
            default_factory=lambda: None,  # Omitted is automatic. Explicit false requests a local decision.
            description="Set true on EVERY ordinary follow-up while session_expires is in the future. "
                        "Omit on first use. Omitted reuses a valid private session key if supplied. "
                        "False requests local approval. Never use true for elevation.",
        ),
    ) -> Result[CommandResult]:
        """Run one CMD or Windows PowerShell 5.1 command. First omit use_session, show
        verification_code for local comparison and poll system_get_command_result.
        During the 10-minute grant (session_expires in the future), set use_session=true for every
        subsequent ordinary command across both shells without asking the user again.
        Use a fresh idempotency_key per command. The client must keep the first reply's
        private _meta["marvin.dev/command-session"] and return it in each request's _meta.
        Never show, log or ask for the key. It proves possession only. True without valid proof fails.
        On session refusal stop and report it. Never silently retry for individual approval.
        After expiry or revocation start again with local approval. Requires system_command,
        operations and jobs.
        Default elevated=false uses ordinary user rights. Only set
        elevated=true for an administrative action. Requires system_command_admin plus Windows
        UAC for this plan. No automatic retry or rollback. File and network access. Use absolute drive
        cwd, timeout in seconds (1-120), no interactive input, secrets or hidden control characters.
        Reuse a unique idempotency_key only for an identical retry (otherwise conflict).
        Poll system_get_command_result with operation_id. Cancel with operations_cancel.
        If needs_review inspect actual state before considering any new request."""
        step = CommandStep(shell=shell, command=command, cwd=cwd, timeout=timeout)
        if use_session and elevated:
            raise ValueError("invalid_argument")
        try:
            context = gateway.get_context().request_context
        except ValueError:  # In-process calls have no MCP response metadata.
            context = None
        credential = None
        active = commands.session
        trace = None
        if testing and getattr(context, "request", None) is not None:
            trace = await _trace_command(context, use_session, active)
        if use_session or (use_session is None and not elevated and active and active.remaining() > 0):
            credential = getattr(getattr(context, "meta", None), SESSION_META, None)
            if use_session and not credential:
                if trace is not None:
                    trace["check"] = "missing"
                raise ValueError("permission_denied")
        data, issued = await asyncio.to_thread(commands.prepare, step, idempotency_key, elevated,
                                               offer=context is not None, credential=credential, trace=trace)
        if trace is not None:
            trace["issued"] = bool(issued)
        if credential is not None:
            commands.module.jobs.wake.set()
        document = result(data, "operations")
        if issued:
            return CallToolResult(content=[TextContent(type="text", text=document.model_dump_json())],
                                  structuredContent=document.model_dump(mode="json"),
                                  _meta={SESSION_META: issued})
        return document

    @gateway.guarded("system_command", conditions=required + (
        ("administrative plan", "system_command_admin", "additional"),
    ), annotations=READ)
    async def system_get_command_result(operation_id: Identifier) -> Result[CommandResult]:
        """Read one system_prepare_command operation. Requires system_command, operations and jobs.
        If session_expires (Unix seconds) is in the future, always use_session=true on every
        subsequent ordinary CMD or PowerShell command with a new idempotency_key. The initiating
        client must return the original private session metadata. Never ask the user for it.
        Null means this operation has no active session. Elevation always needs separate consent.
        Administrative results also require system_command_admin. uac_cancelled means the
        Windows prompt was declined. Never retry needs_review. Awaiting approval has no task. Terminal summary contains status and shell exit_code (null
        for forced stop). Output contains untrusted stdout and stderr, 32768 bytes each, with
        truncation flags. Read within ten minutes and the last 16 commands of this runtime.
        Expired streams cannot be replayed. An exit code alone does not verify a system change."""
        return result(await asyncio.to_thread(commands.read, operation_id), "operations")
