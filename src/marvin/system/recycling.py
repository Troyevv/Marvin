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


def delete_shell(path, recycle, precondition):
    import pythoncom
    from win32com.server.exception import COMException
    from win32com.server.util import wrap
    from win32com.shell import shell, shellcon

    class Deletion:
        _com_interfaces_ = [shell.IID_IFileOperationProgressSink]
        _public_methods_ = ["PreDeleteItem", "PostDeleteItem"]
        verified = False

        def PreDeleteItem(self, flags, item):
            try:
                if recycle and not flags & shellcon.TSF_DELETE_RECYCLE_IF_POSSIBLE:
                    raise ValueError("unsupported")
                if Path(item.GetDisplayName(0x80058000 - 2**32)) != path:
                    raise ValueError("stale_target")
                precondition()
            except Exception:
                # A failing HRESULT vetoes the shell operation before it touches the item.
                raise COMException(scode=-2147467260) from None  # E_ABORT

        def PostDeleteItem(self, flags, item, hr, created):
            self.verified = hr >= 0 and (not recycle or created is not None)

    operation = pythoncom.CoCreateInstance(
        shell.CLSID_FileOperation, None, pythoncom.CLSCTX_ALL, shell.IID_IFileOperation
    )
    flags = (
        shellcon.FOF_SILENT
        | shellcon.FOF_NOCONFIRMATION
        | shellcon.FOF_NOERRORUI
        | shellcon.FOFX_EARLYFAILURE
    )
    if recycle:
        flags |= 0x00080000 | 0x20000000  # FOFX_RECYCLEONDELETE | FOFX_ADDUNDORECORD
    operation.SetOperationFlags(flags)
    item = shell.SHCreateItemFromParsingName(str(path), None, shell.IID_IShellItem)
    sink = Deletion()
    operation.DeleteItem(item, wrap(sink, shell.IID_IFileOperationProgressSink))
    operation.PerformOperations()
    if operation.GetAnyOperationsAborted() or not sink.verified or path.exists():
        raise ValueError("needs_review")
