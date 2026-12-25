"""Small independent test double for service/Operations tests on non-Windows.

Never imported by Marvin. Native tree correctness, ACLs and performance have
separate C++ and ordinary-token Windows gates. This double tests ownership,
contracts, grant changes and immutable mutation plans without a Windows DLL.
"""

import os
from collections import deque
from pathlib import Path, PureWindowsPath
import time

from marvin.system.file_scope import is_link, temp_provider
from marvin.system.native_file_snapshot import SnapshotChanged

CATEGORIES = ("other", "documents", "images", "video", "audio", "archives", "applications", "temporary")


class FakeGuard:
    def __init__(self, scope, token, directory=".", *, invalidate=None, authorize=None):
        self.scope, self.token, self.authorize = scope, token, authorize
        self.fresh, self.visibility, self.reason = True, "verified", None
        self.generation, self.closed, self.invalidations = 0, False, 0
        self.on_rows = None

    def check(self):
        self.scope.current(self.token)
        if self.authorize:
            self.authorize()
        return dict(fresh=self.fresh, visibility="unverified" if self.closed else self.visibility,
                    reason=self.reason, change_generation=self.generation)

    def begin(self):
        return self.generation if self.check()["visibility"] != "unverified" else None

    def publication_state(self, ticket):
        value = self.check()
        return value if ticket is not None and ticket == self.generation and value["visibility"] != "unverified" else None

    def end(self, ticket):
        return self.publication_state(ticket) is not None

    def revalidate_rows(self, page, prefix="."):
        if self.on_rows:
            self.on_rows(page)
        self.check()
        return page

    def close(self):
        self.closed = True


class FakeSnapshot:
    instances = []
    auto_complete = True

    def __init__(self, scope, token, *, directory=".", workers=4, memory_limit_bytes=1024**3, requested=True):
        self.scope, self.token = scope, token
        self.closed, self.close_count = False, 0
        self.state = "completed" if self.auto_complete else "running"
        self.started = time.monotonic()
        self.mode = "requested" if requested else "background"
        self.limit, self.workers = memory_limit_bytes, workers
        self.revision = 1
        self.nodes = {}
        self.query_calls = []
        root = scope.path(directory, token, metadata=True)
        pending = deque([(root, ".", None)])
        while pending:
            path, relative, parent = pending.popleft()
            if scope.blocked_metadata(path):
                continue
            info = path.stat(follow_symlinks=False)
            if is_link(info):
                continue
            is_dir = path.is_dir()
            if is_dir and scope.profile_directory(path):
                continue
            identifier = len(self.nodes)
            temporary = not is_dir and bool(temp_provider(path, info.st_mtime, time.time())) and info.st_nlink == 1
            self.nodes[identifier] = dict(node_id=identifier, parent_id=parent, file_id=str(info.st_ino),
                path=relative, directory=is_dir, complete=True, partial=False,
                temporary_candidate=temporary, logical_bytes=0 if is_dir else info.st_size,
                allocated_bytes=0 if is_dir else info.st_size, file_count=0 if is_dir else 1,
                directory_count=1 if is_dir else 0, modified_ns=info.st_mtime_ns,
                created_ns=info.st_ctime_ns, category="temporary" if temporary else "other", error=0)
            if is_dir:
                for child in sorted(path.iterdir()):
                    pending.append((child, child.name if relative == "." else relative + "\\" + child.name, identifier))
        self._aggregate()
        type(self).instances.append(self)

    def _aggregate(self):
        for row in self.nodes.values():
            if row["directory"]:
                row.update(logical_bytes=0, allocated_bytes=0, file_count=0, directory_count=1)
        for row in reversed(tuple(self.nodes.values())):
            parent = self.nodes.get(row["parent_id"])
            if parent:
                for key in ("logical_bytes", "allocated_bytes", "file_count", "directory_count"):
                    parent[key] += row[key]

    def _check(self):
        if self.closed:
            raise ValueError("snapshot_closed")
        self.scope.current(self.token)

    def status(self):
        self._check()
        row = self.nodes.get(0, dict(file_count=0, directory_count=0, logical_bytes=0, allocated_bytes=0))
        elapsed = int((time.monotonic() - self.started) * 1e9)
        return dict(state=self.state, revision=self.revision, entries=max(0, len(self.nodes)-1),
                    files=row["file_count"], directories=row["directory_count"], directories_done=row["directory_count"],
                    directories_pending=0, active_workers=0 if self.state in {"completed", "cancelled", "paused"} else self.workers,
                    inaccessible_directories=0, inaccessible_files=0, policy_excluded=0, reparse_excluded=0,
                    changed_entries=0, io_errors=0, visibility_excluded=0,
                    memory_bytes=1024, memory_peak_bytes=1024, memory_limit_bytes=self.limit,
                    elapsed_ns=elapsed, traversal_ns=elapsed if self.state == "completed" else 0,
                    allocated_unique_bytes=row["allocated_bytes"], allocated_unknown_files=0, mode=self.mode)

    def resolve(self, relative, revision=0):
        self._check()
        if revision and revision != self.revision:
            raise SnapshotChanged()
        relative = relative.replace("/", "\\")
        for node, row in self.nodes.items():
            if row["path"] == relative:
                return node, self.revision
        raise FileNotFoundError(2, "not_observed")

    def _within(self, row, parent):
        prefix = self.nodes[parent]["path"]
        return row["node_id"] != parent and (prefix == "." or row["path"].startswith(prefix + "\\"))

    def query(self, kind="children", parent_id=0, revision=0, offset=0, limit=100, **filters):
        self._check()
        self.query_calls.append((kind, parent_id, revision, offset, limit, filters))
        if revision and revision != self.revision:
            raise SnapshotChanged()
        if offset and not revision:
            raise ValueError("snapshot_revision_required")
        rows = [r for r in self.nodes.values() if (
            r["node_id"] == parent_id if kind == "node" else
            r["parent_id"] == parent_id if kind == "children" else
            self._within(r, parent_id) and r["directory"] == (kind == "directories"))]
        rows = [r for r in rows if filters.get("name_contains", "").casefold() in PureWindowsPath(r["path"]).name.casefold()
                and r["logical_bytes"] >= filters.get("min_bytes", 0)
                and (not filters.get("folders_only", False) or r["directory"])
                and (not filters.get("candidates_only", False) or r["temporary_candidate"])]
        rows.sort(key=lambda r: (-r["logical_bytes"], r["node_id"]))
        result = [dict(r) for r in rows[offset:offset+limit]]
        return dict(items=result, revision=self.revision, total=len(rows),
                    next_offset=offset+len(result) if offset+len(result) < len(rows) else None)

    def view(self, kind="children", parent_id=0, revision=0, offset=0, limit=100, **filters):
        result = self.query(kind, parent_id, revision, offset, limit, **filters)
        result["summary"] = self.summary(parent_id, result["revision"])
        return result

    def summary(self, node_id=0, revision=0):
        self._check()
        row = self.nodes[node_id]
        data = {k: row[k] for k in ("node_id", "logical_bytes", "allocated_bytes", "file_count", "directory_count", "error", "complete", "partial")}
        data.update(revision=self.revision, category_bytes=dict.fromkeys(CATEGORIES, 0), category_files=dict.fromkeys(CATEGORIES, 0))
        for item in self.nodes.values():
            if not item["directory"] and self._within(item, node_id):
                data["category_bytes"][item["category"]] += item["logical_bytes"]
                data["category_files"][item["category"]] += 1
        return data

    def hide(self, node, revision=0):
        prefix = self.nodes[node]["path"]
        for identifier, row in tuple(self.nodes.items()):
            if identifier == node or prefix == "." or row["path"].startswith(prefix + "\\"):
                del self.nodes[identifier]
        self.revision += 1
        self._aggregate()

    def cancel(self):
        self.state = "cancelled"

    def pause(self):
        self.state = "paused"

    def resume(self):
        self.state = "running"

    def set_requested(self, value):
        self.mode = "requested" if value else "background"

    def close(self):
        if not self.closed:
            self.closed = True
            self.close_count += 1
