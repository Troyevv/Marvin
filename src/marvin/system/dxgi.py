"""Dedicated capacity from IDXGIAdapter1, including integrated and non-NVIDIA adapters."""

import ctypes as c
from ctypes import wintypes as w
from uuid import UUID


class Description(c.Structure):
    _fields_ = [
        ("description", w.WCHAR * 128),
        ("vendor", w.UINT),
        ("device", w.UINT),
        ("subsystem", w.UINT),
        ("revision", w.UINT),
        ("dedicated_video", c.c_size_t),
        ("dedicated_system", c.c_size_t),
        ("shared_system", c.c_size_t),
        ("luid_low", w.DWORD),
        ("luid_high", w.LONG),
        ("flags", w.UINT),
    ]


def method(pointer, index, result, *args):
    vtable = c.cast(pointer, c.POINTER(c.POINTER(c.c_void_p))).contents
    return c.WINFUNCTYPE(result, c.c_void_p, *args)(vtable[index])


def capacities():
    # IDXGIFactory1::EnumAdapters1 and IDXGIAdapter1::GetDesc1 (dxgi.h).
    library = c.WinDLL("dxgi", winmode=0x800)
    iid = (c.c_ubyte * 16).from_buffer_copy(
        UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le
    )
    factory = c.c_void_p()
    create = library.CreateDXGIFactory1
    create.argtypes = [c.c_void_p, c.POINTER(c.c_void_p)]
    create.restype = w.LONG
    if create(iid, c.byref(factory)) < 0:
        raise OSError("source_unavailable")
    try:
        enumerate_adapter = method(factory, 12, w.LONG, w.UINT, c.POINTER(c.c_void_p))
        index = 0
        while True:
            adapter = c.c_void_p()
            status = enumerate_adapter(factory, index, c.byref(adapter))
            if status & 0xFFFFFFFF == 0x887A0002:  # DXGI_ERROR_NOT_FOUND
                return
            if status < 0:
                raise OSError("source_unavailable")
            try:
                desc = Description()
                if (
                    method(adapter, 10, w.LONG, c.POINTER(Description))(
                        adapter, c.byref(desc)
                    )
                    < 0
                ):
                    raise OSError("source_unavailable")
                if not desc.flags & 2:  # DXGI_ADAPTER_FLAG_SOFTWARE
                    yield desc.description, desc.dedicated_video
            finally:
                method(adapter, 2, w.ULONG)(adapter)
            index += 1
    finally:
        method(factory, 2, w.ULONG)(factory)
