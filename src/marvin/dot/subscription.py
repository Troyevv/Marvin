"""Private subscription credentials live outside database snapshots."""

import base64
import json
import math
import re
import os
import time

from marvin.core.config import atomic_write


class SubscriptionFile:
    def __init__(self, directory, *, briefing=False, proactive=False):
        self.path = directory / (
            "dot-proactive-subscription.bin" if proactive else "dot-briefing-subscription.bin" if briefing else "dot-subscription.bin"
        )

    def clear(self):
        self.path.unlink(missing_ok=True)

    def save(self, sub, *, target=None):
        document = {
            "id": sub.id,
            "url": sub.url,
            "expires": sub.expires,
            "grant_id": sub.grant_id,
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
        atomic_write(self.path if target is None else target, raw)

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
        if not isinstance(document, dict) or set(document) - {"id", "url", "expires", "grant_id", "key", "correlation_key"}:
            raise ValueError("unreadable_subscription")
        if not (isinstance(document["id"], str) and re.fullmatch(r"sub_[0-9a-f]{32}", document["id"])
                and isinstance(document["url"], str) and 0 < len(document["url"]) <= 2048
                and type(document["expires"]) in (int, float) and math.isfinite(document["expires"])
                and isinstance(document.get("grant_id", ""), str)):
            raise ValueError("unreadable_subscription")
        if not keep_expired and document["expires"] <= time.time():
            self.clear()
            return None
        document["key"] = base64.b64decode(document["key"], validate=True)
        if not 24 <= len(document["key"]) <= 64:
            raise ValueError("unreadable_subscription")
        if "correlation_key" in document:
            document["correlation_key"] = base64.b64decode(
                document["correlation_key"], validate=True
            )
            if len(document["correlation_key"]) != 32:
                raise ValueError("unreadable_subscription")
        return document
