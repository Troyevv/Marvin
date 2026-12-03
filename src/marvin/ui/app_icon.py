"""Small local class icons. No messages to the target, file lookups or shell extensions."""

import base64
import ctypes as C
from ctypes import wintypes as W

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage

from marvin.desktop.windows import api


def class_icon(hwnd, cache):
    user, gdi = C.windll.user32, C.windll.gdi32
    get = api(user, "GetClassLongPtrW", C.c_size_t, W.HWND, C.c_int)
    handle = get(hwnd, -14) or get(hwnd, -34)  # GCLP_HICON, GCLP_HICONSM
    if not handle:
        return ""
    if handle in cache:
        return cache[handle]
    icon = api(user, "CopyIcon", W.HANDLE, W.HANDLE)(handle)
    if not icon:
        return ""
    dc = api(gdi, "CreateCompatibleDC", W.HANDLE, W.HANDLE)(None)
    try:
        # BITMAPINFOHEADER for a top-down, 32-bit BI_RGB DIB.
        import struct
        header = struct.pack("<IiiHHIIiiII", 40, 32, -32, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = C.c_void_p()
        bmp = api(gdi, "CreateDIBSection", W.HANDLE, W.HANDLE, C.c_void_p, W.UINT,
                  C.POINTER(C.c_void_p), W.HANDLE, W.DWORD)(dc, header, 0, C.byref(bits), None, 0)
        if not bmp:
            return ""
        select = api(gdi, "SelectObject", W.HANDLE, W.HANDLE, W.HANDLE)
        previous = select(dc, bmp)
        try:
            if not previous or not bits.value:
                return ""
            C.memmove(bits, bytes.fromhex("352d28ff") * 1024, 4096)
            draw = api(user, "DrawIconEx", W.BOOL, W.HANDLE, C.c_int, C.c_int, W.HANDLE,
                       C.c_int, C.c_int, W.UINT, W.HANDLE, W.UINT)
            if not draw(dc, 0, 0, icon, 32, 32, 0, None, 3):
                return ""
            gdi.GdiFlush()
            pixels = C.string_at(bits, 4096)
            image = QImage(pixels, 32, 32, 128, QImage.Format.Format_RGB32)
            raw = QByteArray()
            stream = QBuffer(raw)
            stream.open(QIODevice.OpenModeFlag.WriteOnly)
            if not image.save(stream, "PNG"):
                return ""
            cache[handle] = "data:image/png;base64," + base64.b64encode(bytes(raw)).decode("ascii")
            return cache[handle]
        finally:
            select(dc, previous)
            api(gdi, "DeleteObject", W.BOOL, W.HANDLE)(bmp)
    finally:
        api(gdi, "DeleteDC", W.BOOL, W.HANDLE)(dc)
        api(user, "DestroyIcon", W.BOOL, W.HANDLE)(icon)
