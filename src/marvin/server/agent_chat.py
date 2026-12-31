"""Optional native client for the local portal agent. No HTTP relay or transcript store."""
import asyncio
import hashlib
import ipaddress
import json
import os
import stat
import tempfile
import time
from pathlib import Path
from typing import Literal

from pydantic import Field

from marvin.core.config import Model
from marvin.core.link import encode
from marvin.core.metadata import DeviceID, Digest
from marvin.core.rich_response import RichResponse

from . import enrollment, household, phone_inbox

SOCKET = Path("/run/marvin-agent/chat.sock")
MEMBERS = Path("/run/marvin-portal-members")
LIMIT = 256 * 1024


class Notice(Model):
    id: DeviceID
    thread: DeviceID
    type: Literal["answer", "approval"]
    at: int


class Choice(Model):
    id: str = Field(min_length=1, max_length=160)
    name: str
    group: str
    blocked: bool
    loaded: bool


class Thread(Model):
    thread: DeviceID
    title: str
    at: int
    status: str


class Step(Model):
    label: str
    detail: str = ""
    state: str


class Action(Model):
    title: str = Field(min_length=1, max_length=32000)
    detail: str = Field(max_length=32000)
    command: str | None = Field(default=None, max_length=32000)
    expires: int
    ticket: Digest


class Job(Model):
    id: DeviceID
    thread: DeviceID
    question: str
    answer: str
    status: Literal["queued", "running", "waiting", "done", "cancelled", "expired", "failed"]
    phase: str
    created: int
    at: int
    model: str
    error: str = ""
    can_cancel: bool
    steps: list[Step] = Field(max_length=100)
    approval: Action | None = None
    rich_response: dict | None = None


class Reply(Model):
    version: Literal[1]
    owner: bool
    notices: list[Notice] = Field(max_length=100)
    models: list[Choice] | None = Field(default=None, max_length=100)
    threads: list[Thread] | None = Field(default=None, max_length=100)
    thread: DeviceID | None = None
    jobs: list[Job] | None = Field(default=None, max_length=32)
    truncated: bool = False


def clean(reply, query, scope):
    if not isinstance(reply, dict) or reply.get("version") != 1:
        raise ValueError
    if "error" in reply:
        error = reply["error"]
        if error not in ("invalid", "stale", "forbidden", "busy", "unknown", "unavailable"):
            raise ValueError
        return dict(version=1, scope=scope, error=error)
    value = Reply.model_validate(reply)
    if not value.owner and any(n.type == "approval" for n in value.notices):
        raise ValueError
    if value.thread != query.thread or (value.jobs is None) != (query.thread is None):
        raise ValueError
    if query.action == "sync" and (value.models is not None or value.threads is not None):
        raise ValueError
    for job in value.jobs or []:
        if job.thread != value.thread or job.approval and (not value.owner or job.status != "waiting"):
            raise ValueError
        if job.rich_response is not None:
            try:
                parsed = RichResponse.model_validate(job.rich_response)
                job.rich_response = parsed.model_dump(mode="json", exclude_none=True)
            except (ValueError, OverflowError):
                job.rich_response = None  # the original answer remains readable
    result = value.model_dump(mode="json", exclude_none=True)
    tag = hashlib.sha256(encode([scope, query.action, result])).hexdigest()
    if query.known == tag:
        return dict(version=1, scope=scope, known=tag, unchanged=True)
    return dict(result, scope=scope, known=tag)


async def exchange(packet):
    # The portal owns the socket. It gives only the Marvin group connect access.
    info = SOCKET.lstat()
    parent = SOCKET.parent.lstat()
    if (not stat.S_ISSOCK(info.st_mode) or not stat.S_ISDIR(parent.st_mode)
            or info.st_uid != parent.st_uid or info.st_mode & 0o007 or parent.st_mode & 0o022):
        raise PermissionError
    reader, writer = await asyncio.open_unix_connection(str(SOCKET), limit=LIMIT)
    try:
        writer.write(json.dumps(packet, separators=(",", ":"), ensure_ascii=False).encode() + b"\n")
        await writer.drain()
        return json.loads(await reader.readuntil(b"\n"))
    finally:
        writer.close()


def identity(store, row):
    if not isinstance(row, enrollment.Paired) or row.kind != "phone":
        return None
    owner = store.run(phone_inbox.scope, store.run(household.read), row)
    if owner:
        marker = owner["assignment"]
        return dict(device=row.device_id, profile=owner["profile_id"],
                    since=0 if marker == "initial" else int(float(marker) * 1000),
                    assignment=hashlib.sha256(encode([row.device_id, row.digest, owner])).hexdigest())


async def poll(store, row, query):
    origin = identity(store, row)
    if not origin:
        return None
    scope = origin["assignment"]
    if query.scope != scope and (query.action != "sync" or query.scope):
        return dict(version=1, scope=scope, error="stale")
    packet = query.model_dump(exclude_none=True, exclude={"scope", "known"})
    try:
        async with asyncio.timeout(4.5):
            reply = await exchange(dict(packet, version=1, **origin))
        result = clean(reply, query, scope)
    except (OSError, EOFError, asyncio.LimitOverrunError, ValueError, TypeError, RecursionError, OverflowError):
        # After a lost receipt the caller must reconcile, never resend an approval.
        result = dict(version=1, scope=scope, error="unknown" if query.request else "unavailable")
    return result if origin == identity(store, row) else None


def mark_presence(live, row, profile, address):
    """Preserve the LAN portal's short-lived local presence indication across upgrades."""
    try:
        address = str(ipaddress.ip_address(address))
        key = (address, profile)
        now = time.monotonic()
        last, stamp = getattr(live, "presence", (None, 0))
        if last == key and now - stamp < 8:
            return
        name = hashlib.sha256(row.device_id.encode()).hexdigest()
        tag = hashlib.sha256((row.device_id + "/" + (profile or "shared")).encode()).hexdigest()
        with tempfile.NamedTemporaryFile(dir=MEMBERS, delete=False) as f:
            f.write(f"{address} {tag}".encode("ascii"))
        try:
            os.chmod(f.name, 0o644)
            os.replace(f.name, MEMBERS / name)
        finally:
            Path(f.name).unlink(missing_ok=True)
        live.presence = (key, now)
    except (OSError, ValueError):
        pass  # Local presence is optional and never a Link credential.
