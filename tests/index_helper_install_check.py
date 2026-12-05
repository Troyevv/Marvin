"""CI check of the separately installed x64 artifact. Never starts the executable."""
import ctypes
from ctypes import wintypes
import json
import os
import sys
from xml.etree import ElementTree

from marvin.system.index_helper_target import PRODUCT, helper_available, verified_helper


def check_uac_manifest(image):
    # Load the PE resource as data only. Never start code from the installer
    # during this check, or trust CMake flags in place of the embedded manifest.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    load = kernel.LoadLibraryExW
    load.argtypes = (wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD)
    load.restype = wintypes.HMODULE
    find = kernel.FindResourceW
    find.argtypes = (wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p)
    find.restype = wintypes.HANDLE
    size = kernel.SizeofResource
    size.argtypes = (wintypes.HMODULE, wintypes.HANDLE)
    size.restype = wintypes.DWORD
    resource = kernel.LoadResource
    resource.argtypes = (wintypes.HMODULE, wintypes.HANDLE)
    resource.restype = wintypes.HANDLE
    lock = kernel.LockResource
    lock.argtypes = (wintypes.HANDLE,)
    lock.restype = ctypes.c_void_p
    kernel.FreeLibrary.argtypes = (wintypes.HMODULE,)
    module = load(str(image), None, 0x22)  # AS_DATAFILE | AS_IMAGE_RESOURCE
    if not module:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        item = find(module, 1, 24)  # CREATEPROCESS_MANIFEST_RESOURCE_ID, RT_MANIFEST
        if not item:
            raise AssertionError("No executable manifest found")
        pointer = lock(resource(module, item))
        if not pointer:
            raise ctypes.WinError(ctypes.get_last_error())
        raw = ctypes.string_at(pointer, size(module, item))
        levels = ElementTree.fromstring(raw).findall(".//{urn:schemas-microsoft-com:asm.v3}requestedExecutionLevel")
        if len(levels) != 1 or levels[0].attrib != dict(level="requireAdministrator", uiAccess="false"):
            raise AssertionError("The built component did not declare its elevation level")
    finally:
        kernel.FreeLibrary(module)


def write_open_error(path):
    """Request write access to an existing file without truncating or writing it."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    open_file.restype = wintypes.HANDLE
    # FILE_WRITE_DATA, share read/write/delete, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL.
    handle = open_file(str(path), 2, 7, None, 3, 0x80, None)
    if handle == wintypes.HANDLE(-1).value:
        return ctypes.get_last_error()
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    if not kernel.CloseHandle(handle):
        raise ctypes.WinError(ctypes.get_last_error())
    return 0


def check_write_open(paths, expected):
    for path in paths:
        actual = write_open_error(path)
        if actual != expected:
            raise AssertionError(f"{path.name}: CreateFileW(FILE_WRITE_DATA) returned {actual}, expected {expected}")


def main(standard_user=False):
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Requires the disposable Windows packaging runner")
    if bool(ctypes.windll.shell32.IsUserAnAdmin()) == standard_user:
        raise AssertionError("Unexpected Windows account for the write-access check")
    if not helper_available():
        raise AssertionError("The installed helper failed integrity verification")
    with verified_helper() as image:
        files = (image, image.with_name(PRODUCT + ".identity.json"))
        receipt = json.loads(files[1].read_bytes())
        assert image.name == "MarvinFileIndex.exe" and image.stat().st_size == receipt["size"]
        if not standard_user:
            check_uac_manifest(image)
            check_write_open(files, 32)  # ERROR_SHARING_VIOLATION
    # With the share lock released, the machine administrator can open both
    # existing files for writing. The standard account is denied by the DACL.
    check_write_open(files, 5 if standard_user else 0)  # ERROR_ACCESS_DENIED or success
    print("INDEX_HELPER_INSTALLED", receipt["version"], receipt["revision"], receipt["sha256"],
          "standard_write_denied" if standard_user else "admin_write_pinned_then_released")


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--standard-user"]):
        raise SystemExit("Expected an optional --standard-user")
    main(standard_user=bool(sys.argv[1:]))
