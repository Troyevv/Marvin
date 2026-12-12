"""Session-only evidence for publishing an ordinary-user RAM snapshot.

This guard never enumerates, persists, repairs or refreshes a tree. The owner
arms it before opening the native scanner, calls check() at progress/publication
boundaries, and closes it when releasing the snapshot. Native ``invalidate``
removes a known relative node and its contributions; it must do no filesystem
I/O and return False only when that exact spelling is absent/already hidden.

A volume SECURITY signal permanently restricts aggregate disclosure for this
snapshot. Authorized local history can survive it. Volume attributes make observations
stale: an external alias cannot add a reparse target's contents to this RAM
snapshot. Scoped route changes and freshly checked result rows exclude reparse
objects. Ordinary writes/archive flags therefore do not erase whole analytics.
No notification API provides an atomic transaction with a later file operation;
mutations keep their separate live identity/permission/approval checks.
"""

from dataclasses import dataclass
from functools import cache
import hashlib
import os
from pathlib import Path, PureWindowsPath
from threading import RLock

from .analysis_diagnostics import evidence
from .directory_watch import DirectoryWatch
from .file_scope import filesystem_errors, handle_identity, require_normalized_handle, volume_guid
from .native_directory_scan import require_ordinary_token


_MAX_ROWS = 256
_MAX_NOTICES = 4096
_MAX_PAGES = 4
_MAX_HIDDEN = 4096
_MAX_HIDDEN_BYTES = 1024 * 1024
_DATA = 0x58  # size, last write, creation; no names/security/attributes
_NAMESPACE = 0x07  # file/directory names and attributes, separate from data writes


def _relative(value):
    if value == ".":
        return value
    if not isinstance(value, str) or not value or len(value) > 32767:
        raise ValueError("invalid_snapshot_path")
    p = PureWindowsPath(value)
    if p.drive or p.root or len(p.parts) > 128:
        raise ValueError("invalid_snapshot_path")
    for part in value.split("\\"):
        if (not part or part in (".", "..") or part.endswith((".", " "))
                or PureWindowsPath(part).is_reserved()
                or any(ord(ch) < 32 or ch in '<>:"/|?*' for ch in part)):
            raise ValueError("invalid_snapshot_path")
    return value


def _join(prefix, relative):
    prefix, relative = _relative(prefix), _relative(relative)
    return relative if prefix == "." else prefix if relative == "." else prefix + "\\" + relative


def _parents(relative):
    # Strings preserve case-sensitive NTFS spellings; PureWindowsPath equality
    # would incorrectly merge names that differ only by case.
    parts = relative.split("\\")
    return ["\\".join(parts[:n]) for n in range(len(parts), 0, -1)] + ["."]


def _pin(scope, relative, token, *, directory=False):
    return getattr(scope, "metadata_pinned", scope.pinned)(relative, token, directory=directory)


def _listing(scope, relative, token):
    return getattr(scope, "metadata_listing", scope.pinned_listing)(relative, token)


@cache
def _notify_api():
    import ctypes as c
    from ctypes import wintypes as w

    api = c.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    api.FindFirstChangeNotificationW.argtypes = (w.LPCWSTR, w.BOOL, w.DWORD)
    api.FindFirstChangeNotificationW.restype = w.HANDLE
    api.FindCloseChangeNotification.argtypes = (w.HANDLE,)
    api.FindCloseChangeNotification.restype = w.BOOL
    api.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
    api.WaitForSingleObject.restype = w.DWORD
    return api


class _Signal:
    """Latched boolean notification, deliberately without an out-of-scope name buffer."""

    def __init__(self, path, mask):
        import ctypes as c

        self._api = _notify_api()
        self.handle = self._api.FindFirstChangeNotificationW(str(path), True, mask)
        if not self.handle or self.handle == c.c_void_p(-1).value:
            self.handle = None
            error = c.WinError(c.get_last_error())
            error.funcname = "FindFirstChangeNotificationW"
            raise error

    def poll(self):
        if self.handle is None:
            raise OSError("snapshot_watch_closed")
        result = self._api.WaitForSingleObject(self.handle, 0)
        if result not in (0, 258):
            import ctypes as c
            error = c.WinError(c.get_last_error())
            error.funcname = "WaitForSingleObject"
            raise error
        return result == 0

    def close(self):
        if self.handle is not None:
            handle, self.handle = self.handle, None
            self._api.FindCloseChangeNotification(handle)


class _Names:
    """Bounded non-blocking drain of scope-local namespace/attribute records."""

    def __init__(self, path):
        self.watch = DirectoryWatch(path, mask=_NAMESPACE, buffer_size=65536)

    def pending(self):
        import win32event

        if self.watch is None:
            raise OSError("snapshot_watch_closed")
        result = win32event.WaitForSingleObject(self.watch.overlapped.hEvent, 0)
        if result not in (win32event.WAIT_OBJECT_0, win32event.WAIT_TIMEOUT):
            raise OSError("snapshot_watch_wait")
        return result == win32event.WAIT_OBJECT_0

    def poll(self):
        import win32event
        import win32file

        if self.watch is None:
            raise OSError("snapshot_watch_closed")
        result = []
        for _ in range(_MAX_PAGES):
            status = win32event.WaitForSingleObject(self.watch.overlapped.hEvent, 0)
            if status == win32event.WAIT_TIMEOUT:
                return result
            if status != win32event.WAIT_OBJECT_0:
                raise OSError("snapshot_watch_wait")
            size = win32file.GetOverlappedResult(self.watch.handle, self.watch.overlapped, False)
            if not size:
                gap = OSError("snapshot_watch_gap")
                gap.funcname = "GetOverlappedResult"
                raise gap
            # pywin32 materializes independent names before this native buffer is
            # rearmed. Every completed page is examined, never silently discarded.
            try:
                records = win32file.FILE_NOTIFY_INFORMATION(self.watch.buffer, size)
            except (TypeError, ValueError, RuntimeError) as exc:
                raise ValueError("snapshot_invalid_notice") from exc
            self.watch.arm()
            if not records:
                raise ValueError("snapshot_invalid_notice")
            if len(result) + len(records) > _MAX_NOTICES:
                raise OSError("snapshot_watch_budget")
            result.extend(records)
        status = win32event.WaitForSingleObject(self.watch.overlapped.hEvent, 0)
        if status != win32event.WAIT_TIMEOUT:
            raise OSError("snapshot_watch_budget" if status == win32event.WAIT_OBJECT_0 else "snapshot_watch_wait")
        return result

    def close(self):
        if self.watch is not None:
            watch, self.watch = self.watch, None
            watch.close()


def _principal():
    """Token identity and modification stamp; no imported legacy index service."""
    import ctypes as c
    from ctypes import wintypes as w
    import win32api
    import win32security as security

    class Statistics(c.Structure):
        _fields_ = [("token", c.c_int64), ("logon", c.c_int64), ("expiration", c.c_int64),
                    ("type", w.DWORD), ("level", w.DWORD), ("charged", w.DWORD),
                    ("available", w.DWORD), ("groups", w.DWORD), ("privileges", w.DWORD),
                    ("modified", c.c_int64)]

    token = security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    try:
        read = c.WinDLL("advapi32", use_last_error=True, winmode=0x800).GetTokenInformation
        read.argtypes = (w.HANDLE, w.DWORD, c.c_void_p, w.DWORD, c.POINTER(w.DWORD))
        read.restype = w.BOOL
        info, received = Statistics(), w.DWORD()
        if not read(int(token), 10, c.byref(info), c.sizeof(info), c.byref(received)):
            error = c.WinError(c.get_last_error())
            error.funcname = "GetTokenInformation"
            raise error
        if received.value != c.sizeof(info):
            raise ValueError("snapshot_token_statistics")
        return info.token, info.logon, info.modified
    finally:
        token.Close()


def _root_security(path):
    import win32file
    import win32security as security

    handle = win32file.CreateFile(str(path), 0x20081, 3, None, 3, 0x02200000, None)
    try:
        require_normalized_handle(handle, path)
        attrs = win32file.GetFileInformationByHandle(handle)[0]
        if not attrs & 0x10 or attrs & 0x400:
            raise ValueError("snapshot_root_changed")
        identity = handle_identity(handle)
        if identity is None or not all(identity):
            raise ValueError("snapshot_identity_unavailable")
        flags = security.OWNER_SECURITY_INFORMATION | security.GROUP_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION
        descriptor = security.GetSecurityInfo(handle, security.SE_FILE_OBJECT, flags)
        sddl = security.ConvertSecurityDescriptorToStringSecurityDescriptor(descriptor, 1, flags)
        return identity, hashlib.sha256(sddl.encode("utf-16le")).digest()
    finally:
        handle.Close()


@dataclass(frozen=True)
class _Binding:
    root: Path
    grant_root: Path
    volume: str
    scope_identity: tuple
    root_identity: tuple
    volume_identity: tuple
    principal: tuple
    permission: object
    policy: frozenset
    root_security: bytes
    volume_security: bytes


def _capture_binding(scope, token, directory, authorize):
    require_ordinary_token()
    if os.name != "nt":
        raise OSError("snapshot_windows_required")
    with filesystem_errors(), _listing(scope, directory, token) as (root, handle):
        grant_root, _ = scope.current(token)
        for ancestor in reversed(root.parents):
            if ancestor.is_relative_to(grant_root):
                _current_metadata(ancestor, True)
        volume = volume_guid(root)
        if not volume or volume != scope.volumes.get(token):
            raise ValueError("snapshot_volume_changed")
        identity, descriptor = _root_security(root)
        if identity != handle_identity(handle):
            raise ValueError("snapshot_root_changed")
        volume_identity, volume_descriptor = _root_security(Path(root.anchor))
        if identity[0] != volume_identity[0]:
            raise ValueError("snapshot_volume_changed")
        policy = frozenset(scope.private_roots)
        return _Binding(root, grant_root, volume, tuple(scope.identity_for(token)), identity, volume_identity,
                        _principal(), authorize() if authorize is not None else None,
                        policy, descriptor, volume_descriptor)


def _current_metadata(path, directory):
    """Fresh metadata access, including hard links; never open file contents."""
    import win32file

    handle = win32file.CreateFile(str(path), 0x81 if directory else 0x80, 3, None, 3, 0x02200000, None)
    try:
        require_normalized_handle(handle, path)
        attrs, _, _, _, _, high, low, _, _, _ = win32file.GetFileInformationByHandle(handle)
        if attrs & 0x400 or (directory is not None and bool(attrs & 0x10) != directory):
            raise ValueError("snapshot_object_changed")
        identity = handle_identity(handle)
        if identity is None or not all(identity):
            raise ValueError("snapshot_identity_unavailable")
        return identity, ((high & 0xffffffff) << 32) | (low & 0xffffffff), bool(attrs & 0x10)
    finally:
        handle.Close()


@dataclass(frozen=True)
class _Publication:
    owner: object
    generation: int


class SnapshotVisibility:
    """Guard the local binding, observed changes, and current access to returned rows."""

    def __init__(self, scope, token, directory=".", *, invalidate=None, authorize=None):
        self.scope, self.token, self.directory = scope, token, _relative(directory)
        self.invalidate, self.authorize = invalidate, authorize
        self.lock = RLock()
        self.binding = None
        self.security = self.attributes = self.names = self.data = None
        self.closed = False
        self.fresh = True
        self.visibility = "verified"
        self.reason = None
        self.failure = None
        self._operation = "binding_error"
        self.change_generation = 0
        self.hidden = set()
        self.hidden_bytes = 0
        self.pending = False
        try:
            with filesystem_errors():
                self.binding = _capture_binding(scope, token, directory, authorize)
                # Bind by volume GUID, not a drive letter that can be remapped.
                self._operation = "watch_open"
                self.security = _Signal(self.binding.volume, 0x100)
                self.attributes = _Signal(self.binding.volume, 0x04)
                with _listing(scope, directory, token) as (root, _):
                    self.names = _Names(root)
                    self.data = _Signal(root, _DATA)
                self._operation = "binding_error"
                if self.binding != _capture_binding(scope, token, directory, authorize):
                    raise ValueError("snapshot_binding_changed")
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            self._revoke("watch_unavailable", exc)
            self._close_watches()

    def _stale(self):
        if self.fresh:
            self.fresh = False
            self.change_generation += 1

    def _restrict_aggregates(self):
        # The volume signal has no object identity. It may concern an external
        # hard link. Invalidate the current publication even if data was stale
        # already, then keep checking the binding, namespace and individual rows.
        if self.visibility != "unverified" and self.reason != "security_changed":
            self.fresh = False
            self.visibility = "partial"
            self.reason = "security_changed"
            self.change_generation += 1

    def _revoke(self, reason, exc=None):
        self._stale()
        self.pending = False
        if self.visibility != "unverified":
            self.visibility = "unverified"
            self.reason = reason
            cause = reason
            if exc is not None:
                cause = {
                    "snapshot_invalid_notice": "invalid_notice",
                    "snapshot_watch_gap": "watch_gap",
                    "snapshot_watch_budget": "watch_budget",
                    "snapshot_watch_closed": "watch_lost",
                    "snapshot_watch_wait": "watch_lost",
                    "snapshot_binding_changed": "binding_changed",
                }.get(str(exc), self._operation)
                if cause == "watch_lost" and getattr(exc, "winerror", None) == 1022:
                    cause = "watch_gap"  # ERROR_NOTIFY_ENUM_DIR
            self.failure = evidence(cause, exc)
            if cause in {"binding_error", "binding_changed", "scope_namespace_changed"}:
                self.failure["target"] = "root"
            elif cause in {"invalid_notice", "path_authority_changed"}:
                self.failure["target"] = "descendant"
            elif cause == "native_invalidation":
                self.failure["target"] = self._invalidation_target
            self.change_generation += 1

    def _hidden(self, relative):
        return any(parent in self.hidden for parent in _parents(relative))

    def _hide(self, relative, *, parents=False):
        if self._hidden(relative):
            return
        if self.invalidate is None:
            self._revoke("invalidation_unavailable")
            return
        for candidate in _parents(relative) if parents else (relative,):
            self._invalidation_target = "root" if candidate == "." else "descendant"
            self._operation = "native_invalidation"
            removed = self.invalidate(candidate)
            self._operation = "watch_lost"
            if removed:
                if candidate == ".":
                    self._revoke("scope_namespace_changed")
                    return
                charged = 4 * len(candidate) + 128  # Conservative string/set memory charge.
                if len(self.hidden) >= _MAX_HIDDEN or self.hidden_bytes + charged > _MAX_HIDDEN_BYTES:
                    self._revoke("invalidation_budget")
                    return
                self.hidden.add(candidate)
                self.hidden_bytes += charged
                self.visibility = "partial"
                if self.reason != "security_changed":
                    self.reason = "namespace_changed"
                self.change_generation += 1
                return
        if parents:
            self._revoke("namespace_unresolved")

    def _attribute_changed(self, relative):
        full = _join(self.directory, relative)
        try:
            with _pin(self.scope, full, self.token) as path:
                _current_metadata(path, None)
        except (OSError, ValueError):
            # An initially excluded/denied object has no saved contribution.
            # Only a known RAM node can be removed; no new names are discovered.
            self._hide(relative)

    def _parent_policy(self, relative, checked):
        # A directory can become a protected Marvin profile after the scan.
        # Its new marker names have no RAM node to invalidate, but its old
        # children still contribute to every ancestor's totals. Check each
        # affected parent once per bounded notice batch; never enumerate it.
        # Do not match marker spellings: NTFS may return an 8.3 alias instead.
        parent = relative.rpartition("\\")[0] or "."
        if parent in checked:
            return
        checked.add(parent)
        try:
            with _pin(self.scope, _join(self.directory, parent), self.token, directory=True):
                pass
        except ValueError:
            # Policy or normalized-path failure is stronger than an ordinary
            # access denial. A short-name parent may have a saved long name;
            # exact lookup failure cannot prove that its totals were excluded.
            self._hide(parent, parents=True)
        except OSError:
            # An unknown/initially denied parent has no saved contribution.
            # A known parent is removed together with late native batches.
            self._hide(parent)

    def _poll(self):
        if self.security.poll():
            self._restrict_aggregates()
        if self.attributes.poll() or self.data.poll():
            self._stale()
        checked_parents = set()
        for action, name in self.names.poll():
            self._operation = "invalid_notice"
            relative = _relative(name)
            if action not in (1, 2, 3, 4, 5):
                raise ValueError("snapshot_invalid_notice")
            self._operation = "watch_lost"
            path = self.binding.root.joinpath(*relative.split("\\"))
            if any(path.is_relative_to(private) for private in self.binding.policy):
                continue  # These paths were excluded before native traversal.
            self._stale()
            if action in (1, 3, 5):
                self._parent_policy(relative, checked_parents)
                if self.visibility == "unverified":
                    return
                if self._hidden(relative):
                    continue
            if action == 3:
                self._attribute_changed(relative)
            else:
                # New names do not replace/add RAM records. Removed names may
                # use an 8.3 spelling or precede a pending native batch. Even a
                # previously seen ADD cannot prove that the long name contributes
                # nothing now. Hide the nearest known parent on doubt.
                self._hide(relative, parents=action in (2, 4))
            if self.visibility == "unverified":
                return
        # Poll the kernel again after any blocking path checks/native callbacks.
        if self.security.poll():
            self._restrict_aggregates()

    def _binding_changed(self):
        self._operation = "binding_error"
        current = _capture_binding(self.scope, self.token, self.directory, self.authorize)
        self._operation = "watch_lost"
        return self.binding != current

    def check(self):
        with self.lock:
            if self.closed:
                self._revoke("snapshot_closed")
            if self.visibility != "unverified":
                try:
                    with filesystem_errors():
                        if self._binding_changed():
                            self._revoke("binding_changed")
                        else:
                            self._poll()
                            if self.visibility != "unverified":
                                if self._binding_changed():
                                    self._revoke("binding_changed")
                                elif self.security.poll():
                                    self._restrict_aggregates()
                                if self.visibility != "unverified":
                                    self.pending = self.names.pending()
                except (OSError, ValueError, TypeError, RuntimeError) as exc:
                    self._revoke("evidence_unavailable", exc)
            return dict(fresh=self.fresh, visibility="unverified" if self.pending else self.visibility,
                        reason="namespace_pending" if self.pending else self.reason,
                        change_generation=self.change_generation)

    def begin(self):
        with self.lock:
            state = self.check()
            return None if state["visibility"] == "unverified" else _Publication(self, self.change_generation)

    def publication_state(self, ticket):
        """Return the exact final freshness/visibility state, or reject this response."""
        with self.lock:
            state = self.check()
            if (isinstance(ticket, _Publication) and ticket.owner is self
                    and ticket.generation == self.change_generation
                    and state["visibility"] != "unverified"):
                return state
            return None

    def end(self, ticket):
        return self.publication_state(ticket) is not None

    def revalidate_rows(self, page, prefix="."):
        """Return only currently accessible names; owner must still call end().

        A rejected row changes native aggregates, invalidating the publication
        ticket. The owner retries its bounded page once; never reuse old totals.
        """
        prefix = _relative(prefix)
        if not isinstance(page, dict):
            raise ValueError("invalid_snapshot_page")
        rows = page.get("items")
        if not isinstance(rows, list) or len(rows) > _MAX_ROWS:
            raise ValueError("invalid_snapshot_page")
        with self.lock:
            if self.check()["visibility"] == "unverified":
                return dict(items=[], total=None, next_offset=None, revision=None)
            visible, checked = [], set()
            for row in rows:
                if not isinstance(row, dict):
                    raise ValueError("invalid_snapshot_row")
                relative = _join(prefix, row.get("path"))
                if self._hidden(relative):
                    continue
                full = _join(self.directory, relative)
                failed = relative
                pinned = False
                try:
                    if type(row.get("directory")) is not bool:
                        raise ValueError("invalid_snapshot_row")
                    with filesystem_errors(), _pin(self.scope, full, self.token, directory=row["directory"]) as path:
                        pinned = True
                        # Traverse access alone does not authorize disclosing a
                        # child of a directory whose listing is inaccessible.
                        for ancestor in reversed(path.parents):
                            if ancestor.is_relative_to(self.binding.grant_root) and ancestor not in checked:
                                failed = (str(ancestor.relative_to(self.binding.root)).replace(os.sep, "\\")
                                          if ancestor.is_relative_to(self.binding.root) else ".")
                                _current_metadata(ancestor, True)
                                checked.add(ancestor)
                        failed = relative
                        identity, size, _ = _current_metadata(path, row["directory"])
                        if identity[0] != self.binding.root_identity[0] or str(identity[1]) != row.get("file_id"):
                            raise ValueError("snapshot_object_changed")
                        if not row["directory"] and size != row.get("logical_bytes"):
                            self._stale()  # Keep explicitly historical bytes, never pretend to refresh them.
                    if not self._hidden(relative):
                        visible.append(dict(row))
                except (OSError, ValueError) as exc:
                    self._stale()
                    if not pinned:
                        self._operation = "path_authority_changed"
                        self._revoke("path_authority_changed", exc)
                        break
                    if isinstance(exc, PermissionError):
                        # A DACL can take effect before the writer closes its handle.
                        self._restrict_aggregates()
                    try:
                        self._hide(failed)
                    except (OSError, ValueError, TypeError, RuntimeError) as exc:
                        self._revoke("invalidation_failed", exc)
                    if self.visibility == "unverified":
                        break
            result = dict(page, items=visible)
            if len(visible) != len(rows):
                result.update(total=None, next_offset=None)
            if self.check()["visibility"] == "unverified":
                return dict(items=[], total=None, next_offset=None, revision=None)
            return result

    def _close_watches(self):
        for name in ("security", "attributes", "names", "data"):
            watch = getattr(self, name)
            setattr(self, name, None)
            if watch is not None:
                try:
                    with filesystem_errors():
                        watch.close()
                except (OSError, ValueError, TypeError, RuntimeError):
                    pass

    def close(self):
        with self.lock:
            if not self.closed:
                self.closed = True
                self._revoke("snapshot_closed")
                self._close_watches()
                self.hidden.clear()
                self.hidden_bytes = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
