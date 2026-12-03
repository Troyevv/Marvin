"""Atomically publish verified text, with durable before/after evidence for recovery."""

from contextlib import contextmanager
import ctypes
from hashlib import sha256
import os
import shutil
from uuid import uuid4

from .file_scope import file_info, open_file, require_normalized_handle, stream_identity


@contextmanager
def source_file(path):
    if os.name != "nt":
        with open_file(path) as stream:
            yield stream, None
        return

    # A name-based replace can displace an object swapped after the final check.
    # An NTFS transaction isolates writes on the verified file handle through commit.
    import msvcrt
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ktm = ctypes.WinDLL("ktmw32", use_last_error=True)
    create = ktm.CreateTransaction
    create.argtypes = [
        w.LPVOID,
        w.LPVOID,
        w.DWORD,
        w.DWORD,
        w.DWORD,
        w.DWORD,
        w.LPCWSTR,
    ]
    create.restype = w.HANDLE
    open_tx = kernel.CreateFileTransactedW
    open_tx.argtypes = [
        w.LPCWSTR,
        w.DWORD,
        w.DWORD,
        w.LPVOID,
        w.DWORD,
        w.DWORD,
        w.HANDLE,
        w.HANDLE,
        w.LPVOID,
        w.LPVOID,
    ]
    open_tx.restype = w.HANDLE
    invalid = ctypes.c_void_p(-1).value

    def checked(handle):
        if handle == invalid or not handle:
            code = ctypes.get_last_error()
            if code in (1, 50, 6801, 6805, 6831):
                raise ValueError("unsupported")
            raise ctypes.WinError(code)
        return w.HANDLE(handle)

    transaction = checked(create(None, None, 0, 0, 0, 0, None))
    try:
        # Share reads only, disallow deletion, never follow a leaf reparse point.
        handle = checked(
            open_tx(
                str(path),
                0xC0000000,
                1,
                None,
                3,
                0x00200000,
                None,
                transaction,
                None,
                None,
            )
        )
        try:
            require_normalized_handle(handle.value, path)
            fd = msvcrt.open_osfhandle(handle.value, os.O_BINARY | os.O_RDWR)
        except BaseException:
            kernel.CloseHandle(handle)
            raise
        with os.fdopen(fd, "r+b", buffering=0) as stream:
            yield stream, transaction
    finally:
        # Closing the last handle aborts an uncommitted transaction, including process exit.
        kernel.CloseHandle(transaction)


def publish(path, stage, transaction):
    if transaction is not None:
        ktm = ctypes.WinDLL("ktmw32", use_last_error=True)
        if not ktm.CommitTransaction(transaction):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        os.replace(stage, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def same_object(a, b):
    return (a.device, a.inode) == (b.device, b.inode)


def journal(store, plan, index, original, identity, stage_name):
    def intent(db):
        db.execute(
            "UPDATE file_material SET original=? WHERE operation_id=? AND ordinal=?",
            (original, plan.operation_id, index),
        )
        db.execute(
            "INSERT INTO file_replace_intent(operation_id,ordinal,staged,original_hash,stage_name) VALUES(?,?,?,?,?)",
            (
                plan.operation_id,
                index,
                identity.model_dump_json(),
                sha256(original).hexdigest(),
                stage_name,
            ),
        )

    store.run(intent)


def replace(store, plan, index, path, source, transaction, data, authorize):
    step = plan.steps[index]
    original = source.read(65537)
    original.decode("utf8")
    if len(original) > 65536 or stream_identity(source) != step.before:
        raise ValueError("stale_target")

    def write_verified(target):
        target.seek(0)
        target.write(data)
        target.truncate()
        os.fsync(target.fileno())
        target.seek(0)
        if target.read() != data:
            raise ValueError("conflict")

    if transaction is not None:
        journal(store, plan, index, original, step.before, None)
        write_verified(source)
        authorize()
        publish(path, None, transaction)
        # Query the committed name after releasing the transactional stream in the caller.
        return step.before.model_copy(update={"size": len(data)})

    stage = path.with_name(".marvin-stage-" + uuid4().hex)
    staged = None
    try:
        with open_file(stage, create=True, write=True) as target:
            staged = stream_identity(target)
            journal(store, plan, index, original, staged, stage.name)
            st = os.fstat(source.fileno())
            os.fchown(target.fileno(), st.st_uid, st.st_gid)
            shutil.copystat(path, stage, follow_symlinks=False)
            write_verified(target)
        staged = file_info(stage)
        authorize()
        if file_info(path) != step.before or file_info(stage) != staged:
            raise ValueError("stale_target")
        publish(path, stage, None)
        return staged
    finally:
        if staged and os.path.lexists(stage) and same_object(file_info(stage), staged):
            stage.unlink()


def clean_private(store, plan, index, path):
    from marvin.core.file_plan import FileIdentity

    row = store.run(
        lambda db: db.execute(
            "SELECT stage_name,staged FROM file_replace_intent WHERE operation_id=? AND ordinal=?",
            (plan.operation_id, index),
        ).fetchone()
    )
    if not row or not row["stage_name"]:
        return
    candidate = path.with_name(row["stage_name"])
    if os.path.lexists(candidate) and same_object(
        file_info(candidate), FileIdentity.model_validate_json(row["staged"])
    ):
        candidate.unlink()
