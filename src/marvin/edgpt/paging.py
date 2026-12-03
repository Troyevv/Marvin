"""Query-bound continuations over a fixed projection revision."""

import hashlib
import json


def signature(query):
    return hashlib.sha256(
        json.dumps(
            query, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()


def position(cursor, key):
    if cursor is None:
        return 0, 0
    try:
        tag, offset, part = cursor.split(".")
        offset, part = int(offset), int(part)
        if not (0 <= offset < 2**63 and 0 <= part < 2**63):
            raise ValueError
    except (ValueError, AttributeError):
        raise ValueError("invalid_argument") from None
    if tag != key:
        raise ValueError("stale_cursor")
    return offset, part


def continuation(key, offset, part=0):
    return f"{key}.{offset}.{part}"
