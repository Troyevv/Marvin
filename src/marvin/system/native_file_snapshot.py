"""Bounded process-local access to the native, restricted-token RAM snapshot.

This is an internal transport, not a public metadata permission check. The
System owner must authorize the caller and validate the snapshot's security
epoch before publishing a page. An observed file identity never authorizes a
mutation. Python only owns status and the requested page, never the tree.
"""

from contextlib import contextmanager
import ctypes as c
from functools import cache
from pathlib import PureWindowsPath
import struct
import threading

from .native_directory_scan import NativeUnavailable, _identity, _library, require_ordinary_token


_UNKNOWN = (1 << 64) - 1
_CAPACITY = 1024 * 1024
_MAX_CAPACITY = 8 * 1024 * 1024
_MAX_ROWS = 256
_PAGE = struct.Struct("<IIIIQQQ")
_ROW = struct.Struct("<8Q2q4I")
_CATEGORIES = ("other", "documents", "images", "video", "audio", "archives", "applications", "temporary")
_STATES = {1: "running", 2: "paused", 3: "completed", 4: "cancelled", 5: "resource_limit", 6: "failed"}
_KINDS = {"children": 0, "files": 1, "directories": 2, "node": 3}
_STATUS_COUNTERS = (
    "revision", "elapsed_ns", "active_ns", "first_data_ns", "traversal_ns",
    "entries", "files", "directories", "directories_done", "directories_pending",
    "logical_bytes", "allocated_unique_bytes", "allocated_unknown_files", "hardlink_names",
    "inaccessible_directories", "inaccessible_files", "policy_excluded", "reparse_excluded",
    "changed_entries", "io_errors", "memory_bytes", "memory_peak_bytes", "memory_limit_bytes",
    "worker_reserve_bytes", "queue_depth", "active_workers",
)
_READER_COUNTERS = (
    "reader_pin_ns", "reader_page_ns", "reader_size_ns", "reader_acl_ns", "reader_cache_ns",
    "reader_backpressure_ns", "cache_hits", "cache_misses", "page_facts", "live_size_reads",
)
_ENGINE_COUNTERS = ("bookkeeping_ns", "scan_lock_wait_ns", "query_ns", "query_lock_wait_ns")


class _Status(c.Structure):
    _fields_ = (
        [(name, c.c_uint32) for name in ("size", "abi", "state", "error")]
        + [(name, c.c_uint64) for name in _STATUS_COUNTERS]
        + [(name, c.c_uint32) for name in ("mode", "worker_limit")]
        + [(name, c.c_uint64) for name in _READER_COUNTERS]
        + [(name, c.c_uint64 * len(_CATEGORIES)) for name in ("category_bytes", "category_files")]
        + [(name, c.c_uint64) for name in _ENGINE_COUNTERS]
        + [("visibility_excluded", c.c_uint64)]
    )


class _Summary(c.Structure):
    _fields_ = ([("size", c.c_uint32), ("abi", c.c_uint32)]
                + [(name, c.c_uint64) for name in ("revision", "node_id", "logical_bytes",
                   "allocated_bytes", "file_count", "directory_count")]
                + [("flags", c.c_uint32), ("error", c.c_uint32)]
                + [(name, c.c_uint64 * len(_CATEGORIES)) for name in ("category_bytes", "category_files")])


class SnapshotChanged(OSError):
    """The requested page revision changed; restart pagination at offset zero."""

    def __init__(self):
        super().__init__(1237, "snapshot_revision_changed")


@cache
def _snapshot_library():
    lib = _library()
    ptr, uint, number, wide = c.c_void_p, c.c_uint32, c.c_uint64, c.c_wchar_p
    try:
        for name, result, args in (
            ("abi", uint, ()),
            ("open", uint, (wide, wide, number, number, number, c.POINTER(wide), uint, uint,
                            number, uint, c.POINTER(ptr))),
            ("status", uint, (ptr, c.POINTER(_Status), uint)),
            ("query", uint, (ptr, uint, number, number, number, uint, ptr, uint, c.POINTER(uint))),
            ("query_filtered", uint, (ptr, uint, number, number, number, uint, wide, number, uint,
                                      ptr, uint, c.POINTER(uint))),
            ("view", uint, (ptr, uint, number, number, number, uint, wide, number, uint,
                            ptr, uint, c.POINTER(uint), c.POINTER(_Summary), uint)),
            ("resolve", uint, (ptr, wide, number, c.POINTER(number), c.POINTER(number))),
            ("summary", uint, (ptr, number, number, c.POINTER(_Summary), uint)),
            ("verify", uint, (ptr, number)),
            ("verify_siblings", uint, (ptr, number, c.POINTER(number), uint, c.POINTER(uint))),
            ("verify_private", uint, (ptr, uint)),
            ("hide", uint, (ptr, number, number)),
            ("control", uint, (ptr, uint)),
            ("close", None, (ptr,)),
        ):
            fn = getattr(lib, "marvin_snapshot_" + name)
            fn.restype, fn.argtypes = result, args
        if lib.marvin_snapshot_abi() != 2:
            raise NativeUnavailable("native_snapshot_abi")
    except AttributeError as exc:
        raise NativeUnavailable("native_snapshot_unavailable") from exc
    return lib


def native_snapshot_available():
    require_ordinary_token()
    try:
        _snapshot_library()
    except NativeUnavailable:
        return False
    return True


def _error(code):
    if code == 1237:
        raise SnapshotChanged()
    if code:
        raise c.WinError(code)


def _relative(value):
    if value == ".":
        return value
    path = PureWindowsPath(value)
    if not value or path.is_absolute() or path.drive or path.root:
        raise ValueError("invalid_snapshot_path")
    for part in value.split("\\"):
        if (not part or part in (".", "..") or part.endswith((".", " "))
                or PureWindowsPath(part).is_reserved()
                or any(ord(ch) < 32 or ch in '<>:"/|?*' for ch in part)):
            raise ValueError("invalid_snapshot_path")
    return value


def _decode_page(raw, limit, *, totals_only=False):
    if not _PAGE.size <= len(raw) <= _MAX_CAPACITY:
        raise ValueError("invalid_snapshot_page")
    size, abi, count, more, revision, total, next_offset = _PAGE.unpack_from(raw)
    if size != _PAGE.size or abi != 2 or count > limit or more not in (0, 1) or count > total:
        raise ValueError("invalid_snapshot_page")
    result, offset = [], _PAGE.size
    for _ in range(count):
        if offset + _ROW.size > len(raw):
            raise ValueError("invalid_snapshot_page")
        (node, parent, low, high, logical, allocated, files, directories,
         modified, created, flags, category, units, error) = _ROW.unpack_from(raw, offset)
        offset += _ROW.size
        end = offset + units * 2
        if flags & ~63 or category >= len(_CATEGORIES) or not 0 < units <= 32767 or end > len(raw):
            raise ValueError("invalid_snapshot_page")
        # Descendants in a summary contribute counters only. Their names
        # stay in the native tree and are verified there using node IDs.
        path = None if totals_only else _relative(bytes(raw[offset:end]).decode("utf-16le"))
        offset = end
        result.append({
            "node_id": node, "parent_id": None if parent == _UNKNOWN else parent, "file_id": str((high << 64) | low), "path": path,
            "directory": bool(flags & 1), "complete": bool(flags & 8), "partial": bool(flags & 16),
            "temporary_candidate": bool(flags & 32), "logical_bytes": logical,
            "allocated_bytes": None if allocated == _UNKNOWN else allocated,
            "file_count": files, "directory_count": directories,
            "modified_ns": modified if flags & 2 else None,
            "created_ns": created if flags & 4 else None,
            "category": _CATEGORIES[category], "error": error,
        })
    if offset != len(raw) or (more and (not count or not next_offset or next_offset >= total)):
        raise ValueError("invalid_snapshot_page")
    return {"revision": revision, "total": total, "next_offset": next_offset if more else None, "items": result}


class NativeFileSnapshot:
    """Own one native snapshot; close joins its workers and frees all native data."""

    def __init__(self, scope, token, workers=4, memory_limit_bytes=1024**3, requested=True, *, directory=".", protected_roots=None):
        require_ordinary_token(local_snapshot=protected_roots is not None)
        if type(workers) is not int or not 1 <= workers <= 16:
            raise ValueError("invalid_worker_count")
        if type(memory_limit_bytes) is not int or not 8 * 1024**2 <= memory_limit_bytes < 1 << 63:
            raise ValueError("invalid_memory_budget")
        if type(requested) is not bool:
            raise ValueError("invalid_requested_mode")
        self._lib = _snapshot_library()
        self._scope, self._token = scope, token
        self._scope_root, _ = scope.current(token)
        self._scope_identity = scope.identity_for(token)
        self.historical = protected_roots is not None
        denied = sorted(map(str, protected_roots if self.historical else scope.private_roots))
        self._private_paths = tuple(denied)
        self._cv = threading.Condition()
        self._query_lock = threading.Lock()
        self._buffer = c.create_string_buffer(_CAPACITY)
        self._calls, self._closing = 0, False
        self._handle = c.c_void_p()
        with scope.metadata_pinned(directory, token, directory=True, listing=True) as root:
            self._root = root
            self.volume_snapshot = self.historical and root.parent == root
            info = root.stat(follow_symlinks=False)
            self._device, self._fid = info.st_dev, info.st_ino
            if not self._fid:
                raise NativeUnavailable("unsupported_native_snapshot")
            low, high = _identity(self._fid)
            code = self._lib.marvin_snapshot_open(
                str(self._root), scope.volumes.get(token) or "", self._device, low, high,
                (c.c_wchar_p * len(denied))(*denied), len(denied), workers, memory_limit_bytes,
                int(requested) | (8 if self.historical else 0), c.byref(self._handle),
            )
        if code in (1, 50, 87):
            raise NativeUnavailable("unsupported_native_snapshot")
        _error(code)
        if not self._handle:
            raise ValueError("invalid_snapshot_handle")

    def _check_grant(self):
        root, _ = self._scope.current(self._token)
        if root != self._scope_root or self._scope.identity_for(self._token) != self._scope_identity:
            raise ValueError("stale_target")

    @contextmanager
    def _using(self):
        require_ordinary_token(local_snapshot=self.historical)
        self._check_grant()
        with self._cv:
            if self._closing or not self._handle:
                raise ValueError("snapshot_closed")
            self._calls += 1
            handle = self._handle
        try:
            yield handle
        finally:
            with self._cv:
                self._calls -= 1
                self._cv.notify_all()

    def status(self):
        status = _Status()
        with self._using() as handle:
            _error(self._lib.marvin_snapshot_status(handle, c.byref(status), c.sizeof(status)))
        if status.size != c.sizeof(status) or status.abi != 2 or status.state not in _STATES or status.mode not in (0, 1):
            raise ValueError("invalid_snapshot_status")
        result = {name: getattr(status, name) for name in (*_STATUS_COUNTERS, *_READER_COUNTERS, *_ENGINE_COUNTERS, "visibility_excluded")}
        for name, value in result.items():
            if value == _UNKNOWN:
                result[name] = None
        result.update(state=_STATES[status.state], error=status.error, mode="requested" if status.mode else "background",
                      worker_limit=status.worker_limit)
        for name in ("category_bytes", "category_files"):
            result[name] = dict(zip(_CATEGORIES, getattr(status, name)))
        return result

    def query(self, kind="children", parent_id=0, revision=0, offset=0, limit=100, *,
              name_contains="", min_bytes=0, candidates_only=False):
        return self._page(kind, parent_id, revision, offset, limit, name_contains,
                          min_bytes, candidates_only, summary=False)

    def view(self, kind="children", parent_id=0, revision=0, offset=0, limit=100, *,
             name_contains="", min_bytes=0, candidates_only=False, folders_only=False):
        """One bounded page and its scoped aggregate at the same native revision."""
        return self._page(kind, parent_id, revision, offset, limit, name_contains,
                          min_bytes, candidates_only, summary=True, folders_only=folders_only)

    def summary_children(self, parent_id, revision, offset, limit):
        return self._page("children", parent_id, revision, offset, limit, "", 0, False,
                          summary=False, totals_only=True)

    def _page(self, kind, parent_id, revision, offset, limit, name_contains,
              min_bytes, candidates_only, *, summary, totals_only=False, folders_only=False):
        if kind not in _KINDS or type(limit) is not int or not 1 <= limit <= _MAX_ROWS:
            raise ValueError("invalid_snapshot_query")
        if any(type(x) is not int or not 0 <= x < _UNKNOWN for x in (parent_id, revision, offset)):
            raise ValueError("invalid_snapshot_query")
        if offset and not revision:
            raise ValueError("snapshot_revision_required")
        if (not isinstance(name_contains, str) or len(name_contains.encode("utf-16le")) > 510
                or "\0" in name_contains or type(min_bytes) is not int or not 0 <= min_bytes < _UNKNOWN
                or type(candidates_only) is not bool):
            raise ValueError("invalid_snapshot_query")
        with self._query_lock, self._using() as handle:
            size = c.c_uint32()
            value = _Summary() if summary else None
            fn = self._lib.marvin_snapshot_view if summary else self._lib.marvin_snapshot_query_filtered
            extra = (c.byref(value), c.sizeof(value)) if summary else ()
            def invoke():
                return fn(handle, _KINDS[kind], parent_id, revision, offset, limit,
                          name_contains, min_bytes, int(candidates_only) | (2 if folders_only else 0),
                          self._buffer, len(self._buffer), c.byref(size), *extra)
            code = invoke()
            if code == 122 and len(self._buffer) < size.value <= _MAX_CAPACITY:
                self._buffer = c.create_string_buffer(size.value)
                code = invoke()
            _error(code)
            if not _PAGE.size <= size.value <= len(self._buffer):
                raise ValueError("invalid_snapshot_page")
            result = _decode_page(memoryview(self._buffer).cast("B")[:size.value], limit,
                                  totals_only=totals_only)
            if summary:
                result["summary"] = self._summary(value)
                if result["summary"]["revision"] != result["revision"] or value.node_id != parent_id:
                    raise ValueError("invalid_snapshot_summary")
            self._check_grant()
            return result

    def resolve(self, relative, revision=0):
        relative = _relative(relative.replace("/", "\\"))
        node, actual = c.c_uint64(), c.c_uint64()
        with self._using() as handle:
            _error(self._lib.marvin_snapshot_resolve(handle, relative, revision, c.byref(node), c.byref(actual)))
            self._check_grant()
        return node.value, actual.value

    def summary(self, node_id=0, revision=0):
        value = _Summary()
        with self._using() as handle:
            _error(self._lib.marvin_snapshot_summary(handle, node_id, revision, c.byref(value), c.sizeof(value)))
            self._check_grant()
        return self._summary(value)

    @staticmethod
    def _summary(value):
        if value.abi != 2 or value.size != c.sizeof(value) or value.flags & ~63:
            raise ValueError("invalid_snapshot_summary")
        result = {name: getattr(value, name) for name in ("revision", "node_id", "logical_bytes",
                  "allocated_bytes", "file_count", "directory_count", "error")}
        if result["allocated_bytes"] == _UNKNOWN:
            result["allocated_bytes"] = None
        result.update(complete=bool(value.flags & 8), partial=bool(value.flags & 16))
        for name in ("category_bytes", "category_files"):
            result[name] = dict(zip(_CATEGORIES, getattr(value, name)))
        return result

    def verify_siblings(self, parent, nodes):
        if not 1 <= len(nodes) <= _MAX_ROWS:
            raise ValueError("invalid_snapshot_page")
        ids = (c.c_uint64 * len(nodes))(*nodes)
        errors = (c.c_uint32 * len(nodes))()
        with self._using() as handle:
            _error(self._lib.marvin_snapshot_verify_siblings(handle, parent, ids, len(nodes), errors))
        return list(errors)

    def verify_private(self, path):
        index = self._private_paths.index(str(path))
        with self._using() as handle:
            _error(self._lib.marvin_snapshot_verify_private(handle, index))

    def verify(self, node_id):
        with self._using() as handle:
            _error(self._lib.marvin_snapshot_verify(handle, node_id))

    def hide(self, node_id, revision=0):
        with self._using() as handle:
            _error(self._lib.marvin_snapshot_hide(handle, node_id, revision))

    def _control(self, command):
        with self._using() as handle:
            _error(self._lib.marvin_snapshot_control(handle, command))

    def cancel(self):
        # Revocation must not prevent cancellation or resource reclamation.
        with self._cv:
            if self._handle and not self._closing:
                _error(self._lib.marvin_snapshot_control(self._handle, 1))

    def pause(self):
        self._control(2)

    def resume(self):
        self._control(3)

    def set_requested(self, requested):
        if type(requested) is not bool:
            raise ValueError("invalid_requested_mode")
        self._control(4 if requested else 5)

    def close(self):
        with self._cv:
            if not self._handle or self._closing:
                return
            self._closing = True
            self._lib.marvin_snapshot_control(self._handle, 1)
            self._cv.wait_for(lambda: not self._calls)
            handle, self._handle = self._handle, None
        self._lib.marvin_snapshot_close(handle)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
