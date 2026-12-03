"""Use the shell's per-user Recycle Bin and operate on explicitly selected items."""
from contextlib import contextmanager
import os
from pathlib import Path


@contextmanager
def apartment():
    if os.name != "nt":
        raise ValueError("unsupported")
    import pythoncom
    pythoncom.CoInitialize()
    try:
        yield
    finally:
        pythoncom.CoUninitialize()


def contents(root):
    from win32com.client import Dispatch
    folder = Dispatch("Shell.Application").NameSpace(10)
    if folder is None:
        raise ValueError("source_unavailable")
    for item in folder.Items():
        origin = item.ExtendedProperty("System.Recycle.DeletedFrom")
        name = item.ExtendedProperty("System.FileName")
        if not origin or not name or Path(name).name != name or item.IsFolder:
            continue
        path = Path(origin) / name
        if path.is_relative_to(root):
            yield path, Path(item.Path)


def delete_shell(path, recycle):
    import pythoncom
    from win32com.shell import shell
    operation = pythoncom.CoCreateInstance(shell.CLSID_FileOperation, None,
                pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IFileOperation)
    # No prompts, no traversal through junctions, abort if a file cannot be recycled.
    flags = 0x4 | 0x10 | 0x400 | 0x00100000 | 0x00040000
    if recycle:
        flags |= 0x00080000  # FOFX_RECYCLEONDELETE
    operation.SetOperationFlags(flags)
    item = shell.SHCreateItemFromParsingName(str(path), None, shell.IID_IShellItem)
    operation.DeleteItem(item)
    operation.PerformOperations()
    if operation.GetAnyOperationsAborted() or path.exists():
        raise ValueError("needs_review")
