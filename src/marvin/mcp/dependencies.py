"""Authorization dependencies actually consulted while handling one MCP request."""

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Callable

server_command = ContextVar("marvin_server_command", default=None)
_current_call = ContextVar("marvin_call_permissions", default=None)


@dataclass
class CallPermissions:
    access: object
    admitted: int
    grants: set[str] = field(default_factory=set)
    modules: set[str] = field(default_factory=set)
    active: bool = True
    publication: Callable[[], None] | None = None
    delivered: Callable[[], None] | None = None

    def verify(self, check):
        # Workers created via to_thread inherit the call context. The shared policy
        # lock makes this a single authorization decision across all observed grants.
        with self.access.lock:
            for grant in tuple(self.grants):
                check(grant, self.admitted)
            for name in tuple(self.modules):
                self.access.require_module(name, self.admitted)


def _observed_call(access, changed_at):
    # Invoked under the same policy lock, after successful authorization.
    call = _current_call.get()
    if call is not None and call.active and call.access is access:
        if changed_at > call.admitted:
            raise ValueError("permission_denied")
        return call
    return None


def observe_grant(access, grant, changed_at):
    if call := _observed_call(access, changed_at):
        call.grants.add(grant)


def observe_module(access, module, changed_at):
    if call := _observed_call(access, changed_at):
        call.modules.add(module)


@contextmanager
def track_grants(access, primary, admitted):
    parent = _current_call.get()
    call = CallPermissions(access, admitted, {primary})
    token = _current_call.set(call)
    try:
        yield call
        # A combined response must retain the authorization dependencies of
        # successful nested reads until the outer Gateway hands off its result.
        with access.lock:
            if parent and parent.active and parent.access is access:
                parent.grants.update(call.grants)
                parent.modules.update(call.modules)
    finally:
        # A background task can inherit a copy of the ContextVar. After handoff
        # it is responsible for its own captured tickets and must not extend this call.
        with access.lock:
            call.active = False
        _current_call.reset(token)


# Only in-process closures. No ticket, policy or data goes into the MCP schema.
_delivery = ContextVar("marvin_delivery", default=None)


def before_publication(check, *, delivered=None):
    call = _current_call.get()
    if call is None or not call.active or call.publication is not None:
        raise ValueError("permission_denied")
    call.publication = check
    call.delivered = delivered


@contextmanager
def delivery_checks():
    checks = []
    token = _delivery.set(checks)
    try:
        yield checks
    finally:
        _delivery.reset(token)


async def verify_delivery(checks):
    for check in checks:
        await asyncio.to_thread(check)


def delivery_complete(checks):
    for check in checks:
        if callback := getattr(check, "delivered", None):
            callback()


async def bind_publication(call, gateway):
    if call.publication is None:
        return
    try:
        request = gateway.get_context().request_context.request
    except ValueError:
        request = None
    checks = request.scope.get("marvin.delivery") if request is not None else _delivery.get()
    if request is not None and checks is None:
        raise ValueError("permission_denied")
    tunnel = getattr(getattr(gateway.probe, "window", None), "tunnel", None)
    tag = request.headers.get("x-marvin-transport") if request is not None else None

    def verify():
        call.publication()
        call.verify(gateway.probe.check)
        if request is not None and tunnel is not None and not tunnel.current_transport(tag):
            raise ValueError("permission_denied")

    verify.delivered = call.delivered
    if checks is None:  # In-process Gateway, after FastMCP result conversion.
        await asyncio.to_thread(verify)
        delivery_complete([verify])
    else:
        checks.append(verify)


class PublicationGuard:
    """Check a stateless JSON reply at the last Marvin-owned ASGI handoff."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        checks = scope["marvin.delivery"] = []
        start = None
        rejected = False

        async def guarded(message):
            nonlocal start, rejected
            if rejected:
                return
            if checks and message["type"] == "http.response.start":
                start = message
                return
            if checks and message["type"] == "http.response.body":
                try:
                    if start is None or message.get("more_body"):
                        raise ValueError("permission_denied")
                    await verify_delivery(checks)
                except Exception:
                    rejected = True
                    await send({"type": "http.response.start", "status": 403, "headers": []})
                    await send({"type": "http.response.body", "body": b""})
                    return
                await send(start)
                await send(message)
                delivery_complete(checks)
                return
            await send(message)

        await self.app(scope, receive, guarded)
