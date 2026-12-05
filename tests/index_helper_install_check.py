"""CI check of the separately installed x64 artifact. Never starts the executable."""
import ctypes
from ctypes import wintypes
import json
import os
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


def main():
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Requires the disposable Windows packaging runner")
    if not helper_available():
        raise AssertionError("The installed helper failed integrity verification")
    with verified_helper() as image:
        check_uac_manifest(image)
        receipt = json.loads(image.with_name(PRODUCT + ".identity.json").read_bytes())
        assert image.name == "MarvinFileIndex.exe" and image.stat().st_size == receipt["size"]
        for file in (image, image.with_name(PRODUCT + ".identity.json")):
            try:
                # No write or truncate. Windows sharing must prevent even the
                # elevated fixture owner from acquiring a write handle during UAC.
                fd = os.open(file, os.O_RDWR | os.O_BINARY)
            except OSError as exc:
                if exc.winerror != 32:
                    raise
            else:
                os.close(fd)
                raise AssertionError("Unpinned machine file")
        print("INDEX_HELPER_INSTALLED", receipt["version"], receipt["revision"], receipt["sha256"])


if __name__ == "__main__":
    main()
