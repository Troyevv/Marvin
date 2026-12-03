"""Named session rights shared with the spawned panel under one epoch and lock."""

import logging
from uuid import uuid4
import multiprocessing as mp
from pathlib import Path

from pydantic import ValidationError

from marvin.core.catalog import CATALOG
from .policy import GrantPolicy as GrantPolicy, PolicyFiles

Grant = str
OWNERS = CATALOG.owners
GRANTS = tuple(OWNERS)
MODULES = tuple(name for name in CATALOG.modules if name != "core")


class LocalAccess:
    def __init__(self, profile: Path | None = None, catalog=CATALOG):
        self.session_id = uuid4().hex
        self.catalog = catalog
        self.policy_file = profile / "access-policy.json" if profile else None
        ctx = mp.get_context("spawn")
        self.lock = ctx.RLock()
        self.epoch = ctx.RawValue("q", 0)
        self.live = {key: ctx.RawValue("b", False) for key in catalog.owners}
        self.permanent = {key: ctx.RawValue("b", False) for key in catalog.owners}
        self.modules = {key: ctx.RawValue("b", module.default_enabled)
                        for key, module in catalog.modules.items()}
        self.policy_problem = ""
        self.capture_generation = ctx.RawValue("Q", 0)
        if self.policy_file:
            try:
                disk = PolicyFiles(self.policy_file, catalog.bindings)
                if disk.needs_migration:
                    disk.save(disk.allowed)
                for key in disk.allowed:
                    self.permanent[key].value = True
            except (OSError, ValidationError) as exc:
                self.policy_problem = "Политика доступа недоступна. Проверьте файлы политики в профиле."
                logging.getLogger(__name__).warning("%s (%s)", self.policy_problem, type(exc).__name__)

    def grant_identity(self, grant):
        """Bind a receiver lease to a live grant. A new grant cannot inherit a revoked lease."""
        with self.lock:
            epoch = self.require(grant)
            if self.policy_file and self.permanent[grant].value:
                policy = PolicyFiles(self.policy_file, self.catalog.bindings)
                if grant not in policy.allowed:
                    raise ValueError("permission_denied")
                if not policy.saved or grant not in policy.saved.grant_ids:
                    # Pre-identity extension policy. Materialize only existing approvals.
                    policy.save(policy.allowed)
                    policy = PolicyFiles(self.policy_file, self.catalog.bindings)
                if policy.saved and grant in policy.saved.grant_ids:
                    return policy.saved.grant_ids[grant]
            return f"{self.session_id}:{epoch}"

    def write_policy(self, allowed, reviewed=None):
        if self.policy_problem:
            raise ValueError("policy_unavailable")
        if self.policy_file:
            disk = PolicyFiles(self.policy_file, self.catalog.bindings)
            allowed = disk.save(allowed & (disk.allowed | {reviewed}), reviewed)
        for key, flag in self.permanent.items():
            flag.value = key in allowed

    def set_policy(self, grant, scope):
        if grant not in self.live or scope not in {"denied", "session", "always"}:
            raise ValueError("invalid_policy")
        with self.lock:
            if scope != "denied" and not self.enabled(self.catalog.owners[grant]):
                raise ValueError("module_disabled")
            allowed = {g for g, flag in self.permanent.items() if flag.value}
            if scope == "always":
                allowed.add(grant)
            else:
                self.set_grant(grant, False)
                allowed.discard(grant)
                self.permanent[grant].value = False
            self.write_policy(allowed, grant if scope == "always" else None)
            self.set_grant(grant, scope != "denied")

    def revoke_policy(self, module=None):
        with self.lock:
            keep = set()
            for grant, owner in self.catalog.owners.items():
                if module is None or module == owner:
                    self.set_grant(grant, False)
                    self.permanent[grant].value = False
                elif self.permanent[grant].value:
                    keep.add(grant)
            self.write_policy(keep)

    def restore_policy(self):
        with self.lock:
            self.configure({g for g, flag in self.permanent.items() if flag.value})

    def enabled(self, module):
        return module in self.modules and bool(self.modules[module].value)

    def module(self, module, enabled):
        with self.lock:
            if self.enabled(module) == enabled:
                return
            self.modules[module].value = enabled
            self.epoch.value += 1
            for grant, owner in self.catalog.owners.items():
                if owner == module:
                    self.live[grant].value = False

    def set_grant(self, grant: Grant, enabled: bool):
        if grant not in self.live or (enabled and self.policy_problem):
            raise ValueError("permission_denied")
        with self.lock:
            self.epoch.value += 1
            self.live[grant].value = enabled and self.enabled(self.catalog.owners[grant])

    def configure(self, grants: set[Grant]):
        with self.lock:
            self.epoch.value += 1
            for key, flag in self.live.items():
                flag.value = not self.policy_problem and key in grants and self.enabled(self.catalog.owners[key])

    def invalidate_tickets(self):
        with self.lock:
            self.epoch.value += 1

    def invalidate_capture(self):
        # Close an in-flight transfer without changing any local grant or System ticket.
        with self.lock:
            self.capture_generation.value += 1

    def require(self, grant: Grant, epoch: int | None = None) -> int:
        with self.lock:
            current = self.epoch.value
            if grant == "desktop_capture":
                current = (current << 64) | self.capture_generation.value
            if (grant not in self.live or not self.live[grant].value
                    or not self.enabled(self.catalog.owners[grant])
                    or (epoch is not None and current != epoch)):
                raise ValueError("permission_denied")
            return current
