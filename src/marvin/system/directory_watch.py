"""Subtree notifications on a normal directory handle. An empty buffer signals a gap."""

from pathlib import PureWindowsPath


class DirectoryWatch:
    def __init__(self, path, *, mask=0x15F, buffer_size=32768):
        import pywintypes
        import win32event
        import win32file

        self.handle = win32file.CreateFile(str(path), 1, 7, None, 3, 0x42200000, None)
        self.overlapped = pywintypes.OVERLAPPED()
        self.overlapped.hEvent = win32event.CreateEvent(None, True, False, None)
        self.buffer = win32file.AllocateReadBuffer(buffer_size)
        self.mask = mask
        try:
            self.arm()
        except BaseException:
            self.handle.Close()
            self.overlapped.hEvent.Close()
            raise

    def arm(self):
        import win32event
        import win32file

        win32event.ResetEvent(self.overlapped.hEvent)
        # name, directory name, attributes, size, last write, creation and ACL
        win32file.ReadDirectoryChangesW(
            self.handle, self.buffer, True, self.mask, self.overlapped
        )

    def changes(self):
        import win32event
        import win32file

        if win32event.WaitForSingleObject(self.overlapped.hEvent, 0) != 0:
            return set()
        length = win32file.GetOverlappedResult(self.handle, self.overlapped, False)
        result = set()
        if length:
            for _, name in win32file.FILE_NOTIFY_INFORMATION(self.buffer, length):
                p = PureWindowsPath(name)
                if p.is_absolute() or p.drive or ".." in p.parts:
                    raise ValueError("invalid_change_path")
                result.add(str(p.parent))
        self.arm()
        return result if length else None

    def close(self):
        import ctypes
        from ctypes import wintypes
        import pywintypes
        import win32file

        ctypes.windll.kernel32.CancelIoEx(wintypes.HANDLE(int(self.handle)), None)
        try:
            win32file.GetOverlappedResult(self.handle, self.overlapped, True)
        except pywintypes.error:
            pass
        self.handle.Close()
        self.overlapped.hEvent.Close()
