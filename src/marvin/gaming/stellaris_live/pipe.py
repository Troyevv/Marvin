"""One short-lived, serialized JSON-RPC conversation with the stock Yidhar plugin."""

import ctypes
import json
import os
from pathlib import Path
import struct
import time

import psutil


PIPE = r"\\.\pipe\stellaris_mcp_bridge"
MAX_REPLY = 8 * 1024**2
BUILD = 0x6B12A621  # sdk signature, Corona Borealis 4.6.2 Windows x64


def check_build(path):
    with open(path, "rb") as file:
        if file.read(2) != b"MZ":
            raise ValueError("unsupported_version")
        file.seek(60)
        offset = file.read(4)
        if len(offset) == 4:
            file.seek(int.from_bytes(offset, "little"))
            if file.read(4) == b"PE\0\0" and file.read(2) == b"\x64\x86":
                file.read(2)
                if file.read(4) == struct.pack("<I", BUILD):
                    return
    raise ValueError("unsupported_version")


class Pipe:
    def __init__(self):
        self.counter = 0

    def __enter__(self):
        if os.name != "nt":
            raise ValueError("source_unavailable")
        import _winapi as win

        try:
            self.handle = win.CreateFile(PIPE, win.GENERIC_READ | win.GENERIC_WRITE, 0, 0,
                                         win.OPEN_EXISTING, win.FILE_FLAG_OVERLAPPED, 0)
        except OSError as exc:
            if exc.winerror not in (2, 231):
                raise
            win.WaitNamedPipe(PIPE, 200)
            self.handle = win.CreateFile(PIPE, win.GENERIC_READ | win.GENERIC_WRITE, 0, 0,
                                         win.OPEN_EXISTING, win.FILE_FLAG_OVERLAPPED, 0)
        try:
            pid = ctypes.c_ulong()
            if not ctypes.windll.kernel32.GetNamedPipeServerProcessId(ctypes.c_void_p(self.handle), ctypes.byref(pid)):
                raise ValueError("source_unavailable")
            process = psutil.Process(pid.value)
            path = Path(process.exe())
            if path.name.casefold() != "stellaris.exe":
                raise ValueError("unsupported_version")
            check_build(path)
            self.pid = pid.value
            self.identity = (self.pid, process.create_time())
            return self
        except BaseException as exc:
            win.CloseHandle(self.handle)
            if isinstance(exc, psutil.Error):
                raise ValueError("source_unavailable") from exc
            raise

    def __exit__(self, *exc):
        import _winapi as win
        win.CloseHandle(self.handle)

    def transfer(self, payload, deadline):
        import _winapi as win

        if payload is None:
            op, _ = win.ReadFile(self.handle, 65536, overlapped=True)
        else:
            op, _ = win.WriteFile(self.handle, payload, overlapped=True)
        timeout = max(0, int((deadline - time.monotonic()) * 1000))
        if win.WaitForSingleObject(op.event, timeout) != win.WAIT_OBJECT_0:
            op.cancel()
            op.GetOverlappedResult(True)
            raise TimeoutError
        size, error = op.GetOverlappedResult(True)
        if error or not size or payload is not None and size != len(payload):
            raise OSError("pipe_closed")
        if payload is None:
            return bytes(op.getbuffer())

    def call(self, method, **params):
        self.counter += 1
        data = dict(id=self.counter, jsonrpc="2.0", method=method, params=params)
        wire = json.dumps(data, ensure_ascii=False, allow_nan=False).encode() + b"\n"
        deadline = time.monotonic() + 3
        self.transfer(wire, deadline)
        buf = bytearray()
        while True:
            chunk = self.transfer(None, deadline)
            buf.extend(chunk)
            if len(buf) > MAX_REPLY:
                raise ValueError("resource_limit")
            if b"\n" in chunk:
                break
        reply = json.loads(buf)
        if (not isinstance(reply, dict) or reply.get("id") != self.counter or reply.get("jsonrpc") != "2.0"
                or "error" in reply or not isinstance(reply.get("result"), (dict, list))):
            raise ValueError("source_unavailable")
        return reply["result"]
