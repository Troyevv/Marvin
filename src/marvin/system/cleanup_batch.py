"""One approval covers one digest of exact measured targets; execution never rescans for targets."""

from contextlib import ExitStack
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import time

from marvin.core.file_plan import DirectoryIdentity, FileIdentity, FilePlan, FileStep
from marvin.core.storage import audit
from . import recycling
from .file_scope import (
    file_info,
    open_file,
    remove_or_move,
    stream_identity,
    temp_provider,
)

COLUMNS = "ordinal,path,bytes,provider,identity,parent,physical"


def encoded(values):
    return (
        json.dumps(tuple(values), ensure_ascii=True, separators=(",", ":")).encode()
        + b"\n"
    )


def prepare(files, ops, key, scan, epoch, scope_id=None):
    root, selection = files.scope.current(scope_id)

    def build(oid, profile, expires):
        def snapshot(db):
            files.check("system_file_changes", epoch)
            files.check("system_file_metadata", epoch)
            if not db.execute(
                "SELECT 1 FROM file_scans WHERE id=? AND selection=?", (scan, selection)
            ).fetchone():
                raise ValueError("source_unavailable")
            rows = db.execute(
                "SELECT path,bytes,provider,identity,NULL FROM file_entries WHERE scan=? AND provider IS NOT NULL ORDER BY path",
                (scan,),
            )
            return manifest(
                db, files, oid, profile, root, selection, expires, key, "scan", rows
            )

        return files.store.run(snapshot)

    return ops.prepare_provider(
        "file_changes", key, ["cleanup_batch", scan, selection], build, epoch
    )


def manifest(db, files, oid, profile, root, selection, expires, key, source, rows):
    @lru_cache(maxsize=256)
    def anchor(parent):
        with files.scope.pinned(parent, selection, directory=True) as directory:
            st = directory.stat()
            return DirectoryIdentity(path=parent, device=st.st_dev, inode=st.st_ino)

    hasher = sha256()
    count = total = 0

    def values():
        nonlocal count, total
        for path, size, provider, identity, physical in rows:
            parent = anchor(str(Path(path).parent))
            row = (
                count,
                path,
                size,
                provider,
                identity,
                parent.model_dump_json(),
                physical,
            )
            hasher.update(encoded(row))
            count += 1
            total += size
            yield (oid, *row)

    db.executemany(
        "INSERT INTO cleanup_targets(operation_id,"
        + COLUMNS
        + ") VALUES(?,?,?,?,?,?,?,?)",
        values(),
    )
    if not count:
        raise ValueError("source_unavailable")
    db.execute("INSERT INTO file_material(operation_id,ordinal) VALUES(?,0)", (oid,))
    step = FileStep(
        method="cleanup_batch",
        path=".",
        before=None,
        bytes=total,
        cleanup_source=source,
        manifest_hash=hasher.hexdigest(),
        target_count=count,
    )
    return FilePlan(
        operation_id=oid,
        profile=profile,
        selection=selection,
        scope=str(root),
        directories=(anchor("."),),
        steps=(step,),
        expires=expires,
        idempotency_key=key,
        risk="irreversible_files",
        reversible=False,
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


def interrupted(store, operation_id):
    # A missing receipt is ambiguous. Never retry a destructive target on restart.
    def record(db):
        db.execute(
            "UPDATE cleanup_targets SET outcome='unknown',reason='interrupted' WHERE operation_id=? AND outcome='intent'",
            (operation_id,),
        )
        db.execute(
            "UPDATE cleanup_targets SET outcome='not_started',reason='interrupted' WHERE operation_id=? AND outcome IS NULL",
            (operation_id,),
        )

    store.run(record)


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

    with ExitStack() as stack:
        verified = stack.enter_context(
            tempfile.TemporaryFile(dir=files.store.path.parent)
        )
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
        bin_items = {}
        if step.cleanup_source == "recycle_bin":
            stack.enter_context(recycling.apartment())
            for original, physical, item in recycling.contents(Path(plan.scope)):
                authorize()
                bin_items[(original, physical)] = item
        verified.seek(0)
        for line in verified:
            i, rel, size, provider, identity, parent, physical = json.loads(line)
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
                    ):
                        raise ValueError("stale_target")
                    if physical:
                        entry = bin_items.get((path, Path(physical)))
                        if not entry or step.cleanup_source != "recycle_bin":
                            raise ValueError("stale_target")
                        target = Path(physical)
                    else:
                        if (
                            temp_provider(path, expected.modified_ns / 1e9, time.time())
                            != provider
                        ):
                            raise ValueError("stale_target")
                        target = path
                    with open_file(
                        target, delete_access=not physical, shell=bool(physical)
                    ) as handle:
                        if stream_identity(handle) != expected:
                            raise ValueError("stale_target")
                        mark(i, "intent")
                        files.core.run(audit, f"cleanup.{i}.intent", oid)

                        def effect():
                            nonlocal intended
                            authorize()
                            if file_info(target) != expected:
                                raise ValueError("stale_target")
                            intended = True

                        if physical:
                            recycling.delete_shell(target, False, effect, None, entry)
                        else:
                            authorize()
                            intended = True
                            remove_or_move(handle, target, None)
                    if os.path.lexists(target):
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
                    reason = str(exc)
                    mark(i, "skipped", reason)
                    files.store.run(
                        lambda db: db.execute(
                            "UPDATE cleanup_targets SET outcome='not_started',reason=? WHERE operation_id=? AND outcome IS NULL",
                            (reason, oid),
                        )
                    )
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
