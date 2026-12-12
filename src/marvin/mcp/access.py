"""Local consent and in-flight permission checks shared with the spawned panel."""

import logging
import multiprocessing as mp
from pathlib import Path
from secrets import randbits
from uuid import uuid4

from pydantic import ValidationError

from .dependencies import observe_grant, observe_module
from .policy import GrantPolicy as GrantPolicy, PolicyFiles

Grant = str


def __getattr__(name):
    # Compatibility for callers inspecting the default Windows catalog.
    if name not in {"OWNERS", "GRANTS", "MODULES"}:
        raise AttributeError(name)
    from marvin.core.catalog import CATALOG

    if name == "OWNERS":
        return CATALOG.owners
    if name == "GRANTS":
        return tuple(CATALOG.owners)
    return tuple(key for key in CATALOG.modules if key != "core")


class GrantDenied(ValueError):
    """Describe the check that failed without re-reading a later policy state."""

    def __init__(self, grant, reason):
        super().__init__("permission_denied")
        self.grant, self.reason = grant, reason


class LocalAccess:
    def __init__(self, profile: Path | None = None, catalog=None):
        if catalog is None:
            from marvin.core.catalog import CATALOG

            catalog = CATALOG
        self.session_id = uuid4().hex
        self.catalog = catalog
        self.policy_file = profile / "access-policy.json" if profile else None
        ctx = mp.get_context("spawn")
        self.lock = ctx.RLock()
        # A ticket is a runtime-local point in the ordered history of policy changes.
        # It must fit the existing signed SQLite/IPC integer. Start a new range on
        # restart, above legacy small counters; saved operations also undergo recovery.
        self.epoch = ctx.RawValue("q", (1 << 61) | randbits(61))
        self.changed_at = {key: ctx.RawValue("q", self.epoch.value) for key in catalog.owners}
        self.live = {key: ctx.RawValue("b", False) for key in catalog.owners}
        self.permanent = {key: ctx.RawValue("b", False) for key in catalog.owners}
        # Eligible persistent rights may resume on module start. A global stop clears
        # this selection even for modules already paused, without touching disk.
        self.selected = {key: ctx.RawValue("b", False) for key in catalog.owners}
        self.modules = {key: ctx.RawValue("b", module.default_enabled)
                        for key, module in catalog.modules.items()}
        self.module_changed_at = {name: ctx.RawValue("q", self.epoch.value) for name in self.modules}
        self.policy_problem = ""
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
        """Bind a receiver lease to consent, independently of unrelated policy edits."""
        with self.lock:
            generation = self.generation(grant)
            if self.policy_file and self.permanent[grant].value:
                policy = PolicyFiles(self.policy_file, self.catalog.bindings)
                if grant not in policy.allowed:
                    raise ValueError("permission_denied")
                if grant not in policy.grant_ids:
                    # Materialize identities only for approvals already present on disk.
                    policy.save(policy.allowed, materialize_identity=grant)
                    policy = PolicyFiles(self.policy_file, self.catalog.bindings)
                return policy.grant_ids[grant]
            return f"{self.session_id}:{grant}:{generation}"

    def write_policy(self, allowed, reviewed=None):
        if self.policy_problem:
            raise ValueError("policy_unavailable")
        if self.policy_file:
            disk = PolicyFiles(self.policy_file, self.catalog.bindings)
            # A failed earlier disk revoke still disarmed this runtime. A fresh
            # local grant must never reuse the stale on-disk receiver identity.
            if reviewed is not None and not self.permanent[reviewed].value:
                disk.grant_ids.pop(reviewed, None)
            allowed = disk.save(allowed & (disk.allowed | {reviewed}), reviewed)
        for key, flag in self.permanent.items():
            if flag.value and key not in allowed:
                self.set_grant(key, False)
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
                upgrading = self.live[grant].value and not self.permanent[grant].value
                self.write_policy(allowed, grant)
                if upgrading:
                    self.invalidate_tickets(grant)
            else:
                # Revoke the previous authority in memory even if saving to disk fails.
                if scope == "denied" or self.permanent[grant].value:
                    self.set_grant(grant, False)
                    self.permanent[grant].value = False
                allowed.discard(grant)
                self.write_policy(allowed)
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

    def has_saved_grants(self, module):
        with self.lock:
            return any(self.permanent[grant].value for grant, owner in self.catalog.owners.items()
                       if owner == module)

    def enabled(self, module):
        return module in self.modules and bool(self.modules[module].value)

    def _activate(self, grant, enabled):
        if self.live[grant].value != enabled:
            self.epoch.value += 1
            self.changed_at[grant].value = self.epoch.value
            self.live[grant].value = enabled

    def module(self, module, enabled):
        with self.lock:
            if self.enabled(module) == enabled:
                return
            self.modules[module].value = enabled
            self.epoch.value += 1
            self.module_changed_at[module].value = self.epoch.value
            for grant, owner in self.catalog.owners.items():
                if owner != module:
                    continue
                if not self.permanent[grant].value:
                    self.selected[grant].value = False
                self._activate(grant, bool(enabled and self.selected[grant].value))

    def set_grant(self, grant: Grant, enabled: bool):
        if grant not in self.live or (enabled and self.policy_problem):
            raise ValueError("permission_denied")
        with self.lock:
            active = enabled and self.enabled(self.catalog.owners[grant])
            self.selected[grant].value = active
            self._activate(grant, active)

    def configure(self, grants: set[Grant]):
        with self.lock:
            for grant in self.live:
                selected = not self.policy_problem and grant in grants
                running = self.enabled(self.catalog.owners[grant])
                self.selected[grant].value = selected and (running or self.permanent[grant].value)
                self._activate(grant, selected and running)

    def invalidate_tickets(self, *grants):
        """Invalidate in-flight uses of these rights without changing stored consent."""
        with self.lock:
            affected = grants or self.live
            if any(grant not in self.live for grant in affected):
                raise ValueError("invalid_policy")
            self.epoch.value += 1
            for grant in affected:
                self.changed_at[grant].value = self.epoch.value

    def invalidate_capture(self):
        if "desktop_capture" in self.live:
            self.invalidate_tickets("desktop_capture")

    def _check_ticket(self, changed, epoch):
        current = self.epoch.value
        if epoch is None:
            return current
        if type(epoch) is not int or not changed <= epoch <= current:
            raise ValueError("permission_denied")
        return epoch

    def require_module(self, module: str, epoch: int | None = None) -> int:
        """Require continuous availability of a provider owned by another module."""
        with self.lock:
            if not self.enabled(module):
                raise ValueError("permission_denied")
            changed = self.module_changed_at[module].value
            ticket = self._check_ticket(changed, epoch)
            observe_module(self, module, changed)
            return ticket

    def require(self, grant: Grant, epoch: int | None = None) -> int:
        """Admit a call now or recheck its original admission watermark for one right.

        Several grants can be checked against the same watermark. Each must have
        been continuously available from admission, including at each side effect.
        """
        with self.lock:
            if (grant not in self.live or not self.live[grant].value
                    or not self.enabled(self.catalog.owners[grant])):
                if grant not in self.live or self.policy_problem:
                    reason = "profile_unavailable"
                elif not self.enabled(self.catalog.owners[grant]):
                    reason = "module_disabled"
                elif epoch is not None:
                    reason = "revoked"
                elif self.permanent[grant].value:
                    reason = "paused"
                else:
                    reason = "missing"
                raise GrantDenied(grant, reason)
            changed = self.changed_at[grant].value
            try:
                ticket = self._check_ticket(changed, epoch)
                observe_grant(self, grant, changed)
            except ValueError as exc:
                raise GrantDenied(grant, "generation_changed") from exc
            return ticket

    def generation(self, grant: Grant, *others: Grant) -> int:
        """Stable cache/lease stamp for this exact set of currently available rights."""
        with self.lock:
            grants = (grant, *others)
            for name in grants:
                self.require(name)
            return max(self.changed_at[name].value for name in grants)
