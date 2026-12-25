"""Plan and execute explicit per-file changes under a locally selected root."""

from contextlib import ExitStack
from itertools import chain, islice
from hashlib import sha256
import os
from pathlib import Path
import shutil
import stat
import time
from typing import Annotated, Literal

from pydantic import Field

from marvin.core.ordinary import ordinary_access
from marvin.core.config import Model
from marvin.core.file_plan import (
    DirectoryIdentity,
    FileIdentity,
    FilePlan,
    FileStep,
    ShortPath,
)
from . import atomic_text, cleanup_batch, recycling
from .file_tree import tree_plan
from .file_scope import (
    FileTargetDenied,
    check_add_file,
    file_info,
    stream_identity,
    open_file,
    remove_or_move,
    remove_empty_directory,
    stamp,
    temp_provider,
)

TEXT_LIMIT = 65536
TEXT_TYPES = {".txt", ".md", ".csv", ".log", ".json", ".yaml", ".yml", ".xml"}
REVERSIBLE = {
    "create_text",
    "replace_text",
    "copy",
    "move",
    "create_directory",
    "remove_empty_directory",
}


class Change(Model):
    method: Literal["create_text", "replace_text", "copy", "move", "recycle", "delete"]
    path: ShortPath
    destination: ShortPath | None = None
    text: Annotated[str, Field(max_length=TEXT_LIMIT)] | None = None


def digest(data):
    return sha256(data).hexdigest()


def absent(path):
    if os.path.lexists(path):
        raise ValueError("stale_target")


def free(path):
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


class FileOperations:
    disk_free = staticmethod(free)

    def __init__(self, scope, store, check, core, *, analysis=None):
        self.core = core
        self.scope, self.store, self.check = scope, store, check
        self.analysis = analysis

    def discard(self, identifier):
        def forget(db):
            for table in ("file_material", "cleanup_targets"):
                db.execute(f"DELETE FROM {table} WHERE operation_id=?", (identifier,))

        self.store.run(forget)

    def targets(self, plan, offset=0, limit=20):
        if plan.action != "file_changes" or plan.steps[0].method != "cleanup_batch":
            return None
        return cleanup_batch.page(self.store, plan, offset, limit)

    def preview(self, plan):
        rows = self.store.run(
            lambda db: db.execute(
                "SELECT ordinal,content FROM file_material WHERE operation_id=? ORDER BY ordinal",
                (plan.operation_id,),
            ).fetchall()
        )
        if len(rows) != len(plan.steps):
            raise ValueError("conflict")
        preview = []
        for row, step in zip(rows, plan.steps, strict=True):
            data = row["content"]
            if step.content_hash and (
                data is None or digest(data) != step.content_hash
            ):
                raise ValueError("conflict")
            preview.append(data.decode("utf8") if data is not None else None)
        return preview

    def report(self, op):
        rows = self.store.run(
            lambda db: db.execute(
                "SELECT * FROM file_material WHERE operation_id=? ORDER BY ordinal",
                (op.plan.operation_id,),
            ).fetchall()
        )
        if len(rows) != len(op.plan.steps):
            raise ValueError("needs_review")
        batch_removed = None
        if op.plan.steps[0].method == "cleanup_batch":
            batch_removed = self.store.run(
                lambda db: db.execute(
                    "SELECT coalesce(sum(bytes),0) FROM cleanup_targets WHERE operation_id=? AND outcome='applied'",
                    (op.plan.operation_id,),
                ).fetchone()[0]
            )
        return [
            dict(
                ordinal=i,
                method=step.method,
                path=step.path,
                destination=step.destination,
                outcome=row["outcome"] or op.steps[i],
                reason=row["reason"],
                estimated_removed_bytes=batch_removed
                if batch_removed is not None
                else row["estimated"] or 0,
                measured_free_delta=row["free_delta"],
            )
            for i, (step, row) in enumerate(zip(op.plan.steps, rows, strict=True))
        ]

    def inspect(self, plan):
        self.check("system_file_changes")
        if plan.steps[0].cleanup_source == "scan":
            self.check("system_file_metadata")
        root, token = self.scope.current(plan.selection)
        if token != plan.selection or str(root) != plan.scope:
            raise ValueError("permission_denied")
        with self.scope.pinned(".", token, directory=True):
            pass

    def authorize(self, plan, epoch):
        self.check("system_file_changes", epoch)
        if plan.steps[0].cleanup_source == "scan":
            self.check("system_file_metadata", epoch)
        try:
            root, _ = self.scope.current(plan.selection)
        except ValueError as exc:
            raise ValueError("stale_target") from exc
        if str(root) != plan.scope:
            raise ValueError("stale_target")

    def build_step(self, change, token):
        method = change.method
        writes = method in ("create_text", "replace_text")
        if writes != (change.text is not None) or (method in ("move", "copy")) != (
            change.destination is not None
        ):
            raise ValueError("invalid_argument")
        data = change.text.encode("utf-8") if writes else None
        with self.scope.pinned(change.path, token) as path:
            if writes and (
                path.suffix.lower() not in TEXT_TYPES or len(data) > TEXT_LIMIT
            ):
                raise ValueError("invalid_argument")
            if method == "create_text":
                absent(path)
                check_add_file(path.parent)
                before = None
            else:
                before = file_info(path)
            if method == "replace_text" and before.size > TEXT_LIMIT:
                raise ValueError("invalid_argument")
            if change.destination:
                with self.scope.pinned(change.destination, token) as dest:
                    absent(dest)
            return FileStep(
                method=method,
                path=change.path,
                destination=change.destination,
                before=before,
                content_hash=digest(data) if writes else None,
                bytes=len(data) if writes else before.size,
            ), data

    def change_steps(self, change, root, token, scan, index):
        try:
            if not scan and change.method in ("copy", "move", "delete", "recycle"):
                with self.scope.pinned(change.path, token) as path:
                    directory = stat.S_ISDIR(path.lstat().st_mode)
                if directory:
                    return tree_plan(self.scope, change, token)
            step, data = self.build_step(change, token)
        except FileTargetDenied as exc:
            exc.index = index
            raise
        except PermissionError as exc:
            denied = FileTargetDenied("filesystem")
            denied.index = index
            raise denied from exc
        except FileNotFoundError as exc:
            raise ValueError("stale_target") from exc
        if scan:
            if self.analysis is None or step.before is None:
                raise ValueError("source_unavailable")
            self.analysis.candidate(scan, token, change.path, step.before)
            if not temp_provider(root / change.path, step.before.modified_ns / 1e9, time.time()):
                raise ValueError("stale_target")
        return [(step, data)]

    @ordinary_access()
    def prepare(
        self, ops, key, changes, epoch, *, scan=None, empty=False, bin_paths=(), scope_id=None
    ):
        root, token = self.scope.current(scope_id)
        if not changes and not empty:
            raise ValueError("invalid_argument")

        def build(oid, profile, expires):
            self.check("system_file_changes", epoch)
            items = []
            if empty:
                requested = {self.scope.path(name, token) for name in bin_paths}

                def selected():
                    found = set()
                    for original, binpath, _ in recycling.contents(root):
                        if (
                            requested and original not in requested
                        ) or self.scope.blocked(original):
                            continue
                        rel = str(original.relative_to(root))
                        with self.scope.pinned(rel, token):
                            before = file_info(binpath)
                        found.add(original)
                        yield FileStep(
                            method="empty_recycle",
                            path=rel,
                            before=before,
                            recycle_item=str(binpath),
                            bytes=before.size,
                        )
                    if requested - found:
                        raise ValueError("stale_target")

                with recycling.apartment():
                    entries = selected()
                    first = list(islice(entries, 33))
                    if len(first) > 32:
                        rows = (
                            (
                                s.path,
                                s.bytes,
                                "recycle_bin",
                                s.before.model_dump_json(),
                                s.recycle_item,
                            )
                            for s in chain(first, entries)
                        )
                        return self.store.run(
                            cleanup_batch.manifest,
                            self,
                            oid,
                            profile,
                            root,
                            token,
                            expires,
                            key,
                            "recycle_bin",
                            rows,
                        )
                    items = [(s, None) for s in first]
            else:
                for index, change in enumerate(changes):
                    items.extend(self.change_steps(change, root, token, scan, index))
                    if len(items) > 32:
                        raise ValueError("queue_full")
            return self.save_plan(items, root, token, oid, profile, expires, key)

        fingerprint = [
            token,
            scan,
            empty,
            sorted(bin_paths),
            [digest(c.model_dump_json().encode()) for c in changes],
        ]
        return ops.prepare_provider("file_changes", key, fingerprint, build, epoch)

    def save_plan(self, items, root, token, oid, profile, expires, key, parent=None):
        if not items:
            raise ValueError("source_unavailable")
        if sum(len(data) for _, data in items if data) > TEXT_LIMIT:
            raise ValueError("invalid_argument")
        paths = [
            os.path.normcase(p)
            for step, _ in items
            for p in (step.recycle_item or step.path, step.destination)
            if p
        ]
        if len(set(paths)) != len(paths):
            raise ValueError("conflict")
        reversible = (
            all(step.method in REVERSIBLE for step, _ in items) and parent is None
        )
        permanent = any(step.method in ("empty_recycle", "delete") for step, _ in items)
        anchors = {}
        for step, _ in items:
            for relative in (step.path, step.destination):
                if not relative:
                    continue
                parent_dir = self.scope.path(relative, token).parent
                while not parent_dir.exists():
                    parent_dir = parent_dir.parent
                rel = str(parent_dir.relative_to(root))
                if rel in anchors:
                    continue
                with self.scope.pinned(rel, token, directory=True):
                    st = parent_dir.stat()
                    anchors[rel] = DirectoryIdentity(
                        path=rel, device=st.st_dev, inode=st.st_ino
                    )
        plan = FilePlan(
            operation_id=oid,
            profile=profile,
            selection=token,
            directories=tuple(anchors.values()),
            scope=str(root),
            steps=tuple(s for s, _ in items),
            expires=expires,
            idempotency_key=key,
            risk="irreversible_files" if permanent else "files",
            reversible=reversible,
            rollback_of=parent,
        )
        self.store.run(
            lambda db: db.executemany(
                "INSERT INTO file_material(operation_id,ordinal,content) VALUES(?,?,?)",
                ((oid, i, data) for i, (_, data) in enumerate(items)),
            )
        )
        return plan

    def planned_parents(self, plan, index, path):
        for anchor in plan.directories:
            parent = Path(plan.scope) / anchor.path
            if path.is_relative_to(parent):
                current = parent.lstat()
                if (current.st_dev, current.st_ino) != (anchor.device, anchor.inode):
                    raise ValueError("stale_target")
        for i, step in enumerate(plan.steps[:index]):
            if step.method != "create_directory" or not path.is_relative_to(
                Path(plan.scope) / step.path
            ):
                continue
            row = self.store.run(
                lambda db: db.execute(
                    "SELECT after_identity FROM file_material WHERE operation_id=? AND ordinal=?",
                    (plan.operation_id, i),
                ).fetchone()
            )
            if not row or not row[0]:
                raise ValueError("stale_target")
            expected = FileIdentity.model_validate_json(row[0])
            actual = (Path(plan.scope) / step.path).lstat()
            if (actual.st_dev, actual.st_ino) != (expected.device, expected.inode):
                raise ValueError("stale_target")

    def change_directory(self, step, path, effect):
        if step.method == "create_directory":
            absent(path)
            effect()
            path.mkdir()
            return stamp(path.stat())
        remove_empty_directory(path, step.before, effect)
        return None

    @ordinary_access()
    def apply(self, plan, index, authorize):
        if plan.steps[index].method == "cleanup_batch":
            return cleanup_batch.execute(self, plan, authorize)
        step = plan.steps[index]
        # Distinguish failures before the first external effect from uncertain post-effect outcomes.
        started = False

        def mark_started():
            nonlocal started
            started = True

        def effect():
            authorize()
            mark_started()

        outcome, detail, after, estimated = "applied", None, None, 0
        baseline = free(plan.scope)
        try:
            with ExitStack() as stack:
                bin_item = None
                if step.method == "empty_recycle":
                    stack.enter_context(recycling.apartment())
                    found = next(
                        (
                            (p, item)
                            for orig, p, item in recycling.contents(Path(plan.scope))
                            if str(p) == step.recycle_item
                            and orig == Path(plan.scope) / step.path
                        ),
                        None,
                    )
                    if not found:
                        raise ValueError("stale_target")
                    path, bin_item = found
                else:
                    path = stack.enter_context(
                        self.scope.pinned(step.path, plan.selection)
                    )
                dest = (
                    stack.enter_context(
                        self.scope.pinned(step.destination, plan.selection)
                    )
                    if step.destination
                    else None
                )
                self.planned_parents(plan, index, path)
                if dest:
                    self.planned_parents(plan, index, dest)
                directory_step = step.method in (
                    "create_directory",
                    "remove_empty_directory",
                )
                if directory_step:
                    after = self.change_directory(step, path, effect)
                else:
                    if dest:
                        absent(dest)
                    create = step.method == "create_text"
                    writes = create or step.method == "replace_text"
                    shell = step.method in ("recycle", "empty_recycle")
                    data = None
                    if writes:
                        data = self.store.run(
                            lambda db: db.execute(
                                "SELECT content FROM file_material WHERE operation_id=? AND ordinal=?",
                                (plan.operation_id, index),
                            ).fetchone()
                        )[0]
                        if data is None or digest(data) != step.content_hash:
                            raise ValueError("conflict")
                    authorize()
                    if create:
                        absent(path)
                        # CREATE_NEW can fail before creating anything. Mark the effect
                        # immediately on acquiring the handle, before further checks.
                        authorize()
                    if step.method == "replace_text":
                        stream, transaction = stack.enter_context(
                            atomic_text.source_file(path)
                        )
                    else:
                        stream = stack.enter_context(
                            open_file(
                                path,
                                create=create,
                                on_created=mark_started,
                                write=create,
                                shell=shell,
                                delete_access=step.method in ("delete", "move"),
                            )
                        )
                    if not create and stream_identity(stream) != step.before:
                        raise ValueError("stale_target")
                    if step.method == "replace_text":
                        after = atomic_text.replace(
                            self.store,
                            plan,
                            index,
                            path,
                            stream,
                            transaction,
                            data,
                            effect,
                        )
                    elif create:
                        effect()
                        stream.seek(0)
                        stream.write(data)
                        stream.truncate()
                        os.fsync(stream.fileno())
                        stream.seek(0)
                        if digest(stream.read(TEXT_LIMIT + 1)) != step.content_hash:
                            raise ValueError("needs_review")
                        after = stream_identity(stream)
                    elif step.method == "copy":
                        # Only expose the destination name after the complete copy was verified.
                        # The temporary file is exclusively owned by this plan and shares its volume.
                        temporary = dest.with_name(
                            ".marvin-copy-" + plan.operation_id + "-" + str(index)
                        )
                        authorize()
                        with open_file(
                            temporary, write=True, create=True, delete_access=True
                        ) as target:
                            published = False
                            try:
                                source_hash = sha256()
                                while block := stream.read(1024 * 1024):
                                    authorize()
                                    source_hash.update(block)
                                    target.write(block)
                                os.fsync(target.fileno())
                                target.seek(0)
                                copied_hash = sha256()
                                while block := target.read(1024 * 1024):
                                    authorize()
                                    copied_hash.update(block)
                                after = stream_identity(target)
                                if (
                                    after.size != step.before.size
                                    or source_hash.digest() != copied_hash.digest()
                                ):
                                    raise ValueError("conflict")
                                effect()
                                remove_or_move(target, temporary, dest)
                                published = True
                            finally:
                                if not published:
                                    remove_or_move(target, temporary, None)
                    elif shell:
                        if step.method == "recycle":
                            stack.enter_context(recycling.apartment())

                        def shell_precondition():
                            if file_info(path) != step.before:
                                raise ValueError("stale_target")
                            effect()

                        def matches(physical):
                            actual = file_info(physical)
                            return (actual.device, actual.inode) == (
                                step.before.device,
                                step.before.inode,
                            )

                        recycling.delete_shell(
                            path,
                            step.method == "recycle",
                            shell_precondition,
                            matches,
                            bin_item,
                        )
                    else:
                        effect()
                        remove_or_move(stream, path, dest)
            # Windows commits deletion / last-write time on the last handle close.
            if step.method in ("delete", "move", "recycle", "empty_recycle"):
                absent(path)
            if step.method in REVERSIBLE and not directory_step:
                result_path = dest or path
                observed = file_info(result_path)
                expected = step.before if step.method == "move" else after
                if (observed.device, observed.inode, observed.size) != (
                    expected.device,
                    expected.inode,
                    expected.size,
                ):
                    raise ValueError("needs_review")
                if writes:
                    with open_file(result_path) as check_file:
                        if digest(check_file.read(TEXT_LIMIT + 1)) != step.content_hash:
                            raise ValueError("needs_review")
                after = observed
            estimated = step.bytes if step.method in ("delete", "empty_recycle") else 0
        except Exception as exc:
            code = getattr(exc, "winerror", None) or (exc.args[0] if exc.args else None)
            numeric = getattr(exc, "hresult", None) or (
                code if isinstance(code, int) else None
            )
            if code in (32, 33) and not started:
                outcome, detail = "skipped", "locked"
            elif not started and isinstance(exc, PermissionError):
                outcome, detail = "skipped", "filesystem_access_denied"
            elif (
                not started
                and isinstance(exc, (ValueError, OSError))
                or not started
                and isinstance(code, int)
            ):
                reason = str(exc)
                if reason in (
                    "cancelled",
                    "permission_denied",
                    "expired_plan",
                ) and isinstance(exc, ValueError):
                    raise
                outcome, detail = (
                    "skipped",
                    reason
                    if reason in ("stale_target", "conflict", "unsupported")
                    else "unavailable",
                )
            else:
                outcome = "error"
                detail = (
                    str(exc)
                    if isinstance(exc, ValueError)
                    and str(exc)
                    in {
                        "shell_unverified",
                        "recycle_unverified",
                        "needs_review",
                        "stale_target",
                    }
                    else type(exc).__name__
                    + (f":{numeric}" if numeric is not None else "")
                )
        end = free(plan.scope)
        self.store.run(
            lambda db: db.execute(
                """UPDATE file_material SET outcome=?,reason=?,after_identity=?,
              estimated=?,free_delta=? WHERE operation_id=? AND ordinal=?""",
                (
                    outcome,
                    detail,
                    after.model_dump_json() if after else None,
                    estimated,
                    end - baseline
                    if end is not None and baseline is not None
                    else None,
                    plan.operation_id,
                    index,
                ),
            )
        )
        if outcome == "applied" and step.method == "replace_text":
            with self.scope.pinned(step.path, plan.selection) as path:
                atomic_text.clean_private(self.store, plan, index, path)
        if outcome == "error":
            raise ValueError("needs_review")
        return outcome

    @ordinary_access()
    def reconcile(self, plan, index):
        # A recovered plan retains its original grant, including beneath overlapping roots.

        step = plan.steps[index]
        if step.method == "cleanup_batch":
            cleanup_batch.interrupted(self.store, plan.operation_id)
            return "unknown"
        scope = self.scope
        try:
            self.inspect(plan)
            root, token = scope.current(plan.selection)
            target = step.destination or step.path
            with scope.pinned(target, token) as path:
                for anchor in plan.directories:
                    directory = root / anchor.path
                    if path.is_relative_to(directory):
                        current = directory.lstat()
                        if (current.st_dev, current.st_ino) != (
                            anchor.device,
                            anchor.inode,
                        ):
                            return "other"
                if step.method == "empty_recycle":
                    return "unknown"
                if not os.path.lexists(path):
                    return (
                        "after"
                        if step.method
                        in ("delete", "recycle", "remove_empty_directory")
                        else "before"
                        if step.before is None
                        else "unknown"
                    )
                if step.method in ("create_directory", "remove_empty_directory"):
                    observed = stamp(path.lstat())
                else:
                    observed = file_info(path)
                if step.method == "replace_text":
                    intent = self.store.run(
                        lambda db: db.execute(
                            "SELECT staged FROM file_replace_intent WHERE operation_id=? AND ordinal=?",
                            (plan.operation_id, index),
                        ).fetchone()
                    )
                    if intent and atomic_text.same_object(
                        observed, FileIdentity.model_validate_json(intent[0])
                    ):
                        with open_file(path) as check_file:
                            if (
                                digest(check_file.read(TEXT_LIMIT + 1))
                                == step.content_hash
                            ):
                                self.store.run(
                                    lambda db: db.execute(
                                        "UPDATE file_material SET after_identity=? WHERE operation_id=? AND ordinal=?",
                                        (
                                            observed.model_dump_json(),
                                            plan.operation_id,
                                            index,
                                        ),
                                    )
                                )
                                atomic_text.clean_private(self.store, plan, index, path)
                                return "after"
                    if observed == step.before:
                        atomic_text.clean_private(self.store, plan, index, path)
                        return "before"
                row = self.store.run(
                    lambda db: db.execute(
                        "SELECT after_identity FROM file_material WHERE operation_id=? AND ordinal=?",
                        (plan.operation_id, index),
                    ).fetchone()
                )
                if (
                    row
                    and row[0]
                    and observed == FileIdentity.model_validate_json(row[0])
                ):
                    return "after"
                return (
                    "before"
                    if observed == step.before and not step.destination
                    else "other"
                )
        except (ValueError, OSError):
            return "unknown"

    @ordinary_access()
    def rollback(self, ops, op, key, epoch):
        if op.plan.rollback_of or op.state not in (
            "succeeded",
            "partially_succeeded",
            "needs_review",
            "cancelled",
        ):
            raise ValueError("conflict")
        root, token = self.scope.current(op.plan.selection)
        self.check("system_file_changes", epoch)
        if str(root) != op.plan.scope:
            raise ValueError("permission_denied")

        def build(oid, profile, expires):
            items = []
            planned_dirs = set()
            for i in reversed(range(len(op.plan.steps))):
                step = op.plan.steps[i]
                if (
                    op.steps[i] != "applied"
                    and not (
                        op.steps[i] == "observed_after"
                        and step.method == "replace_text"
                    )
                ) or step.method not in REVERSIBLE:
                    continue
                row = self.store.run(
                    lambda db: db.execute(
                        "SELECT original,after_identity FROM file_material WHERE operation_id=? AND ordinal=?",
                        (op.plan.operation_id, i),
                    ).fetchone()
                )
                if step.method == "remove_empty_directory":
                    path = self.scope.path(step.path, token)
                    absent(path)
                    items.append(
                        (
                            FileStep(
                                method="create_directory",
                                path=step.path,
                                before=None,
                                bytes=0,
                            ),
                            None,
                        )
                    )
                    planned_dirs.add(path)
                    continue
                if not row or not row[1]:
                    raise ValueError("needs_review")
                expected = FileIdentity.model_validate_json(row[1])
                if step.method == "create_directory":
                    with self.scope.pinned(
                        step.path, token, directory=True
                    ) as directory:
                        actual = stamp(directory.stat())
                        if (actual.device, actual.inode) != (
                            expected.device,
                            expected.inode,
                        ):
                            raise ValueError("stale_target")
                    items.append(
                        (
                            FileStep(
                                method="remove_empty_directory",
                                path=step.path,
                                before=actual,
                                bytes=0,
                            ),
                            None,
                        )
                    )
                    continue
                path = step.destination or step.path
                method = {
                    "copy": "delete",
                    "create_text": "delete",
                    "move": "move",
                    "replace_text": "replace_text",
                }[step.method]
                item = Change(
                    method=method,
                    path=path,
                    destination=step.path if method == "move" else None,
                    text=bytes(row[0]).decode() if method == "replace_text" else None,
                )
                if (
                    method == "move"
                    and self.scope.path(step.path, token).parent in planned_dirs
                ):
                    with self.scope.pinned(path, token) as src:
                        reverse = FileStep(
                            method="move",
                            path=path,
                            destination=step.path,
                            before=file_info(src),
                            bytes=expected.size,
                        )
                    data = None
                else:
                    reverse, data = self.build_step(item, token)
                if reverse.before != FileIdentity.model_validate_json(row[1]):
                    raise ValueError("stale_target")
                items.append((reverse, data))
            return self.save_plan(
                items, root, token, oid, profile, expires, key, op.plan.operation_id
            )

        return ops.prepare_provider(
            "file_changes", key, ["rollback", op.plan.operation_id], build, epoch
        )
