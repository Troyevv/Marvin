"""Session-only evidence for publishing an ordinary-user RAM snapshot.

This guard never enumerates, persists, repairs or refreshes a tree. The owner
arms it before opening the native scanner, calls check() at progress/publication
boundaries, and closes it when releasing the snapshot. Native ``invalidate``
removes a known relative node and its contributions; it must do no filesystem
I/O and return False only when that exact spelling is absent/already hidden.

For the legacy reader, detected security changes anywhere on the volume revoke the generation (hard-link ACLs
are shared across names). Volume attributes only make historical observations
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
import stat
from pathlib import Path, PureWindowsPath
from threading import RLock

from .directory_watch import DirectoryWatch
from .file_scope import directory_lock, filesystem_errors, handle_identity, require_normalized_handle, volume_guid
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
    api.FindNextChangeNotification.argtypes = (w.HANDLE,)
    api.FindNextChangeNotification.restype = w.BOOL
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
            raise c.WinError(c.get_last_error())

    def poll(self):
        if self.handle is None:
            raise OSError("snapshot_watch_closed")
        result = self._api.WaitForSingleObject(self.handle, 0)
        if result not in (0, 258):
            raise OSError("snapshot_watch_wait")
        return result == 0

    def rearm(self):
        if self.handle is None or not self._api.FindNextChangeNotification(self.handle):
            raise OSError("snapshot_watch_lost")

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
                raise OSError("snapshot_watch_gap")
            # pywin32 materializes independent names before this native buffer is
            # rearmed. Every completed page is examined, never silently discarded.
            records = win32file.FILE_NOTIFY_INFORMATION(self.watch.buffer, size)
            self.watch.arm()
            if not records or len(result) + len(records) > _MAX_NOTICES:
                raise OSError("snapshot_watch_budget")
            result.extend(records)
        if win32event.WaitForSingleObject(self.watch.overlapped.hEvent, 0) != win32event.WAIT_TIMEOUT:
            raise OSError("snapshot_watch_budget")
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
            raise c.WinError(c.get_last_error())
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
    ancestors: tuple = ()


def _capture_binding(scope, token, directory, authorize):
    require_ordinary_token(local_snapshot=True)
    if os.name != "nt":
        raise OSError("snapshot_windows_required")
    with filesystem_errors(), _listing(scope, directory, token) as (root, handle):
        grant_root, _ = scope.current(token)
        # Keep the missing part of the chain above the Store root. A parent
        # replacement must invalidate the ticket even if the leaf ID survives.
        ancestors = tuple(_current_metadata(parent, True)[0] for parent in reversed(root.parents))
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
                        policy, descriptor, volume_descriptor, ancestors)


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
        self.historical = False
        self.private_watches = []
        self.verify_node = None
        self.private_reader = None
        self.security = self.attributes = self.names = self.data = None
        self.closed = False
        self.fresh = True
        self.visibility = "verified"
        self.reason = None
        self.change_generation = 0
        self.hidden = set()
        self.hidden_bytes = 0
        self.pending = False
        try:
            with filesystem_errors():
                self.binding = _capture_binding(scope, token, directory, authorize)
                # Bind by volume GUID, not a drive letter that can be remapped.
                self.security = _Signal(self.binding.volume, 0x100)
                self.attributes = _Signal(self.binding.volume, 0x04)
                with _listing(scope, directory, token) as (root, _):
                    self.names = _Names(root)
                    self.data = _Signal(root, _DATA)
                if self.binding != _capture_binding(scope, token, directory, authorize):
                    raise ValueError("snapshot_binding_changed")
        except (OSError, ValueError, TypeError, RuntimeError):
            self._revoke("watch_unavailable")
            self._close_watches()

    def _private_binding(self):
        identities = {}
        for path in sorted(self.binding.policy, key=lambda p: len(p.parts)):
            if path.drive != self.binding.root.drive and volume_guid(path) != self.binding.volume:
                continue
            if any(path.is_relative_to(parent) for parent in identities):
                continue
            try:
                path.lstat()
            except FileNotFoundError:
                continue  # Absence is checked again at every boundary.
            if path.resolve(strict=True) != path or volume_guid(path) != self.binding.volume:
                raise ValueError("private_root_changed")
            with directory_lock(path, list_contents=True) as handle:
                identity = handle_identity(handle)
                if not identity or not identity[1] or identity[0] != self.binding.root_identity[0]:
                    raise ValueError("private_root_changed")
                identities[path] = identity
        return identities

    def prepare_historical(self):
        with self.lock, filesystem_errors():
            self.historical = True
            self.policy_generation = self.scope.private_roots.generation
            self.private = self._private_binding()
            for path in self.private:
                self.private_watches.append(_Signal(path, 0x03))
            self.check()
            if self.visibility == "unverified":
                raise ValueError("snapshot_visibility_unavailable")
            return tuple(self.private)

    def _policy_changed(self):
        if (self.policy_generation != self.scope.private_roots.generation
                or self.private != self._private_binding()):
            return True
        if not any(watch.poll() for watch in self.private_watches):
            return False
        if self.private_reader is None or self.private_reader.status()["state"] != "completed":
            # Leave the signal latched. The product DLL refuses all tree reads
            # in this state, and begin() checks again after completion.
            return False
        # FindNext can immediately replay an event that predates the new
        # proof (e.g. CREATE + RENAME during atomic settings replacement).
        # Overlap the two watches. Verify the complete root after the new
        # watch is armed. Only changes during this proof require another pass.
        for _ in range(_MAX_PAGES):
            for index, path in enumerate(self.private):
                previous = self.private_watches[index]
                if previous.poll():
                    self.private_watches[index] = _Signal(path, 0x03)
                    previous.close()
                    try:
                        self.private_reader.verify_private(path)
                    except OSError as exc:
                        self._revoke("private_alias" if getattr(exc, "winerror", None) == 1260
                                     else "private_verification_failed")
                        return True
            if (self.policy_generation != self.scope.private_roots.generation
                    or self.private != self._private_binding()):
                return True
            if not any(watch.poll() for watch in self.private_watches):
                return False
        return True

    def _stale(self):
        if self.fresh:
            self.fresh = False
            self.change_generation += 1

    def _revoke(self, reason):
        self._stale()
        self.pending = False
        if self.visibility != "unverified":
            self.visibility = "unverified"
            self.reason = reason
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
            if self.invalidate(candidate):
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

    def _checked_addition(self, relative, renamed):
        # A newly created temporary tree can already be populated by the
        # time the notification arrives. Validate markers under pinned LIST
        # handles, without adding anything to the historical snapshot.
        pending = [relative]
        remaining = _MAX_NOTICES
        while pending:
            current = pending.pop()
            with _listing(self.scope, _join(self.directory, current), self.token) as (folder, _):
                with os.scandir(folder) as entries:
                    for item in entries:
                        if renamed or remaining == 0:
                            return False
                        remaining -= 1
                        if item.is_dir(follow_symlinks=False):
                            pending.append(_join(current, item.name))
        return True

    def _historical_changes(self):
        # A notification is a hint, never proof that a row is accessible.
        # Names are rechecked against the original chain at every publication.
        if self.security.poll():
            self.change_generation += 1  # Always reject a change of security evidence.
            self.fresh = False
            for _ in range(_MAX_PAGES):
                self.security.rearm()
                if not self.security.poll():
                    break
        # A write can make historical sizes stale without changing the ACL
        # proof. Return final freshness instead of aborting a long summary.
        if self.attributes.poll() or self.data.poll():
            self.fresh = False
        for action, name in self.names.poll():
            if action not in (1, 2, 3, 4, 5):
                raise ValueError("snapshot_invalid_notice")
            relative = _relative(name)
            path = self.binding.root.joinpath(*relative.split("\\"))
            self.fresh = False
            if action in (1, 3, 5) and not any(path.is_relative_to(p) for p in self.private):
                # FileScope checks every parent for reparse points, exact
                # spelling and markers, including notifications in 8.3 form.
                parent = relative.rpartition("\\")[0] or "."
                try:
                    with _pin(self.scope, _join(self.directory, parent), self.token, directory=True):
                        if action in (1, 5) and stat.S_ISDIR(path.lstat().st_mode):
                            if not self._checked_addition(relative, action == 5):
                                self._revoke("namespace_changed")
                                return
                except FileNotFoundError:
                    # A temporary parent can disappear before its queued notice.
                    # No new names enter the Store. Live rows still require a pin.
                    continue
                except PermissionError:
                    # A system directory may report activity without granting
                    # LIST. Do not follow it or claim complete coverage.
                    self.visibility = "partial"
                    self.reason = "row_access_changed"

    def _poll(self):
        if self.historical:
            self._historical_changes()
            return
        if self.security.poll():
            self._revoke("security_changed")
            return
        if self.attributes.poll() or self.data.poll():
            self._stale()
        checked_parents = set()
        for action, name in self.names.poll():
            relative = _relative(name)
            if action not in (1, 2, 3, 4, 5):
                raise ValueError("snapshot_invalid_notice")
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
            self._revoke("security_changed")

    def check(self):
        with self.lock:
            if self.closed:
                self._revoke("snapshot_closed")
            if self.visibility != "unverified":
                try:
                    with filesystem_errors():
                        if self.binding != _capture_binding(self.scope, self.token, self.directory, self.authorize):
                            self._revoke("binding_changed")
                        else:
                            self._poll()
                            # Processing a burst on a live volume can itself
                            # span the next notice. Drain a bounded number of
                            # batches; a persistent backlog still blocks reads.
                            if self.historical:
                                for _ in range(_MAX_PAGES - 1):
                                    if self.visibility == "unverified" or not self.names.pending():
                                        break
                                    self._poll()
                            if self.visibility != "unverified":
                                if self.binding != _capture_binding(self.scope, self.token, self.directory, self.authorize):
                                    self._revoke("binding_changed")
                                elif self.historical and self._policy_changed():
                                    self._revoke("private_roots_changed")
                                elif not self.historical and self.security.poll():
                                    self._revoke("security_changed")
                                if self.visibility != "unverified":
                                    self.pending = self.names.pending() or (self.historical and self.security.poll())
                except (OSError, ValueError, TypeError, RuntimeError):
                    self._revoke("evidence_unavailable")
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

        With the legacy reader, hiding a rejected row changes aggregates.
        Historical pages filter names without mutating the Store.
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
            if self.historical:
                visible = []
                for row in rows:
                    try:
                        self.verify_node(row["node_id"])
                    except OSError as exc:
                        if getattr(exc, "winerror", None) == 1260:
                            self._revoke("profile_changed")
                            break
                        self._stale()
                        self.visibility = "partial"
                        self.reason = "row_access_changed"
                    else:
                        visible.append(dict(row))
                if self.check()["visibility"] == "unverified":
                    return dict(items=[], total=None, next_offset=None, revision=None)
                result = dict(page, items=visible)
                if len(visible) != len(rows):
                    result.update(total=None, next_offset=None)
                return result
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
                except (OSError, ValueError):
                    self._stale()
                    if not pinned:
                        self._revoke("path_authority_changed")
                        continue
                    try:
                        self._hide(failed)
                    except (OSError, ValueError, TypeError, RuntimeError):
                        self._revoke("invalidation_failed")
            result = dict(page, items=visible)
            if len(visible) != len(rows):
                result.update(total=None, next_offset=None)
            if self.check()["visibility"] == "unverified":
                return dict(items=[], total=None, next_offset=None, revision=None)
            return result

    def _close_watches(self):
        while self.private_watches:
            self.private_watches.pop().close()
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
