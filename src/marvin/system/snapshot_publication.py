"""Bounded external projection of a sealed NTFS Store. Never enumerate the disk.

LIST can include a name whose individual metadata open fails. In particular a
filter, or a page of directories, does not authorize the native subtree totals.
Keep counters only for the requested summary and the folders on this page.
"""

import time


# Metadata opens are more expensive than RAM seeks. Leave time for the final
# authorization and serialization inside the existing Gateway deadline.
_MAX_CONTRIBUTORS = 4096


def checked_totals(snapshot, node, page, check):
    summary = page["summary"]
    folders = {row["path"]: row for row in page["items"] if row["directory"]}
    totals = [summary, *folders.values()]
    for row in totals:
        row.update(logical_bytes=0, allocated_bytes=0, directory_count=1, file_count=0)
    for key in ("category_files", "category_bytes"):
        summary[key] = dict.fromkeys(summary[key], 0)

    def add(entry):
        path = entry["path"]
        parents = [summary]
        while "\\" in path:
            path = path.rpartition("\\")[0]
            if path in folders:
                parents.append(folders[path])
        if entry["directory"]:
            for parent in parents:
                parent["directory_count"] += 1
            return
        summary["category_files"][entry["category"]] += 1
        summary["category_bytes"][entry["category"]] += entry["logical_bytes"]
        for parent in parents:
            parent["file_count"] += 1
            parent["logical_bytes"] += entry["logical_bytes"]
            if entry["allocated_bytes"] is None:
                parent["allocated_bytes"] = None
            elif parent["allocated_bytes"] is not None:
                parent["allocated_bytes"] += entry["allocated_bytes"]

    remaining = _MAX_CONTRIBUTORS
    deadline = time.monotonic() + 8
    reason = None
    for kind in ("files", "directories"):
        offset = 0
        while True:
            if not remaining or time.monotonic() >= deadline:
                reason = "verification_budget"
                break
            check()
            raw = snapshot.native.query(kind, node, page["revision"], offset, min(256, remaining))
            count = len(raw["items"])
            remaining -= count
            visible = snapshot.guard.revalidate_rows(raw)
            if visible["revision"] != page["revision"]:
                raise ValueError("snapshot_visibility_unavailable")
            if len(visible["items"]) != count:
                reason = "row_access_changed"
            for entry in visible["items"]:
                add(entry)
            following = raw["next_offset"]
            if following is None:
                break
            if following <= offset:
                raise ValueError("snapshot_visibility_unavailable")
            offset = following
    if reason:
        for row in totals:
            row.update(complete=False, partial=True)
        page["total"] = None
    return reason
