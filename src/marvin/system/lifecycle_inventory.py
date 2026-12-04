"""Inventory returned by the System module. Target IDs exclude volatile metrics."""

from dataclasses import dataclass
from hashlib import sha256
import json

from pydantic import Field

from marvin.core.config import Model
from marvin.core.file_plan import Hash
from marvin.core.lifecycle_plan import LifecycleStep, Method


class Target(Model):
    target_id: Hash
    name: str
    source: str
    identity: str
    actions: list[Method]
    executable: str | None = None
    pid: int | None = None
    created_ticks: str | None = None
    memory_bytes: int | None = None
    version: str | None = None
    publisher: str | None = None
    package_code: str | None = None
    limitation: str | None = None

    def step(self, method):
        if method not in self.actions:
            raise ValueError("unsupported")
        return LifecycleStep(
            method=method,
            **self.model_dump(exclude={"actions", "memory_bytes", "limitation"}),
        )


def target(*, actions, memory_bytes=None, limitation=None, material=None, **facts):
    digest = sha256(json.dumps([facts, material], sort_keys=True).encode()).hexdigest()
    return Target(
        target_id=digest,
        actions=actions,
        memory_bytes=memory_bytes,
        limitation=limitation,
        **facts,
    )


class Inventory(Model):
    snapshot: str
    observed_at: str
    items: list[Target]
    total: int
    next_offset: int | None
    limitations: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class Snapshot:
    identifier: str
    observed_at: str
    collected: float
    epoch: int
    rows: list[Target]
    limitations: list[str]
