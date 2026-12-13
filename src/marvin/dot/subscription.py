"""Private subscription credentials live outside database snapshots."""

import base64
import hashlib
import json
import math
import re
import os
import time

from uuid import uuid4

from marvin.core.config import atomic_write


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


class SubscriptionFile:
    def __init__(self, directory, *, briefing=False, proactive=False):
        self.path = directory / (
            "dot-proactive-subscription.bin" if proactive else "dot-briefing-subscription.bin" if briefing else "dot-subscription.bin"
        )

    @property
    def consent_path(self):
        # The PR Testing exclusion covers the entire subscription.bin family.
        return self.path.with_name(self.path.name + ".consent")

    def load_consent(self):
        try:
            if self.consent_path.stat().st_size > 16384:
                raise ValueError("unreadable_consent")
            data = decode(self.consent_path.read_bytes())
        except FileNotFoundError:
            return None
        if (not isinstance(data, dict) or set(data) != {"receiver", "grant", "generation", "channel", "device"}
                or not all(isinstance(value, str) and value for value in data.values())
                or not re.fullmatch(r"sub_[0-9a-f]{32}", data["receiver"])
                or not re.fullmatch(r"[0-9a-f]{64}", data["generation"])):
            raise ValueError("unreadable_consent")
        return data

    def clear(self):
        self.path.unlink(missing_ok=True)
        self.clean_details()

    def clean_details(self, keep=None):
        for saved in self.path.parent.glob(self.path.name + ".receipt-*"):
            if saved != keep:
                saved.unlink(missing_ok=True)

    def discard(self, staged):
        staged.with_name(staged.name + ".consent").unlink(missing_ok=True)
        staged.unlink(missing_ok=True)
        staged.with_name(staged.name + ".details").unlink(missing_ok=True)

    def commit_consent(self, staged):
        staged.with_name(staged.name + ".consent").replace(self.consent_path)

    def commit(self, staged):
        # Older installed versions read the primary file unchanged. Publish the
        # optional receipt first; only replacing the primary makes it current.
        fingerprint = hashlib.sha256(staged.read_bytes()).hexdigest()
        current = self.path.with_name(self.path.name + ".receipt-" + fingerprint)
        staged.with_name(staged.name + ".details").replace(current)
        staged.replace(self.path)
        try:
            self.clean_details(keep=current)
        except OSError:
            pass  # Superseded receipts cannot match the current primary.


    def save(self, sub, *, target=None, consent=None):
        document = {
            "id": sub.id,
            "url": sub.url,
            "expires": sub.expires,
            "grant_id": sub.grant_id,
            "key": base64.b64encode(sub.key).decode(),
        }
        if sub.expires is None:
            document["indefinite"] = True
        if sub.correlation_key is not None:
            document["correlation_key"] = base64.b64encode(sub.correlation_key).decode()
        raw = encode(document)
        fingerprint = hashlib.sha256(raw).hexdigest()
        details = {"primary": fingerprint, "registered_at": sub.registered_at,
                   "last_renewed_at": sub.last_renewed_at}
        if sub.old_key and sub.rotate_until > time.time():
            details.update(previous=base64.b64encode(sub.old_key).decode(), until=sub.rotate_until)
        staged = target or self.path.with_name(f".{self.path.name}.{uuid4().hex}")
        try:
            if consent:
                atomic_write(staged.with_name(staged.name + ".consent"), encode(consent))
            atomic_write(staged, raw)
            atomic_write(staged.with_name(staged.name + ".details"), encode(details))
            if target is None:
                if consent:
                    self.commit_consent(staged)
                self.commit(staged)
        finally:
            if target is None:
                self.discard(staged)

    def load_details(self, raw, expires):
        fingerprint = hashlib.sha256(raw).hexdigest()
        path = self.path.with_name(self.path.name + ".receipt-" + fingerprint)
        try:
            if path.stat().st_size > 16384:
                return {}
            data = decode(path.read_bytes())
            if not isinstance(data, dict) or data.get("primary") != fingerprint:
                return {}
            dates = {k: data[k] for k in ("registered_at", "last_renewed_at")
                     if type(data.get(k)) in (int, float) and 0 < data[k] <= (time.time() if expires is None else expires)}
            until = data.get("until")
            if type(until) in (int, float) and time.time() < until <= time.time() + 30:
                previous = base64.b64decode(data["previous"], validate=True)
                if 24 <= len(previous) <= 64:
                    dates.update(old_key=previous, rotate_until=until)
            return dates
        except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError):
            # An older release or a restored profile can lack these observations.
            # Never derive current credentials or extend a lease from a receipt.
            return {}

    def load(self, *, keep_expired=False):
        if not self.path.exists():
            return None
        if self.path.stat().st_size > 16384:
            raise ValueError("invalid_argument")
        raw = self.path.read_bytes()
        document = decode(raw)
        if not isinstance(document, dict):
            raise ValueError("unreadable_subscription")
        # A missing or damaged finite deadline must never become open-ended.
        if document.get("expires") is None:
            if (document.pop("indefinite", None) is not True or not document.get("grant_id")
                    or "correlation_key" not in document or "expires" not in document):
                raise ValueError("unreadable_subscription")
        elif type(document["expires"]) not in (int, float) or not math.isfinite(document["expires"]):
            raise ValueError("unreadable_subscription")
        if set(document) - {"id", "url", "expires", "grant_id", "key", "correlation_key"}:
            raise ValueError("unreadable_subscription")
        if not (isinstance(document["id"], str) and re.fullmatch(r"sub_[0-9a-f]{32}", document["id"])
                and isinstance(document["url"], str) and 0 < len(document["url"]) <= 2048
                and isinstance(document.get("grant_id", ""), str)):
            raise ValueError("unreadable_subscription")
        if not keep_expired and document["expires"] is not None and document["expires"] <= time.time():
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
        document.update(self.load_details(raw, document["expires"]))
        return document
