"""Private subscription credentials live outside database snapshots."""

import base64
import json
import os
import time

from marvin.core.config import atomic_write


class SubscriptionFile:
    def __init__(self, directory, *, briefing=False):
        self.path = directory / (
            "dot-briefing-subscription.bin" if briefing else "dot-subscription.bin"
        )

    def clear(self):
        self.path.unlink(missing_ok=True)

    def save(self, sub):
        document = {
            "id": sub.id,
            "url": sub.url,
            "expires": sub.expires,
            "key": base64.b64encode(sub.key).decode(),
        }
        if sub.correlation_key is not None:
            document["correlation_key"] = base64.b64encode(sub.correlation_key).decode()
        raw = json.dumps(document).encode()
        if os.name == "nt":
            import win32crypt

            raw = win32crypt.CryptProtectData(
                raw, "Marvin MCP Events", None, None, None, 1
            )
        atomic_write(self.path, raw)

    def load(self, *, keep_expired=False):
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
        if not keep_expired and document["expires"] <= time.time():
            self.clear()
            return None
        document["key"] = base64.b64decode(document["key"], validate=True)
        if "correlation_key" in document:
            document["correlation_key"] = base64.b64decode(
                document["correlation_key"], validate=True
            )
            if len(document["correlation_key"]) != 32:
                raise ValueError("unreadable_subscription")
        return document
