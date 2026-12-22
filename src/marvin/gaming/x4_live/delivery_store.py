"""Profile-local queue. Publish immutable history pages before replacing the checkpoint."""
from typing import Literal
from uuid import uuid4

from pydantic import Field

from marvin.core.config import Model, atomic_write
from ..protocol.models import Key
from .deliveries import Delivery, Entry
from .install import regular

CHUNK = 64
PAGE = 12


class Ledger(Model):
    version: Literal[1, 2] = 2
    jobs: list[Delivery] = Field(default_factory=list)


class Archive(Model):
    job: Key
    events: list[Entry] = Field(min_length=CHUNK, max_length=CHUNK)


def load(path):
    if not path.exists():
        return []
    regular(path)
    original = path.read_bytes()
    ledger = Ledger.model_validate_json(original)
    if len({job.id for job in ledger.jobs}) != len(ledger.jobs):
        raise ValueError("conflict")
    if ledger.version == 1:
        backup = path.with_suffix(".v1.bak")
        if not backup.exists():
            atomic_write(backup, original)
    for job in ledger.jobs:
        if not job.closed and job.state != "review":
            if job.state in ("interrupted", "active"):
                job.state = "paused"
                job.reason = "После перезапуска продолжение требует вашего решения."
            job.recovering = True
    return ledger.jobs


def archive_path(path, key):
    return path.with_name(f"{path.stem}-{key}.json")


def commit(path, jobs):
    for job in jobs:
        while len(job.history) > CHUNK:
            key = uuid4().hex
            archive = Archive(job=job.id, events=job.history[-CHUNK:])
            atomic_write(archive_path(path, key), archive.model_dump_json().encode())
            job.archives.insert(0, key)
            del job.history[-CHUNK:]
    atomic_write(path, Ledger(jobs=jobs).model_dump_json().encode())


def history(path, job, offset):
    """Bound a UI read to a page even after thousands of transfers."""
    total = len(job.history) + len(job.archives) * CHUNK
    offset = min(max(0, offset), max(0, total-1))
    events = job.history[offset:offset+PAGE]
    start = max(0, offset - len(job.history))
    while len(events) < PAGE and start < len(job.archives) * CHUNK:
        index, skip = divmod(start, CHUNK)
        chunk = archive_path(path, job.archives[index])
        regular(chunk)
        archive = Archive.model_validate_json(chunk.read_bytes())
        if archive.job != job.id:
            raise ValueError("conflict")
        events.extend(archive.events[skip:skip+PAGE-len(events)])
        start = (index+1)*CHUNK
    return events, offset, total
