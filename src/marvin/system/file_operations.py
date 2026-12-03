"""Plan and execute explicit per-file changes under a locally selected root."""
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import stat
import time
from typing import Annotated, Literal

from pydantic import Field

from marvin.core.config import Model
from marvin.core.file_plan import FileAction, FileIdentity, FilePlan, FileStep, ShortPath
from . import recycling
from .file_scope import file_info, open_file, remove_or_move, stamp, temp_provider

TEXT_LIMIT = 65536
TEXT_TYPES = {".txt", ".md", ".csv", ".log", ".json", ".yaml", ".yml", ".xml"}
REVERSIBLE = {"create_text", "replace_text", "copy", "move"}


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
    def __init__(self, scope, store, check):
        self.scope, self.store, self.check = scope, store, check

    def authorize(self, plan, epoch):
        self.check("system_file_changes", epoch)
        if self.scope.selection != plan.selection or str(self.scope.root) != plan.scope:
            raise ValueError("stale_target")

    def build_step(self, change, token):
        method = change.method
        writes = method in ("create_text", "replace_text")
        if writes != (change.text is not None) or (method in ("move", "copy")) != (change.destination is not None):
            raise ValueError("invalid_argument")
        data = change.text.encode("utf-8") if writes else None
        with self.scope.pinned(change.path, token) as path:
            if writes and (path.suffix.lower() not in TEXT_TYPES or len(data)>TEXT_LIMIT):
                raise ValueError("invalid_argument")
            if method == "create_text":
                absent(path)
                before = None
            else:
                before = file_info(path)
            if method == "replace_text" and before.size > TEXT_LIMIT:
                raise ValueError("invalid_argument")
            if change.destination:
                with self.scope.pinned(change.destination, token) as dest:
                    absent(dest)
            return FileStep(method=method, path=change.path, destination=change.destination,
                            before=before, content_hash=digest(data) if writes else None,
                            bytes=len(data) if writes else before.size), data

    def prepare(self, ops, key, changes, epoch, *, scan=None, empty=False):
        root, token = self.scope.current()
        if not changes and not empty:
            raise ValueError("invalid_argument")
        def build(oid, profile, expires):
            self.check("system_file_changes", epoch)
            items = []
            if empty:
                with recycling.apartment():
                    for original, binpath in recycling.contents(root):
                        rel = str(original.relative_to(root))
                        if self.scope.blocked(original):
                            continue
                        before = file_info(binpath)
                        items.append((FileStep(method="empty_recycle", path=rel, before=before,
                                      recycle_item=str(binpath), bytes=before.size), None))
                        if len(items) > 32:
                            raise ValueError("queue_full")
            else:
                for change in changes:
                    step, data = self.build_step(change, token)
                    if scan:
                        row = self.store.run(lambda db: db.execute("""SELECT identity,provider FROM file_entries
                            JOIN file_scans ON file_scans.id=scan WHERE scan=? AND path=? AND selection=?""",
                            (scan, change.path, token)).fetchone())
                        if not row or not row[1] or FileIdentity.model_validate_json(row[0]) != step.before:
                            raise ValueError("stale_target")
                        if not temp_provider(root/change.path, step.before.modified_ns/1e9, time.time()):
                            raise ValueError("stale_target")
                    items.append((step, data))
            return self.save_plan(items, root, token, oid, profile, expires, key)
        fingerprint = [token, scan, empty, [digest(c.model_dump_json().encode()) for c in changes]]
        return ops.prepare_provider("file_changes", key, fingerprint, build, epoch)

    def save_plan(self, items, root, token, oid, profile, expires, key, parent=None):
        if not items:
            raise ValueError("source_unavailable")
        paths = [os.path.normcase(p) for step,_ in items for p in (step.recycle_item or step.path, step.destination) if p]
        if len(set(paths)) != len(paths):
            raise ValueError("conflict")
        reversible = all(step.method in REVERSIBLE for step,_ in items) and parent is None
        permanent = any(step.method in ("empty_recycle", "delete") for step,_ in items)
        plan = FilePlan(operation_id=oid, profile=profile, selection=token, scope=str(root),
                        steps=tuple(s for s,_ in items), expires=expires, idempotency_key=key,
                        risk="irreversible_files" if permanent else "files", reversible=reversible,
                        rollback_of=parent)
        self.store.run(lambda db: db.executemany("INSERT INTO file_material(operation_id,ordinal,content) VALUES(?,?,?)",
                                                  ((oid,i,data) for i,(_,data) in enumerate(items))))
        return plan

    def apply(self, plan, index, authorize):
        step = plan.steps[index]
        # Distinguish failures before the first external effect from uncertain post-effect outcomes.
        started = False
        def effect():
            nonlocal started
            authorize()
            started = True
        outcome, detail, after, estimated = "applied", None, None, 0
        baseline = free(plan.scope)
        try:
            with ExitStack() as stack:
                if step.method == "empty_recycle":
                    stack.enter_context(recycling.apartment())
                    path = next((p for orig,p in recycling.contents(Path(plan.scope))
                                if str(p)==step.recycle_item and orig == Path(plan.scope)/step.path), None)
                    if not path:
                        raise ValueError("stale_target")
                else:
                    path = stack.enter_context(self.scope.pinned(step.path, plan.selection))
                dest = stack.enter_context(self.scope.pinned(step.destination, plan.selection)) if step.destination else None
                if dest:
                    absent(dest)
                create = step.method == "create_text"
                writes = create or step.method == "replace_text"
                shell = step.method in ("recycle", "empty_recycle")
                data = None
                if writes:
                    data = self.store.run(lambda db: db.execute(
                        "SELECT content FROM file_material WHERE operation_id=? AND ordinal=?",
                        (plan.operation_id,index)).fetchone())[0]
                    if data is None or digest(data) != step.content_hash:
                        raise ValueError("conflict")
                authorize()
                if create:
                    absent(path)
                    effect()
                stream = stack.enter_context(open_file(path, create=create, write=writes, shell=shell,
                                             delete_access=step.method in ("delete","move")))
                if not create and stamp(os.fstat(stream.fileno())) != step.before:
                    raise ValueError("stale_target")
                if writes:
                    old = stream.read(TEXT_LIMIT+1) if not create else None
                    if old is not None:
                        if len(old)>TEXT_LIMIT:
                            raise ValueError("stale_target")
                        old.decode("utf8")
                        self.store.run(lambda db: db.execute("UPDATE file_material SET original=? WHERE operation_id=? AND ordinal=?",
                                                   (old,plan.operation_id,index)))
                    effect()
                    stream.seek(0)
                    stream.write(data)
                    stream.truncate()
                    os.fsync(stream.fileno())
                    stream.seek(0)
                    if digest(stream.read(TEXT_LIMIT+1)) != step.content_hash:
                        raise ValueError("needs_review")
                    after = stamp(os.fstat(stream.fileno()))
                elif step.method == "copy":
                    effect()
                    target = stack.enter_context(open_file(dest, write=True, create=True))
                    while block := stream.read(1024*1024):
                        authorize()
                        target.write(block)
                    os.fsync(target.fileno())
                    after = stamp(os.fstat(target.fileno()))
                    if after.size != step.before.size:
                        raise ValueError("needs_review")
                elif shell:
                    if step.method == "recycle":
                        stack.enter_context(recycling.apartment())
                    if file_info(path) != step.before:
                        raise ValueError("stale_target")
                    effect()
                    recycling.delete_shell(path, step.method == "recycle")
                else:
                    effect()
                    remove_or_move(stream, path, dest)
            # Windows commits deletion / last-write time on the last handle close.
            if step.method in ("delete","move","recycle","empty_recycle"):
                absent(path)
            if step.method in REVERSIBLE:
                result_path = dest or path
                observed = file_info(result_path)
                expected = step.before if step.method == "move" else after
                if (observed.device, observed.inode, observed.size) != (expected.device, expected.inode, expected.size):
                    raise ValueError("needs_review")
                if writes:
                    with open_file(result_path) as check_file:
                        if digest(check_file.read(TEXT_LIMIT+1)) != step.content_hash:
                            raise ValueError("needs_review")
                after = observed
            estimated = step.bytes if step.method in ("delete","empty_recycle") else 0
        except Exception as exc:
            code = getattr(exc,"winerror",None) or (exc.args[0] if exc.args else None)
            if code in (32,33):
                outcome, detail = "skipped", "locked"
            elif not started and isinstance(exc,(ValueError,OSError)) or not started and isinstance(code,int):
                reason = str(exc)
                if reason in ("cancelled","permission_denied","expired_plan") and isinstance(exc,ValueError):
                    raise
                outcome, detail = "skipped", reason if reason in ("stale_target","conflict") else "unavailable"
            else:
                outcome, detail = "error", "needs_review"
        end = free(plan.scope)
        self.store.run(lambda db: db.execute("""UPDATE file_material SET outcome=?,reason=?,after_identity=?,
              estimated=?,free_delta=? WHERE operation_id=? AND ordinal=?""",
              (outcome,detail,after.model_dump_json() if after else None,estimated,
               end-baseline if end is not None and baseline is not None else None,plan.operation_id,index)))
        if detail == "needs_review":
            raise ValueError("needs_review")
        return outcome

    def reconcile(self, plan, index):
        step = plan.steps[index]
        try:
            with self.scope.pinned(step.path,plan.selection) as path:
                return "before" if file_info(path)==step.before else "other"
        except (ValueError,OSError):
            return "unknown"

    def rollback(self, ops, op, key, epoch):
        if op.plan.rollback_of or op.state not in ("succeeded","partially_succeeded","cancelled"):
            raise ValueError("conflict")
        root, token = self.scope.current()
        self.authorize(op.plan,epoch)
        def build(oid,profile,expires):
            items = []
            for i in reversed(range(len(op.plan.steps))):
                step = op.plan.steps[i]
                if op.steps[i] != "applied" or step.method not in REVERSIBLE:
                    continue
                row = self.store.run(lambda db: db.execute("SELECT original,after_identity FROM file_material WHERE operation_id=? AND ordinal=?",
                                                           (op.plan.operation_id,i)).fetchone())
                if not row or not row[1]:
                    raise ValueError("needs_review")
                path = step.destination or step.path
                method = {"copy":"delete","create_text":"delete","move":"move","replace_text":"replace_text"}[step.method]
                item = Change(method=method,path=path,destination=step.path if method=="move" else None,
                              text=bytes(row[0]).decode() if method=="replace_text" else None)
                reverse, data = self.build_step(item,token)
                if reverse.before != FileIdentity.model_validate_json(row[1]):
                    raise ValueError("stale_target")
                items.append((reverse,data))
            return self.save_plan(items,root,token,oid,profile,expires,key,op.plan.operation_id)
        return ops.prepare_provider("file_changes",key,["rollback",op.plan.operation_id],build,epoch)
