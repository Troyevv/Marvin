"""Snapshot a stopped service as its own UID, including committed WAL pages."""

from marvin.core import language
from marvin.core.language import tr

import hashlib
import os
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import pysqlite3 as sql

from marvin.core.storage import snapshot
from marvin.server.n8n.history import backup_catalogue
from marvin.server.runtime import check_device, locked_profile, server_policy


def backup(profile):
    with locked_profile(profile, create=False) as (locked, _):
        source = locked / "core.sqlite"
        server_policy(locked / "access-policy.json")
        directory = Path(tempfile.mkdtemp(dir=profile.parent, prefix="backup-"))
        target = directory / "core.sqlite"
        with closing(sql.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
            device = check_device(db)
            snapshot(db, target)
            catalogue = backup_catalogue(db, locked, directory)
        # A normal read-only open of a WAL database can create empty sidecars.
        # Recovery accepts only a standalone snapshot.
        with closing(sql.connect(target.as_uri() + "?immutable=1", uri=True)) as copy:
            if check_device(copy) != device:
                raise ValueError(tr("server.backup", "The snapshot belongs to a different device"))
        with target.open("rb") as stream:
            os.fsync(stream.fileno())
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        for parent in (directory, directory.parent):
            fd = os.open(parent, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        if catalogue:
            print(f"workflows_sha256={catalogue}", flush=True)
        print(f"device_id={device}\nbackup={target}\nsha256={checksum}", flush=True)


if __name__ == "__main__":
    language.activate(language.resolve(language.server_profile()))
    backup(Path(sys.argv[1]))
