"""Jomini SaveHeader subset and bounded, non-extracting ZIP access."""

from contextlib import contextmanager
import io
import re
import stat
import struct
import zipfile
import zlib

from .text import BLOCK, require

META_LIMIT = 4 * 1024**2


def blocks(stream, progress):
    while chunk := stream.read(BLOCK):
        yield chunk
        progress()


def signature(stream, magic):
    if magic:
        header = stream.read(len(magic) + 3)
        require(header != magic + b"bin", "binary_tokens")
        require(header == magic + b"txt" and stream.readline(3) in (b"\n", b"\r\n"))


@contextmanager
def archive(stream, start, size, limit, required, optional=frozenset()):
    # Check the directory before ZipFile can allocate its list of members.
    # These games use a flat, single-disk archive without ZIP64 or comments.
    require(size >= start + 22, "invalid_zip")
    stream.seek(size - 22)
    sig, disk, first, n, total, length, offset, comment = struct.unpack("<4s4H2LH", stream.read(22))
    require(
        sig == b"PK\x05\x06"
        and not (disk or first or comment)
        and 1 <= n == total <= 3
        and length <= 4096
        and offset + length + 22 in (size, size - start),
        "invalid_zip",
    )
    # Do not let a ZIP64 locator replace the bounded classic directory.
    if size >= 42:
        stream.seek(size - 42)
        require(stream.read(4) != b"PK\x06\x07", "invalid_zip")
    try:
        with zipfile.ZipFile(stream) as z:
            names = set(z.namelist())
            require(
                len(z.infolist()) == len(names) == n
                and required <= names <= required | optional
                and z.start_dir == size - length - 22,
                "invalid_zip",
            )
            cursor = start
            for entry in sorted(z.infolist(), key=lambda e: e.header_offset):
                require(
                    entry.header_offset == cursor
                    and entry.orig_filename == entry.filename
                    and not entry.extra
                    and entry.compress_type in (0, 8)
                    and entry.flag_bits & ~0x806 == 0
                    and (entry.compress_type or entry.file_size == entry.compress_size)
                    and stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG),
                    "invalid_zip",
                )
                limit -= entry.file_size
                require(
                    limit >= 0 and (entry.filename != "meta" or entry.file_size <= META_LIMIT),
                    "resource_limit:expanded",
                )
                stream.seek(cursor)
                header = struct.unpack("<4s5H3L2H", stream.read(30))
                require(
                    header[0] == b"PK\x03\x04"
                    and header[2:4] == (entry.flag_bits, entry.compress_type)
                    and header[6:9] == (entry.CRC, entry.compress_size, entry.file_size)
                    and header[9] == len(entry.filename)
                    and header[10] == 0,
                    "invalid_zip",
                )
                cursor += 30 + sum(header[9:]) + entry.compress_size
            require(cursor == z.start_dir, "invalid_zip")
            yield z
    except (zipfile.BadZipFile, struct.error, zlib.error, NotImplementedError) as exc:
        raise ValueError("invalid_zip") from exc


@contextmanager
def open_save(stream, profile, limit, progress):
    size = stream.seek(0, io.SEEK_END)
    stream.seek(0)
    prefix = stream.read(4)
    stream.seek(0)
    magic = {"eu4": b"EU4", "hoi4": b"HOI4"}.get(profile.projection)
    if magic and prefix.startswith(magic):
        require(size <= limit, "resource_limit:expanded")
        signature(stream, magic)
        yield None, stream, "text"
        return
    if profile.projection in ("eu4", "stellaris"):
        require(prefix == b"PK\x03\x04")
        with archive(stream, 0, size, limit, {"gamestate", "meta"}, {"ai"} if magic else set()) as z:
            with z.open("meta") as meta, z.open("gamestate") as body:
                signature(meta, magic)
                signature(body, magic)
                yield meta.read(), body, "zip"
            if "ai" in z.namelist():
                with z.open("ai") as ai:
                    signature(ai, magic)
                    for _ in blocks(ai, progress):
                        pass  # validate the trailer, never publish AI state
        return

    # Jomini 0.39.2 envelope::SaveHeader::from_slice, supported layouts only.
    header = stream.readline(34)
    require(re.fullmatch(rb"SAV[\da-fA-F]{20}(?:[\da-fA-F]{8})?\r?\n", header))
    kind = int(header[5:7], 16)
    require(kind not in (1, 3, 5), "binary_tokens")
    # Jomini uses the same length field for short and extended envelopes.
    # EU5 since 1.0.8 has eight additional reserved bytes after it.
    revision = int(header[3:5], 16)
    reserved = header[23:].rstrip(b"\r\n")
    require(
        (revision == 1 and not reserved) or (revision in (2, 3) and reserved == b"00000000"),
        "unsupported_version",
    )
    require(kind in (0, 2))
    length = int(header[15:23], 16)
    require(length)
    require(length <= min(META_LIMIT, limit), "resource_limit:expanded")
    meta = stream.read(length)
    require(len(meta) == length)
    if kind == 0:
        require(size <= limit, "resource_limit:expanded")
        yield meta, stream, "sav-text"
    else:
        with archive(stream, stream.tell(), size, limit - length, {"gamestate"}) as z:
            with z.open("gamestate") as body:
                yield meta, body, "sav-zip"
