"""Low-level ordinary Win32 reader; retained as a native regression baseline.

Product recursion, tree and rankings use NativeFileSnapshot exclusively.
"""

from contextlib import contextmanager
import ctypes as c
from dataclasses import dataclass, field
from functools import cache
import os
from pathlib import Path, PureWindowsPath
import struct
import threading
import time


_HEADER = struct.Struct("<QQIIII10Q")
_PHASES = ("pin", "page", "size", "acl", "cache", "backpressure")
_ROW = struct.Struct("<HHQQqqqq")
_CAPACITY = 128 * 1024
_U64 = (1 << 64) - 1


class NativeUnavailable(RuntimeError):
    """This deployment or filesystem needs the existing ordinary directory reader."""


@dataclass(frozen=True)
class ScanPage:
    job: int
    rows: list
    done: bool
    error: int
    enumerate_ns: int
    skipped: int = 0
    worker_timing_ns: dict = field(default_factory=dict)
    cache_hits: int = 0
    cache_misses: int = 0
    page_facts: int = 0
    live_size_reads: int = 0


def require_ordinary_token(*, local_snapshot=False):
    """Only the local protected NTFS reader may use a high-integrity admin."""
    if os.name != "nt":
        return
    import pywintypes
    import win32api
    import win32con
    import win32security as security

    try:
        h = security.OpenThreadToken(win32api.GetCurrentThread(), win32con.TOKEN_QUERY, True)
    except pywintypes.error as exc:
        if exc.winerror != 1008:  # ERROR_NO_TOKEN is the only acceptable failure.
            raise PermissionError("ordinary_token_required") from exc
    else:
        h.Close()
        raise PermissionError("ordinary_token_required")
    try:
        token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            sid, _ = security.GetTokenInformation(token, security.TokenIntegrityLevel)
            rid = sid.GetSubAuthority(sid.GetSubAuthorityCount() - 1)
            elevated = security.GetTokenInformation(token, security.TokenElevation)
            if local_snapshot and elevated and rid == 0x3000 and c.windll.shell32.IsUserAnAdmin():
                return
            if elevated or rid >= 0x3000:
                raise PermissionError("ordinary_token_required")
        finally:
            token.Close()
    except pywintypes.error as exc:
        raise PermissionError("ordinary_token_required") from exc


@cache
def _library():
    if os.name != "nt":
        raise NativeUnavailable("native_directory_unavailable")
    path = Path(__file__).with_name("MarvinDirectoryScan.dll").resolve(strict=False)
    try:
        # Only load the packaged image. Its dependencies must come from System32.
        lib = c.WinDLL(str(path), winmode=0x800)
        ptr, uint, number, wide = c.c_void_p, c.c_uint32, c.c_uint64, c.c_wchar_p
        for name, result, args in (
            ("abi", uint, ()),
            ("open", uint, (wide, wide, number, number, number, c.POINTER(wide), uint, uint, c.POINTER(ptr))),
            ("submit", uint, (ptr, number, wide, number, number)),
            ("poll", uint, (ptr, ptr, uint, uint, c.POINTER(uint))),
            ("cancel", None, (ptr,)),
            ("close", None, (ptr,)),
        ):
            fn = getattr(lib, "marvin_scan_" + name)
            fn.restype, fn.argtypes = result, args
        if lib.marvin_scan_abi() != 1:
            raise NativeUnavailable("native_directory_abi")
        return lib
    except (AttributeError, OSError) as exc:
        raise NativeUnavailable("native_directory_unavailable") from exc


def _identity(value):
    fid = int(value)
    if not 0 < fid < 1 << 128:
        raise ValueError("invalid_file_id")
    return fid & _U64, fid >> 64


def native_available():
    """Probe the ordinary reader ABI without opening a root or starting workers."""
    require_ordinary_token()
    try:
        _library()
    except NativeUnavailable:
        return False
    return True


def _decode(raw, classify):
    if not _HEADER.size <= len(raw) <= _CAPACITY:
        raise ValueError("invalid_native_page")
    job, elapsed, error, skipped, count, done, *work = _HEADER.unpack_from(raw)
    if not job or done not in (0, 1) or count > 128 or (not done and (error or skipped)) or (error and count):
        raise ValueError("invalid_native_page")
    rows = []
    offset = _HEADER.size
    for _ in range(count):
        if offset + _ROW.size > len(raw):
            raise ValueError("invalid_native_page")
        length, flags, low, high, size, allocated, modified, created = _ROW.unpack_from(raw, offset)
        offset += _ROW.size
        if not 0 < length <= 255 or flags & ~7 or not (low or high) or size < 0 or allocated < -1:
            raise ValueError("invalid_native_page")
        end = offset + 2 * length
        if end > len(raw):
            raise ValueError("invalid_native_page")
        name = bytes(raw[offset:end]).decode("utf-16le")
        if (name.startswith(".") or name.endswith((".", " ")) or PureWindowsPath(name).is_reserved()
                or any(ord(ch) < 32 or ch in '<>:"/\\|?*' for ch in name)):
            raise ValueError("invalid_native_name")
        offset = end
        directory = bool(flags & 1)
        if directory and (size or allocated != -1):
            raise ValueError("invalid_native_page")
        modified = modified if flags & 2 else None
        created = created if flags & 4 else None
        category, temporary = classify(name, directory, modified)
        rows.append((name, str((high << 64) | low), directory, size,
                     None if allocated == -1 else allocated, modified, created, category, temporary))
    if offset != len(raw):
        raise ValueError("invalid_native_page")
    return ScanPage(job, rows, bool(done), error, elapsed, skipped, dict(zip(_PHASES, work[:6])), *work[6:])


class NativeDirectoryScan:
    def __init__(self, scope, token, workers=2):
        require_ordinary_token()
        if not 1 <= workers <= 8:
            raise ValueError("invalid_worker_count")
        self._lib = _library()
        self._scope, self._token = scope, token
        self._root, _ = scope.current(token)
        self._device, self._fid = scope.identity_for(token)
        low, high = _identity(self._fid)
        denied = sorted(map(str, scope.protected | scope.private_roots))
        self._cv = threading.Condition()
        self._poll_lock = threading.Lock()
        self._poll_buffer = c.create_string_buffer(_CAPACITY)
        self._calls = 0
        self._cancelled = False
        self._tickets = {}
        self._handle = c.c_void_p()
        code = self._lib.marvin_scan_open(str(self._root), scope.volumes.get(token) or "", self._device,
                                         low, high, (c.c_wchar_p * len(denied))(*denied),
                                         len(denied), workers, c.byref(self._handle))
        if code in (1, 50, 87):
            raise NativeUnavailable("unsupported_native_directory")
        if code:
            raise c.WinError(code)

    def _check_grant(self):
        root, _ = self._scope.current(self._token)
        if root != self._root or self._scope.identity_for(self._token) != (self._device, self._fid):
            raise ValueError("stale_target")

    @contextmanager
    def _using(self):
        require_ordinary_token()
        self._check_grant()
        with self._cv:
            if self._cancelled or not self._handle:
                raise ValueError("cancelled")
            self._calls += 1
            handle = self._handle
        try:
            yield handle
        finally:
            with self._cv:
                self._calls -= 1
                self._cv.notify_all()

    def submit(self, job, relative, expected_fid=None):
        from .file_scope import temp_provider_directory

        if not isinstance(job, int) or not 0 < job <= _U64:
            raise ValueError("invalid_native_job")
        relative = str(relative)
        if expected_fid is None and relative == ".":
            expected_fid = self._fid
        if expected_fid is None:
            raise ValueError("missing_file_identity")
        low, high = _identity(expected_fid)
        folder = self._scope.path(relative, self._token)
        with self._using() as handle, self._cv:
            if job in self._tickets:
                raise ValueError("duplicate_native_job")
            if self._cancelled:
                raise ValueError("cancelled")
            code = self._lib.marvin_scan_submit(handle, job, relative.replace("/", "\\"), low, high)
            if code == 1237:  # ERROR_RETRY, admission queue is full
                return False
            if code:
                raise c.WinError(code)
            self._tickets[job] = (relative, temp_provider_directory(folder), time.time())
            return True

    def poll(self, timeout_ms=0):
        if not 0 <= timeout_ms <= 60000:
            raise ValueError("invalid_timeout")
        if not self._poll_lock.acquire(blocking=False):
            deadline = time.monotonic_ns() + timeout_ms * 1_000_000
            if not self._poll_lock.acquire(timeout=timeout_ms / 1000):
                return None
            timeout_ms = max(0, (deadline - time.monotonic_ns()) // 1_000_000)
        try:
            return self._read_page(timeout_ms)
        finally:
            self._poll_lock.release()

    def _read_page(self, timeout_ms):
        from .file_categories import classification

        with self._using() as handle:
            # Decode into owned Python values before another consumer reuses the buffer.
            buf = self._poll_buffer
            size = c.c_uint32()
            code = self._lib.marvin_scan_poll(handle, buf, len(buf), timeout_ms, c.byref(size))
            if code == 258:  # WAIT_TIMEOUT
                return None
            if code:
                raise c.WinError(code)
            if not _HEADER.size <= size.value <= len(buf):
                raise ValueError("invalid_native_page")
            raw = memoryview(buf).cast("B")[:size.value]
            job = struct.unpack_from("<Q", raw)[0]
            with self._cv:
                if self._cancelled:
                    raise ValueError("cancelled")
                ticket = self._tickets[job]
            if ticket is not None:
                relative, providers, observed = ticket
                try:
                    self._scope.path(relative, self._token)
                except ValueError as exc:
                    if str(exc) != "permission_denied":
                        raise
                    self._check_grant()  # a revoked whole scope must still stop the pump
                else:
                    page = _decode(raw, lambda n, d, m: classification(n, d, m, providers, observed))
                    with self._cv:
                        if self._cancelled:
                            raise ValueError("cancelled")
                        if page.done:
                            self._tickets.pop(job)
                        return page
            # Discard denied names without decoding. The owner gets one terminal
            # failure; consume outstanding frames for this job until native EOF.
            done = struct.unpack_from("<I", raw, 28)[0]
            if done not in (0, 1):
                raise ValueError("invalid_native_page")
            with self._cv:
                if self._cancelled:
                    raise ValueError("cancelled")
                if done:
                    self._tickets.pop(job)
                else:
                    self._tickets[job] = None
            return None if ticket is None else ScanPage(job, [], True, 5, 0)

    def cancel(self):
        with self._cv:
            if self._handle and not self._cancelled:
                self._cancelled = True
                self._lib.marvin_scan_cancel(self._handle)
                self._tickets.clear()

    def close(self):
        self.cancel()
        with self._cv:
            self._cv.wait_for(lambda: not self._calls)
            handle, self._handle = self._handle, None
        if handle:
            self._lib.marvin_scan_close(handle)
