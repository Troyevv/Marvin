"""Accepted Dot analyses reuse its existing durable signed-event delivery.

Only request IDs and terminal receipts enter Dot storage. Core owns the pending
work; the file tree remains in the System session's native RAM snapshot.
"""

import asyncio
import hashlib
import json
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field

from marvin.core.config import Model
from marvin.core.observations import Facts, Id, Observation, advance


KIND = "system.file_analysis_completed"
TERMINAL = {"completed", "resource_limit", "cancelled", "failed", "expired"}


class FileAnalysisFacts(Facts):
    request_id: Id
    snapshot_id: Id | None
    state: Literal["completed", "resource_limit", "cancelled", "failed", "expired"]
    completed_at: Annotated[float, Field(ge=0, allow_inf_nan=False)] | None


class RequestedFileAnalysis(Model):
    request_id: Id
    completion_event_id: Id
    state: Literal["queued", "deferred", "running", "paused", "completed", "resource_limit", "cancelled", "failed", "expired"]
    snapshot_id: Id | None = None


def requested_completion(row):
    """Only a locally accepted request may bypass unsolicited-event selection."""
    return bool(row["kind"] == KIND and row["work_request_id"] == row["subject"]
                and row["work_request_id"] and row["work_digest"])


class FileAnalysisEvents:
    def __init__(self, engine, provider):
        self.engine, self.provider = engine, provider
        self.store = engine.service.store
        self.lock = asyncio.Lock()

    def _lookup(self, source):
        return self.store.run(lambda db: db.execute(
            "SELECT * FROM significant_events WHERE provider='system' AND source_id=?", (source,)
        ).fetchone())

    def _response(self, row):
        analysis = self.provider()
        receipt = analysis.completion_receipt(row["work_request_id"]) or analysis.receipt(row["work_request_id"])
        return RequestedFileAnalysis(request_id=row["work_request_id"], completion_event_id=row["id"],
                                     state=receipt["state"], snapshot_id=receipt.get("snapshot_id"))

    async def request(self, directory, key, scope_id=None, *, correlation=None):
        from marvin.dot.proactive import permitted, policy

        async with self.lock:
            engine = self.engine
            engine.reconcile()
            sub = engine.sub
            engine.authorize(sub)
            epoch = engine.generation("dot_proactive", "system_file_metadata", "jobs")

            def guard():
                engine.authorize(sub)
                for grant in ("dot_proactive", "system_file_metadata", "jobs"):
                    engine.check(grant, epoch)

            guard()
            parent = await asyncio.to_thread(self.store.run, engine.correlated, correlation) if correlation else None
            analysis = self.provider()
            root, selection = await asyncio.to_thread(analysis.scope.current, scope_id)
            if parent:
                if parent["kind"] == KIND:
                    raise ValueError("permission_denied")
                if parent["kind"] in {"system.volume_space", "system.free_space_drop", "system.folder_growth"}:
                    facts = Observation.model_validate_json(parent["body"]).facts
                    if parent["kind"] == "system.folder_growth":
                        if selection != facts["scope_id"]:
                            raise ValueError("permission_denied")
                    elif not facts.get("drive_letter") or root.drive.upper() != facts["drive_letter"]:
                        raise ValueError("permission_denied")
                key = "episode." + parent["id"]
            key_hash = hashlib.sha256(key.encode()).hexdigest()
            source = "file-analysis." + key_hash
            fingerprint = hashlib.sha256(json.dumps(
                [directory, selection, parent["id"] if parent else None], ensure_ascii=False
            ).encode()).hexdigest()
            old = await asyncio.to_thread(self._lookup, source)
            if old:
                if old["work_digest"] != fingerprint:
                    raise ValueError("conflict")
                if old["state"] == "revoked":
                    raise ValueError("permission_denied")
                await asyncio.to_thread(engine.authorize_row, old, sub, time.time(), fresh=False)
                return await asyncio.to_thread(self._response, old)

            cfg = await asyncio.to_thread(self.store.run, policy)
            priority = parent["priority"] if parent else int("system" in cfg.priority_categories)
            if "storage" not in cfg.sources or not permitted(cfg, "system", priority, time.time()):
                raise ValueError("permission_denied")
            grant, source_grant = engine.authority("dot_proactive"), engine.authority("system_file_metadata")
            identifier = await analysis.submit(directory, "dot-" + key_hash, selection,
                                               admission="when_idle", origin="dot")

            def reserve(db):
                guard()
                if db.execute("SELECT count(*) FROM significant_events WHERE state='pending_work'").fetchone()[0] >= 128:
                    raise ValueError("queue_full")
                now, event = time.time(), uuid4().hex
                db.execute("""INSERT INTO significant_events
                    (id,provider,source_id,digest,kind,category,subject,observed,expires,body,created,
                     transition,priority,state,due,deliver_by,grant_id,source_grant,receiver,work_request_id,work_digest)
                    VALUES (?,'system',?,?,?,'system',?,?,?,?,?,'point',0,'pending_work',?,?,?,?,?,?,?)""",
                           (event, source, fingerprint, KIND, identifier, now, now + 30 * 86400,
                            json.dumps({"parent_event_id": parent["id"] if parent else None}), now,
                            now, now + 30 * 86400, grant, source_grant, sub.id, identifier, fingerprint))
                return db.execute("SELECT * FROM significant_events WHERE id=?", (event,)).fetchone()

            row = await asyncio.to_thread(self.store.run, reserve)
            # Completion can precede this Dot commit. The durable Core receipt
            # closes that race immediately; no two-database atomicity is claimed.
            await self.reconcile(identifier)
            return await asyncio.to_thread(self._response, row)

    def _complete(self, identifier, receipt):
        facts = FileAnalysisFacts.model_validate({
            "request_id": identifier, "snapshot_id": receipt.get("snapshot_id"),
            "state": receipt["state"], "completed_at": receipt.get("completed_at"),
        })

        def save(db):
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("""SELECT * FROM significant_events WHERE kind=?
                AND work_request_id=? AND state='pending_work'""", (KIND, identifier)).fetchall()
            changed = 0
            for row in rows:
                now = time.time()
                try:
                    self.engine.authorize_row(row, self.engine.sub, now, fresh=False)
                except ValueError as exc:
                    if str(exc) == "permission_denied":
                        db.execute("UPDATE significant_events SET state='revoked',grant_id=NULL WHERE id=?", (row["id"],))
                        continue
                    raise
                # The completion is a fresh receipt, even when the scan's own
                # completion time is unavailable. Never invent that source time.
                observed = datetime.fromtimestamp(now, UTC)
                body = Observation(schema_version=1, source_event_id=row["source_id"], kind=KIND,
                                   subject_id=identifier, position=int(now * 1000000), observed_at=observed,
                                   expires_at=observed + timedelta(minutes=10), transition="point", historical=False,
                                   facts=facts.model_dump(), parent_event_id=json.loads(row["body"])["parent_event_id"])
                advance(db, "system", body)
                raw = body.canonical()
                db.execute("""UPDATE significant_events SET body=?,digest=?,observed=?,expires=?,
                    state='waiting',due=?,deliver_by=? WHERE id=? AND state='pending_work'""",
                           (raw, hashlib.sha256(raw.encode()).hexdigest(), now, now + 600, now, now + 300, row["id"]))
                changed += 1
            return changed

        return self.store.run(save)

    async def completed(self, identifier, receipt):
        if receipt["state"] not in TERMINAL:
            return
        await asyncio.to_thread(self._complete, identifier, receipt)
        self.engine.signal()

    def _reconcile(self, identifier):
        if identifier:
            identifiers = [identifier]
        else:
            identifiers = self.store.run(lambda db: [row[0] for row in db.execute(
                "SELECT DISTINCT work_request_id FROM significant_events WHERE kind=? AND state='pending_work' LIMIT 128", (KIND,)
            )])
        if not identifiers:
            return
        analysis = self.provider()
        for identifier in identifiers:
            try:
                receipt = analysis.completion_receipt(identifier)
                if receipt is not None and receipt["state"] in TERMINAL:
                    self._complete(identifier, receipt)
            except ValueError as exc:
                if str(exc) == "permission_denied":
                    self.store.run(lambda db: db.execute("""UPDATE significant_events SET state='revoked',grant_id=NULL
                        WHERE kind=? AND work_request_id=? AND state='pending_work'""", (KIND, identifier)))
                elif str(exc) != "source_unavailable":
                    raise

    async def reconcile(self, identifier=None):
        """Only at acceptance, provider commit, startup or existing engine wake."""
        await asyncio.to_thread(self._reconcile, identifier)
