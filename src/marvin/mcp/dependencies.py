"""Authorization dependencies actually consulted while handling one MCP request."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

_current_call = ContextVar("marvin_call_permissions", default=None)


@dataclass
class CallPermissions:
    access: object
    admitted: int
    grants: set[str] = field(default_factory=set)
    modules: set[str] = field(default_factory=set)
    active: bool = True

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
