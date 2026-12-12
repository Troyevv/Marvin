"""Snapshot a stopped service as its own UID, including committed WAL pages."""

import hashlib
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import pysqlite3 as sql

from marvin.core.storage import snapshot
from marvin.server.runtime import locked_profile, read_device, server_policy


def backup(profile):
    with locked_profile(profile, create=False) as (locked, _):
        source = locked / "core.sqlite"
        device = read_device(source)
        server_policy(locked / "access-policy.json")
        directory = Path(tempfile.mkdtemp(dir=profile.parent, prefix="backup-"))
        target = directory / "core.sqlite"
        with closing(sql.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
            snapshot(db, target)
        if read_device(target) != device:
            raise ValueError("Другое устройство в снимке")
        with target.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        print(f"device_id={device}\nbackup={target}\nsha256={checksum}", flush=True)


if __name__ == "__main__":
    backup(Path(sys.argv[1]))
