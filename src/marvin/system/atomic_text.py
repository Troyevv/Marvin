"""Publish a verified sibling file and retain enough evidence to reconcile a lost receipt."""

import ctypes
from hashlib import sha256
import os
import shutil
from uuid import uuid4

from .file_scope import file_info, open_file, stream_identity


def publish(path, stage, backup):
    if os.name == "nt":
        from ctypes import wintypes as w

        fn = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
        fn.argtypes = [w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, w.DWORD, w.LPVOID, w.LPVOID]
        if not fn(str(path), str(stage), str(backup), 0, None, None):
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


def windows_security(stream):
    import msvcrt
    import win32security as security

    flags = (
        security.DACL_SECURITY_INFORMATION
        | security.OWNER_SECURITY_INFORMATION
        | security.GROUP_SECURITY_INFORMATION
    )
    return security.GetKernelObjectSecurity(
        msvcrt.get_osfhandle(stream.fileno()), flags
    )


def copy_windows_security(target, original):
    import msvcrt
    import win32security as security

    current = windows_security(target)
    if (
        str(current.GetSecurityDescriptorOwner()),
        str(current.GetSecurityDescriptorGroup()),
    ) != (
        str(original.GetSecurityDescriptorOwner()),
        str(original.GetSecurityDescriptorGroup()),
    ):
        raise ValueError("metadata_unavailable")
    flags = security.DACL_SECURITY_INFORMATION

    def dacl(descriptor):
        return security.ConvertSecurityDescriptorToStringSecurityDescriptor(
            descriptor, 1, flags
        )

    if dacl(current) != dacl(original):
        security.SetKernelObjectSecurity(
            msvcrt.get_osfhandle(target.fileno()), flags, original
        )
        if dacl(windows_security(target)) != dacl(original):
            raise ValueError("metadata_unavailable")


def replace(store, plan, index, path, source, data, authorize):
    step = plan.steps[index]
    original = source.read(65537)
    original.decode("utf8")
    if len(original) > 65536 or stream_identity(source) != step.before:
        raise ValueError("stale_target")
    nonce = uuid4().hex
    stage = path.with_name(".marvin-stage-" + nonce)
    backup = path.with_name(".marvin-previous-" + nonce)
    staged = None
    prepared = False
    try:
        original_security = windows_security(source) if os.name == "nt" else None
        with open_file(
            stage, create=True, write=True, security_access=os.name == "nt"
        ) as target:
            staged = stream_identity(target)
            if os.name == "nt":
                copy_windows_security(target, original_security)
            else:
                st = os.fstat(source.fileno())
                os.fchown(target.fileno(), st.st_uid, st.st_gid)
                shutil.copystat(path, stage, follow_symlinks=False)
            target.write(data)
            os.fsync(target.fileno())
            target.seek(0)
            if target.read() != data:
                raise ValueError("conflict")
        staged = file_info(stage)

        def intent(db):
            db.execute(
                "UPDATE file_material SET original=? WHERE operation_id=? AND ordinal=?",
                (original, plan.operation_id, index),
            )
            db.execute(
                "INSERT INTO file_replace_intent VALUES(?,?,?,?,?,?)",
                (
                    plan.operation_id,
                    index,
                    staged.model_dump_json(),
                    sha256(original).hexdigest(),
                    stage.name,
                    backup.name,
                ),
            )

        store.run(intent)
        prepared = True
        authorize()
        if (
            file_info(path) != step.before
            or file_info(stage) != staged
            or os.path.lexists(backup)
        ):
            raise ValueError("stale_target")
        publish(path, stage, backup)
        if os.name == "nt":
            previous = file_info(backup)
            if not same_object(previous, step.before):
                raise ValueError("needs_review")
            # Leave an unidentifiable or unexpected backup in place for reconciliation.
            with open_file(backup) as old:
                if old.read(65537) != original:
                    raise ValueError("needs_review")
        with open_file(path, security_access=os.name == "nt") as saved:
            if (
                not same_object(stream_identity(saved), staged)
                or saved.read(65537) != data
            ):
                raise ValueError("needs_review")
            if os.name == "nt":
                copy_windows_security(saved, original_security)
            return stream_identity(saved)
    finally:
        if (
            not prepared
            and staged is not None
            and os.path.lexists(stage)
            and same_object(file_info(stage), staged)
        ):
            stage.unlink()


def clean_private(store, plan, index, path):
    from marvin.core.file_plan import FileIdentity

    row = store.run(
        lambda db: db.execute(
            "SELECT * FROM file_replace_intent WHERE operation_id=? AND ordinal=?",
            (plan.operation_id, index),
        ).fetchone()
    )
    if not row:
        return
    for name, expected in (
        (row["stage_name"], FileIdentity.model_validate_json(row["staged"])),
        (row["backup_name"], plan.steps[index].before),
    ):
        candidate = path.with_name(name)
        if not os.path.lexists(candidate):
            continue
        try:
            # Remove only verified implementation-owned objects. On Windows bind deletion to the handle.
            from .file_scope import remove_or_move

            with open_file(candidate, delete_access=True) as stream:
                identity = stream_identity(stream)
                expected_hash = (
                    row["original_hash"]
                    if name == row["backup_name"]
                    else plan.steps[index].content_hash
                )
                if (
                    same_object(identity, expected)
                    and sha256(stream.read(65537)).hexdigest() == expected_hash
                ):
                    remove_or_move(stream, candidate, None)
        except (FileNotFoundError, OSError):
            pass
