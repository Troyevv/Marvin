"""One durable queue per local profile. Jobs never accept paths or commands."""

import asyncio
import json
from pathlib import Path
from uuid import uuid4

import pysqlite3

from .models import now
from .storage import audit

DB_ORDER = ("edgpt", "system", "core")
KINDS = ("verify_storage", "backup")


class Jobs:
    def __init__(self, stores, profile: Path):
        self.stores, self.profile = stores, profile
        self.owner = profile.name
        self.core = stores["core"]
        self.wake = asyncio.Event()
        self.stopping = False
        self.worker = None
        self.operations = None

    def submit(self, kind, key, authorize=None):
        if kind not in KINDS:
            raise ValueError("unsupported")

        def insert(db):
            if authorize:
                authorize()
            old = db.execute(
                "SELECT id,kind FROM jobs WHERE owner=? AND request_key=?",
                (self.owner, key),
            ).fetchone()
            if old:
                if old["kind"] != kind:
                    raise ValueError("conflict")
                return old["id"]
            if (
                db.execute(
                    "SELECT count(*) FROM jobs WHERE state IN ('running','queued')"
                ).fetchone()[0]
                >= 16
            ):
                raise ValueError("queue_full")
            job_id = uuid4().hex
            timestamp = now()
            db.execute(
                "INSERT INTO jobs(id,owner,kind,params,state,created,updated,request_key) VALUES (?,?,?,'{}','queued',?,?,?)",
                (job_id, self.owner, kind, timestamp, timestamp, key),
            )
            audit(db, "job.submit", job_id)
            return job_id

        return self.core.run(insert)

    def get(self, job_id, remote=False):
        def fetch(db):
            row = db.execute(
                "SELECT id,kind,state,checkpoint,result,error,updated,CASE WHEN kind='operation' THEN (SELECT count(*) FROM operation_steps WHERE operation_id=jobs.params) ELSE 3 END AS total FROM jobs WHERE id=? AND owner=? AND (?=0 OR request_key LIKE 'mcp-%')",
                (job_id, self.owner, remote),
            ).fetchone()
            if row is None:
                raise ValueError("source_unavailable")
            return {
                **dict(row),
                "result": json.loads(row["result"]) if row["result"] else None,
            }

        return self.core.run(fetch)

    def recent(self):
        return self.core.run(
            lambda db: [
                dict(r)
                for r in db.execute(
                    "SELECT id,kind,state,checkpoint,error,CASE WHEN kind='operation' THEN (SELECT count(*) FROM operation_steps WHERE operation_id=jobs.params) ELSE 3 END AS total FROM jobs WHERE owner=? ORDER BY created DESC LIMIT 12",
                    (self.owner,),
                )
            ]
        )

    def cancel(self, job_id, remote=False, authorize=None):
        def update(db):
            if self.operations and not remote:
                op = db.execute(
                    "SELECT id FROM operations WHERE task_id=?", (job_id,)
                ).fetchone()
                if op:
                    self.operations.cancel(op[0], authorize)
                    return
            if authorize:
                authorize()
            changed = db.execute(
                "UPDATE jobs SET cancel_requested=1,state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END,updated=? WHERE id=? AND owner=? AND (?=0 OR request_key LIKE 'mcp-%') AND state IN ('queued','running')",
                (now(), job_id, self.owner, remote),
            ).rowcount
            if changed:
                audit(db, "job.cancel", job_id)

        self.core.run(update)
        return self.get(job_id, remote)

    def recover(self, db):
        db.execute(
            "UPDATE jobs SET state='cancelled',updated=? WHERE cancel_requested=1 AND "
            "(state='queued' OR (state='running' AND kind='verify_storage'))",
            (now(),),
        )
        db.execute(
            "UPDATE jobs SET state='queued',updated=? WHERE state='running' AND kind='verify_storage'",
            (now(),),
        )
        db.execute(
            "UPDATE jobs SET state='interrupted',error='needs_review',updated=? "
            "WHERE state IN ('running','needs_review')",
            (now(),),
        )

    def claim(self, db):
        row = db.execute(
            "SELECT id,kind,checkpoint FROM jobs WHERE owner=? AND state='queued' ORDER BY created LIMIT 1",
            (self.owner,),
        ).fetchone()
        if row:
            db.execute(
                "UPDATE jobs SET state='running',updated=? WHERE id=?", (now(), row[0])
            )
            return tuple(row)

    def checkpoint(self, db, job, kind, step):
        cancelled = db.execute(
            "SELECT cancel_requested FROM jobs WHERE id=?", (job,)
        ).fetchone()[0]
        state = "running"
        result = None
        if cancelled:
            state = "cancelled"
        elif step == len(DB_ORDER):
            state = "succeeded"
            summary = (
                {"verified": DB_ORDER}
                if kind == "verify_storage"
                else {"databases": DB_ORDER, "backup_id": job}
            )
            result = json.dumps(summary)
        db.execute(
            "UPDATE jobs SET state=?,checkpoint=?,result=?,updated=? WHERE id=?",
            (state, step, result, now(), job),
        )
        if state != "running":
            audit(db, "job." + state, job)
        return state

    async def work(self):
        while not self.stopping:
            self.wake.clear()
            job = await asyncio.to_thread(self.core.run, self.claim)
            if not job:
                await self.wake.wait()
                continue
            job_id, kind, step = job
            try:
                if kind == "operation":
                    await asyncio.to_thread(self.operations.execute, job_id)
                    continue
                while not self.stopping:
                    state = await asyncio.to_thread(
                        self.core.run, self.checkpoint, job_id, kind, step
                    )
                    if state != "running":
                        break
                    store = self.stores.get(DB_ORDER[step])
                    if store is None:
                        raise ValueError("storage_unavailable")
                    if kind == "verify_storage":
                        await asyncio.to_thread(store.verify)
                    elif kind == "backup":
                        await asyncio.to_thread(
                            store.backup,
                            self.profile / "backups" / job_id / store.path.name,
                        )
                    else:
                        raise ValueError("unsupported")
                    step += 1
            except (OSError, ValueError, pysqlite3.Error) as exc:
                error = type(exc).__name__
                await asyncio.to_thread(
                    self.core.run,
                    lambda db, error=error, job_id=job_id: db.execute(
                        "UPDATE jobs SET state='failed',error=?,updated=? WHERE id=?",
                        (error, now(), job_id),
                    ),
                )

    async def start(self):
        if self.operations:
            await asyncio.to_thread(self.operations.recover)
        await asyncio.to_thread(self.core.run, self.recover)
        self.worker = asyncio.create_task(self.work())

    async def stop(self):
        self.stopping = True
        self.wake.set()
        if self.worker:
            await self.worker
