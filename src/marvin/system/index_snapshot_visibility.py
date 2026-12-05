"""Evidence for publishing whole-index aggregates. SQLite rows alone are not authority."""
from collections import Counter, defaultdict
from contextlib import closing, ExitStack
from dataclasses import dataclass
import json
from itertools import islice
import logging
import os
from pathlib import Path, PureWindowsPath
import stat
from threading import RLock, Thread
import time

from . import directory_metadata, ntfs_journal
from .file_scope import filesystem_errors, is_link, temp_provider_directory, volume_guid

MAX_MANIFEST = 128
MAX_NOTICES = 4096
NOTICE_PAGE = 128
FENCE_KEYS = ("journal", "position", "root_generation", "processed", "updated")
_events = logging.getLogger(__name__)


def evidence_event(code, error=None):
    """Bounded reason codes only; no token, path, journal position or exception text."""
    _events.debug("aggregate_evidence %s %d", code,
                  (getattr(error, "winerror", None) or getattr(error, "errno", None) or 0))
    return False


def _notice_count(code, count):
    _events.debug("aggregate_notification_count %s %d", code, count)


class _Incomplete(Exception):
    """The bounded verifier ran out of time or capacity."""


def _principal():
    """The effective Windows token; a process-local certificate cannot outlive this token."""
    import win32api
    import win32security
    import pywintypes
    import ctypes
    from ctypes import wintypes
    try:
        handle = win32security.OpenThreadToken(win32api.GetCurrentThread(), 8, True)
    except pywintypes.error as exc:
        if exc.winerror != 1008:  # ERROR_NO_TOKEN
            raise
        handle = win32security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    try:
        class Statistics(ctypes.Structure):
            _fields_ = [("token", ctypes.c_int64), ("logon", ctypes.c_int64), ("expiration", ctypes.c_int64),
                        ("type", wintypes.DWORD), ("level", wintypes.DWORD), ("charged", wintypes.DWORD),
                        ("available", wintypes.DWORD), ("groups", wintypes.DWORD), ("privileges", wintypes.DWORD),
                        ("modified", ctypes.c_int64)]
        info, received = Statistics(), wintypes.DWORD()
        read = ctypes.WinDLL("advapi32", use_last_error=True, winmode=0x800).GetTokenInformation
        read.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                         ctypes.POINTER(wintypes.DWORD))
        if not read(int(handle), 10, ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(received)):
            raise ctypes.WinError(ctypes.get_last_error())
        if received.value != ctypes.sizeof(info):
            raise ValueError("invalid_token_statistics")
        return info.token, info.logon, info.modified
    finally:
        handle.Close()


def _binding(grants, token):
    root, _ = grants.current(token)
    return (root, tuple(grants.identity_for(token)), grants.volumes.get(token), _principal(),
            frozenset(grants.protected), grants.reserved_names, frozenset(grants.private_roots))


class AggregateWatch:
    """One independently armed namespace/security watcher from a fully authorized deep pass."""
    def __init__(self, grants, token, epoch, binding, watcher, database=None, metadata=None):
        self.grants, self.token, self.epoch = grants, token, epoch
        self.binding, self.watcher = binding, watcher
        self.metadata = metadata
        self.stopped = self.pump = None
        self.database = database
        self.lock = RLock()
        self.notices = {}  # First notice wins FIFO position; later duplicates still invalidate the proof.
        self.sequence = 0
        self.gap = False
        self.kernel_pending = False

    def _collect(self):
        if self.gap or self.watcher is None:
            return
        try:
            with filesystem_errors():
                self.kernel_pending = self._collect_completion(self.watcher, True)
                if self.metadata is not None and not self.gap:
                    self.kernel_pending |= self._collect_completion(self.metadata, False)
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            evidence_event("notify_error", exc)
            self.gap = True

    def _collect_completion(self, watch, critical):
        import win32event
        import win32file
        status = win32event.WaitForSingleObject(watch.overlapped.hEvent, 0)
        if status == win32event.WAIT_TIMEOUT:
            return False
        if status != win32event.WAIT_OBJECT_0:
            evidence_event("notify_wait_failed")
            self.gap = True
            return False
        size = win32file.GetOverlappedResult(watch.handle, watch.overlapped, False)
        if not size:
            evidence_event("notify_overflow")
            _notice_count("critical_overflows" if critical else "metadata_overflows", 1)
            self.gap = True
            return False
        records = win32file.FILE_NOTIFY_INFORMATION(watch.buffer, size)
        # pywin32 returns independent unicode names. Rearm the native buffer
        # before route/policy checks; pending names below belong to the writer.
        watch.arm()
        # Even if this whole page was outside the grant, an already completed
        # next page has not yet been inspected and cannot support publication.
        pending = win32event.WaitForSingleObject(watch.overlapped.hEvent, 0) != win32event.WAIT_TIMEOUT
        _notice_count("pages", 1)
        _notice_count("records", len(records))
        _notice_count("critical_records" if critical else "metadata_records", len(records))
        if not records:
            evidence_event("notify_empty_page")
            self.gap = True
            return False
        root = self.binding[0]
        for _, name in records:
            rel = PureWindowsPath(name)
            if rel.is_absolute() or rel.drive or not rel.parts or ".." in rel.parts:
                evidence_event("notify_invalid")
                self.gap = True
                return False
            if not self.grants.blocked(root / rel):
                key = str(rel)
                self.notices[key] = critical or self.notices.get(key, False)
                self.sequence += 1
                if len(self.notices) > MAX_NOTICES:
                    evidence_event("notify_budget")
                    self.gap = True
                    return False
        _notice_count("peak_pending", len(self.notices))
        return pending

    def start_pump(self):
        """Drain OS completions independently of the writer's USN polling interval."""
        import win32event
        self.stopped = win32event.CreateEvent(None, True, False, None)
        events = (self.stopped, self.watcher.overlapped.hEvent, self.metadata.overlapped.hEvent)

        def run():
            try:
                with filesystem_errors():
                    while True:
                        selected = win32event.WaitForMultipleObjects(events, False, win32event.INFINITE)
                        if selected == win32event.WAIT_OBJECT_0:
                            return
                        with self.lock:
                            if self.gap or self.watcher is None:
                                return
                            if selected not in (win32event.WAIT_OBJECT_0 + 1, win32event.WAIT_OBJECT_0 + 2):
                                raise OSError("notification_wait")
                            self._collect()
                            if self.gap:
                                return
            except (OSError, ValueError, TypeError, RuntimeError) as exc:
                with self.lock:
                    evidence_event("notify_pump_error", exc)
                    self.gap = True

        self.pump = Thread(target=run, name="file-index-notifications", daemon=True)
        try:
            self.pump.start()
        except RuntimeError:
            self.stopped.Close()
            self.stopped = self.pump = None
            raise

    def changes(self):
        """Transfer one bounded FIFO page. Report readers never consume its inbox."""
        with self.lock:
            self._collect()
            if self.gap or self.watcher is None:
                return None
            result = {name: self.notices.pop(name) for name in list(islice(self.notices, NOTICE_PAGE))}
            if result:
                _notice_count("drained", len(result))
            return result

    def _unchanged(self, fence):
        if self.gap or self.watcher is None:
            return evidence_event("watch_closed")
        if self.binding != _binding(self.grants, self.token):
            return evidence_event("binding_changed")
        with self.grants.pinned_listing(".", self.token) as (root, _):
            if volume_guid(root) != self.binding[2]:
                return evidence_event("volume_changed")
            end = ntfs_journal.tail(root)
            if str(end.journal) != fence[0] or end.position < fence[1]:
                return evidence_event("journal_changed")
            if end.position != fence[1] and not self._external_changes(root, fence, end):
                return False
            self._collect()
            return (not self.gap and not self.notices and not self.kernel_pending) or evidence_event("notify_pending")

    def _external_changes(self, root, fence, end):
        # Writes to the profile's own WAL can advance the volume USN. Accept
        # a bounded range only if neither file nor parent intersects coverage.
        if self.database is None:
            return evidence_event("journal_no_database")
        import pysqlite3
        limit = time.monotonic() + .04
        cursor = ntfs_journal.Cursor(end.journal, fence[1])
        ids = set()
        for _ in range(2):
            if time.monotonic() >= limit:
                return evidence_event("journal_budget")
            cursor, changes, _ = ntfs_journal.read(root, cursor)
            ids.update(value for change in changes for value in change)
            if cursor.position >= end.position:
                break
        if cursor.position < end.position or str(self.binding[1][1]) in ids:
            return evidence_event("journal_unresolved")
        try:
            with closing(pysqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True, timeout=.02)) as db:
                db.execute("BEGIN")
                current = db.execute(
                    "SELECT journal,position,generation,processed,updated FROM roots WHERE scope=?", (self.token,)
                ).fetchone()
                if tuple(current or ()) != fence:
                    return evidence_event("journal_snapshot_changed")
                present = db.execute(
                    "SELECT 1 FROM nodes INDEXED BY identity WHERE scope=? AND fid IN "
                    "(SELECT value FROM json_each(?)) LIMIT 1", (self.token, json.dumps(list(ids)))
                ).fetchone()
                if present is not None:
                    return evidence_event("journal_scope_changed")
                return time.monotonic() < limit or evidence_event("journal_budget")
        except pysqlite3.DatabaseError as exc:
            return evidence_event("journal_database_error", exc)

    def certify(self, fence):
        """Called only after the writer commits complete native coverage and all changes."""
        try:
            with self.lock, filesystem_errors():
                values = tuple(fence[key] for key in FENCE_KEYS)
                if values[0] is not None and values[1] is not None and self._unchanged(values):
                    evidence_event("certified")
                    return AggregateCertificate(self, self.sequence, values)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            evidence_event("certify_error", exc)
            return None
        return None

    def close(self):
        with self.lock:
            if self.watcher is None:
                return
            watch, metadata = self.watcher, self.metadata
            self.watcher = self.metadata = None
            self.notices.clear()
            self.gap = True
            if self.stopped is not None:
                import win32event
                win32event.SetEvent(self.stopped)
        if self.pump is not None:
            self.pump.join()
            self.stopped.Close()
        try:
            watch.close()
        finally:
            if metadata is not None:
                metadata.close()


@dataclass(frozen=True)
class AggregateCertificate:
    watch: AggregateWatch
    sequence: int
    fence: tuple

    def allows(self, grants, token, epoch, snapshot):
        guard = self.watch
        if (grants is not guard.grants or token != guard.token or epoch != guard.epoch
                or snapshot.get("state") != "ready" or snapshot.get("skipped") != 0):
            return evidence_event("report_scope_or_state")
        work = snapshot.get("work") or {}
        if any(work.get(key) != 0 for key in ("pending_deep", "pending_shallow", "sweeps_pending", "inaccessible_directories")):
            return evidence_event("report_pending")
        candidate = snapshot.get("_aggregate_fence") or {}
        if self.fence != tuple(candidate.get(key) for key in FENCE_KEYS):
            return evidence_event("report_snapshot_changed")
        with guard.lock, filesystem_errors():
            return guard._unchanged(self.fence) and (guard.sequence == self.sequence or evidence_event("report_new_notice"))

    def close(self):
        self.watch.close()


def start_aggregate_watch(grants, token, epoch, database=None):
    """Pin the original token, root and policy before arming ordinary subtree notifications."""
    if os.name != "nt":
        return None
    from .directory_watch import DirectoryWatch
    phase = "start_pin"
    try:
        with filesystem_errors(), grants.pinned_listing(".", token) as (root, _):
            phase = "start_binding"
            binding = _binding(grants, token)
            if not binding[2] or binding[2] != volume_guid(root):
                evidence_event("start_volume")
                return None
            phase = "start_watch"
            path = Path(database).resolve() if database is not None else None
            # A generic MODIFIED action does not identify which selected filter
            # fired. Separate security/name from attributes/size/write/creation
            # so ordinary timestamp events never imply inherited ACL changes.
            with ExitStack() as opened:
                critical = DirectoryWatch(root, mask=0x103, buffer_size=65536)
                opened.callback(critical.close)
                metadata = DirectoryWatch(root, mask=0x05C, buffer_size=65536)
                opened.callback(metadata.close)
                guard = AggregateWatch(grants, token, epoch, binding, critical, path, metadata)
                guard.start_pump()
                opened.pop_all()
            evidence_event("armed")
            return guard
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        evidence_event(phase, exc)
        return None


def _stamp(path):
    info = path.stat(follow_symlinks=False)
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            info.st_nlink, info.st_mode, getattr(info, "st_file_attributes", None))


def _denied_child(grants, token, relative, directory):
    from .index_visibility import _check_metadata
    # Pin the authorized parent, then attempt the producer's own leaf access.
    # A policy rejection, missing name or sharing violation is not ACL evidence.
    with grants.pinned(relative, token) as path:
        try:
            _check_metadata(path, directory)
        except PermissionError as exc:
            return getattr(exc, "winerror", None) in (None, 5)
    return False


def _matches_small(grants, token, result, rows, deadline):
    from .index_visibility import _check_metadata
    expected = defaultdict(dict)
    folders = {"."}
    for row in rows:
        rel = Path(row["path"])
        parent = str(rel.parent)
        if parent != row["parent"] or rel.is_absolute() or rel.name in expected[parent]:
            return False
        expected[parent][rel.name] = row
        if row["directory"]:
            folders.add(str(rel))
    if not set(expected).issubset(folders):
        return False
    logical = Counter()
    categories = Counter()
    category_sizes = Counter()
    unique = {}
    stamps = []
    visited = 0
    markers = set((result.get("_aggregate_fence") or {}).get("inaccessible", ()))
    denied = {}
    confirmed = set()
    # A removed, added, unlistable or replaced directory invalidates coverage,
    # even when every displayed top-10 row is still present and accessible.
    for relative in sorted(folders, key=lambda p: len(Path(p).parts)):
        if time.monotonic() >= deadline:
            raise _Incomplete
        if relative in denied:
            continue
        with grants.pinned_listing(relative, token) as (folder, _):
            identity, _ = _check_metadata(folder, True)
            required_fid = (grants.identity_for(token)[1] if relative == "." else
                            expected[str(Path(relative).parent)][Path(relative).name]["fid"])
            if str(required_fid) != identity:
                return False
            before = _stamp(folder)
            stamps.append((relative, True, identity, before))
            seen = set()
            excluded = grants.excluded_children(folder)
            providers = temp_provider_directory(folder)
            with os.scandir(folder) as listing:
                for entry in listing:
                    visited += 1
                    if visited > 2 * MAX_MANIFEST or time.monotonic() >= deadline:
                        raise _Incomplete
                    name = entry.name
                    if (name.startswith(".") or name.casefold() in grants.reserved_names
                            or os.path.normcase(name) in excluded):
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except PermissionError:
                        if not markers:
                            raise
                        # Some providers require extra access for stat. The
                        # parent can still supply the kind for a denied child.
                        info = None
                    if info is not None and (is_link(info) or not (
                            stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))):
                        continue
                    row = expected[relative].get(name)
                    directory = stat.S_ISDIR(info.st_mode) if info is not None else entry.is_dir(follow_symlinks=False)
                    child_relative = str(Path(relative) / name)
                    if ((relative in markers or child_relative in markers) and not expected.get(child_relative)
                            and (row is None or (row["directory"] and directory))
                            and _denied_child(grants, token, child_relative, directory)):
                        # Native can omit a denied child at its parent's EOF, or
                        # report a denial opening its already indexed directory.
                        if row is not None:
                            seen.add(name)
                        denied[child_relative] = directory
                        confirmed.update(markers.intersection((relative, child_relative)))
                        continue
                    if info is None or row is None or name in seen or bool(row["directory"]) != directory:
                        return False
                    seen.add(name)
                    if row["directory"]:
                        continue
                    child = grants.path(row["path"], token)
                    fid, size = _check_metadata(child, False)
                    if not fid or fid == "0" or row["fid"] != fid or row["bytes"] != size:
                        return False
                    if (row["modified"] != info.st_mtime_ns
                            or row["created"] != getattr(info, "st_birthtime_ns", None)):
                        return False
                    if os.name == "nt":
                        logical_size, allocation = directory_metadata.link_sizes(grants, token, row["path"], fid)
                        if logical_size != size:
                            return False
                    else:
                        allocation = info.st_blocks * 512 if hasattr(info, "st_blocks") else None
                    category, temp = directory_metadata.classification(name, False, info.st_mtime_ns, providers, time.time())
                    if (allocation != row["allocated"] or row["category"] != category or bool(row["temp"]) != temp
                            or (fid in unique and unique[fid] != allocation)):
                        return False
                    stamps.append((row["path"], False, fid, _stamp(child)))
                    unique[fid] = allocation
                    categories[category] += 1
                    category_sizes[category] += size
                    for ancestor in Path(row["path"]).parents:
                        logical[str(ancestor)] += size
            if seen != set(expected[relative]) or _stamp(folder) != before:
                return False
    for relative, directory, fid, previous in stamps:
        if time.monotonic() >= deadline:
            raise _Incomplete
        with grants.pinned(relative, token, directory=directory) as path:
            if _check_metadata(path, directory)[0] != fid or _stamp(path) != previous:
                return False
    count, total = sum(categories.values()), sum(category_sizes.values())
    if markers:
        if markers != confirmed:
            return False
        for child_relative, directory in denied.items():
            if time.monotonic() >= deadline:
                raise _Incomplete
            if not _denied_child(grants, token, child_relative, directory):
                return False
        # Only the freshly examined, accessible part. Historical totals and
        # inclusive SQLite summaries keep their separate, stricter boundary.
        result["_aggregate_fence"]["partial_counts"] = dict(file_count=count, logical_bytes=total,
                                                            directory_count=len(folders.difference(denied)) - 1)
        return False
    if result.get("file_count") not in (None, count) or result.get("logical_bytes") not in (None, total):
        return False
    if result.get("directory_count") not in (None, len(folders) - 1):
        return False
    if "categories" in result and {r["category"]: (r["count"], r["bytes"]) for r in result["categories"]} != {
            k: (categories[k], category_sizes[k]) for k in categories}:
        return False
    if any(r["path"] not in folders or r["bytes"] != logical[r["path"]] for r in result.get("folders", ())):
        return False
    space = result.get("physical")
    return space is None or space == {"bytes": sum(x for x in unique.values() if x is not None),
                                      "unknown": sum(x is None for x in unique.values())}


def authorize_aggregates(grants, token, epoch, snapshot, certification, deadline):
    """Publish exact current aggregates only with current scope-wide evidence."""
    if certification is not None:
        try:
            if certification.allows(grants, token, epoch, snapshot):
                return True
        except (OSError, ValueError, KeyError, TypeError) as exc:
            evidence_event("report_error", exc)
    try:
        rows = snapshot.get("_aggregate_manifest")
        if rows is None or len(rows) > MAX_MANIFEST or time.monotonic() >= deadline:
            return False
        with filesystem_errors():
            matched = _matches_small(grants, token, snapshot, rows, deadline)
        if (not matched and snapshot.get("state") in ("ready", "partial")
                and "partial_counts" not in (snapshot.get("_aggregate_fence") or {})):
            snapshot["_aggregate_changed"] = True
        return matched
    except (PermissionError, FileNotFoundError):
        snapshot["_aggregate_changed"] = True
        return False
    except ValueError as exc:
        if str(exc) in ("permission_denied", "stale_target"):
            snapshot["_aggregate_changed"] = True
        return False
    except (_Incomplete, OSError, KeyError, TypeError, OverflowError):
        return False
