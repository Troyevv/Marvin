"""Local grant policy and session rights. A transition invalidates old tickets."""

import multiprocessing as mp
from pathlib import Path
from typing import Literal

from pydantic import Field

from marvin.core.config import Model, atomic_write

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


class GrantPolicy(Model):
    version: Literal[1] = 1
    allowed: list[Grant] = Field(default_factory=list)


class LocalAccess:
    def __init__(self, profile: Path | None = None):
        self.policy_file = profile / "access-policy.json" if profile else None
        self.permanent = mp.get_context("spawn").Array("b", len(GRANTS), lock=False)
        self.state = mp.get_context("spawn").Array(
            "q", [0] * (1 + len(GRANTS)) + [1] * len(MODULES)
        )

        if self.policy_file:
            try:
                policy = GrantPolicy.model_validate_json(self.policy_file.read_bytes())
            except FileNotFoundError:
                policy = GrantPolicy()
            for index, grant in enumerate(GRANTS):
                self.permanent[index] = grant in policy.allowed

    def write_policy(self, allowed):
        if self.policy_file:
            document = GrantPolicy(allowed=[g for g in GRANTS if g in allowed])
            atomic_write(self.policy_file, document.model_dump_json(indent=2).encode())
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
            self.write_policy(allowed)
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
        with self.state.get_lock():
            self.state[0] += 1
            self.state[1 + GRANTS.index(grant)] = int(
                enabled and self.enabled(OWNERS[grant])
            )

    def configure(self, grants: set[Grant]):
        with self.state.get_lock():
            self.state[0] += 1
            for i, g in enumerate(GRANTS, 1):
                self.state[i] = int(g in grants and self.enabled(OWNERS[g]))

    def invalidate_tickets(self):
        """Invalidate outstanding calls after a local disclosure policy was narrowed."""
        with self.state.get_lock():
            self.state[0] += 1

    def require(self, grant: Grant, epoch: int | None = None) -> int:
        with self.state.get_lock():
            current = self.state[0]
            if (
                not self.enabled(OWNERS[grant])
                or not self.state[1 + GRANTS.index(grant)]
                or (epoch is not None and current != epoch)
            ):
                raise ValueError("permission_denied")
            return current
