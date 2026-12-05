"""Non-elevated change hints. Keep only file and parent IDs, never journal names."""

from contextlib import closing
from dataclasses import dataclass
import struct


@dataclass(frozen=True)
class Cursor:
    journal: int
    position: int


def root_handle(root):
    import win32file

    return closing(
        win32file.CreateFile(str(root.anchor), 0x80, 7, None, 3, 0x02000000, None)
    )


def bounds(handle):
    import win32file

    raw = win32file.DeviceIoControl(handle, 0x900F4, None, 128)
    journal, first, end, lowest_valid = struct.unpack_from("<Qqqq", raw)
    return journal, max(first, lowest_valid), end


def tail(root):
    with root_handle(root) as handle:
        journal, _, end = bounds(handle)
        return Cursor(journal, end)


class Discontinuity(ValueError):
    pass


def parse(raw):
    if len(raw) < 8:
        raise Discontinuity("truncated_journal")
    after = struct.unpack_from("<q", raw)[0]
    changes = set()
    offset = 8
    while offset < len(raw):
        if len(raw) - offset < 8:
            raise Discontinuity("truncated_journal")
        length, version = struct.unpack_from("<IH", raw, offset)
        width = {2: 8, 3: 16}.get(version)
        if not width or length < 60 + (width - 8) * 2 or length > len(raw) - offset:
            raise Discontinuity("unknown_journal_record")
        start = offset + 8
        file_id = int.from_bytes(raw[start : start + width], "little")
        parent_id = int.from_bytes(raw[start + width : start + 2 * width], "little")
        changes.add((str(file_id), str(parent_id)))
        offset += length
    return after, changes


def read(root, cursor):
    """One bounded page; the caller commits affected directories and the cursor together."""
    import win32file

    with root_handle(root) as handle:
        journal, floor, end = bounds(handle)
        if cursor.journal != journal or not floor <= cursor.position <= end:
            raise Discontinuity("journal_gap")
        if cursor.position == end:
            return cursor, set(), True
        query = struct.pack(
            "<qIIQQQHH4x", cursor.position, 0xFFFFFFFF, 0, 0, 0, journal, 2, 3
        )
        data = win32file.DeviceIoControl(handle, 590763, query, 65536)
    after, changed = parse(data)
    if after <= cursor.position:
        raise Discontinuity("journal_not_advancing")
    return Cursor(journal, after), changed, after >= end
