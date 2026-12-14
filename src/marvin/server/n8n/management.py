"""The private registration surface has no owner decision or execution route."""

import asyncio
from collections import deque
from hashlib import sha256
import re
import secrets
from time import monotonic

from starlette.requests import Request
from starlette.responses import JSONResponse

from marvin.core.operations import canonical, sha
from ..operations import RegistrationPlan
from .publication import _decode, deployment
from .registration import Proposal

PREFIX = "/v1/n8n-management/"
LIMIT = 64 * 1024
ERRORS = {"permission_denied", "invalid_argument", "conflict", "expired_plan", "busy",
          "workflow_not_found", "workflow_limit_exceeded", "workflow_publication_changed",
          "workflow_publication_unverified", "stale_revision", "n8n_unavailable", "size_limit",
          "catalogue_write_failed", "needs_review", "cancelled", "queue_full", "unsupported"}


def safe_error(exc):
    if type(exc) is ValueError and exc.args and type(exc.args[0]) is str and exc.args[0] in ERRORS:
        return exc.args[0]
    from .catalogue import CatalogueError
    if isinstance(exc, CatalogueError) and str(exc) in ERRORS:
        return str(exc)
    return "invalid_argument" if isinstance(exc, (ValueError, UnicodeError)) else "needs_review"


def receipt(op):
    if not isinstance(op.plan, RegistrationPlan):
        raise ValueError("permission_denied")
    step, = op.plan.steps
    change = step.change
    preview = dict(action=change.action, registration_id=change.registration_id,
                   expected_revision=change.expected_revision, catalogue_revision=step.revision)
    if target := change.manifest:
        preview.update(title=target.title, effect=target.effect, revision=target.revision)
    return dict(device_id=op.plan.device_id, operation_id=op.plan.operation_id, digest=op.digest,
                expires_at=op.plan.expires, state=op.state, task_id=op.task_id, preview=preview,
                error=op.error if op.error in ERRORS else "needs_review" if op.error else None)


def describe(reg, row):
    book = reg.book
    target = row.manifest
    drain = None if row.enabled else book.execution.drain(target.id, target.revision).state
    blocked = book.execution.blocked(target.id, target.revision)
    revision, checked, error = reg.checks.get(target.id, (None, None, None))
    if revision != target.revision:
        checked = error = None
    return dict(id=target.id, revision=target.revision, title=target.title, effect=target.effect,
                state="enabled" if row.enabled else "disabled", drain=drain, last_check=checked,
                last_error_code=blocked if blocked in ("needs_review", "workflow_publication_changed") else error)


def listing(reg, kind, params):
    if set(params) - {"query", "cursor", "limit"}:
        raise ValueError("invalid_argument")
    term = params.get("query", "")
    limit = params.get("limit", "20")
    if len(term) > 80 or not re.fullmatch(r"[1-9]|1[0-9]|20", limit):
        raise ValueError("invalid_argument")
    if kind == "candidates":
        rows = [item.model_dump() for item in reg.source.list()]
    with reg.ops.core.lock:
        snap = reg.book.snapshot
        if kind == "registrations":
            rows = [describe(reg, row) for row in snap.registrations]
        rows = [r for r in rows if term.strip().casefold() in
                (r.get("id", r.get("n8n_workflow_id")) + " " + r["title"]).casefold()]
        digest = sha(canonical([reg.ops.provider.instance_id, kind, term, snap.revision, rows]))

    def cursor(index):
        return sha(f"{digest}:{index}")

    start = 0
    if "cursor" in params:
        start = next((i for i in range(1, len(rows)) if cursor(i) == params["cursor"]), None)
        if start is None:
            raise ValueError("invalid_argument")
    end = start + int(limit)
    return dict(items=rows[start:end], cursor=cursor(end) if end < len(rows) else None,
                catalogue_revision=snap.revision)


def readiness(reg, slug):
    snapshot = reg.book.snapshot
    row = snapshot.get(slug)
    if not row:
        raise ValueError("workflow_not_found")
    if row.pause:
        # A new publication is expected here. Do not compare it to the old fingerprint.
        raise ValueError("conflict")
    reg.verify(row.manifest)
    with reg.ops.core.lock:
        if snapshot is not reg.book.snapshot:
            raise ValueError("stale_revision")
        try:
            available = reg.book.schema(slug).state == "enabled"
        except ValueError:
            available = False
        return dict(describe(reg, row), publication="verified", execution_available=available)


def proposal(body):
    if len(body) > LIMIT:
        raise ValueError("size_limit")
    try:
        return Proposal.model_validate(_decode(body))
    except (ValueError, RecursionError):
        raise ValueError("invalid_argument") from None


class Management:
    def __init__(self, registration, *, host, peer, read_token, propose_token):
        self.owner = None
        self.reg, self.host, self.peer = registration, host, peer
        if (read_token == propose_token or any(k in registration.source.keys or
                not re.fullmatch(rb"[!-~]{32,512}", k) for k in (read_token, propose_token))):
            raise ValueError("invalid_argument")
        self.read_token, self.propose_token = read_token, propose_token
        self.principal = sha256(read_token + b"\x00" + propose_token).hexdigest()
        registration.management = self.principal
        self.buckets = {"auth": deque(), "read": deque(), "propose": deque()}

    def revoke(self):
        with self.reg.ops.core.lock:
            if self.reg.management == self.principal:
                self.reg.management = None

    def _limit(self, name, maximum):
        bucket = self.buckets[name]
        now = monotonic()
        while bucket and now - bucket[0] >= 60:
            bucket.popleft()
        if len(bucket) >= maximum:
            raise ValueError("busy")
        bucket.append(now)

    def check(self):
        if self.reg.management != self.principal:
            raise ValueError("permission_denied")
        self.reg.ops.provider.access.require_module("n8n")

    def route(self, path, method, params, body):
        self.check()
        if method == "POST" and path == "proposals" and not params:
            result = receipt(self.reg.prepare(proposal(body), "management"))
            if self.owner:
                result["approval_url"] = self.owner.url(result["operation_id"])
            return result
        if method != "GET":
            raise ValueError("unsupported")
        if path in ("registrations", "candidates"):
            return listing(self.reg, path, params)
        if params:
            raise ValueError("invalid_argument")
        if match := re.fullmatch(r"proposals/([0-9a-f]{32})", path):
            try:
                op = self.reg.ops.get(match[1], remote=True)
                if (isinstance(op.plan, RegistrationPlan) and op.plan.source == "management"
                        and op.plan.principal == self.principal):
                    return receipt(op)
            except ValueError:
                pass
            raise ValueError("permission_denied")
        if match := re.fullmatch(r"registrations/([a-z][a-z0-9_]{0,39})", path):
            with self.reg.ops.core.lock:
                snapshot = self.reg.book.snapshot
                row = snapshot.get(match[1])
                if row is None:
                    raise ValueError("workflow_not_found")
                target = row.manifest
                data = dict(describe(self.reg, row), catalogue_revision=snapshot.revision,
                            description=target.description, published_version=target.n8n_published_version_id,
                            input_schema=target.input_schema.model_dump(exclude_none=True),
                            output_schema=target.output_schema.model_dump(exclude_none=True))
            if (target.effect == "read" and self.reg.book.execution.read_enabled
                    and not data["last_error_code"] and data["drain"] in (None, "drained")):
                try:
                    expected = row.pause.deployment if row.pause else target.deployment
                    deployment(self.reg.source.port, self.reg.source.headers.get(target.credential_ref), expected)
                    data["compatible_update"] = "refresh" if self.reg.paused(row) else "pause"
                except ValueError:
                    pass  # Strict update remains available even without a root worker.
            return data
        if match := re.fullmatch(r"registrations/([a-z][a-z0-9_]{0,39})/readiness", path):
            return readiness(self.reg, match[1])
        raise ValueError("unsupported")

    async def handle(self, request):
        self._limit("auth", 120)
        headers = request.headers
        path = request.url.path
        write = request.method == "POST"
        keys = headers.getlist("authorization")
        key = self.propose_token if write else self.read_token
        if (not request.client or request.client.host != self.peer or headers.getlist("host") != [self.host]
                or not path.startswith(PREFIX) or request.scope["raw_path"] != path.encode()
                or any(k in {"cookie", "origin", "forwarded", "x-real-ip", "x-marvin-origin",
                             "x-marvin-workflow-key", "x-marvin-transport"} or k.startswith("x-forwarded-")
                       for k in headers)
                or len(keys) != 1 or not secrets.compare_digest(keys[0].encode("latin1"), b"Bearer " + key)):
            raise ValueError("permission_denied")
        self.check()
        self._limit("propose" if write else "read", 16 if write else 80)
        if (len(request.query_params) != len(request.query_params.multi_items())
                or len(request.scope["query_string"]) > 1024 or "content-encoding" in headers
                or (write and headers.getlist("content-type") != ["application/json"])):
            raise ValueError("invalid_argument")
        data = bytearray()
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(data) + len(chunk) > (LIMIT if write else 0):
                    raise ValueError("size_limit")
                data.extend(chunk)
        reply = await asyncio.to_thread(self.route, path[len(PREFIX):], request.method,
                                        dict(request.query_params), bytes(data))
        self.check()
        return reply

    async def __call__(self, scope, receive, send):
        headers = {"Cache-Control": "no-store"}
        try:
            reply = await self.handle(Request(scope, receive))
            response = JSONResponse(reply, headers=headers)
        except Exception as exc:
            code = safe_error(exc)
            status = {"permission_denied": 403, "unsupported": 404, "busy": 429,
                      "size_limit": 413, "conflict": 409, "needs_review": 503}.get(code, 400)
            response = JSONResponse({"error": code}, status, headers=headers)
        await response(scope, receive, send)
