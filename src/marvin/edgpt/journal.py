"""Binary offsets and content-verified journal generations. All inputs are read-only."""

from marvin.core.language import tr

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from marvin.core.models import now

MAX_RECORD = 32 * 1024 * 1024
BATCH_BYTES = 1024 * 1024
BATCH_ROWS = 256


class InputError(ValueError):
    pass


def signature(info):
    if not stat.S_ISREG(info.st_mode):
        raise InputError(tr("edgpt.journal", "Source is not a regular file"))
    # On Windows CPython 3.12 stat(path).st_ctime can mean creation time,
    # while fstat(fd).st_ctime is the NTFS change time for the same file.
    stamp = info.st_birthtime_ns if os.name == "nt" else info.st_ctime_ns
    return str((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, stamp))


def reject_constant(value):
    raise ValueError(tr("edgpt.journal", "Invalid JSON number"))


def parse(raw):
    value = json.loads(
        raw.decode("utf-8-sig"),
        parse_int=Decimal,
        parse_float=Decimal,
        parse_constant=reject_constant,
    )
    if not isinstance(value, dict):
        raise InputError(tr("edgpt.journal", "Expected JSON object"))
    return value


def field(data, key):
    value = data.get(key)
    if isinstance(value, str) and value and (key == "event" or len(value) <= 512):
        # SQLite TEXT requires scalar Unicode. The original bytes remain intact.
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return None
        return value
    return None


def environment(data):
    version = (field(data, "gameversion") or "").lower()
    if "beta" in version or "alpha" in version or data.get("beta") is True:
        return "test"
    if version.startswith("4."):
        return "live"
    if (
        version.startswith("3.8")
        and (field(data, "timestamp") or "")[:10] >= "2022-11-29"
    ):
        return "legacy"
    return None


def identify(ctx, data, generation, offset, filename):
    event = field(data, "event")
    fid = field(data, "FID")
    anchor = f"{generation}:{offset}"
    if event == "Fileheader":
        world = (
            "test"
            if filename.casefold().startswith("journalbeta.")
            else environment(data)
        )
        return {"environment": world, "session": anchor}
    if event in {"Commander", "LoadGame", "NewCommander", "ClearSavedGame"}:
        if ctx.get("commander") != fid or event in {"NewCommander", "ClearSavedGame"}:
            ctx = {"environment": ctx.get("environment"), "session": anchor}
        if event == "LoadGame":
            if ctx.get("loaded"):
                ctx["session"] = anchor
            ctx["loaded"] = True
        ctx.setdefault("session", anchor)
        ctx["commander"] = fid
        if event == "NewCommander" and fid:
            ctx["epoch"] = anchor
    return ctx


@dataclass
class Record:
    start: int
    end: int
    digest: bytes
    raw: bytes
    data: dict
    error: str | None


def read_batch(stream, digest):
    batch = []
    start = stream.tell()
    while len(batch) < BATCH_ROWS and stream.tell() - start < BATCH_BYTES:
        pos = stream.tell()
        raw = stream.readline(MAX_RECORD + 1)
        if len(raw) > MAX_RECORD:
            if batch:
                stream.seek(pos)
                break
            raise InputError(
                tr("edgpt.journal", "Line at {0} exceeds {1} bytes").format(pos, MAX_RECORD)
            )
        if not raw.endswith(b"\n"):
            stream.seek(pos)
            break
        digest.update(raw)
        try:
            data = parse(raw)
            if not field(data, "event"):
                raise ValueError(tr("edgpt.journal", "Missing event name"))
            data = {
                k: data[k]
                for k in ("event", "timestamp", "FID", "gameversion", "beta")
                if k in data
            }
            error = None
        except (ValueError, RecursionError) as exc:
            data, error = {}, str(exc)[:200]
        batch.append(Record(pos, stream.tell(), digest.digest(), raw, data, error))
    return batch


def source_seconds(stamp):
    try:
        parsed = datetime.fromisoformat(stamp)
        return parsed.timestamp() if parsed.tzinfo else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def commit_batch(db, source, name, generation, header, records, watch_since=None):
    db.execute("BEGIN IMMEDIATE")
    if generation is None:
        generation = db.execute(
            "INSERT INTO generations(header_hash,origin,filename) VALUES(?,?,?)",
            (header, source, name),
        ).lastrowid
    offset, context = db.execute(
        "SELECT offset,context FROM generations WHERE id=?", (generation,)
    ).fetchone()
    if offset != records[0].start:
        raise RuntimeError(tr("edgpt.journal", "Generation position changed"))
    ctx = json.loads(context)
    observed = now()
    damaged = 0
    for record in records:
        event = field(record.data, "event")
        ctx = identify(ctx, record.data, generation, record.start, name)
        inserted = db.execute(
            """INSERT INTO observations(kind,source,filename,generation,position,end_offset,
               prefix_hash,event,source_time,observed_at,environment,commander,epoch,session,raw,error)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "damaged" if record.error else "event",
                source,
                name,
                generation,
                record.start,
                record.end,
                record.digest,
                event,
                field(record.data, "timestamp"),
                observed,
                ctx.get("environment"),
                ctx.get("commander"),
                ctx.get("epoch"),
                ctx.get("session"),
                record.raw,
                record.error,
            ),
        )
        if watch_since is not None and not record.error:
            stamp=source_seconds(field(record.data,"timestamp"))
            observed_seconds=source_seconds(observed)
            if stamp is not None and max(int(watch_since),observed_seconds-30)<=stamp<=observed_seconds+2:
                db.execute("INSERT INTO live_observations(seq) VALUES(?)",(inserted.lastrowid,))
        if record.error:
            ctx = {}
        elif event in {"Shutdown", "ClearSavedGame"}:
            ctx = {"environment": ctx.get("environment")}
        damaged += int(record.error is not None)
    db.execute(
        """UPDATE generations SET offset=?,context=?,events=events+?,damaged=damaged+?
           WHERE id=?""",
        (records[-1].end, json.dumps(ctx), len(records) - damaged, damaged, generation),
    )
    return generation


def match_generation(store, stream, header, size):
    # Longest first. An archived shorter copy can end within a known record.
    before = last_id = 2**63 - 1
    while True:
        row = store.run(
            lambda db, before=before, last_id=last_id: db.execute(
                """SELECT id,offset FROM generations WHERE header_hash=?
               AND (offset,id)<(?,?) ORDER BY offset DESC,id DESC LIMIT 1""",
                (header, before, last_id),
            ).fetchone()
        )
        if row is None:
            stream.seek(0)
            return None, hashlib.sha256(), False
        generation, before = row
        last_id = generation
        boundary = store.run(
            lambda db, generation=generation: db.execute(
                """SELECT end_offset,prefix_hash FROM observations WHERE generation=? AND end_offset<=?
               ORDER BY end_offset DESC LIMIT 1""",
                (generation, size),
            ).fetchone()
        )
        if not boundary:
            continue
        end, expected = boundary
        stream.seek(0)
        digest = hashlib.sha256()
        while stream.tell() < end:
            block = stream.read(min(BATCH_BYTES, end - stream.tell()))
            if not block:
                raise InputError(tr("edgpt.journal", "File changed during verification"))
            digest.update(block)
            yield header
        if digest.digest() == expected:
            if end == before:
                return generation, digest, False
            rest = stream.readline(MAX_RECORD + 1)
            if len(rest) <= MAX_RECORD and not rest.endswith(b"\n"):
                stream.seek(end)
                return generation, digest, True


def ingest_file(store, source, path, *, except_header=None, watch_since=None):
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        stamp = signature(info)
        first = stream.readline(MAX_RECORD + 1)
        if len(first) > MAX_RECORD:
            raise InputError(tr("edgpt.journal", "First line too large"))
        generation = None
        if first.endswith(b"\n"):
            # The beta journal filename is explicit world evidence even if its
            # embedded version looks identical to production.
            marker = (
                b"JournalBeta\0"
                if path.name.casefold().startswith("journalbeta.")
                else b""
            )
            header = hashlib.sha256(marker + first).digest()
            if header == except_header:
                return
            generation, digest, shorter = yield from match_generation(
                store, stream, header, info.st_size
            )
            # A newly discovered file (including a copied archive) is historical.
            # Only verified appends to a stream already registered at this path can be live.
            if watch_since is not None:
                tracked=store.run(lambda db: db.execute(
                    "SELECT generation FROM journal_files WHERE source=? AND name=?",(source,path.name)).fetchone())
                if not tracked or generation is None or tracked[0]!=generation:
                    watch_since=None
            while not shorter:
                batch = read_batch(stream, digest)
                if not batch:
                    break
                if signature(os.fstat(stream.fileno())) != stamp:
                    raise InputError(tr("edgpt.journal", "File changed while reading"))
                generation = store.run(
                    commit_batch, source, path.name, generation, header, batch, watch_since
                )
                yield header
        else:
            stream.seek(0)
        if signature(path.stat()) != stamp:
            raise InputError(tr("edgpt.journal", "File replaced while reading"))
        pending = info.st_size - stream.tell()
        store.run(
            lambda db: db.execute(
                """INSERT INTO journal_files(source,name,generation,signature,pending) VALUES(?,?,?,?,?)
               ON CONFLICT(source,name) DO UPDATE SET generation=excluded.generation,
               signature=excluded.signature,pending=excluded.pending,error=NULL""",
                (source, path.name, generation, stamp, pending),
            )
        )
