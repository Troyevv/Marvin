"""Ephemeral grants, written only by the local control window."""

import multiprocessing as mp
from typing import Literal

Grant = Literal["read", "image", "write", "message", "jobs"]
GRANTS = ("read", "image", "write", "message", "jobs")


class LocalAccess:
    def __init__(self):
        # One epoch and one flag per grant; shared only with the spawned UI.
        self.state = mp.get_context("spawn").Array("q", 1 + len(GRANTS))

    def configure(self, grants: set[Grant]):
        with self.state.get_lock():
            self.state[0] += 1
            self.state[1:] = [int(g in grants) for g in GRANTS]

    def require(self, grant: Grant, epoch: int | None = None) -> int:
        with self.state.get_lock():
            current = self.state[0]
            if not self.state[1 + GRANTS.index(grant)] or (
                epoch is not None and current != epoch
            ):
                raise ValueError("permission_denied")
            return current
