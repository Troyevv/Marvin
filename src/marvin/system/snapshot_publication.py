"""Checked projections of a sealed Store. No directory enumeration or file index.

A navigation page never schedules an exhaustive pass. An explicit summary is
one continuous authorization operation, not a cache of positive ACL decisions.
Only its caller can collect it once. Notifications alone cannot prove access.
"""
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
import heapq
import os
import secrets
import threading
import time


_INLINE = 128
_BATCH = 256
_WAIT = 2.0
_POLL_IDLE = 60.0


def _reset(summary):
    summary.update(logical_bytes=0, allocated_bytes=0, directory_count=1, file_count=0)
    for key in ("category_files", "category_bytes"):
        summary[key] = dict.fromkeys(summary[key], 0)


def _add(summary, entry):
    if entry["directory"]:
        summary["directory_count"] += 1
        return
    summary["file_count"] += 1
    summary["logical_bytes"] += entry["logical_bytes"]
    if entry["allocated_bytes"] is None:
        summary["allocated_bytes"] = None
    elif summary["allocated_bytes"] is not None:
        summary["allocated_bytes"] += entry["allocated_bytes"]
    if "category_files" in summary:
        summary["category_files"][entry["category"]] += 1
        summary["category_bytes"][entry["category"]] += entry["logical_bytes"]


def _partial(page):
    page["total"] = None
    page["summary"].update(complete=False, partial=True)
    for row in page["items"]:
        if row["directory"]:
            row.update(complete=False, partial=True)


def page_totals(snapshot, node, page, check):
    """Keep exact small-tree compatibility. Large pages count only published rows."""
    summary = page["summary"]
    small = summary["file_count"] + summary["directory_count"] - 1 <= _INLINE
    _reset(summary)
    folders = {}
    for row in page["items"]:
        if row["directory"]:
            row.update(logical_bytes=0, allocated_bytes=0, directory_count=1, file_count=0)
            folders[row["path"]] = row
    if not small:
        for row in page["items"]:
            _add(summary, row)
        _partial(page)
        return "page_only"

    denied = False
    for kind in ("files", "directories"):
        offset = 0
        while True:
            check()
            raw = snapshot.native.query(kind, node, page["revision"], offset, _INLINE)
            visible = snapshot.guard.revalidate_rows(raw)
            if visible["revision"] != page["revision"]:
                raise ValueError("snapshot_visibility_unavailable")
            denied |= len(visible["items"]) != len(raw["items"])
            for entry in visible["items"]:
                _add(summary, entry)
                path = entry["path"]
                while "\\" in path:
                    path = path.rpartition("\\")[0]
                    if path in folders:
                        _add(folders[path], entry)
            following = raw["next_offset"]
            if following is None:
                break
            if following <= offset:
                raise ValueError("invalid_snapshot_page")
            offset = following
    if denied:
        _partial(page)
        return "row_access_changed"


def _walk(snapshot, node, revision, check, summary, limit):
    # Only the immediate children need publishable paths. The owner reduces
    # counters and top-k, while independent sibling pages check ACLs in parallel.
    native = snapshot.native
    compact = getattr(native, "summary_children", None)
    workers = min(8, os.cpu_count() or 2) if compact else 1

    def read(parent, offset):
        if compact and parent != node:
            page = compact(parent, revision, offset, _BATCH)
        else:
            page = native.query("children", parent, revision, offset, _BATCH)
        following = page["next_offset"]
        if page["revision"] != revision or (following is not None and following <= offset):
            raise ValueError("invalid_snapshot_page")
        rows = page["items"]
        if not rows:
            return [], following, 0
        if hasattr(native, "verify_siblings"):
            errors = native.verify_siblings(parent, [row["node_id"] for row in rows])
            if len(errors) != len(rows):
                raise ValueError("invalid_snapshot_page")
            visible = [row for row, error in zip(rows, errors) if not error]
        else:
            verified = snapshot.guard.revalidate_rows(page)
            if verified["revision"] != revision:
                raise ValueError("snapshot_visibility_unavailable")
            visible = verified["items"]
        return visible, following, len(rows)

    denied = False
    largest = []
    offset = 0
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="Marvin ACL") as pool:
        while offset is not None:
            check()
            roots, offset, count = read(node, offset)
            denied |= len(roots) != count
            pending = []
            for row in roots:
                _add(summary, row)
                if row["directory"]:
                    if row["file_count"] or row["directory_count"] > 1:
                        pending.append((row["node_id"], 0, row))
                    row.update(logical_bytes=0, allocated_bytes=0, directory_count=1, file_count=0)

            # One root page at a time. Take the next work from the deepest
            # pending branch and never queue more than one page per worker.
            checked = count
            boundary = time.monotonic() + .05
            running = {}
            while pending or running:
                if checked >= _BATCH or time.monotonic() >= boundary:
                    check()
                    checked = 0
                    boundary = time.monotonic() + .05
                while pending and len(running) < workers:
                    parent, start, folder = pending.pop()
                    running[pool.submit(read, parent, start)] = parent, folder
                done, _ = wait(running, return_when=FIRST_COMPLETED)
                for task in done:
                    parent, folder = running.pop(task)
                    visible, following, count = task.result()
                    checked += max(1, count)
                    denied |= len(visible) != count
                    if following is not None:
                        pending.append((parent, following, folder))
                    for row in visible:
                        _add(summary, row)
                        _add(folder, row)
                        if row["directory"] and (row["file_count"] or row["directory_count"] > 1):
                            pending.append((row["node_id"], 0, folder))

            for row in roots:
                if row["directory"]:
                    heapq.heappush(largest, (row["logical_bytes"], -row["node_id"], row))
                    if len(largest) > limit:
                        heapq.heappop(largest)
    return denied, [row for _, _, row in sorted(largest, reverse=True)]


@dataclass
class Summary:
    """One live proof per Store. Retain at most one bounded reply for its holder."""
    key: tuple
    ticket: object
    cursor: int = field(default_factory=lambda: secrets.randbelow(2**52 - 1) + 1)
    result: Future = field(default_factory=Future)
    accessed: float = field(default_factory=time.monotonic)
    stopped: threading.Event = field(default_factory=threading.Event)

    def run(self, snapshot, node, revision, authorize, limit):
        def check():
            if self.stopped.is_set() or time.monotonic() - self.accessed > _POLL_IDLE:
                raise ValueError("summary_expired")
            authorize()
            if not snapshot.guard.end(self.ticket):
                raise ValueError("snapshot_visibility_unavailable")

        try:
            check()
            summary = snapshot.native.summary(node, revision)
            _reset(summary)
            denied, largest = _walk(snapshot, node, revision, check, summary, limit)
            snapshot.native.verify(node)
            check()
            page = dict(items=largest, total=None, revision=revision, next_offset=None, summary=summary)
            if denied:
                _partial(page)
            self.result.set_result((page, "row_access_changed" if denied else None))
        except Exception as error:
            code = str(error) if isinstance(error, ValueError) else None
            if code not in {"permission_denied", "snapshot_expired", "cancelled", "summary_expired"}:
                code = "snapshot_visibility_unavailable"
            self.result.set_exception(ValueError(code))


def expire_summary(snapshot, *, closing=False):
    with snapshot.publication_lock:
        job = snapshot.summary_job
        if job and (closing or time.monotonic() - job.accessed > _POLL_IDLE):
            job.stopped.set()
            snapshot.summary_job = None
        if closing:
            snapshot.cursors.clear()


def summary_page(snapshot, identifier, ticket, node, revision, offset, authorize, limit):
    key = identifier, node, revision, limit
    with snapshot.publication_lock:
        job = snapshot.summary_job
        if job and time.monotonic() - job.accessed > _POLL_IDLE:
            job.stopped.set()
            snapshot.summary_job = job = None
        if offset:
            if job is None or job.key != key or job.cursor != offset:
                raise ValueError("summary_expired")
            if job.ticket != ticket:
                job.stopped.set()
                snapshot.summary_job = None
                raise ValueError("snapshot_visibility_unavailable")
        else:
            if job and not job.result.done():
                raise ValueError("analysis_busy")
            job = Summary(key, ticket)
            threading.Thread(target=job.run, args=(snapshot, node, revision, authorize, limit),
                             name="Marvin summary", daemon=True).start()
            snapshot.summary_job = job
        job.accessed = time.monotonic()
    wait([job.result], timeout=_WAIT)
    with snapshot.publication_lock:
        if snapshot.summary_job is not job:
            raise ValueError("summary_expired")
        if not job.result.done():
            return dict(items=[], total=None, revision=revision, next_offset=job.cursor,
                        summary=None), "summary_in_progress"
        snapshot.summary_job = None
    return job.result.result()
