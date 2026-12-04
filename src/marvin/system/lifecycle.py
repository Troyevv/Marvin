"""Inventory and approved lifecycle plans. Core owns the journal, queue and decisions."""

import asyncio
from threading import RLock
import time
from uuid import uuid4


from marvin.core.lifecycle_plan import LifecyclePlan
from marvin.core.models import now
from marvin.core.storage import audit

from . import lifecycle_windows as native
from .lifecycle_inventory import Inventory, Snapshot

RISKS = {
    "launch": "start_program",
    "close": "request_close",
    "terminate": "unsaved_data_loss",
    "uninstall": "remove_program",
}


class Lifecycle:
    def __init__(self, module):
        self.module = module
        self.snapshots = {}
        self.lock = RLock()
        self.reads = {}

    def check(self, epoch=None):
        if self.module.state != "running":
            raise ValueError("source_unavailable")
        return self.module.probe.check("system_app_inventory", epoch)

    def generation(self):
        self.check()
        return self.module.probe.access.generation("system_app_inventory")

    def authorize(self, plan, epoch):
        self.check(epoch)
        self.module.probe.check("system_app_control", epoch)

    def inspect(self, plan):
        self.authorize(plan, self.check())

    async def collect(self, kind, identifier, epoch):
        rows, limits = await native.inventory(
            kind, self.module.files.scope.private_roots
        )
        self.check(epoch)
        data = Snapshot(identifier, now(), time.monotonic(), epoch, rows, limits)
        with self.lock:
            self.snapshots[kind] = data
        return data

    async def stop(self):
        for _, _, task in self.reads.values():
            task.cancel()
        await asyncio.gather(
            *(task for _, _, task in self.reads.values()), return_exceptions=True
        )
        self.reads.clear()
        with self.lock:
            self.snapshots.clear()

    def pending(self, kind, epoch):
        read = self.reads.get(kind)
        if not read or read[2].done() or read[1] != epoch:
            identifier = uuid4().hex
            task = asyncio.create_task(self.collect(kind, identifier, epoch))
            task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
            read = self.reads[kind] = (identifier, epoch, task)
        return read

    async def refresh(self, kind):
        await self.pending(kind, self.generation())[2]

    async def page(self, kind, query="", offset=0, snapshot=None, *, panel=False):
        epoch = self.generation()
        read = self.reads.get(kind)
        if snapshot is None:
            read = self.pending(kind,epoch)
        if read and read[1] == epoch and snapshot in (None, read[0]):
            identifier, _, task = read
            if panel and not task.done():
                return {"collecting": identifier}
            data = await asyncio.shield(task)
        else:
            with self.lock:
                data = self.snapshots.get(kind)
        if (
            not data
            or (snapshot and data.identifier != snapshot)
            or data.epoch != epoch
            or time.monotonic() - data.collected > 300
        ):
            raise ValueError("stale_target")
        query = query.strip().casefold()
        matches = [
            r
            for r in data.rows
            if query in f"{r.name} {r.pid or ''} {r.publisher or ''}".casefold()
        ]
        await asyncio.to_thread(
            self.module.jobs.core.run, audit, "system.read.lifecycle", kind
        )
        self.check(epoch)
        return Inventory(
            snapshot=data.identifier,
            observed_at=data.observed_at,
            items=matches[offset : offset + 20],
            total=len(matches),
            next_offset=offset + 20 if len(matches) > offset + 20 else None,
            limitations=data.limitations,
        )

    async def process_page(self, query, offset, order):
        epoch = self.generation()
        monitor = self.module.monitor
        monitor.want_processes = time.monotonic() + 5
        if not monitor.rows:
            monitor.wake.set()
        snap = self.snapshots.get("processes")
        if not snap or snap.epoch != epoch or time.monotonic() - snap.collected >= 8:
            response = await self.page("processes", panel=True)
            if isinstance(response, dict):
                return response
            snap = self.snapshots["processes"]
        query = query.strip().casefold()
        items = []
        for target in snap.rows:
            if query not in f"{target.name} {target.pid}".casefold():
                continue
            values = monitor.process_metrics(target.pid, target.created_ticks)
            items.append(target.model_dump() | values)
        if order != "name":
            metric = "memory_bytes" if order == "ram" else order
            items.sort(key=lambda r: (-(r.get(metric) if r.get(metric) is not None else -1), r["name"], r["pid"]))
        self.check(epoch)
        return dict(snapshot=snap.identifier, observed_at=snap.observed_at, items=items[offset:offset+20],
                    total=len(items), next_offset=offset+20 if offset+20<len(items) else None,
                    limitations=snap.limitations)

    def prepare(self, key, method, target_id):
        epoch = self.check()
        self.module.probe.check("operations", epoch)
        self.module.probe.check("system_app_control", epoch)
        kind = "processes" if method in ("close", "terminate") else "applications"

        def build(oid, profile, expires):
            with self.lock:
                data = self.snapshots.get(kind)
                if (
                    not data
                    or data.epoch != self.generation()
                    or time.monotonic() - data.collected > 300
                ):
                    raise ValueError("stale_target")
                row = next((r for r in data.rows if r.target_id == target_id), None)
            if row is None:
                raise ValueError("stale_target")
            step = row.step(method)
            native.verify(step, self.module.files.scope.private_roots)
            return LifecyclePlan(
                operation_id=oid,
                profile=profile,
                steps=(step,),
                expires=expires,
                idempotency_key=key,
                risk=RISKS[method],
            )

        return self.module.jobs.operations.prepare_provider(
            "application_lifecycle", key, [method, target_id], build, epoch
        )

    def apply(self, plan, index, authorize):
        return native.apply(
            plan.steps[index], self.module.files.scope.private_roots, authorize
        )

    def reconcile(self, plan, index):
        return native.observe(plan.steps[index])

    def discard(self, identifier):
        # The complete pre-action identity is in the manifest; no staged material.
        pass
