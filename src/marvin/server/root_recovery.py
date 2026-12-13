"""One transient PID 1 timer for a signed change. No dependency on Marvin at trigger time."""

import os
from pathlib import Path
import re
import subprocess
import time
from typing import Annotated, Literal

from pydantic import Field

from marvin.core.config import Model
from marvin.core.operations import sha

DIRECTORY = Path("/run/marvin-recovery")
CHECK_SECONDS = 20
ACCESS_SECONDS = 90
Check = Annotated[str, Field(min_length=1, max_length=4096)]


class Guard(Model, frozen=True):
    target: Literal["network", "vpn", "firewall", "ssh", "systemd", "marvin"]
    precheck: Check = Field(description="Check prerequisites and save known-good state before apply.")
    verify: Check = Field(description="Local service and management health after apply. Exit 0 only if healthy.")
    rollback: str = Field(min_length=1, max_length=16384, description="Restore known-good state offline.")
    verify_rollback: Check = Field(description="Check restored service and management health.")

    @staticmethod
    def delay(timeout):
        return timeout + CHECK_SECONDS + ACCESS_SECONDS + 15

    def scripts(self):
        return self.precheck, self.verify, self.rollback, self.verify_rollback


# Only this constant program and digests enter the unit definition. The root-only
# snapshots are outside the installation, so even a broken Marvin can be restored.
# rename of the same marker arbitrates between acknowledgement and recovery.
RECOVER = r"""
cd "$1" || exit 0
test -f "$2.armed" || exit 0
mv -T "$2.armed" "$2.restoring" || exit 1
echo "$3  rollback" | sha256sum --strict -c -
echo "$4  verify" | sha256sum --strict -c -
cd /
timeout -k 2 60 /bin/sh "$1/rollback"
timeout -k 2 20 /bin/sh "$1/verify"
rm "$1/rollback" "$1/verify" "$1/$2.restoring"
rmdir "$1"
"""


def system(*args):
    subprocess.run(args, check=True, timeout=4, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def arm(oid, group, command):
    unit = Path(group).name
    if not re.fullmatch(r"marvin-root@[\w.\\:-]+\.service", unit, re.ASCII):
        raise ValueError("invalid_unit")
    guard = command.guard
    delay = guard.delay(command.timeout_seconds)
    name = "marvin-recover-" + oid
    DIRECTORY.mkdir(mode=0o700)
    try:
        for path, text in (("rollback", guard.rollback), ("verify", guard.verify_rollback)):
            (DIRECTORY / path).write_bytes(text.encode())
        # Conflicts + After stop the entire socket service cgroup before restore,
        # including a stalled apply or a descendant that created a new session.
        started = time.monotonic()
        system("/usr/bin/systemd-run", "--quiet", "--description=Marvin local recovery", "--unit=" + name, f"--on-active={delay}s",
               "--timer-property=AccuracySec=1s", "--expand-environment=no",
               "--property=Conflicts=" + unit, "--property=After=" + unit,
               "--property=RuntimeMaxSec=90s", "--property=UMask=0077",
               "--property=StandardOutput=null", "--property=StandardError=null",
               "/usr/bin/env", "-i", "PATH=/usr/sbin:/usr/bin:/sbin:/bin", "HOME=/root", "LANG=C.UTF-8",
               "/bin/sh", "-ec", RECOVER, "marvin-recovery", str(DIRECTORY), oid,
               sha(guard.rollback), sha(guard.verify_rollback))
        system("/usr/bin/systemctl", "is-active", "--quiet", name + ".timer")
        if time.monotonic() - started >= 10:
            raise TimeoutError()
        (DIRECTORY / (oid + ".armed")).touch(exist_ok=False)
    except (OSError, subprocess.SubprocessError):
        # No apply yet. A late timer without this operation's marker is inert.
        (DIRECTORY / "rollback").unlink(missing_ok=True)
        (DIRECTORY / "verify").unlink(missing_ok=True)
        DIRECTORY.rmdir()
        raise


def commit(oid):
    done = DIRECTORY / (oid + ".confirmed")
    os.rename(DIRECTORY / (oid + ".armed"), done)
    (DIRECTORY / "rollback").unlink()
    (DIRECTORY / "verify").unlink()
    done.unlink()
    DIRECTORY.rmdir()
    try:
        system("/usr/bin/systemctl", "stop", "marvin-recover-" + oid + ".timer")
    except (OSError, subprocess.SubprocessError):
        # A stale unit cannot claim another operation's marker.
        pass
