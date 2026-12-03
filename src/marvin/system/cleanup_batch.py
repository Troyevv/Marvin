"""One approval covers one digest of exact measured targets; execution never rescans for targets."""

from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import time

from marvin.core.file_plan import DirectoryIdentity, FileIdentity, FilePlan, FileStep
from marvin.core.storage import audit
from .file_scope import open_file, remove_or_move, stream_identity, temp_provider

COLUMNS = "ordinal,path,bytes,provider,identity,parent"


def encoded(values):
    return (
        json.dumps(tuple(values), ensure_ascii=True, separators=(",", ":")).encode()
        + b"\n"
    )


def prepare(files, ops, key, scan, epoch):
    root, selection = files.scope.current()

    def build(oid, profile, expires):
        def snapshot(db):
            files.check("system_file_changes", epoch)
            files.check("system_file_metadata", epoch)
            if not db.execute(
                "SELECT 1 FROM file_scans WHERE id=? AND selection=?", (scan, selection)
            ).fetchone():
                raise ValueError("source_unavailable")
            stamped = {}
            rows = db.execute(
                "SELECT path,bytes,provider,identity FROM file_entries WHERE scan=? AND provider IS NOT NULL ORDER BY path",
                (scan,),
            )
            hasher = sha256()
            count = total = 0

            def values():
                nonlocal count, total
                for path, size, provider, identity in rows:
                    parent = str(Path(path).parent)
                    if parent not in stamped:
                        with files.scope.pinned(
                            parent, selection, directory=True
                        ) as directory:
                            st = directory.stat()
                            stamped[parent] = DirectoryIdentity(
                                path=parent, device=st.st_dev, inode=st.st_ino
                            )
                    row = (
                        count,
                        path,
                        size,
                        provider,
                        identity,
                        stamped[parent].model_dump_json(),
                    )
                    hasher.update(encoded(row))
                    count += 1
                    total += size
                    yield (oid, *row)

            db.executemany(
                "INSERT INTO cleanup_targets(operation_id,"
                + COLUMNS
                + ") VALUES(?,?,?,?,?,?,?)",
                values(),
            )
            if not count:
                raise ValueError("source_unavailable")
            db.execute(
                "INSERT INTO file_material(operation_id,ordinal) VALUES(?,0)", (oid,)
            )
            return FilePlan(
                operation_id=oid,
                profile=profile,
                selection=selection,
                scope=str(root),
                directories=tuple(stamped.values()),
                steps=(
                    FileStep(
                        method="cleanup_batch",
                        path=".",
                        before=None,
                        bytes=total,
                        manifest_hash=hasher.hexdigest(),
                        target_count=count,
                    ),
                ),
                expires=expires,
                idempotency_key=key,
                risk="irreversible_files",
                reversible=False,
            )

        return files.store.run(snapshot)

    return ops.prepare_provider(
        "file_changes", key, ["cleanup_batch", scan, selection], build, epoch
    )


def page(store, plan, offset, limit):
    if plan.action != "file_changes" or plan.steps[0].method != "cleanup_batch":
        raise ValueError("invalid_argument")

    def fetch(db):
        rows = db.execute(
            "SELECT ordinal,path,bytes,provider,outcome,reason FROM cleanup_targets WHERE operation_id=? AND ordinal>=? ORDER BY ordinal LIMIT ?",
            (plan.operation_id, offset, limit + 1),
        ).fetchall()
        counts = dict(
            db.execute(
                "SELECT coalesce(outcome,'pending'),count(*) FROM cleanup_targets WHERE operation_id=? GROUP BY outcome",
                (plan.operation_id,),
            )
        )
        return dict(
            total=plan.steps[0].target_count,
            manifest_hash=plan.steps[0].manifest_hash,
            counts=counts,
            items=[dict(r) for r in rows[:limit]],
            next_offset=rows[limit]["ordinal"] if len(rows) > limit else None,
        )

    return store.run(fetch)


def execute(files, plan, authorize):
    step = plan.steps[0]
    oid = plan.operation_id
    before = files.disk_free(plan.scope)
    applied = estimated = 0

    def mark(i, outcome, reason=None):
        files.store.run(
            lambda db: db.execute(
                "UPDATE cleanup_targets SET outcome=?,reason=? WHERE operation_id=? AND ordinal=?",
                (outcome, reason, oid, i),
            )
        )

    with tempfile.TemporaryFile(dir=files.store.path.parent) as verified:
        hasher = sha256()
        count = 0
        with files.store.reader() as db:
            for row in db.execute(
                "SELECT "
                + COLUMNS
                + " FROM cleanup_targets WHERE operation_id=? ORDER BY ordinal",
                (oid,),
            ):
                if count % 512 == 0:
                    authorize()
                if row[0] != count:
                    raise ValueError("conflict")
                line = encoded(row)
                verified.write(line)
                hasher.update(line)
                count += 1
        if count != step.target_count or hasher.hexdigest() != step.manifest_hash:
            raise ValueError("conflict")
        verified.seek(0)
        for line in verified:
            i, rel, size, provider, identity, parent = json.loads(line)
            intended = False
            try:
                authorize()
                with files.scope.pinned(rel, plan.selection) as path:
                    expected = FileIdentity.model_validate_json(identity)
                    anchor = DirectoryIdentity.model_validate_json(parent)
                    st = path.parent.stat()
                    if (st.st_dev, st.st_ino) != (
                        anchor.device,
                        anchor.inode,
                    ) or temp_provider(
                        path, expected.modified_ns / 1e9, time.time()
                    ) != provider:
                        raise ValueError("stale_target")
                    with open_file(path, delete_access=True) as source:
                        if stream_identity(source) != expected:
                            raise ValueError("stale_target")
                        mark(i, "intent")
                        files.core.run(audit, f"cleanup.{i}.intent", oid)
                        authorize()
                        intended = True
                        remove_or_move(source, path, None)
                    if os.path.lexists(path):
                        raise ValueError("needs_review")
                    applied += 1
                    estimated += size
                    mark(i, "applied")
                    files.core.run(audit, f"cleanup.{i}.applied", oid)
            except Exception as exc:
                if intended:
                    mark(i, "error", "needs_review")
                    raise ValueError("needs_review") from exc
                if isinstance(exc, ValueError) and str(exc) in (
                    "permission_denied",
                    "cancelled",
                    "expired_plan",
                ):
                    mark(i, "skipped", str(exc))
                    if not applied:
                        raise
                    break
                code = getattr(exc, "winerror", None) or (
                    exc.args[0] if exc.args else None
                )
                if not isinstance(exc, (ValueError, OSError)) and not isinstance(
                    code, int
                ):
                    raise
                mark(
                    i,
                    "skipped",
                    "locked"
                    if code in (32, 33)
                    else "stale_target"
                    if str(exc) == "stale_target"
                    else "unavailable",
                )
    outcome = "applied" if applied == count else "partial" if applied else "skipped"
    after = files.disk_free(plan.scope)
    files.store.run(
        lambda db: db.execute(
            "UPDATE file_material SET outcome=?,estimated=?,free_delta=? WHERE operation_id=? AND ordinal=0",
            (
                outcome,
                estimated,
                after - before if before is not None and after is not None else None,
                oid,
            ),
        )
    )
    return outcome
