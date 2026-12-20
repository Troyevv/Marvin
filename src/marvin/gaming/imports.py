"""One private compressed input at a time. Never hold a game file during parsing."""

from collections import Counter
from dataclasses import dataclass, field
import hashlib
import multiprocessing as mp
import os
from pathlib import Path, PureWindowsPath
import shutil
import time

import psutil
from pydantic import Field

from marvin.core.config import Model
from marvin.system.file_scope import FileScope, file_info, is_link, open_file, stream_identity
from .decoder import MIB, VERSION, worker
from .profiles import Profile
from .projection import MAX_OUTPUT


FORMAT_DETAILS = {"invalid_gzip", "invalid_xml", "invalid_zip", "binary_tokens", "missing_fields"}


class Budget(Model, frozen=True):
    compressed: int = Field(256, ge=64, le=512)
    expanded: int = Field(1536, ge=256, le=3072)
    memory: int = Field(256, ge=128, le=512)
    timeout: int = Field(60, ge=15, le=180)


def effective(budget, directory):
    memory = psutil.virtual_memory().available // (4 * MIB)
    disk = (shutil.disk_usage(directory).free // MIB) - 256
    if memory < 128 or disk < 64:
        raise ValueError("resource_limit")
    return budget.model_copy(
        update={"memory": min(memory, budget.memory), "compressed": min(disk, budget.compressed)}
    )


@dataclass
class Source:
    id: str
    profile: Profile
    scope: FileScope
    token: str
    root: Path
    budget: Budget | None
    automatic: bool = True
    remote: bool = False
    latest: dict | None = None
    stamp: str | None = None
    rejected: str | None = None
    failure: str | None = None
    task: str | None = None
    active: Budget | None = None
    observed: str | None = None
    progress: int | None = None
    verified: bool = False
    dirty: bool = True
    pending: bool = False
    watch: object = None
    counts: Counter = field(default_factory=Counter)
    generation: int = 0
    limited: Budget | None = None
    remote_epoch: int = 0
    stage: str | None = None
    detected: str | None = None
    detail: str | None = None
    retry_at: float = 0

    @property
    def state(self):
        if self.task:
            return "indexing"
        if self.failure in ("incomplete", "waiting_for_save"):
            return "waiting"
        if self.failure == "source_unavailable":
            return "unavailable"
        if self.failure:
            return "error"
        if not self.automatic:
            return "paused"
        return "ready" if self.latest and not self.pending else "waiting"

    def changed(self, parents):
        # DirectoryWatch reports relative parent directories, or None on overflow.
        return parents is None or any(
            len(PureWindowsPath(p).parts) <= self.profile.save_depth for p in parents
        )

    def candidate(self):
        # Keep relative names local. Pin every directory before listing it, and
        # re-pin the complete path when copying the winning file.
        pending = [(".", 0)]
        latest = None
        remaining = 4096
        while pending:
            relative, depth = pending.pop()
            with (
                self.scope.pinned(relative, self.token, directory=True) as directory,
                os.scandir(directory) as entries,
            ):
                for entry in entries:
                    remaining -= 1
                    if remaining < 0:
                        raise ValueError("resource_limit")
                    path = Path(entry.path)
                    if entry.is_dir(follow_symlinks=False):
                        if depth < self.profile.save_depth and not is_link(entry.stat(follow_symlinks=False)):
                            pending.append((str(path.relative_to(self.root)), depth + 1))
                        continue
                    name = entry.name.lower()
                    if not name.endswith(self.profile.suffix) or any(
                        part in self.profile.temporary for part in name.replace("_", ".").split(".")
                    ):
                        continue
                    info = file_info(path)
                    item = (info.modified_ns, info.changed_ns, str(path.relative_to(self.root)), info)
                    if latest is None or item[:3] > latest[:3]:
                        latest = item
        return latest[2:] if latest else None

    def close(self):
        if self.watch:
            self.watch.close()
            self.watch = None


def copy_input(source, candidate, directory, check):
    name, expected = candidate
    limit = (
        source.active.expanded if source.profile.compression == "plain" else source.active.compressed
    ) * MIB
    if expected.size > min(limit, 512 * MIB) or shutil.disk_usage(directory).free < expected.size + 256 * MIB:
        source.detail = (
            ("expanded" if source.profile.compression == "plain" else "compressed")
            if expected.size > limit
            else "disk"
        )
        raise ValueError("resource_limit")
    revision = VERSION if source.profile.decoder == "xml-v1" else source.profile.decoder
    digest = hashlib.sha256((source.profile.fingerprint + revision).encode())
    check()
    with source.scope.pinned(name, source.token) as path, open_file(path) as stream:
        source.counts["open"] += 1
        if stream_identity(stream) != expected:
            raise ValueError("waiting_for_save")
        with (Path(directory) / "input.bin").open("xb") as output:
            total = 0
            while chunk := stream.read(MIB):
                check()
                total += len(chunk)
                if total > expected.size:
                    raise ValueError("waiting_for_save")
                output.write(chunk)
                digest.update(chunk)
        if total != expected.size or stream_identity(stream) != expected or file_info(path) != expected:
            raise ValueError("waiting_for_save")
    source.counts["hash"] += 1
    return output.name, digest.hexdigest()


def run_decoder(source, path, check):
    ctx = mp.get_context("spawn")
    percent = ctx.RawValue("i", 0)
    reader, writer = ctx.Pipe(False)
    budget = source.active
    child = ctx.Process(target=worker, args=(path, source.profile, budget, percent, writer), daemon=True)
    check()
    start = time.monotonic()
    child.start()
    writer.close()
    source.counts["decode"] += 1
    try:
        process = psutil.Process(child.pid)
        while True:
            check()
            if time.monotonic() - start > budget.timeout:
                source.detail = "timeout"
                raise ValueError("resource_limit")
            if reader.poll(0.075):
                result = reader.recv_bytes(MAX_OUTPUT)
                if result.startswith(b"{"):
                    return result
                if result.startswith(b"version:"):
                    source.detected = result[8:].decode("utf-8")
                    continue
                code = result.decode("ascii")
                if code in FORMAT_DETAILS:
                    source.detail = code
                    raise ValueError("unsupported_format")
                if code in {"expanded", "memory", "projection"}:
                    source.detail = code
                    raise ValueError("resource_limit")
                raise ValueError(code)
            if not child.is_alive():
                raise ValueError("source_unavailable")
            if (
                process.memory_info().rss > budget.memory * MIB
                or psutil.virtual_memory().available < 64 * MIB
            ):
                source.detail = "memory"
                raise ValueError("resource_limit")
            source.progress = percent.value
    except (EOFError, psutil.Error):
        raise ValueError("source_unavailable") from None
    finally:
        reader.close()
        if child.is_alive():
            child.kill()
        child.join()
        child.close()
