"""Core Audio in the runtime MTA. Never touch the endpoint/master volume."""

import ctypes as c
from contextlib import ExitStack
from uuid import UUID

import psutil

Ptr = c.c_void_p
UInt = c.c_uint32
Float = c.c_float
AUDCLNT_S_NO_SINGLE_PROCESS = 0x0889000D


def guid(value):
    return (c.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le)


def invoke(obj, slot, *args):
    vtable = c.cast(obj, c.POINTER(c.POINTER(Ptr)))[0]
    call = c.WINFUNCTYPE(c.c_long, Ptr, *(type(arg) for arg in args))(vtable[slot])
    hr = call(obj, *args)
    if hr < 0:
        raise OSError(hr, "Core Audio unavailable")
    return hr


def session_pid(control):
    # GetProcessId may succeed with only the initial PID of a shared session.
    # This neither identifies the other clients nor invalidates other sessions.
    pid = UInt()
    hr = invoke(control, 14, c.pointer(pid))
    if hr == AUDCLNT_S_NO_SINGLE_PROCESS:
        return None
    return pid.value if hr == 0 else None


def out(obj, slot, *args, kind=Ptr):
    result = kind()
    invoke(obj, slot, *args, c.pointer(result))
    return result


def release(obj):
    table = c.cast(obj, c.POINTER(c.POINTER(Ptr)))[0]
    c.WINFUNCTYPE(UInt, Ptr)(table[2])(obj)


def matches(app, pid):
    process = psutil.Process(pid)
    if "!" not in app:
        name = process.name().casefold()
        return app.casefold() in {name, name.removesuffix(".exe")}
    kernel = c.windll.kernel32
    kernel.OpenProcess.restype = Ptr
    handle = Ptr(kernel.OpenProcess(0x1000, False, pid))
    if not handle:
        return False
    try:
        size, value = UInt(512), c.create_unicode_buffer(512)
        return kernel.GetApplicationUserModelId(handle, c.byref(size), value) == 0 and value.value == app
    finally:
        kernel.CloseHandle(handle)


def candidates(stack, app):
    def own(obj):
        stack.callback(release, obj)
        return obj

    enum = Ptr()
    if c.windll.ole32.CoCreateInstance(guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), None, 1,
                                       guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), c.byref(enum)):
        raise OSError("MMDeviceEnumerator unavailable")
    devices = own(out(own(enum), 3, UInt(0), UInt(1)))
    for index in range(out(devices, 3, kind=UInt).value):
        device = own(out(devices, 4, UInt(index)))
        manager = own(out(device, 3, c.pointer(guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")), UInt(23), Ptr()))
        sessions = own(out(manager, 5))
        for i in range(out(sessions, 3, kind=UInt).value):
            session = own(out(sessions, 4, UInt(i)))
            if out(session, 3, kind=UInt).value != 1:
                continue
            control = own(out(session, 0, c.pointer(guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"))))
            try:
                pid = session_pid(control)
                if pid and matches(app, pid):
                    volume = own(out(session, 0, c.pointer(guid("87CE5498-68D6-44E5-9215-6DA47EF883D8"))))
                    identifier = out(control, 13)
                    try:
                        yield volume, (c.wstring_at(identifier), pid, psutil.Process(pid).create_time()), pid
                    finally:
                        c.windll.ole32.CoTaskMemFree(identifier)
            except (psutil.Error, ProcessLookupError):
                continue


def mixer(app, action="", value=0, expected=None, *, reasons=None):
    """Enumerate all render devices again just before changing a session."""
    def reject(message):
        if reasons is not None:
            reasons.append(message)
        return None

    try:
        with ExitStack() as stack:
            found = list(candidates(stack, app))
            if not found:
                return reject("Нет активного отдельного аудиопотока приложения. Включите воспроизведение.")
            if len(found) != 1:
                return reject("У приложения несколько активных аудиопотоков. Оставьте один источник вывода.")
            volume, identity, pid = found[0]
            if action:
                if (expected != identity or not matches(app, pid)
                        or psutil.Process(pid).create_time() != identity[2]):
                    return reject("Устройство или процесс сменился. Дождитесь обновления громкости.")
                if action == "volume":
                    invoke(volume, 3, Float(value/100), Ptr())
                elif action == "mute":
                    invoke(volume, 5, UInt(bool(value)), Ptr())
            return identity, round(100*out(volume, 4, kind=Float).value), bool(out(volume, 6, kind=UInt).value)
    except (OSError, ValueError, psutil.Error):
        return reject("Windows не предоставила доступ к микшеру приложения.")
