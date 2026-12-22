"""One cancellable reader per enabled binding. Never hold a Store during I/O."""

import asyncio
from contextlib import contextmanager
import hashlib
import hmac
import io
import json
import logging
import os
from pathlib import Path
import stat
import time
from email.utils import parsedate_to_datetime
from typing import Literal
from uuid import uuid4

import httpx
import pysqlite3
from pydantic import Field

from marvin.core.config import Model
from marvin.core.models import now
from marvin.core.operations import Digest, Id as OperationId
from marvin.core.observations import drain_outbox
from .connections import endpoint
from . import xcom2
from .models import Id, Key
from .stream import Batch, Position, current, ingest
from .domain import Effect, Fact
from .x4 import DetailIssue, DetailQuery, DetailRow

LIMIT = 256 * 1024


@contextmanager
def journal(registry, item):
    path = Path(item.target.location)
    if os.name == "nt":
        with registry.open_file(registry.store, item) as stream:
            yield stream
    else:
        directory = os.open(path.anchor, os.O_DIRECTORY)
        try:
            for name in path.parts[1:-1]:
                child = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                os.close(directory)
                directory = child
            info = os.fstat(directory)
            if (info.st_dev, info.st_ino) != item.target.identity:
                raise ValueError("stale_target")
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("permission_denied")
                yield stream
        finally:
            os.close(directory)


def suffix(stream, offset):
    stream.seek(max(0, offset - 256))
    return hashlib.sha256(stream.read(min(offset, 256))).hexdigest()


def batch_from(raw):
    if len(raw) > LIMIT:
        raise ValueError("resource_limit")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("unsupported_version")
    records = data.get("records")
    if not isinstance(records, list):
        raise ValueError("unsupported_format")
    if len(records) > 128 or any(len(json.dumps(f).encode()) > 4096 for f in records):
        raise ValueError("resource_limit")
    return Batch.model_validate(data)


def warn_invalid(registry, item, generation, count):
    # No paths, raw data, validation messages or identifiers in the log.
    with registry.lock:
        registry.authorize(item, "collect", generation)
        stamp = time.monotonic()
        if stamp < registry.file_warnings.get(item.id, 0):
            return
        registry.file_warnings[item.id] = stamp + 60
    logging.getLogger(__name__).warning("Gaming %s: skipped %d invalid line(s) in scan", item.adapter, count)


def next_batch(reader, offset, size, point, item, seen):
    gr = item.adapter == "journal" and xcom2.is_log(item.game, item.target.producer)
    start = xcom2.start_offset(reader, offset, size) if gr else offset
    reader.seek(start)
    invalid = 0
    end = start
    while end < size and end - start < LIMIT:
        raw = reader.readline(min(LIMIT + 1, size - end))
        if len(raw) > LIMIT:
            raise ValueError("resource_limit")
        if not raw.endswith(b"\n"):
            break
        end = reader.tell()
        if gr:
            marker = xcom2.MARKER.match(raw.removeprefix(b"\xef\xbb\xbf"))
            if not marker:
                continue
            raw = marker.string[marker.end():]
        # Only decoding is recoverable. Session lookups and ingest can fail
        # independently and must leave the entire checkpoint unchanged.
        try:
            if gr:
                if len(raw) > 4096:
                    raise ValueError("resource_limit")
                frame = xcom2.Frame.model_validate_json(raw)
            else:
                return batch_from(raw), end, invalid
        except (ValueError, RecursionError):
            invalid += 1
            continue
        batch = xcom2.batch_from_frame(frame, point, item.target.stream, seen)
        if batch:
            return batch, end, invalid
    return None, end, invalid


def lines(registry, item, generation):
    registry.authorize(item, "collect", generation)
    point = current(registry, item)

    def seen(campaign, session):
        return registry.store.run(lambda db: db.execute(
            "SELECT 1 FROM live_facts WHERE source=? AND campaign=? AND session=? LIMIT 1",
            (item.id, campaign, session),
        ).fetchone()) is not None

    with journal(registry, item) as stream:
        info = os.fstat(stream.fileno())
        file_id = f"{info.st_dev}.{info.st_ino}"
        cursor = (dict(file_id=point.file_id, offset=point.offset, prefix=point.prefix)
                  if point else registry.initial_offsets.get(item.id))
        offset = 0
        if (cursor and cursor["file_id"] == file_id and info.st_size >= cursor["offset"]
                and suffix(stream, cursor["offset"]) == cursor["prefix"]):
            offset = cursor["offset"]
        # Windows FileScope returns an unbuffered handle. Buffer line reads,
        # then detach before using the underlying stream for the checkpoint.
        reader = io.BufferedReader(stream) if os.name == "nt" else stream
        try:
            batch, end, invalid = next_batch(reader, offset, info.st_size, point, item, seen)
        finally:
            if reader is not stream:
                reader.detach()
        if batch is None and end <= offset:
            return False
        continuation = dict(offset=end, file_id=file_id, prefix=suffix(stream, end))
    if invalid:
        warn_invalid(registry, item, generation, invalid)
    changed = batch is not None
    if not changed:
        if point is None:
            # No world to commit yet. A restart can safely rescan this prefix.
            with registry.lock:
                registry.authorize(item, "collect", generation)
                registry.initial_offsets[item.id] = continuation
            return False
        # The duplicate path commits only file progress, never a new observation.
        batch = Batch(version=1, game=item.game, producer=item.target.producer,
                      stream=item.target.stream, campaign=point.campaign, branch=point.branch,
                      session=point.session, stream_epoch=point.stream_epoch, through=point.position,
                      revision=point.revision, snapshot=True, complete=point.complete, records=[])
    ingest(registry, item, generation, batch, expected=point, continuation=continuation)
    return changed


class Hello(Model):
    version: int
    producer: Key
    game: str
    game_version: Key
    producer_version: Key
    stream: Key
    stream_epoch: Position
    first: Position
    last: Position
    session: Key | None
    facts_version: int
    actions: list[Key] = Field(max_length=32)
    schemas: list[Id] = Field(default_factory=list, max_length=32)
    streams: list[Key] | None = Field(None, max_length=32)


class Request(Model):
    version: Literal[1]
    producer: Key
    game: Id
    stream: Key
    nonce: OperationId


# Only negotiated on the paired desktop X4 binding. No change to public producer v1.
class X4Probe(Request):
    x4: DetailQuery
    epoch: Position
    session: Key


class X4Hello(Hello):
    x4_issues: list[DetailIssue] = Field(default_factory=list, max_length=12)
    x4_details: list[DetailRow] | None = Field(None, max_length=128)
    x4_error: Literal["x4_world", "x4_incomplete", "resource_limit"] | None = None


class SnapshotRequest(Request):
    epoch: Position
    ack: Position | None
    limit: Literal[128]
    wait_seconds: Literal[0]


class ChangesRequest(SnapshotRequest):
    wait_seconds: Literal[15]


class ReceiptRequest(Request):
    operation_id: OperationId
    digest: Digest


class ActionRequest(ReceiptRequest):
    epoch: Position
    campaign: Key
    branch: Key
    session: Key
    revision: Position
    expires: Position
    effect: Effect


REQUESTS = {"hello": Request, "snapshot": SnapshotRequest, "changes": ChangesRequest,
            "action": ActionRequest, "receipt": ReceiptRequest}


def signed(item, route, payload, registry=None):
    target = item.target
    if item.adapter == "x4_live":
        key = registry.x4.key(item)
    else:
        key = os.environ.get("MARVIN_GAMING_" + target.producer, "").encode()
    if len(key) < 32:
        raise ValueError("permission_denied")
    nonce = uuid4().hex
    model = X4Probe if item.adapter == "x4_live" and route == "hello" and "x4" in payload else REQUESTS[route]
    body = model(version=1, producer=target.producer, game=item.game,
                           stream=target.stream, nonce=nonce, **payload).model_dump_json().encode()

    def signature(direction, data):
        prefix = f"{direction}\n{route}\n{nonce}\n".encode()
        return hmac.digest(key, prefix + data, "sha256").hex()

    request = dict(url=endpoint(target.location) + "/v1/" + route, content=body,
                   headers={"Content-Type": "application/json", "Accept-Encoding": "identity",
                            "X-Gaming-Signature": signature("request", body)})

    def verify(response, raw):
        if not hmac.compare_digest(response.headers.get("X-Gaming-Signature", ""), signature("response", raw)):
            raise ValueError("stale_target")
        return raw

    return request, verify


async def receive(response):
    response.raise_for_status()
    if response.status_code != 200:
        raise ValueError("unsupported_format")
    if response.headers.get("content-encoding", "identity") != "identity":
        raise ValueError("unsupported_format")
    raw = bytearray()
    async for chunk in response.aiter_raw():
        if len(raw) + len(chunk) > LIMIT:
            raise ValueError("resource_limit")
        raw.extend(chunk)
    return bytes(raw)


async def private(client, registry, item, generation):
    async def request(route, **data):
        registry.authorize(item, "collect", generation)
        options, verify = signed(item, route, data, registry)
        async with client.stream("POST", **options) as response:
            return verify(response, await receive(response))

    point = await asyncio.to_thread(current, registry, item)
    probe = registry.x4.probes.get(item.id) if item.adapter == "x4_live" else None
    if probe and probe.item is item and probe.generation == generation and not probe.future.done():
        for right in ("local", "external"):
            registry.authorize(item, right, generation)
        hello = X4Hello.model_validate_json(await request("hello", x4=probe.detail,
            epoch=probe.point.stream_epoch, session=probe.point.session))
    else:
        probe = None
        hello = Hello.model_validate_json(await request("hello"))
    if hello.version != 1 or hello.facts_version != 1:
        raise ValueError("unsupported_version")
    if (hello.game, hello.producer, hello.stream) != (item.game, item.target.producer, item.target.stream):
        raise ValueError("stale_target")
    if hello.streams is not None and hello.stream not in hello.streams:
        raise ValueError("stale_target")
    if set(hello.schemas).difference(item.driver.schemas):
        raise ValueError("unsupported_version")
    if hello.first > hello.last + 1:
        raise ValueError("gap")
    registry.authorize(item, "collect", generation)
    # Withdraw capabilities as soon as the peer stops advertising them, even on an idle stream.
    previous = registry.offered.get(item.id, ((), None))[0]
    registry.offered[item.id] = (set(previous).intersection(hello.actions), generation)
    same = point and point.stream_epoch == hello.stream_epoch
    if point and (hello.stream_epoch < point.stream_epoch or same and hello.last < point.position):
        raise ValueError("stale_target")
    snapshot = not same or point.position + 1 < hello.first or hello.session != point.session
    # A same-world X4 re-anchor can skip intermediate deltas. Keep the
    # intersection until commit. Producer checks every retained intermediate
    # revision (including ones the collector missed) before dispatch.
    stable_x4 = item.adapter == "x4_live" and same and hello.session == point.session
    if not stable_x4 and (snapshot or hello.last > point.position):
        registry.offered.pop(item.id, None)
    raw = await request("snapshot" if snapshot else "changes", epoch=hello.stream_epoch,
                        ack=point.position if same else None, limit=128, wait_seconds=0 if snapshot else 15)
    batch = batch_from(raw)
    if any(not isinstance(f, Fact) and f.data.schema_id not in hello.schemas for f in batch.records):
        raise ValueError("unsupported_version")
    if (batch.stream_epoch != hello.stream_epoch or batch.session != hello.session
            or (snapshot and not batch.snapshot) or batch.through < hello.first - 1):
        raise ValueError("gap")
    updated = await asyncio.to_thread(ingest, registry, item, generation, batch,
                                      actions=hello.actions, expected=point)
    registry.authorize(item, "collect", generation)
    if item.adapter == "x4_live":
        registry.x4_points[item.id] = updated
    if updated.position >= hello.last:
        registry.offered[item.id] = (sorted(set(hello.actions).intersection(item.driver.actions)), generation)
    if probe and registry.x4.probes.get(item.id) is probe:
        probe.future.set_result((updated, hello))
    return updated != point


def retry_after(value):
    try:
        seconds = float(value) if value.isdigit() else parsedate_to_datetime(value).timestamp() - time.time()
        return max(1, seconds)
    except (ValueError, TypeError, OverflowError):
        return 60


async def api(client, registry, item, generation):
    registry.authorize(item, "collect", generation)
    feed = item.driver.feeds[item.target.stream]
    async with client.stream("GET", feed.url,
                             headers={"Accept-Encoding":"identity"}) as response:
        raw = await receive(response)
    return await asyncio.to_thread(item.driver.update, registry, item, generation, raw)


READERS = {"private": private, "api": api}


class Supervisor:
    def __init__(self, registry):
        self.registry = registry
        self.loop = asyncio.get_running_loop()
        self.tasks = {}
        self.not_before = {}
        self.wakes = {}
        registry.refresh = self.refresh
        self.delivery = None
        self.pending = asyncio.Event()
        registry.changed = lambda sid: self.loop.call_soon_threadsafe(self.sync, sid)
        for sid in registry.items:
            self.sync(sid)

    def refresh(self, item):
        self.registry.authorize(item, "refresh")
        self.registry.authorize(item, "collect")
        event = self.wakes.get(item.id)
        if not event:
            raise ValueError("source_unavailable")
        self.loop.call_soon_threadsafe(event.set)

    def sync(self, sid):
        if not self.registry.active:
            return
        old = self.tasks.get(sid)
        if old:
            old.cancel()
            return
        item = self.registry.items.get(sid)
        if item and item.permit.collect:
            self.wakes[sid] = asyncio.Event()
            task = asyncio.create_task(self.run(item))
            self.tasks[sid] = task
            task.add_done_callback(lambda done: self.finished(sid, done))
        if self.registry.publisher and item and item.permit.notify:
            if not self.delivery:
                self.delivery = asyncio.create_task(self.deliver())
            self.pending.set()

    def finished(self, sid, done):
        self.tasks.pop(sid, None)
        self.wakes.pop(sid, None)
        if sid not in self.registry.items:
            self.not_before.pop(sid, None)
        if done.cancelled() or done.exception() is None:
            self.sync(sid)
        elif done.exception():
            self.registry.health[sid] = "error"

    async def close(self):
        self.registry.active = False
        tasks = [*self.tasks.values()] + ([self.delivery] if self.delivery else [])
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def deliver(self):
        registry = self.registry

        def publish(event):
            try:
                registry.check_event(event.kind, event.subject_id)
            except ValueError:
                raise ValueError("expired") from None
            return registry.publisher(event)

        while registry.active:
            await self.pending.wait()
            self.pending.clear()
            try:
                if await asyncio.to_thread(drain_outbox, registry.store, publish) == 32:
                    self.pending.set()
            except (ValueError, pysqlite3.Error):
                await asyncio.sleep(10)
                self.pending.set()

    async def run(self, item):
        registry = self.registry
        driver = item.driver.transport
        delay = 0.25
        client = None
        try:
            while registry.active and registry.items.get(item.id) is item:
                try:
                    remaining = self.not_before.get(item.id, 0) - time.monotonic()
                    if remaining > 0:
                        await asyncio.sleep(remaining)
                    generation = registry.authorize(item, "collect")
                    if driver == "lines":
                        changed = await asyncio.to_thread(lines, registry, item, generation)
                    else:
                        if not client:
                            client = await asyncio.to_thread(httpx.AsyncClient, trust_env=driver == "api",
                                                              follow_redirects=False, timeout=20)
                        async with asyncio.timeout(25):
                            changed = await READERS[driver](client, registry, item, generation)
                    registry.authorize(item, "collect", generation)
                    if driver != "lines":
                        registry.confirmed[item.id] = now()
                    registry.health[item.id] = "ready"
                    if changed and item.permit.notify:
                        self.pending.set()
                    delay = 0.01 if changed else min(3, max(0.25, delay * 1.5))
                    if item.adapter == "x4_live":
                        delay = .65
                    if driver == "lines":
                        delay = min(delay, 0.75)
                    if driver == "api":
                        delay = item.driver.feeds[item.target.stream].seconds
                    self.not_before[item.id] = time.monotonic() + (delay if driver == "api" else 0.01 if changed else 0.25)
                except (ValueError, TypeError, RecursionError, OSError, httpx.HTTPError, pysqlite3.Error) as exc:
                    registry.health[item.id] = {"gap":"gap", "permission_denied":"denied",
                        "unsupported_version":"incompatible", "resource_limit":"limited"}.get(str(exc), "error")
                    delay = min(60, max(1, delay * 2))
                    if item.adapter == "x4_live":
                        delay = 1.5
                        registry.offered.pop(item.id, None)
                    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
                        delay = max(delay, retry_after(exc.response.headers.get("Retry-After", "")))
                        registry.health[item.id] = "limited"
                    self.not_before[item.id] = time.monotonic() + delay
                wake = self.wakes[item.id]
                try:
                    async with asyncio.timeout(delay):
                        await wake.wait()
                except TimeoutError:
                    pass
                wake.clear()
        finally:
            if client:
                await client.aclose()
