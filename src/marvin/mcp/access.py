"""Local grant policy and session rights. A transition invalidates old tickets."""

import logging
import multiprocessing as mp
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from .policy import GrantPolicy as GrantPolicy
from .policy import PolicyFiles

Grant = Literal["read", "image", "write", "message", "jobs", "operations", "edgpt_read", "dot_read", "dot_publish", "dot_notify", "dot_events", "dot_image"]
OWNERS = {
    **dict.fromkeys(("dot_read","dot_publish","dot_notify","dot_events","dot_image"),"dot"),
    "read": "core",
    "image": "desktop",
    "write": "core",
    "message": "core",
    "jobs": "core",
    "operations": "system",
    "edgpt_read": "edgpt",
}
GRANTS = tuple(OWNERS)
MODULES = ("desktop", "system", "edgpt", "dot")


class LocalAccess:
    def __init__(self, profile: Path | None = None):
        self.policy_file = profile / "access-policy.json" if profile else None
        self.permanent = mp.get_context("spawn").Array("b", len(GRANTS), lock=False)
        self.state = mp.get_context("spawn").Array(
            "q", [0] * (1 + len(GRANTS)) + [1] * len(MODULES)
        )

        self.policy_problem = ""
        if self.policy_file:
            try:
                disk = PolicyFiles(self.policy_file, GRANTS)
                if disk.needs_migration:
                    disk.save(disk.allowed)
            except (OSError, ValidationError) as exc:
                self.policy_problem = "Политика доступа недоступна или её формат не поддерживается. Удалённые разрешения закрыты."
                logging.getLogger(__name__).warning("Access policy unavailable (%s)", type(exc).__name__)
            else:
                for index, grant in enumerate(GRANTS):
                    self.permanent[index] = grant in disk.allowed

    def write_policy(self, allowed, reviewed=None):
        if self.policy_file:
            if self.policy_problem:
                raise ValueError("policy_unavailable")
            disk = PolicyFiles(self.policy_file, GRANTS)
            # The only addition may come from this explicit local decision.
            allowed = disk.save(allowed & (disk.allowed | {reviewed}), reviewed)
        for index, grant in enumerate(GRANTS):
            self.permanent[index] = grant in allowed

    def set_policy(self, grant, scope):
        if grant not in GRANTS or scope not in {"denied", "session", "always"}:
            raise ValueError("invalid_policy")
        with self.state.get_lock():
            if scope != "denied" and not self.enabled(OWNERS[grant]):
                raise ValueError("module_disabled")
            allowed = {g for i, g in enumerate(GRANTS) if self.permanent[i]}
            if scope == "always":
                allowed.add(grant)
            else:
                # Revoke the live right even if persistence subsequently fails.
                self.set_grant(grant, False)
                allowed.discard(grant)
                self.permanent[GRANTS.index(grant)] = False
            self.write_policy(allowed, grant if scope == "always" else None)
            self.set_grant(grant, scope != "denied")

    def revoke_policy(self, module=None):
        with self.state.get_lock():
            keep = set()
            for index, grant in enumerate(GRANTS):
                if module is None or module == OWNERS[grant]:
                    self.set_grant(grant, False)
                    self.permanent[index] = False
                elif self.permanent[index]:
                    keep.add(grant)
            self.write_policy(keep)

    def restore_policy(self):
        with self.state.get_lock():
            self.configure({g for i, g in enumerate(GRANTS) if self.permanent[i]})

    def enabled(self, module):
        return module == "core" or bool(
            self.state[1 + len(GRANTS) + MODULES.index(module)]
        )

    def module(self, module, enabled):
        with self.state.get_lock():
            if self.enabled(module) == enabled:
                return
            self.state[1 + len(GRANTS) + MODULES.index(module)] = int(enabled)
            self.state[0] += 1
            for i, grant in enumerate(GRANTS, 1):
                if OWNERS[grant] == module:
                    self.state[i] = 0

    def set_grant(self, grant: Grant, enabled: bool):
        if grant not in OWNERS or (enabled and self.policy_problem):
            raise ValueError("permission_denied")
        with self.state.get_lock():
            self.state[0] += 1
            self.state[1 + GRANTS.index(grant)] = int(
                enabled and self.enabled(OWNERS[grant])
            )

    def configure(self, grants: set[Grant]):
        with self.state.get_lock():
            self.state[0] += 1
            for i, g in enumerate(GRANTS, 1):
                self.state[i] = int(not self.policy_problem and g in grants and self.enabled(OWNERS[g]))

    def invalidate_tickets(self):
        """Invalidate outstanding calls after a local disclosure policy was narrowed."""
        with self.state.get_lock():
            self.state[0] += 1

    def require(self, grant: Grant, epoch: int | None = None) -> int:
        with self.state.get_lock():
            current = self.state[0]
            if (
                grant not in OWNERS
                or not self.enabled(OWNERS[grant])
                or not self.state[1 + GRANTS.index(grant)]
                or (epoch is not None and current != epoch)
            ):
                raise ValueError("permission_denied")
            return current
