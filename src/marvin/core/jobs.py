"""One durable queue per local profile. Jobs never accept paths or commands."""

import asyncio
import json
from pathlib import Path
from uuid import uuid4

import pysqlite3

from .models import now
from .storage import audit

KINDS = ("verify_storage", "backup")


class ProviderDeferred(Exception):
    """A trusted provider yielded its lane; its durable request remains queued."""


class Jobs:
    def __init__(self, stores, profile: Path):
        self.stores, self.profile = stores, profile
        self.databases = tuple(sorted(stores, key=lambda name: ({"edgpt": 0, "system": 1, "core": 2}.get(name, 3), name)))
        self.owner = profile.name
        self.core = stores["core"]
        self.wake = asyncio.Event()
        self.activity = None
        self.stopping = False
        self.recovered = False
        self.worker = None
        self.operations = None
        self.codex_completed = None
        self.observation_committed = None
        self.handlers = {}
        self.inspection_checks = {}
        self.provider_worker = None
        self.file_worker = None
        self.admission_checks = {}
        self.file_handlers = set()

    def observe(self, identifier, outcome):
        if self.activity is not None:
            self.activity.record("task", identifier, outcome)

    def register_handler(self, kind, execute, *, inspect=None, admit=None, file_analysis=False):
        """Bind a trusted async execute(job_id, plan, progress) at composition time."""
        if kind in (*KINDS, "operation", "codex", "edgpt_import") or kind in self.handlers:
            raise ValueError("conflict")
        self.handlers[kind] = execute
        if inspect:
            self.inspection_checks[kind] = inspect
        if admit:
            self.admission_checks[kind] = admit
        if file_analysis:
            self.file_handlers.add(kind)

    def provider_request(self, kind, identifier):
        """Trusted provider projection; the owner still authorizes its own scope."""
        def read(db):
            row = db.execute("SELECT id,params,state,result,error,cancel_requested FROM jobs "
                             "WHERE owner=? AND kind=? AND id=?", (self.owner, kind, identifier)).fetchone()
            if row is None:
                raise ValueError("source_unavailable")
            return {**dict(row), "plan": json.loads(row["params"]),
                    "result": json.loads(row["result"]) if row["result"] else None}
        # Scoped Dot authorization also runs while holding its own inbox lock.
        # A fresh WAL reader avoids reversing the Core -> Dot lock order used
        # by message publication. Materialize everything before closing it.
        with self.core.reader() as db:
            db.row_factory = pysqlite3.Row
            return read(db)

    def _provider_visible(self, row):
        check = self.inspection_checks.get(row["kind"])
        if check:
            try:
                check(json.loads(row["params"]))
            except (ValueError, OSError):
                return False
        return True

    def submit_provider(self, kind, key, plan, authorize, *, reuse_active=False):
        if kind not in self.handlers or not isinstance(plan, list) or not plan:
            raise ValueError("unsupported")
        return self._submit(kind, key, plan, authorize, reuse_active=reuse_active)

    def resume_provider(self, kind, plan, since):
        """Reopen only the latest approved read after recover() or a normal shutdown."""

        def resume(db):
            row = db.execute(
                "SELECT id,state,created,cancel_requested FROM jobs WHERE owner=? AND kind=? AND params=? "
                "ORDER BY rowid DESC LIMIT 1",
                (self.owner, kind, json.dumps(plan, sort_keys=True)),
            ).fetchone()
            if not row or row[1] not in ("queued", "interrupted"):
                return
            valid = since <= row[2] <= now() and not row[3]
            db.execute(
                "UPDATE jobs SET state=?,error=?,updated=? WHERE id=?",
                ("queued" if valid else "cancelled", None if valid else "snapshot_expired", now(), row[0]),
            )
            audit(db, "job.resume" if valid else "job.cancel", row[0])

        self.core.run(resume)

    def cancel_provider(self, kind, *, preserve=None):
        """Withdraw queued and running reads when their trusted provider stops."""
        if kind not in self.handlers:
            return
        def withdraw(db):
            rows = db.execute("UPDATE jobs SET cancel_requested=1,updated=?,"
                              "state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END "
                              "WHERE owner=? AND kind=? AND cancel_requested=0 "
                              "AND state IN ('queued','running') AND params<>? RETURNING id",
                              (now(), self.owner, kind, json.dumps(preserve, sort_keys=True))).fetchall()
            for (identifier,) in rows:
                audit(db, "job.cancel", identifier)
        self.core.run(withdraw)
        if self.observation_committed:
            self.observation_committed()

    def submit(self, kind, key, authorize=None):
        if kind not in KINDS:
            raise ValueError("unsupported")

        return self._submit(kind, key, self.databases, authorize)

    def _active_provider(self, db, kind, params):
        # A profile has one writer. An opt-in panel submit claims or reuses work
        # under that same Store lock, including two overlapping panel requests.
        return db.execute(
            """SELECT id FROM jobs WHERE owner=? AND kind=? AND params=?
               AND state IN ('running','queued') ORDER BY rowid DESC LIMIT 1""",
            (self.owner, kind, params),
        ).fetchone()

    def provider_status(self, kind, plan, identifier=None):
        """Private local projection, confined to the same owner and complete provider plan."""
        params = json.dumps(plan, sort_keys=True)

        def read(db):
            target = identifier
            if not target:
                active = self._active_provider(db, kind, params)
                if not active:
                    return None
                target = active["id"]
            row = db.execute(
                """SELECT id AS job, CASE WHEN cancel_requested AND state='running'
                       THEN 'cancelling' ELSE state END AS state, error
                   FROM jobs WHERE id=? AND owner=? AND kind=? AND params=?""",
                (target, self.owner, kind, params),
            ).fetchone()
            if row is None:
                raise ValueError("source_unavailable")
            return dict(row)

        return self.core.run(read)

    def _submit(self, kind, key, plan, authorize, *, reuse_active=False):
        params = json.dumps(plan, sort_keys=True)
        def insert(db):
            if authorize:
                authorize()
            old = db.execute(
                "SELECT id,kind,params FROM jobs WHERE owner=? AND request_key=?",
                (self.owner, key),
            ).fetchone()
            if old:
                if old["kind"] != kind or (kind in self.handlers and old["params"] != params):
                    raise ValueError("conflict")
                return old["id"]
            if reuse_active:
                active = self._active_provider(db, kind, params)
                if active:
                    return active["id"]
            if (
                db.execute(
                    "SELECT count(*) FROM jobs WHERE kind<>'edgpt_import' AND state IN ('running','queued')"
                ).fetchone()[0]
                >= 16
            ):
                raise ValueError("queue_full")
            job_id = uuid4().hex
            timestamp = now()
            db.execute(
                "INSERT INTO jobs(id,owner,kind,params,state,created,updated,request_key) VALUES (?,?,?,?,'queued',?,?,?)",
                (job_id, self.owner, kind, params, timestamp, timestamp, key),
            )
            audit(db, "job.submit", job_id)
            return job_id

        return self.core.run(insert)

    def import_progress(self, job, source, done, total, state, error=None):
        """Mirror the collector's progress. EDGPT offsets are authoritative on recovery."""
        result = (
            json.dumps({"source_id": source, "store": "edgpt.sqlite"})
            if state == "succeeded"
            else None
        )
        timestamp = now()

        def update(db):
            db.execute(
                """INSERT INTO jobs(id,owner,kind,params,state,checkpoint,result,error,created,updated)
                   VALUES(?,?,'edgpt_import',?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET params=excluded.params,state=excluded.state,
                   checkpoint=excluded.checkpoint,result=excluded.result,error=excluded.error,
                   updated=excluded.updated WHERE jobs.state<>'succeeded' AND
                   (jobs.state,jobs.params,jobs.checkpoint,jobs.error) IS NOT
                   (excluded.state,excluded.params,excluded.checkpoint,excluded.error)""",
                (
                    job,
                    self.owner,
                    str(total),
                    state,
                    done,
                    result,
                    error,
                    timestamp,
                    timestamp,
                ),
            )
            return db.execute("SELECT state FROM jobs WHERE id=?", (job,)).fetchone()[0]

        return self.core.run(update)
    def find_codex(self, key, digest):
        row = self.core.run(lambda db: db.execute(
            "SELECT id,params FROM jobs WHERE owner=? AND request_key=? AND kind='codex'",
            (self.owner, "codex-" + key)).fetchone())
        if row:
            params = json.loads(row["params"])
            if params["digest"] != digest:
                raise ValueError("conflict")
            return {"task_id": row["id"], "session_id": params["session"]}

    def reserve_codex(self, key, digest, session, authorize):
        def insert(db):
            authorize()
            if db.execute("SELECT count(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[0] >= 16:
                raise ValueError("queue_full")
            identifier, stamp = uuid4().hex, now()
            db.execute("INSERT INTO jobs(id,owner,kind,params,state,created,updated,request_key) "
                       "VALUES (?,?,'codex',?,'running',?,?,?)", (identifier, self.owner,
                       json.dumps({"session": session, "digest": digest}), stamp, stamp, "codex-" + key))
            audit(db, "job.submit", identifier)
            return {"task_id": identifier, "session_id": session}
        result = self.core.run(insert)
        self.observe(result["task_id"], "running")
        return result

    def finish_codex(self, identifier, state, error, context=None):
        def finish(db):
            changed = db.execute("UPDATE jobs SET state=?,error=?,checkpoint=?,result=?,updated=? WHERE id=? AND "
                       "owner=? AND kind='codex' AND state='running'", (state, error, int(state == "succeeded"),
                       json.dumps(context) if context else None, now(), identifier, self.owner))
            if changed.rowcount and state == "succeeded" and self.codex_completed:
                self.codex_completed(db, identifier)
            audit(db, "job." + state, identifier)
            return changed.rowcount
        if self.core.run(finish):
            self.observe(identifier, state)
        if self.observation_committed:
            self.observation_committed()

    def linked_operation(self, job_id):
        return (
            self.core.run(
                lambda db: db.execute(
                    "SELECT id FROM operations WHERE task_id=? AND owner=?",
                    (job_id, self.operations.profile),
                ).fetchone()
            )
            if self.operations
            else None
        )

    def get(self, job_id, remote=False, operation_access=None):
        linked = self.linked_operation(job_id)
        if remote and linked:
            if operation_access is None:
                raise ValueError("permission_denied")
            operation_access()
            self.operations.get(linked[0], remote=True)
            remote = False

        def fetch(db):
            row = db.execute(
                "SELECT id,kind,params,state,checkpoint,result,error,updated,CASE WHEN kind='operation' THEN (SELECT count(*) FROM operation_steps WHERE operation_id=jobs.params) WHEN kind='codex' THEN 1 WHEN kind='edgpt_import' THEN CAST(params AS INTEGER) WHEN state='succeeded' THEN checkpoint WHEN json_valid(params) THEN json_array_length(params) ELSE 0 END AS total FROM jobs WHERE id=? AND owner=? AND (?=0 OR request_key LIKE 'mcp-%')",
                (job_id, self.owner, remote),
            ).fetchone()
            if row is None:
                raise ValueError("source_unavailable")
            if remote and not self._provider_visible(row):
                raise ValueError("permission_denied")
            return {
                **{k: row[k] for k in row.keys() if k != "params"},
                "result": json.loads(row["result"]) if row["result"] else None,
            }

        return self.core.run(fetch)

    def remote_page(self, cursor, limit, include_operations):
        def select(db):
            rows = db.execute(
                "SELECT j.rowid,j.id,j.kind,j.params,j.state,j.checkpoint,j.updated,o.id AS operation_id FROM jobs j LEFT JOIN operations o ON o.task_id=j.id AND o.owner=? WHERE j.owner=? AND j.rowid>? AND (j.request_key LIKE 'mcp-%' OR (? AND o.id IS NOT NULL AND o.kind!='windows_command')) ORDER BY j.rowid LIMIT ?",
                (
                    self.operations.profile,
                    self.owner,
                    cursor,
                    include_operations,
                    limit + 1,
                ),
            ).fetchall()
            return {
                "items": [
                    {k: r[k] for k in ("id", "kind", "state", "checkpoint", "updated")}
                    for r in rows[:limit]
                    if self._provider_visible(r) and (r["kind"] != "operation" or (
                        r["operation_id"] and include_operations
                        and self.operations.can_inspect(self.operations._view(db, r["operation_id"]))
                    ))
                ],
                "next_cursor": rows[limit - 1][0] if len(rows) > limit else None,
            }

        return self.core.run(select)

    def local_page(self, before, category):
        filters = {
            "all": "1",
            "active": "state IN ('queued','running')",
            "done": "state='succeeded'",
            "attention": "state NOT IN ('queued','running','succeeded')",
        }

        def select(db):
            rows = db.execute(
                f"""SELECT rowid,id,kind,state,checkpoint,error,updated,
                CASE WHEN kind='operation' THEN (SELECT count(*) FROM operation_steps WHERE operation_id=jobs.params)
                WHEN kind='codex' THEN 1 WHEN kind='edgpt_import' THEN CAST(params AS INTEGER) WHEN state='succeeded' THEN checkpoint WHEN json_valid(params) THEN json_array_length(params) ELSE 0 END AS total FROM jobs WHERE owner=? AND (?=0 OR rowid<?)
                AND {filters[category]} ORDER BY rowid DESC LIMIT 21""",
                (self.owner, before, before),
            ).fetchall()
            return {
                "items": [dict(row) for row in rows[:20]],
                "next": rows[19][0] if len(rows) > 20 else 0,
            }

        return self.core.run(select)

    def profile_tasks(self, include_operations):
        """Active first, then recent. Do not copy job payloads into the device link."""
        from datetime import datetime
        from typing import get_args
        from .link import TaskKind, TaskLine

        def select(db):
            rows = db.execute(
                """SELECT kind, params, state, checkpoint, updated,
                   CASE WHEN kind='operation' THEN (SELECT count(*) FROM operation_steps WHERE operation_id=jobs.params)
                        WHEN kind='edgpt_import' THEN CAST(params AS INTEGER)
                        WHEN kind IN ('verify_storage','backup') AND json_valid(params) THEN json_array_length(params)
                   END AS total
                   FROM jobs WHERE owner=? AND (? OR kind!='operation')
                   ORDER BY state IN ('running','queued') DESC, updated DESC, rowid DESC LIMIT 20""",
                (self.owner, include_operations),
            )
            result = []
            for row in rows:
                kind = row["kind"]
                if not self._provider_visible(row):
                    continue
                try:
                    if kind == "operation" and (not self.operations or not self.operations.can_inspect(
                            self.operations._view(db, row["params"]))):
                        continue
                    if kind not in get_args(TaskKind):
                        kind = "other"
                    result.append(TaskLine(kind=kind, state=row["state"], done=row["checkpoint"],
                                           total=row["total"] or None,
                                           updated=datetime.fromisoformat(row["updated"]).timestamp()))
                except (ValueError, OverflowError, OSError):
                    continue
            return result

        return self.core.run(select)

    def dashboard_counts(self):
        # The primary job and counters must describe the same profile at the same instant.
        return self.core.run(lambda db: dict(db.execute(
            """WITH primary_job AS (
                   SELECT kind, params FROM jobs WHERE owner=? AND state='running'
                   ORDER BY created, rowid LIMIT 1
               )
               SELECT count(*) FILTER (WHERE state='succeeded') AS finished,
                      count(*) FILTER (WHERE state IN ('queued','running')) AS active,
                      count(*) FILTER (WHERE state='running') AS running,
                      (SELECT kind FROM primary_job) AS primary_kind,
                      (SELECT CASE WHEN kind='system_diagnostics' AND json_valid(params)
                                   THEN json_extract(params,'$[0].category') END FROM primary_job) AS primary_category
               FROM jobs WHERE owner=?""", (self.owner, self.owner)
        ).fetchone()))

    def recent(self):
        return self.core.run(
            lambda db: [
                dict(r)
                for r in db.execute(
                    "SELECT id,kind,state,checkpoint,error,CASE WHEN kind='operation' THEN (SELECT count(*) FROM operation_steps WHERE operation_id=jobs.params) WHEN kind='codex' THEN 1 WHEN kind='edgpt_import' THEN CAST(params AS INTEGER) WHEN state='succeeded' THEN checkpoint WHEN json_valid(params) THEN json_array_length(params) ELSE 0 END AS total FROM jobs WHERE owner=? ORDER BY created DESC LIMIT 12",
                    (self.owner,),
                )
            ]
        )

    def cancel(self, job_id, remote=False, authorize=None, operation_access=None):
        linked = self.linked_operation(job_id)
        if linked:

            def check():
                if authorize:
                    authorize()
                if remote:
                    if operation_access is None:
                        raise ValueError("permission_denied")
                    operation_access()

            self.operations.cancel(linked[0], check, remote=remote)
            return self.get(job_id, remote, operation_access)

        def update(db):
            if authorize:
                authorize()
            kind = db.execute(
                "SELECT kind,params FROM jobs WHERE id=? AND owner=?", (job_id, self.owner)
            ).fetchone()
            if remote and kind and not self._provider_visible(kind):
                raise ValueError("permission_denied")
            if kind and kind[0] == "edgpt_import" and not remote:
                raise ValueError("Для приостановки сбора выключите модуль EDGPT")
            changed = db.execute(
                "UPDATE jobs SET cancel_requested=1,state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END,updated=? WHERE id=? AND owner=? AND (?=0 OR request_key LIKE 'mcp-%') AND state IN ('queued','running')",
                (now(), job_id, self.owner, remote),
            ).rowcount
            if changed:
                audit(db, "job.cancel", job_id)

        self.core.run(update)
        if self.observation_committed:
            self.observation_committed()
        return self.get(job_id, remote)

    def recover(self, db):
        db.execute("UPDATE jobs SET state='interrupted',error='snapshot_expired',updated=? "
                   "WHERE kind='system_disk_scan' AND state IN ('queued','running')", (now(),))
        db.execute("UPDATE jobs SET params=?, checkpoint=0 WHERE kind IN ('backup','verify_storage') "
                   "AND params='{}' AND (state='queued' OR (state='running' AND kind='verify_storage'))",
                   (json.dumps(self.databases),))
        db.execute(
            "UPDATE jobs SET state='cancelled',updated=? WHERE cancel_requested=1 AND "
            "(state='queued' OR (state='running' AND kind='verify_storage'))",
            (now(),),
        )
        db.execute(
            "UPDATE jobs SET state='queued',error=NULL,updated=? "
            "WHERE kind='verify_storage' AND state='interrupted' "
            "AND error='runtime_stopped' AND cancel_requested=0", (now(),)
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

    def claim(self, db, exclude=()):
        rows = db.execute(
            "SELECT id,kind,checkpoint,params FROM jobs WHERE owner=? AND state='queued' "
            "AND kind NOT IN (SELECT value FROM json_each(?)) ORDER BY created,rowid LIMIT 16",
            (self.owner, json.dumps(exclude)),
        ).fetchall()
        for row in rows:
            admit = self.admission_checks.get(row[1])
            # Admission reads cached local signals only, never waits or walks a
            # filesystem. Deferred work stays queued and does not occupy a lane.
            if admit:
                try:
                    if not admit(row[0], json.loads(row[3])):
                        continue
                except (ValueError, OSError):
                    # The provider records a revoked/expired request as failed;
                    # one bad request must not stop the queue's owner task.
                    pass
            db.execute(
                "UPDATE jobs SET state='running',updated=? WHERE id=?", (now(), row[0])
            )
            return tuple(row)

    def checkpoint(self, db, job, kind, step, databases):
        cancelled = db.execute(
            "SELECT cancel_requested FROM jobs WHERE id=?", (job,)
        ).fetchone()[0]
        state = "running"
        result = None
        if cancelled:
            state = "cancelled"
        elif step >= len(databases):
            state = "succeeded"
            summary = (
                {"verified": databases}
                if kind == "verify_storage"
                else {"databases": databases, "backup_id": job}
            )
            result = json.dumps(summary)
        elif self.stopping:
            state = "interrupted"
        db.execute(
            "UPDATE jobs SET state=?,checkpoint=?,result=?,error=?,updated=? WHERE id=?",
            (state, step, result, "runtime_stopped" if state == "interrupted" else None, now(), job),
        )
        if state != "running":
            audit(db, "job." + state, job)
        return state

    async def run_provider(self, job_id, kind, params):
        """One bounded provider lane. Cancellation also interrupts a blocked source read."""
        def cancelled(db):
            return db.execute("SELECT cancel_requested FROM jobs WHERE id=?", (job_id,)).fetchone()[0]

        async def progress(step):
            await asyncio.to_thread(self.core.run, lambda db: db.execute(
                "UPDATE jobs SET checkpoint=?,updated=? WHERE id=? AND state='running'",
                (step, now(), job_id)))

        state, error, result = "failed", None, None
        task = None
        try:
            task = asyncio.create_task(self.handlers[kind](job_id, json.loads(params), progress))
            while not task.done():
                if not task.cancelling() and (self.stopping or await asyncio.to_thread(self.core.run, cancelled)):
                    task.cancel()
                await asyncio.wait({task}, timeout=0.25)
            result = await task
            state = "succeeded"
        except asyncio.CancelledError:
            state = "cancelled"
        except ProviderDeferred:
            state = "queued"
        except Exception as exc:
            error = str(exc) if isinstance(exc, ValueError) and str(exc) in {
                "permission_denied", "source_unavailable", "timeout", "unsupported",
                "snapshot_expired", "resource_limit", "analysis_incomplete",
                "snapshot_visibility_unavailable", "ordinary_token_required",
            } else "source_unavailable"
        finally:
            # asyncio.wait does not propagate cancellation to the handler. Join
            # it before publishing a terminal state or releasing its writer lane.
            if task is not None and not task.done():
                if not task.cancelling():
                    task.cancel()
                # A handler may already be unwinding native/thread resources after
                # an earlier cancellation. Shield the join and do not deliver a
                # second cancellation while that cleanup is in progress.
                while not task.done():
                    try:
                        await asyncio.shield(task)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                await asyncio.gather(task, return_exceptions=True)
            def finish(db):
                final = "cancelled" if cancelled(db) else state
                db.execute("UPDATE jobs SET state=?,error=?,result=?,updated=? WHERE id=?",
                           (final, error if final == "failed" else None,
                            json.dumps(result) if final == "succeeded" else None, now(), job_id))
                audit(db, "job." + final, job_id)
                return final
            try:
                committed = await asyncio.to_thread(self.core.run, finish)
                self.observe(job_id, committed)
                if state != "queued" and self.observation_committed:
                    self.observation_committed()
            finally:
                if kind in self.file_handlers:
                    self.file_worker = None
                else:
                    self.provider_worker = None
                self.wake.set()

    async def run_operation(self, job_id):
        outcome = await asyncio.to_thread(self.operations.execute, job_id)
        self.observe(job_id, outcome)

    async def work(self):
        while not self.stopping:
            self.wake.clear()
            excluded = tuple(kind for kind in self.handlers if
                             (self.file_worker is not None if kind in self.file_handlers
                              else self.provider_worker is not None))
            job = await asyncio.to_thread(self.core.run, self.claim, excluded)
            if not job:
                await self.wake.wait()
                continue
            job_id, kind, step, params = job
            self.observe(job_id, "running")
            try:
                if kind in self.handlers:
                    worker = asyncio.create_task(self.run_provider(job_id, kind, params))
                    if kind in self.file_handlers:
                        self.file_worker = worker
                    else:
                        self.provider_worker = worker
                    continue
                if kind == "operation":
                    await self.run_operation(job_id)
                    continue
                databases = json.loads(params)
                if not isinstance(databases, list) or not all(isinstance(n, str) for n in databases):
                    raise ValueError("invalid_storage_plan")
                # Persist the completed step even when stop arrived during the
                # native read/backup. checkpoint decides success vs interruption
                # before another step can start.
                while True:
                    state = await asyncio.to_thread(
                        self.core.run, self.checkpoint, job_id, kind, step, databases
                    )
                    if state != "running":
                        self.observe(job_id, state)
                        break
                    store = self.stores.get(databases[step])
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
                self.observe(job_id, "failed")

    def recover_queue(self):
        if self.operations:
            self.operations.recover()
        self.core.run(self.recover)
        self.recovered = True

    async def start(self):
        if not self.recovered:
            await asyncio.to_thread(self.recover_queue)
        self.worker = asyncio.create_task(self.work())

    async def stop(self):
        self.stopping = True
        self.wake.set()
        if self.worker:
            await self.worker
        if self.provider_worker:
            await self.provider_worker
        if self.file_worker:
            await self.file_worker
