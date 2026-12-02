"""Session grants shared only with the native panel. A transition invalidates old tickets."""

import multiprocessing as mp
from typing import Literal

Grant = Literal["read", "image", "write", "message", "jobs", "operations", "edgpt_read"]
OWNERS = {
    "read": "core",
    "image": "desktop",
    "write": "core",
    "message": "core",
    "jobs": "core",
    "operations": "system",
    "edgpt_read": "edgpt",
}
GRANTS = tuple(OWNERS)
MODULES = ("desktop", "system", "edgpt")


class LocalAccess:
    def __init__(self):
        self.state = mp.get_context("spawn").Array(
            "q", [0] * (1 + len(GRANTS)) + [1] * len(MODULES)
        )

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
