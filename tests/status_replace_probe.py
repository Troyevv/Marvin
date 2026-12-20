from pathlib import Path
import tempfile
import ctypes as c
from ctypes import wintypes as w
import win32file
from marvin.edgpt.collector import open_snapshot

def replace_file(temp, path):
    replace = c.WinDLL("kernel32", use_last_error=True).ReplaceFileW
    if not replace(str(path), str(temp), None, 0, None, None):
        raise c.WinError(c.get_last_error())

def rename_ex(temp, path):
    name = str(path)
    length = len(name.encode("utf-16-le"))
    class Rename(c.Structure):
        _fields_ = [("flags", w.DWORD), ("root", w.HANDLE), ("length", w.DWORD),
                    ("name", c.c_wchar * (length // 2 + 1))]
    info = Rename(3, None, length, name)
    fn = c.WinDLL("kernel32", use_last_error=True).SetFileInformationByHandle
    handle = win32file.CreateFile(str(temp), 0x10000, 7, None, 3, 0, None)
    try:
        if not fn(w.HANDLE(int(handle)), 22, c.byref(info), c.sizeof(info)):
            raise c.WinError(c.get_last_error())
    finally:
        handle.Close()

def exercise(write, held):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / 'Status.json'
        temp = path.with_suffix('.tmp')
        path.write_bytes(b'old')
        temp.write_bytes(b'new')
        with open_snapshot(path) as reader:
            if not held: reader.close()
            try:
                write(temp, path)
            except OSError as exc:
                print(write.__name__, 'reader held', held, exc, flush=True)
                return exc.winerror
            assert path.read_bytes() == b'new' and not temp.exists()
            if held: assert reader.read() == b'old'
            print(write.__name__, 'reader held', held, 'success', flush=True)
            return 0
for method in (Path.replace, replace_file, rename_ex):
    for held in (False, True):
        exercise(method, held)
