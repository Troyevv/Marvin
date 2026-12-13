"""Disposable local harness. The trusted caller substitutes for the UI and authenticated transport."""
import ctypes as ct
import win32api
import json
import secrets
import subprocess
import threading
from pathlib import Path

import pywintypes
import win32job
import win32file
import win32security
from marvin.mcp.access import LocalAccess
from marvin.system.file_scope import FileScope, handle_identity, require_normalized_handle
from marvin.system.snapshot_visibility import _capture_binding, _relative, _root_security

RIGHTS = ("system_file_metadata", "system_file_analysis")
FIELDS = ("files dirs logical allocated unique aliases denied reparse policy changed errors "
          "opens pages start end ready").split()
WARNING = ("Разрешить передачу исторических итогов этого снимка через MCP? "
           "Размеры и количества включают сведения из перечисления каталогов, даже если "
           "сам файл недоступен или доступ к нему уже отозван. По суммам иногда можно "
           "вывести размер отдельного файла. Имена и пути проверяются перед выдачей. "
           "Отзыв останавливает новые ответы, но уже отправленные данные останутся у получателя.")


def check(condition):
    if not condition:
        raise ValueError("unavailable")


def wire_id(value):
    return value.to_bytes(16, 'little').hex()


# A metadata-only CreateFile can succeed despite a deny ACE for READ_ATTRIBUTES.
# Fail closed unless the DACL of the pinned object also authorizes that exact right.
adv = ct.WinDLL('advapi32', use_last_error=True)
ptr, word = ct.c_void_p, ct.c_ulong
adv.GetKernelObjectSecurity.argtypes = [ptr,word,ptr,word,ptr]
adv.AccessCheck.argtypes = [ptr,ptr,word,ptr,ptr,ptr,ptr,ptr]
adv.DuplicateToken.argtypes = [ptr,ct.c_int,ptr]
mapping = (word*4)(0x120089,0x120116,0x1200a0,0x1f01ff)


def explicit_metadata(path, directory):
    rights = 0x81 if directory else 0x80
    handle = win32file.CreateFile(str(path), 0x20000 | rights, 3, None, 3, 0x02200000, None)
    try:
        require_normalized_handle(handle, path)
        attrs = win32file.GetFileInformationByHandle(handle)[0]
        check(not attrs & 0x400 and bool(attrs & 0x10) == directory)
        identity = handle_identity(handle)
        check(identity and all(identity))
        descriptor = ct.create_string_buffer(65536)
        length = word()
        check(adv.GetKernelObjectSecurity(int(handle), 7, descriptor, len(descriptor), ct.byref(length)))
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), 0x0a)
        client = ptr()
        try:
            check(adv.DuplicateToken(int(token), 2, ct.byref(client)))
        finally:
            token.Close()
        try:
            privileges = ct.create_string_buffer(4096)
            size, granted, allowed = word(len(privileges)), word(), ct.c_int()
            check(adv.AccessCheck(descriptor, client, rights, mapping, privileges, ct.byref(size),
                                  ct.byref(granted), ct.byref(allowed)))
            check(allowed.value and granted.value & rights == rights)
        finally:
            win32api.CloseHandle(client.value)
        return identity
    finally:
        handle.Close()


class Probe:
    def __init__(self, root):
        self.root = root
        self.scope = FileScope(root/'policy', persist=False)
        self.token = self.scope.select(root)
        self.access = LocalAccess()
        self.access.module("system", True)
        self.access.configure(set(RIGHTS))
        self.pipe_lock = threading.Lock()
        self.sid = secrets.token_hex(16)
        self.permit = self.job = self.p = self.timeout = None
        self.live = False

    def binding(self):
        bound = _capture_binding(self.scope, self.token, '.', lambda: self.access.generation(*RIGHTS))
        check(explicit_metadata(self.root, True) == bound.root_identity)
        ancestor = _root_security(self.root.parent)
        check(explicit_metadata(self.root.parent, True) == ancestor[0])
        if not hasattr(self, 'ancestor'):
            self.ancestor = ancestor
        check(ancestor == self.ancestor)
        return bound

    def send(self, text):
        self.p.stdin.write((text+'\n').encode("ascii"))
        self.p.stdin.flush()

    def read(self):
        line = self.p.stdout.readline(150000)
        if not line.endswith(b'\n'):
            raise ValueError(("closed", self.p.poll()))
        return line.decode('ascii').strip().split()

    def exclusions(self):
        return ()

    def start(self, pause=None, *, limit=256, observe=None, fixture=0):
        check(self.p is None)
        self.binding0 = self.binding()
        check({p for p in self.binding0.policy if p.is_relative_to(self.root)} == {self.root/'policy'})
        volume, identity = self.binding0.root_identity
        with self.scope.metadata_listing('.', self.token):
            # pywin32 311 requires a name here. Pass a real NULL to the Windows API.
            create = ct.WinDLL("kernel32", use_last_error=True).CreateJobObjectW
            create.argtypes = [ct.c_void_p, ct.c_wchar_p]
            create.restype = ct.c_void_p
            self.job = create(None, None)
            if not self.job:
                raise ct.WinError(ct.get_last_error())
            info = win32job.QueryInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation)
            info['BasicLimitInformation']['LimitFlags'] |= (win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE |
                                                            win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY)
            info['ProcessMemoryLimit'] = limit << 20
            win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, info)
            exe = Path(__file__).with_name('extract.exe')
            self.p = subprocess.Popen([str(exe), str(self.root)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, close_fds=True)
            win32job.AssignProcessToJobObject(self.job, int(self.p._handle))
            self.timeout = threading.Timer(210 if observe else 90, self.p.kill)
            self.timeout.start()
            if observe:
                observe(self.p)
            case = fixture or int(pause is not None)
            check(case in range(5) and bool(pause) == (case in (1,2)))
            self.send(f"{self.sid} {volume} {wire_id(identity)} {case}")
            for excluded in self.exclusions():
                self.send(wire_id(excluded))
            self.send('END')
            if pause:
                check(self.read() == ["PAUSED"])
                pause(self)
                self.p.stdin.write(b'+')
                self.p.stdin.flush()
            resp = self.read()
            check(resp[:2] == ['READY', self.sid])
            self.stats = dict(zip(FIELDS, map(int, resp[2:]), strict=True))
            self.partial = any(self.stats[k] for k in ('denied','reparse','policy','changed','errors'))
            check(self.binding() == self.binding0)
            self.live = True

    def candidates(self, kind):
        check(self.live and kind in ('C','D','F'))
        with self.pipe_lock:
            self.send(self.sid+' '+kind)
            tag, count, total = self.read()
            check(tag == 'ROWS' and int(total) == self.stats['logical'] and 0 <= int(count) <= 20)
            result = []
            for _ in range(int(count)):
                category, size, raw, ids = self.read()
                path = _relative(bytes.fromhex(raw).decode('utf-16le'))
                check(category in ('D','F') and path != '.' and 0 <= int(size) <= self.stats['logical'])
                result.append((path, int(size), category == 'D', ids.split(',')))
            return result

    def local_prompt(self, recipient):
        return self.root, self.sid, recipient, WARNING

    def local_consent(self, recipient, prompt, accepted=False):
        with self.access.lock, self.scope.lock:
            check(self.live and accepted is True and prompt == self.local_prompt(recipient))
            check(self.binding() == self.binding0)
            self.permit = (self.sid, recipient, object())

    def revoke(self):
        with self.access.lock:
            self.permit = None

    def current(self, name, directory, ids):
        try:
            with self.scope.metadata_pinned(name, self.token, directory=directory) as leaf:
                path = self.root
                parts = leaf.relative_to(path).parts
                check(len(parts) == len(ids))
                for i, part in enumerate(parts):
                    path /= part
                    volume, identity = explicit_metadata(path, directory or path != leaf)
                    check(volume == self.binding0.root_identity[0] and wire_id(identity) == ids[i])
                return True
        except (ValueError, OSError, pywintypes.error):
            return False

    def publish(self, recipient, sid, kind, deliver, hook=None, *, admitted=None, before_commit=None):
        # The local test sink represents the last synchronous handoff to transport.
        with self.access.lock:
            grant = self.permit
            check(admitted is None or (grant and grant[2] is admitted))
            check(self.live and grant and grant[:2] == (sid, recipient))
            check(self.access.generation(*RIGHTS) == self.binding0.permission)
        check(self.binding() == self.binding0)
        candidates = self.candidates(kind) if kind != 'summary' else []
        if hook:
            hook()
        visible = [r for r in candidates if self.current(r[0],r[2],r[3])]
        rows = [[r[0],r[1]] for r in visible]
        payload = json.dumps(dict(historical=True, partial=self.partial, rows=rows,
                                  **{k:self.stats[k] for k in ('files','dirs','logical','unique')}))
        if before_commit:
            before_commit()
        # Recheck the selected rows after preparation on the queued transport path.
        if admitted is not None:
            check(all(self.current(n,d,ids) for n,_,d,ids in visible))
        with self.access.lock, self.scope.lock:
            check(self.live and self.permit is grant and self.p.poll() is None)
            check(self.binding() == self.binding0)
            deliver(payload)

    def close(self):
        with self.access.lock:
            self.live = False
            self.permit = None
        try:
            if self.p and self.p.poll() is None:
                try:
                    self.send(self.sid+' X')
                    self.p.wait(2)
                except (OSError, subprocess.TimeoutExpired):
                    self.p.kill()
        finally:
            if self.job:
                win32api.CloseHandle(self.job)
                self.job = None
            if self.timeout:
                self.timeout.cancel()
            if self.p:
                if self.p.poll() is None:
                    self.p.kill()
                self.p.wait(5)
                self.p.stdin.close()
                self.p.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
