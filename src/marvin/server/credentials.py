"""Read the installed service's LoadCredential copy. No access to the source key."""

from marvin.core.language import tr

import hashlib
import os
import re
import secrets
import stat
import struct
from pathlib import Path

from .runtime import profile_path


ROUTE_ID = "marvin-route"
FINGERPRINT = "server.route.sha256"


def fingerprint(db):
    row = db.execute("SELECT value FROM local_preferences WHERE name=?", (FINGERPRINT,)).fetchone()
    if row is None:
        return None
    if not isinstance(row[0], str) or not re.fullmatch("[0-9a-f]{64}", row[0]):
        raise ValueError(tr("server.credentials", "Damaged route binding"))
    # Older recovery tools copied unknown preferences verbatim. Only a
    # binding committed after the last restore may authorize a service.
    latest = db.execute("""
        SELECT event FROM audit WHERE event IN
            ('recovery.full','recovery.sqlite','route.bound','route.unbound')
        ORDER BY id DESC LIMIT 1
    """).fetchone()
    return row[0] if latest and latest[0] == "route.bound" else None


def _private(fd, access):
    info = os.fstat(fd)
    mode = stat.S_IMODE(info.st_mode)
    if info.st_uid == os.geteuid():
        return mode == access << 6
    if info.st_uid != 0 or mode != (access << 6 | access << 3):
        return False
    # systemd can grant the service UID access via a named ACL. In that case
    # the group bits reflect the mask, NOT the owning group's permissions.
    # Accept only the exact Linux posix_acl_xattr layout for that grant.
    acl = os.getxattr(fd, "system.posix_acl_access")
    if len(acl) != 44 or acl[:4] != b"\x02\x00\x00\x00":
        return False
    nobody = 0xFFFFFFFF
    return list(struct.iter_unpack("<HHI", acl[4:])) == [
        (1, access, nobody), (2, access, os.geteuid()),  # owner, named user
        (4, 0, nobody), (16, access, nobody), (32, 0, nobody),  # group, mask, other
    ]


def read_key(stream):
    key = stream.read(65)
    if not re.fullmatch(b"[0-9a-f]{64}", key):
        raise ValueError(tr("server.credentials", "Damaged route secret"))
    return key


def service_secret(store):
    directory = Path(os.environ.get("CREDENTIALS_DIRECTORY", ""))
    if not directory.is_absolute() or profile_path(directory).is_relative_to(store.path.parent.resolve()):
        raise PermissionError(tr("server.credentials", "Separate credentials directory required"))
    parent = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if not _private(parent, 5):
            raise PermissionError(tr("server.credentials", "Unsafe credentials directory"))
        fd = os.open(ROUTE_ID, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not _private(fd, 4):
                raise PermissionError(tr("server.credentials", "Unsafe credential"))
            key = read_key(stream)
    finally:
        os.close(parent)
    expected = store.run(fingerprint)
    if not expected or not secrets.compare_digest(expected, hashlib.sha256(key).hexdigest()):
        raise PermissionError(tr("server.credentials", "No active route binding"))
    return key
