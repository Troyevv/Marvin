"""Windows user-bound encryption for the shared receiver file format."""
import json
import os

from marvin.core.subscription import SubscriptionFile as LeaseFile


def encode(document):
    raw = json.dumps(document).encode()
    if os.name == "nt":
        import win32crypt
        return win32crypt.CryptProtectData(raw, "Marvin MCP Events", None, None, None, 1)
    return raw


def decode(raw):
    if len(raw) > 16384:
        raise ValueError("unreadable_subscription")
    if os.name == "nt":
        import pywintypes
        import win32crypt
        try:
            _, raw = win32crypt.CryptUnprotectData(raw, None, None, None, 1)
        except pywintypes.error as exc:
            raise ValueError("unreadable_subscription") from exc
    return json.loads(raw)


class SubscriptionFile(LeaseFile):
    encode = staticmethod(encode)
    decode = staticmethod(decode)
