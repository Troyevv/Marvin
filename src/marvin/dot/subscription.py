"""Private subscription credentials live outside database snapshots."""

import base64
import json
import os
import time

from marvin.core.config import atomic_write


class SubscriptionFile:
    def __init__(self, directory):
        self.path = directory / "dot-subscription.bin"

    def clear(self):
        self.path.unlink(missing_ok=True)

    def save(self, sub):
        raw = json.dumps(
            {
                "id": sub.id,
                "url": sub.url,
                "expires": sub.expires,
                "key": base64.b64encode(sub.key).decode(),
            }
        ).encode()
        if os.name == "nt":
            import win32crypt

            raw = win32crypt.CryptProtectData(
                raw, "Marvin MCP Events", None, None, None, 1
            )
        atomic_write(self.path, raw)

    def load(self):
        if not self.path.exists():
            return None
        if self.path.stat().st_size > 16384:
            raise ValueError("invalid_argument")
        raw = self.path.read_bytes()
        if os.name == "nt":
            import pywintypes
            import win32crypt

            try:
                _, raw = win32crypt.CryptUnprotectData(raw, None, None, None, 1)
            except pywintypes.error as exc:
                raise ValueError("unreadable_subscription") from exc
        document = json.loads(raw)
        if document["expires"] <= time.time():
            self.clear()
            return None
        document["key"] = base64.b64decode(document["key"], validate=True)
        return document
