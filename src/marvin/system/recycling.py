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
            yield path, Path(item.Path), item


def delete_shell(path, recycle, precondition, matches, bin_item=None):
    import pythoncom
    from win32com.server.exception import COMException
    from win32com.server.policy import DesignatedWrapPolicy
    from win32com.shell import shell, shellcon

    class Deletion:
        _com_interfaces_ = [shell.IID_IFileOperationProgressSink]
        _public_methods_ = ["PreDeleteItem", "PostDeleteItem"]
        status = None
        new_item = False
        veto = None

        def PreDeleteItem(self, flags, item):
            try:
                if recycle and not flags & shellcon.TSF_DELETE_RECYCLE_IF_POSSIBLE:
                    raise ValueError("unsupported")
                if (
                    recycle
                    and Path(item.GetDisplayName(shellcon.SIGDN_FILESYSPATH)) != path
                ):
                    raise ValueError("stale_target")
                precondition()
            except Exception as exc:
                self.veto = (
                    str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                )
                # A failing HRESULT vetoes the shell operation before it touches the item.
                raise COMException(scode=-2147467260) from None  # E_ABORT

        def PostDeleteItem(self, flags, item, hr, created):
            self.status = hr
            self.new_item = created is not None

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
    if bin_item is None:
        item = shell.SHCreateItemFromParsingName(str(path), None, shell.IID_IShellItem)
    else:
        item = shell.SHCreateItemFromIDList(
            shell.SHGetIDListFromObject(bin_item._oleobj_)
        )
    sink = Deletion()
    # pywin32 provides a server gateway for the sink, but no client wrapper for
    # that interface. Pass the gateway as IUnknown; DeleteItem queries its IID.
    gateway = pythoncom.WrapObject(
        DesignatedWrapPolicy(sink),
        shell.IID_IFileOperationProgressSink,
        pythoncom.IID_IUnknown,
    )
    operation.DeleteItem(item, gateway)
    try:
        operation.PerformOperations()
    finally:
        if sink.veto:
            raise ValueError(sink.veto)
    if sink.status is not None and sink.status < 0:
        raise OSError(None, "shell_delete", str(path), sink.status & 0xFFFF)
    if operation.GetAnyOperationsAborted() or sink.status is None:
        raise ValueError("shell_unverified")
    if recycle and not sink.new_item:
        # Some shell providers omit psiNewlyCreated. Confirm the recycled object by its
        # original name and the very same held file identity before reporting success.
        if not any(
            original == path and matches(physical)
            for original, physical, _ in contents(path.parent)
        ):
            raise ValueError("recycle_unverified")
