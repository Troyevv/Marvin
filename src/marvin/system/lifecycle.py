"""Inventory and approved lifecycle plans. Core owns the journal, queue and decisions."""
import asyncio
from hashlib import sha256
import json
from threading import RLock
import time
from uuid import uuid4

from pydantic import Field

from marvin.core.config import Model
from marvin.core.file_plan import Hash
from marvin.core.lifecycle_plan import LifecyclePlan, LifecycleStep, Method
from marvin.core.models import now
from marvin.core.storage import audit

from . import lifecycle_windows as native

RISKS = {"launch": "start_program", "close": "request_close",
         "terminate": "unsaved_data_loss", "uninstall": "remove_program"}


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
        return LifecycleStep(method=method, **self.model_dump(exclude={"actions", "memory_bytes", "limitation"}))


def target(*, actions, memory_bytes=None, limitation=None, **facts):
    digest = sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()
    return Target(target_id=digest, actions=actions, memory_bytes=memory_bytes,
                  limitation=limitation, **facts)


class Inventory(Model):
    snapshot: str
    observed_at: str
    items: list[Target]
    total: int
    next_offset: int | None
    limitations: list[str] = Field(default_factory=list)


class Lifecycle:
    def __init__(self, module):
        self.module = module
        self.snapshots = {}
        self.lock = RLock()
        self.read_lock = asyncio.Lock()

    def check(self, epoch=None):
        return self.module.check("processes", epoch)

    def authorize(self, plan, epoch):
        self.check(epoch)
        self.module.probe.check("system_app_control", epoch)

    def inspect(self, plan):
        self.authorize(plan, self.check())

    async def page(self, kind, query="", offset=0, snapshot=None):
        epoch = self.check()
        if snapshot is None:
            async with self.read_lock:
                self.check(epoch)
                rows, limits = await native.inventory(kind, self.module.files.scope.private_roots)
                self.check(epoch)
                data = (uuid4().hex, now(), time.monotonic(), epoch, rows, limits)
                with self.lock:
                    self.snapshots[kind] = data
        with self.lock:
            data = self.snapshots.get(kind) if snapshot else data
            if (not data or (snapshot and data[0] != snapshot) or data[3] != epoch
                    or time.monotonic() - data[2] > 300):
                raise ValueError("stale_target")
        query = query.strip().casefold()
        matches = [r for r in data[4] if query in f"{r.name} {r.pid or ''} {r.publisher or ''}".casefold()]
        await asyncio.to_thread(self.module.jobs.core.run, audit, "system.read.lifecycle", kind)
        self.check(epoch)
        return Inventory(snapshot=data[0], observed_at=data[1], items=matches[offset:offset+20],
                         total=len(matches), next_offset=offset+20 if len(matches)>offset+20 else None,
                         limitations=data[5])

    def prepare(self, key, method, target_id):
        epoch = self.check()
        self.module.probe.check("operations", epoch)
        self.module.probe.check("system_app_control", epoch)
        kind = "processes" if method in ("close", "terminate") else "applications"

        def build(oid, profile, expires):
            with self.lock:
                data = self.snapshots.get(kind)
                if not data or data[3] != epoch or time.monotonic() - data[2] > 300:
                    raise ValueError("stale_target")
                row = next((r for r in data[4] if r.target_id == target_id), None)
            if row is None:
                raise ValueError("stale_target")
            step = row.step(method)
            native.verify(step, self.module.files.scope.private_roots)
            return LifecyclePlan(operation_id=oid, profile=profile, steps=(step,), expires=expires,
                                 idempotency_key=key, risk=RISKS[method])

        return self.module.jobs.operations.prepare_provider("application_lifecycle", key, [method,target_id], build, epoch)

    def apply(self, plan, index, authorize):
        return native.apply(plan.steps[index], self.module.files.scope.private_roots, authorize)

    def reconcile(self, plan, index):
        return native.observe(plan.steps[index])

    def discard(self, identifier):
        # The complete pre-action identity is in the manifest; no staged material.
        pass
