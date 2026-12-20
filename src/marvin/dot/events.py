"""MCP Events prototype for one explicitly approved receiver on this profile."""

import asyncio
import base64
import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import secrets
import socket
import ssl
import threading
import time
from collections import deque
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import uuid4

from marvin.core.config import Route
from marvin.core.event_schema import REQUEST as DEFINITION, REQUEST_NAME as NAME, registration_attempt
from marvin.pr_testing.isolation import is_test_profile

from .callback_route import connection
from .contracts import Contract, Key
from .service import get, prefs, put
from .subscription import SubscriptionFile


DEFAULT_TTL_MS = 30 * 86400 * 1000
UTC_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
UTC_LIMIT = (datetime.max.replace(tzinfo=UTC) - UTC_EPOCH).days * 86400 + 86400

class Response(Contract):
    request_id: Key
    state: str


@dataclass
class Subscription:
    id: str
    url: str
    key: bytes
    epoch: int
    expires: float | None
    old_key: bytes | None = None
    rotate_until: float = 0
    correlation_key: bytes | None = None
    grant_id: str | None = None
    registered_at: float | None = None
    last_renewed_at: float | None = None

    @property
    def expired(self):
        return self.expires is not None and self.expires <= time.time()

    @property
    def reply_key(self):
        # Older saved leases used their original signing key for correlation.
        return self.correlation_key or self.key


def destination(url):
    parsed = urlsplit(url)
    if (
        len(url) > 2048
        or parsed.scheme != "https"
        or not parsed.hostname
        or parsed.port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or any(ord(c) < 33 or ord(c) > 126 or c == "\\" for c in url)
    ):
        raise ValueError("invalid_argument")
    return parsed


def post(sub, body, event_id, check, route=None):
    check()
    target = destination(sub.url)
    addresses = socket.getaddrinfo(target.hostname, 443, type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(a[4][0]) for a in addresses]
    if not ips or any(
        not ip.is_global
        or ip.is_multicast
        or ip.is_reserved
        or getattr(ip, "is_site_local", False)
        or getattr(ip, "ipv4_mapped", None)
        or getattr(ip, "sixtofour", None)
        or getattr(ip, "teredo", None)
        for ip in ips
    ):
        raise ValueError("permission_denied")
    raw = json.dumps(body, separators=(",", ":")).encode()
    # Pin the resolved public address; authenticate TLS using the original hostname.
    with (
        connection(ips[0], route or Route()) as sock,
        ssl.create_default_context().wrap_socket(
            sock, server_hostname=target.hostname
        ) as tls,
    ):
        conn = http.client.HTTPSConnection(target.hostname, timeout=4)
        conn.sock = tls
        check()
        stamp = str(int(time.time()))
        signed = f"{event_id}.{stamp}.".encode() + raw
        keys = [sub.key]
        if sub.old_key and sub.rotate_until > time.time():
            keys.append(sub.old_key)
        signature = " ".join(
            "v1," + base64.b64encode(hmac.digest(k, signed, "sha256")).decode()
            for k in keys
        )
        conn.request(
            "POST",
            (target.path or "/") + ("?" + target.query if target.query else ""),
            body=raw,
            headers={
                "Content-Type": "application/json",
                "webhook-id": event_id,
                "webhook-timestamp": stamp,
                "webhook-signature": signature,
                "X-MCP-Subscription-Id": sub.id,
            },
        )
        response = conn.getresponse()
        return response.status, response.read(4097)


class EventSubscription:
    permission = "dot_events"
    def __init__(self, service, check, name, sender=None, *, authority, generation):
        self.name = name
        self.authority, self.generation = authority, generation
        self.transport_paused = False
        self.transport = ""
        self.approval_reason = "new_receiver"
        self.service, self.check = service, check
        self.route = Route
        self.sender = sender or self.send_callback
        self.diagnostics = deque(maxlen=32)
        self.approval_changed = asyncio.Event()
        self.permanent = lambda grant: False
        self.indefinite_token = None
        self.approved_indefinite = None
        self.consent = None
        self.proposal_binding = None
        self.withdrawals = 0
        self.proposal_id = None
        self.proposal_token = None
        self.proposal_until = 0.0
        self.phase = "idle"
        self.approval_seconds = 22
        self.verified_until = 0.0
        self.sub = None
        self.expiry_timer = None
        self.lock = asyncio.Lock()
        self.jobs = set()
        self.tokens = {}
        self.approved_url = ""
        self.pending_url = ""
        self.candidate_epoch = None
        self.file = SubscriptionFile(service.store.path.parent, briefing=name == "marvin.briefing.requested",
                                     proactive=self.permission == "dot_proactive")
        self.isolated = is_test_profile(self.file.path.parent)
        if self.isolated:
            self.device = self.parked = self.last_disconnect = None
            return
        self.last_disconnect = service.store.run(lambda db: get(db, "disconnect:" + self.name))
        self.parked = self.saved_lease()
        def identity(db):
            device = get(db, "device") or uuid4().hex
            put(db, "device", device)
            return device

        self.device = service.store.run(identity)
        self.receiver_generation = service.store.run(get, "receiver_generation", "")
        self.direct_file = self.file.path
        self.load_consent()

    def load_consent(self):
        service, name = self.service, self.name
        self.consent = None
        try:
            self.consent = self.file.load_consent()
        except (OSError, ValueError, TypeError, RecursionError):
            self.trace("consent.unreadable")
        if self.consent and (
            self.consent["device"] != self.device or self.consent["channel"] != name
            or service.store.run(get, "revoked_receiver.consent." + name) == self.consent["generation"]
        ):
            self.consent = None

    def saved_lease(self):
        # A saved address is never active until reconcile checks the same grant,
        # receiver, and expiry in the resumed runtime.
        if self.isolated:
            return None
        try:
            saved = self.file.load(keep_expired=True)
            if saved:
                destination(saved["url"])
            return saved
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            self.phase, self.approval_reason = "restore_required", "unreadable"
            self.service.record("subscription.unreadable", "local")
            return None

    def permission_generation(self):
        if self.transport_paused:
            raise ValueError("permission_denied")
        generation = self.generation(self.permission)
        self.check(self.permission, generation)
        return generation

    def receiver_id(self, url):
        binding = self.transport + self.device + self.receiver_generation + self.name + url
        return "sub_" + hashlib.sha256(binding.encode()).hexdigest()[:32]

    def cancel_expiry_timer(self):
        if self.expiry_timer is not None:
            self.expiry_timer.cancel()
            self.expiry_timer = None

    def schedule_expiry(self):
        # A local one-shot deadline; it never polls or contacts the receiver.
        self.cancel_expiry_timer()
        if self.sub.expires is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # A synchronous panel snapshot can precede the runtime's first turn.
            return
        self.expiry_timer = loop.call_later(max(0, self.sub.expires - time.time()), self.expiry_due)

    def expiry_due(self):
        self.expiry_timer = None
        if self.sub and self.sub.expires is not None:
            if not self.sub.expired:
                self.schedule_expiry()  # Wall clock moved back since the timer was armed.
            else:
                self.expire_lease(self.sub.expires)

    def expire_lease(self, expires):
        self.approved_url = ""
        self.verified_until = 0.0
        if not self.pending_url:
            self.phase = self.approval_reason = "expired"
            self.candidate_epoch = self.proposal_token = None
            self.proposal_until = 0.0
        # If another receiver is waiting for a decision, retire only the old
        # lease and its requests. The new proposal still needs its own consent.
        saved = vars(self.sub) if self.sub else self.parked
        self.discard_lease("expired")
        self.note_disconnect("expired", expires, saved)
        self.trace("subscription.expired")

    def reconcile(self):
        """Resume a verified lease only with the same live grant and device/event identity."""
        epoch = self.permission_generation()
        if self.consent and (not self.sub or self.sub.epoch != epoch) and (
            self.consent["grant"] != self.authority(self.permission) or not self.permanent(self.permission)
        ):
            self.forget_consent()
            self.note_disconnect("grant_changed")
        if self.parked:
            saved = self.parked
            grant_id = self.authority(self.permission)
            revoked = self.service.store.run(get, "revoked_receiver." + self.name)
            if revoked == self.revocation_fingerprint(saved):
                self.parked = None
                self.phase = "idle" if self.last_disconnect else "revoked"
                return
            identity_changed = saved["id"] != self.receiver_id(saved["url"])
            if identity_changed:
                self.forget_consent()
            if saved["expires"] is not None and saved["expires"] <= time.time():
                self.expire_lease(saved["expires"])
            elif identity_changed or not saved.get("grant_id") or saved["grant_id"] != grant_id \
                    or (saved["expires"] is None and not self.permanent(self.permission)):
                reason = "identity_changed" if identity_changed else "grant_changed"
                self.discard_lease("revoked")
                self.phase, self.approval_reason = "restore_required", reason
                self.note_disconnect(reason)
            else:
                self.parked = None
                self.sub = Subscription(**saved, epoch=epoch)
                self.approved_url, self.candidate_epoch = self.sub.url, epoch
                self.phase = "registered"
                self.trace("subscription.resumed")
        elif self.sub and self.sub.expired:
            # Also catches resume after sleep or a forward wall-clock adjustment.
            self.expire_lease(self.sub.expires)
        elif self.sub and self.sub.epoch != epoch and self.sub.url == self.approved_url:
            if self.sub.grant_id == self.authority(self.permission):
                self.sub = replace(self.sub, epoch=epoch)
                if not self.pending_url:
                    self.candidate_epoch = epoch
            else:
                self.reset()
                self.phase, self.approval_reason = "restore_required", "grant_changed"

        if self.sub and self.sub.expires is not None and self.expiry_timer is None:
            self.schedule_expiry()

    @staticmethod
    def revocation_fingerprint(lease):
        return hashlib.sha256(lease.get("correlation_key") or lease["key"]).hexdigest()

    def send_callback(self, sub, body, event_id, check):
        return post(sub, body, event_id, check, self.route())

    def send_event(self, sub, body, event_id, check):
        # Verification challenges have no event row. Keep their transport separate.
        def stamp(column):
            at = time.time()
            self.service.store.run(lambda db: db.execute(
                f"UPDATE {self.event_table} SET {column}=? WHERE id=? AND {column} IS NULL",
                (at, event_id),
            ))

        check()
        stamp("first_attempt_at")
        status, response = self.sender(sub, body, event_id, check)
        if 200 <= status < 300:
            # The recipient can finish its MCP work before returning the HTTP receipt.
            # Only the transport fact is updated, including after cancellation or a result.
            stamp("delivered_at")
        return status, response

    def delivery_phase(self, sub, phase):
        # A transport reply can arrive after withdrawal, expiry or a new registration.
        if sub is self.sub and self.phase in {"registered", "delivery_error", "external_error"}:
            self.phase = phase

    def note_disconnect(self, reason, expired_at=None, saved=None):
        receipt = {"reason": reason, "at": time.time(), "expired_at": expired_at}
        if saved:
            receipt.update({key: saved.get(key) for key in ("registered_at", "last_renewed_at")})
        self.trace("subscription.disconnected", reason)
        self.service.store.run(lambda db: put(db, "disconnect:" + self.name, receipt))
        self.last_disconnect = receipt

    def trace(self, stage, detail="", *, attempt=None):
        # Only locally generated attempt IDs and protocol constants enter diagnostics.
        entry = {"at": datetime.now(UTC).isoformat(), "stage": stage, "detail": detail}
        attempt = attempt or registration_attempt.get()
        if attempt:
            entry["attempt"] = attempt
        self.diagnostics.appendleft(entry)
        logging.getLogger(__name__).info("Dot MCP Events %s %s %s %s", self.name, stage, detail, attempt or "")

    def forget_consent(self):
        if self.consent:
            # Preserve withdrawal even if Windows cannot remove a locked file.
            self.service.store.run(put, "revoked_receiver.consent." + self.name, self.consent["generation"])
            self.consent = None
            try:
                self.file.consent_path.unlink(missing_ok=True)
            except OSError:
                self.trace("subscription.removal_deferred")

    def reject(self, url, token):
        if (not url or url != self.pending_url or not token or token != self.proposal_token
                or time.monotonic() >= self.proposal_until):
            raise ValueError("stale_target")
        self.pending_url = ""
        self.proposal_token = self.indefinite_token = self.proposal_binding = None
        self.proposal_until = 0.0
        self.phase = "registered" if self.sub else "idle"
        self.trace("approval.rejected", attempt=self.proposal_id)
        self.approval_changed.set()

    def approve(self, url, token):
        if not url or url != self.pending_url or time.monotonic() >= self.proposal_until:
            raise ValueError("stale_target")
        epoch = self.permission_generation()
        if epoch != self.candidate_epoch:
            raise ValueError("permission_denied")
        indefinite = bool(self.indefinite_token and token == self.indefinite_token)
        if indefinite and not self.permanent(self.permission):
            raise ValueError("permission_denied")
        if not self.proposal_token or (not indefinite and token != self.proposal_token):
            raise ValueError("stale_target")
        if self.consent and self.consent["receiver"] != self.receiver_id(url):
            self.forget_consent()
        if self.sub and (self.sub.url != url or self.sub.expired):
            # The owner's decision ends A immediately, before B's network challenge.
            # Merely proposing B leaves the current receiver and its requests intact.
            reason = "recipient_changed" if self.sub.url != url else "expired"
            self.approved_url = ""
            self.verified_until = 0.0
            self.discard_lease(reason)
            self.note_disconnect("receiver_changed" if reason == "recipient_changed" else "expired")
        self.parked = None
        self.approved_url = url
        self.approved_indefinite = indefinite if self.indefinite_token else None
        self.indefinite_token = None
        self.pending_url = ""
        self.proposal_token = None
        self.phase = "approved"
        self.trace("approval.granted", attempt=self.proposal_id)
        self.approval_changed.set()

    def authorize(self, sub):
        if self.transport_paused or sub is None:
            raise ValueError("permission_denied")
        self.check(self.permission, sub.epoch)
        if self.sub is not sub or sub.expired:
            raise ValueError("permission_denied")

    async def rpc(self, method, params, *, check_transport=None):
        if self.isolated:
            raise ValueError("busy")
        epoch = self.permission_generation()
        if method == "events/list":
            self.trace("catalog.returned")
            return {"events": [DEFINITION]}
        self.reconcile()
        if params.get("name") != self.name or params.get("arguments", {}) != {}:
            self.trace("invalid.event_or_arguments")
            raise ValueError("invalid_argument")
        delivery = params.get("delivery")
        if not isinstance(delivery, dict) or delivery.get("mode") != "webhook":
            self.trace("invalid.delivery")
            raise ValueError("invalid_argument")
        url = delivery.get("url", "")
        try:
            if not isinstance(url, str):
                raise TypeError("invalid_argument")
            destination(url)
        except (ValueError, TypeError):
            self.trace("invalid.callback_url")
            raise ValueError("invalid_argument") from None
        if method == "events/unsubscribe":
            # Unsubscribe can arrive while subscribe is waiting for the owner or
            # doing network I/O. Invalidate the target before any later effect.
            if check_transport:
                check_transport()
            if self.pending_url == url:
                self.withdrawals += 1
                self.pending_url = ""
                self.proposal_token = self.indefinite_token = self.proposal_binding = None
                self.proposal_until = 0.0
                self.phase = "registered" if self.sub else "idle"
                self.approval_changed.set()
            if self.approved_url == url or (self.sub and self.sub.url == url) or (
                self.parked and self.parked["url"] == url
            ) or (self.consent and self.consent["receiver"] == self.receiver_id(url)):
                if self.pending_url:  # A withdrew while B is waiting for local consent.
                    self.approved_url = ""
                    self.forget_consent()
                    self.discard_lease("revoked")
                    self.note_disconnect("unsubscribed")
                else:
                    self.reset(reason="unsubscribed")
            self.trace("unsubscribe.complete")
            return {}
        def check_request():
            self.check(self.permission, epoch)
            if check_transport:
                check_transport()

        def finish_interrupted_verification():
            if self.phase == "verifying":
                self.phase = "registered" if self.sub else "approved" if self.approved_url else "idle"

        # A queued subscribe cannot outlive an intervening withdrawal.
        withdrawals = self.withdrawals
        async with self.lock:
            check_request()
            if withdrawals != self.withdrawals:
                raise ValueError("permission_denied")
            self.reconcile()
            if method != "events/subscribe":
                raise ValueError("unsupported")
            secret = delivery.get("secret", "")
            try:
                if (
                    not isinstance(secret, str)
                    or not secret.startswith("whsec_")
                    or len(secret) > 94
                ):
                    raise ValueError
                key = base64.b64decode(secret[6:], validate=True)
                if not 24 <= len(key) <= 64:
                    raise ValueError
            except ValueError:
                self.trace("invalid.signing_key")
                raise ValueError("invalid_argument") from None
            ttl = params.get("ttlMs", DEFAULT_TTL_MS)
            if ttl is not None and (type(ttl) != int or ttl <= 0):
                self.trace("invalid.lifetime")
                raise ValueError("invalid_argument")
            duration = DEFAULT_TTL_MS if ttl is None else ttl
            # Reject an unrepresentable UTC instant before consent or disk writes.
            if duration >= UTC_LIMIT * 1000:
                raise ValueError("invalid_argument")
            duration /= 1000
            if time.time() + duration >= UTC_LIMIT:
                raise ValueError("invalid_argument")
            offer_indefinite = ttl is None and self.permanent(self.permission)
            self.trace("subscription.lifetime", "indefinite" if ttl is None else
                       "default" if "ttlMs" not in params else "finite")
            # A late panel decision is usable only for the exact proposal.
            grant_id = self.authority(self.permission)
            binding = (url, hashlib.sha256(key).digest(), ttl, epoch, grant_id)
            decided = (self.phase == "approved" and self.proposal_binding == binding
                       and time.monotonic() < self.proposal_until)
            if self.sub and self.sub.grant_id != grant_id:
                self.reset()
                self.approval_reason = "grant_changed"
                decided = False
            same_receiver = self.sub and self.sub.url == url and not self.sub.expired
            key_changed = same_receiver and not hmac.compare_digest(self.sub.key, key)
            needs_term = offer_indefinite and (not self.sub or self.sub.expires is not None)
            if not decided and (self.candidate_epoch != epoch or not same_receiver
                                or self.approved_url != url or key_changed or needs_term):
                self.proposal_binding = binding
                if key_changed:
                    self.approval_reason = "key_changed"
                elif self.sub:
                    self.approval_reason = "receiver_changed" if self.sub.url != url else "lifetime"
                elif self.consent:
                    self.approval_reason = ("expired" if self.receiver_id(url) == self.consent["receiver"]
                                            else "receiver_changed")
                self.pending_url, self.candidate_epoch = url, epoch
                self.proposal_until = time.monotonic() + 300
                self.phase = "waiting_approval"
                self.proposal_id = registration_attempt.get()
                self.proposal_token = secrets.token_urlsafe(24)
                self.indefinite_token = secrets.token_urlsafe(24) if offer_indefinite else None
                self.approved_indefinite = None
                self.approval_changed.clear()
                self.trace("approval.requested")
                try:
                    await asyncio.wait_for(
                        self.approval_changed.wait(), self.approval_seconds
                    )
                except TimeoutError:
                    raise ValueError("approval_required") from None
                check_request()
                if (self.phase != "approved" or self.approved_url != url or self.candidate_epoch != epoch
                        or self.proposal_binding != binding):
                    raise ValueError("permission_denied")
            approved_now = self.phase == "approved" and self.proposal_binding == binding
            indefinite = offer_indefinite and (
                self.approved_indefinite is True if approved_now else self.sub is not None and self.sub.expires is None
            )
            expires = None if indefinite else time.time() + duration
            if expires is not None and expires >= UTC_LIMIT:
                raise ValueError("invalid_argument")
            deadline = None if indefinite else (UTC_EPOCH + timedelta(seconds=expires)).isoformat()
            sid = self.receiver_id(url)
            sub = Subscription(sid, url, key, epoch, expires, grant_id=grant_id)
            old = self.sub
            verify = (
                not old
                or (indefinite and old.expires is not None)
                or old.key != key
                or old.url != url
                or old.epoch != epoch
                or old.expired
                or self.verified_until <= time.monotonic()
            )
            if verify:
                challenge = secrets.token_urlsafe(32)
                challenge_deadline = time.monotonic() + 8
                verification_finished = threading.Event()

                def check_receiver():
                    check_request()
                    if self.approved_url != url:
                        raise ValueError("permission_denied")

                def verify_access():
                    check_receiver()
                    if verification_finished.is_set():
                        raise ValueError("permission_denied")
                    if time.monotonic() >= challenge_deadline:
                        raise ValueError("timeout")

                self.phase = "verifying"
                self.trace("challenge.started", self.route().mode)
                try:
                    try:
                        async with asyncio.timeout(8):
                            status, raw = await asyncio.to_thread(
                                self.sender,
                                sub,
                                {"type": "verification", "challenge": challenge},
                                uuid4().hex,
                                verify_access,
                            )
                    except (OSError, http.client.HTTPException):
                        # A late socket failure must not overwrite a subsequent withdrawal.
                        check_receiver()
                        raise
                    finally:
                        # Cancelling the caller does not stop its socket worker.
                        verification_finished.set()
                    check_receiver()
                except (ValueError, asyncio.CancelledError):
                    finish_interrupted_verification()
                    raise
                except TimeoutError:
                    self.phase = "challenge_failed"
                    self.trace("challenge.timeout")
                    raise
                except socket.gaierror:
                    self.phase = "challenge_failed"
                    self.trace("challenge.dns_error")
                    raise ValueError("challenge_failed") from None
                except ssl.SSLError:
                    self.phase = "challenge_failed"
                    self.trace("challenge.tls_error")
                    raise ValueError("challenge_failed") from None
                except (OSError, http.client.HTTPException):
                    self.phase = "challenge_failed"
                    self.trace("challenge.connection_error", self.route().mode)
                    raise ValueError("challenge_failed") from None
                self.trace("challenge.http_status", str(status))
                try:
                    echoed = json.loads(raw) if len(raw) <= 4096 else None
                    valid = (
                        isinstance(echoed, dict)
                        and isinstance(echoed.get("challenge"), str)
                        and hmac.compare_digest(
                            echoed["challenge"].encode(), challenge.encode()
                        )
                    )
                except (ValueError, RecursionError):
                    valid = False
                if not 200 <= status < 300 or not valid:
                    self.phase = "challenge_failed"
                    self.trace("challenge.rejected")
                    raise ValueError("challenge_failed")
                self.trace("challenge.verified")
            self.check(self.permission, epoch)
            if self.approved_url != url:
                raise ValueError("permission_denied")
            # The public receiver ID is stable for a URL. Correlations belong to
            # one uninterrupted lease, including a normal signing-key rotation.
            continuous = (
                old is not None and self.sub is old and old.id == sid
                and old.grant_id == sub.grant_id and old.epoch == epoch
            )
            if continuous:
                # Legacy manual leases had only a variable-length signing key.
                # Manual reply tokens belong to this live lease object.
                sub.correlation_key = old.correlation_key if self.name == NAME else old.reply_key
            if sub.correlation_key is None:
                sub.correlation_key = secrets.token_bytes(32)
            now = time.time()
            sub.registered_at = old.registered_at if continuous else now
            sub.last_renewed_at = now if continuous else None
            if continuous:
                if old.key != key:
                    sub.old_key, sub.rotate_until = old.key, min(now + 30, old.expires or now + 30)
                elif old.rotate_until > now:
                    sub.old_key, sub.rotate_until = old.old_key, old.rotate_until
            # Prepare the encrypted file off-loop. Until the final authorization
            # succeeds, pausing or revoking cannot overwrite the previous lease.
            staged = self.file.path.with_name(f".{self.file.path.name}.{uuid4().hex}")
            try:
                consent = None
                if approved_now and self.permanent(self.permission):
                    consent = {"receiver": sid, "grant": sub.grant_id, "device": self.device, "channel": self.name,
                               "generation": hashlib.sha256(sub.reply_key).hexdigest()}
                write = asyncio.create_task(asyncio.to_thread(
                    self.file.save, sub, target=staged, **({"consent": consent} if consent else {})
                ))
                try:
                    await asyncio.shield(write)
                except asyncio.CancelledError:
                    await write  # The worker must finish before its staged file is removed.
                    raise
                check_request()
                if indefinite and not self.permanent(self.permission):
                    raise ValueError("permission_denied")
                if self.approved_url != url or sub.expired:
                    raise ValueError("permission_denied")
                if continuous and old.expired:
                    self.phase = "expired"
                    raise ValueError("approval_required")
                if old is not None and not continuous:
                    self.cancel_pending("recipient_changed" if old.url != url else "expired")
                if self.authority(self.permission) != sub.grant_id:
                    raise ValueError("permission_denied")
                if consent:
                    # The verified decision stays visible and revocable even if the
                    # separate technical registration cannot be published.
                    self.file.commit_consent(staged)
                    self.consent = consent
                    self.trace("consent.saved")
                self.file.commit(staged)
            except ValueError:
                finish_interrupted_verification()
                raise
            except OSError:
                finish_interrupted_verification()
                self.trace("subscription.storage_error")
                raise ValueError("storage_unavailable") from None
            finally:
                self.file.discard(staged)
            if verify:
                self.verified_until = time.monotonic() + 600
            if continuous:
                # Delivery workers retain this lease object. Rotate its credentials
                # together only after the verified durable replacement is current.
                vars(old).update(vars(sub))
            else:
                self.sub = sub
            # An unchanged refresh must not consume a pending proposal for
            # another address or a new signing key.
            if approved_now:
                self.approved_indefinite = self.proposal_binding = None
            self.schedule_expiry()
            self.phase = "registered"
            self.service.record("subscribed", sid)
            self.trace("subscription.refreshed" if continuous else "subscription.saved", deadline or "indefinite")
            return {
                "id": sid,
                "refreshBefore": deadline,
                "cursor": None,
                "truncated": False,
            }

    def cancel_pending(self, reason):
        """Retire this receiver's correlations before another authority can take over."""
        self.tokens.clear()

    def discard_lease(self, reason):
        self.cancel_expiry_timer()
        previous, self.sub = self.sub, None
        parked, self.parked = self.parked, None
        try:
            self.cancel_pending(reason)
        finally:
            try:
                self.file.clear()
            except OSError:
                # A locked credential must not revive this receiver on restart.
                if previous:
                    fingerprint = hashlib.sha256(previous.reply_key).hexdigest()
                elif parked:
                    fingerprint = self.revocation_fingerprint(parked)
                else:
                    raise
                self.service.store.run(put, "revoked_receiver." + self.name, fingerprint)
                self.trace("subscription.removal_deferred")

    def reset(self, *, forget=True, reason="revoked"):
        self.withdrawals += 1
        had_receiver = bool(self.consent or self.sub or self.parked or self.pending_url or self.approved_url)
        self.phase = "idle"
        self.approval_reason = "new_receiver"
        self.indefinite_token = None
        self.approved_indefinite = None
        self.proposal_until = self.verified_until = 0.0
        self.approval_changed.set()
        self.approved_url = self.pending_url = ""
        self.proposal_token = None
        self.candidate_epoch = None
        self.proposal_binding = None
        if forget:
            try:
                self.forget_consent()
            finally:
                self.discard_lease("revoked")
            if had_receiver:
                self.note_disconnect(reason)
        else:
            self.cancel_expiry_timer()
            self.sub = None
            self.tokens.clear()
            self.parked = self.saved_lease()

    def describe(self):
        if self.isolated:
            return dict(event_name=self.name, required_permission=self.permission, state="pr_testing",
                        subscribed=False, approved=False, pending_url="", registration=[])
        try:
            self.reconcile()
        except ValueError:
            pass  # Panel still explains the missing grant without restoring access.
        if self.pending_url and time.monotonic() >= self.proposal_until:
            self.pending_url = ""
            self.proposal_token = None
            self.indefinite_token = self.proposal_binding = None
            self.trace("approval.expired", attempt=self.proposal_id)
            self.phase = "registered" if self.sub else "restore_required"
        state = self.phase
        if self.sub and self.sub.expired:
            state = "expired"
        elif self.parked:
            state = "restore_required"
        elif self.pending_url:
            state = "waiting_approval"
        elif state == "approved" and self.approved_url and not self.sub and time.monotonic() >= self.proposal_until:
            state = "restore_required"
        previous = self.last_disconnect if isinstance(self.last_disconnect, dict) else {}
        if state == "idle" and not self.sub and not self.parked:
            state = {"expired": "expired", "grant_changed": "restore_required",
                     "identity_changed": "restore_required", "receiver_changed": "restore_required",
                     "unsubscribed": "unsubscribed", "revoked": "revoked"}.get(previous.get("reason"), state)
        reason = self.approval_reason
        if not self.sub and not self.parked and reason == "new_receiver":
            if previous.get("reason") in {"identity_changed", "grant_changed"}:
                reason = previous["reason"]
        saved = vars(self.sub) if self.sub is not None else self.parked or {}
        expired = previous if state == "expired" else {}
        status = {"event_name": self.name, "required_permission": self.permission, "catalog_available": False,
                  "lease_expires_at": saved.get("expires", expired.get("expired_at")),
                  "indefinite": bool(self.sub and self.sub.expires is None),
                  "registered_at": saved.get("registered_at", expired.get("registered_at")),
                  "last_renewed_at": saved.get("last_renewed_at", expired.get("last_renewed_at")),
                  "pending_url": self.pending_url, "subscribed": False,
                  "consent_saved": bool(self.consent),
                  "permanent_grant": self.permanent(self.permission),
                  "approved": bool(self.consent or self.approved_url or self.parked), "state": state,
                  "registration": list(self.diagnostics), "approval_reason": reason,
                  "proposal_expires_at": (time.time() + max(0, self.proposal_until - time.monotonic())
                                          if self.pending_url else None)}
        try:
            epoch = self.permission_generation()
        except ValueError:
            status["state"] = "permission_error"
            return status
        status["catalog_available"] = True
        if self.pending_url:
            if self.candidate_epoch != epoch and not self.lock.locked():
                # Do not rebind an earlier attempt to newly granted powers.
                self.pending_url = status["pending_url"] = ""
                self.proposal_token = self.indefinite_token = self.proposal_binding = None
                self.phase = status["state"] = "registered" if self.sub else "restore_required"
            if self.candidate_epoch == epoch:
                status["proposal_token"] = self.proposal_token
                if self.indefinite_token:
                    status["indefinite_token"] = self.indefinite_token
        try:
            self.authorize(self.sub)
        except ValueError:
            if self.sub and state != "expired":
                status["state"] = "restore_required"
        else:
            if state not in {"external_error", "delivery_error", "challenge_failed", "verifying", "waiting_approval"}:
                status["state"] = "registered"
            status.update(subscribed=True, receiver_host=urlsplit(self.sub.url).hostname)
        return status


class Requests(EventSubscription):
    event_table = "requests"

    def __init__(self, service, check, sender=None, *, authority, generation):
        super().__init__(service, check, NAME, sender, authority=authority, generation=generation)
        from .generation import BriefingRequests
        self.briefings = BriefingRequests(service, check, sender, authority=authority, generation=generation)
        from .proactive import SignificantEvents
        self.proactive = SignificantEvents(service, check, sender, authority=authority, generation=generation)
        self.game = None
        self.game_times = []
        # In-flight questions are never resent on a new runtime session.
        def startup(db):
            db.execute(
                """UPDATE requests SET notice='popup',state=CASE WHEN expires<=? THEN 'expired' ELSE 'interrupted' END
                       WHERE state IN ('pending','sent','running')""",
                (time.time(),),
            )

        service.store.run(startup)

    async def rpc(self, method, params, *, check_transport=None):
        from .generation import BRIEFING, BRIEFING_EVENT
        if method == "events/list":
            result = {"events": []}
            if self.isolated:
                return result
            try:
                self.check("dot_events")
            except ValueError:
                pass
            else:
                result["events"].extend([DEFINITION, BRIEFING_EVENT])
            try:
                self.check("dot_proactive")
            except ValueError:
                if not result["events"]:
                    raise
            else:
                from .proactive import DEFINITION as significant
                result["events"].append(significant)
            names = {definition["name"] for definition in result["events"]}
            for channel in (self, self.briefings, self.proactive):
                if channel.name in names:
                    channel.trace("catalog.returned")
            return result
        if params.get("name") == self.proactive.name:
            return await self.proactive.rpc(method, params, check_transport=check_transport)
        if params.get("name") == BRIEFING:
            return await self.briefings.rpc(method, params, check_transport=check_transport)
        return await super().rpc(method, params, check_transport=check_transport)

    async def submit(self, question, *, parent_event_id=None, initiative_setup=False, game=None):
        if self.isolated:
            raise ValueError("source_unavailable")
        if not isinstance(question,str) or not 0 < len(question.strip()) <= 500:
            raise ValueError("invalid_argument")
        self.reconcile()
        sub = self.sub
        if not sub:
            raise ValueError("source_unavailable")
        self.authorize(sub)
        key, token = uuid4().hex, secrets.token_urlsafe(32)
        created = time.time()

        self.game_times = [t for t in self.game_times if t > created - 60]

        def insert(db):
            self.authorize(sub)
            if initiative_setup:
                self.check("dot_proactive")
                self.check("dot_notify")
                existing = db.execute(
                    "SELECT id FROM requests WHERE id=? AND state IN ('pending','sent','running') AND expires>?",
                    (get(db, "initiative_setup_request", None), created),
                ).fetchone()
                if existing:
                    return existing["id"]
            if parent_event_id and not db.execute("SELECT 1 FROM significant_events WHERE id=? AND message_id IS NOT NULL",(parent_event_id,)).fetchone():
                raise ValueError("source_unavailable")
            db.execute(
                "DELETE FROM requests WHERE notice IS NULL AND created<?",
                (created - 86400,),
            )
            if (
                db.execute(
                    "SELECT count(*) FROM requests WHERE created>?", (created - 60,)
                ).fetchone()[0]
                + len(self.game_times) >= 3
            ):
                raise ValueError("busy")
            if game:
                # Assistant conversations and their request bodies are memory-only.
                game.require_available()
                self.game_times.append(created)
                return key
            db.execute(
                "INSERT INTO requests (id,device,created,expires,state,question,parent_event_id) VALUES (?,?,?,?,?,?,?)",
                (key, self.device, created, created + 120, "pending", question,parent_event_id),
            )

            if initiative_setup:
                put(db, "initiative_setup_request", key)
            return key

        saved = await asyncio.to_thread(self.service.store.run, insert)
        self.authorize(sub)
        if saved != key:
            return saved
        self.tokens = {k: v for k, v in self.tokens.items() if v[1] > created}
        if game:
            game.require_available()
            game.key = key
            self.game = game
        self.tokens[key] = (token, created + 120, sub)
        await asyncio.to_thread(self.service.record, "request.created", key)
        if game:
            game.require_available()
        task = asyncio.create_task(self.deliver(sub, key, question, token, created, parent_event_id, game))
        self.jobs.add(task)
        task.add_done_callback(self.jobs.discard)
        return key

    def state(self, key, value):
        def update(db):
            if value == "sent":
                db.execute(
                    "UPDATE requests SET state='sent' WHERE id=? AND state='pending'", (key,),
                )
            else:
                db.execute(
                    """UPDATE requests SET state=?, notice=CASE WHEN ?='failed' THEN 'popup' END
                       WHERE id=? AND (state='pending' OR (?='cancelled' AND state IN ('sent','running')))""",
                    (value, value, key, value),
                )

        self.service.store.run(update)
        if value == "failed":
            self.service.flush_request_results()

    async def deliver(self, sub, key, question, token, created, parent_event_id=None, game=None):
        def check():
            self.authorize(sub)
            if game:
                game.require_available()
            if key not in self.tokens or time.time() >= created + 120:
                raise ValueError("cancelled")

        def check_retry():
            check()
            # The reply token stays valid for idempotent receipts. A correlated
            # ACK or answer already proves receipt even when the HTTP response was lost.
            pending = self.service.store.run(lambda db: db.execute(
                "SELECT 1 FROM requests WHERE id=? AND state='pending'", (key,)
            ).fetchone())
            if not pending:
                raise ValueError("cancelled")

        event = {
            "eventId": key,
            "name": NAME,
            "timestamp": datetime.fromtimestamp(created, UTC).isoformat(),
            "cursor": None,
            "data": {
                "request_id": key,
                "device_id": self.device,
                "text": question,
                "reply_token": token,
            },
        }
        if parent_event_id is not None:
            event["data"]["parent_event_id"] = parent_event_id
        if game:
            event["data"].update(game_assistant=True, target=game.target.model_dump())
        for delay in ((0,) if game else (0, 1, 4)):
            await asyncio.sleep(delay)
            try:
                status, _ = await asyncio.to_thread(self.send_event, sub, event, key, check_retry if delay else check)
                self.trace("delivery.http_status", str(status))
                self.delivery_phase(sub, "registered" if 200 <= status < 300 else "external_error")
                if 200 <= status < 300:
                    if game:
                        game.webhook(True)
                    else:
                        await asyncio.to_thread(self.state, key, "sent")
                    await asyncio.to_thread(
                        self.service.record, "webhook.accepted", key
                    )
                    return
                if status not in (408, 429) and status < 500:
                    break
            except (OSError, http.client.HTTPException):
                self.delivery_phase(sub, "delivery_error")
                self.trace("delivery.connection_error")
                continue
            except ValueError:
                break
        if game:
            game.webhook(False)
        else:
            await asyncio.to_thread(self.state, key, "failed")

    def cancel(self, key):
        self.tokens.pop(key, None)
        if self.game and self.game.key == key:
            self.game = None
        else:
            self.state(key, "cancelled")
        self.service.record("request.cancel", key)

    def started(self, key, device, token):
        return self._receipt(key, device, token, None, None, starting=True)

    def complete(self, key, device, token, answer=None, rich=None, *, presentation=None):
        if not answer and not (rich and rich.blocks):
            raise ValueError("invalid_argument")
        return self._receipt(
            key, device, token, answer, rich.model_dump_json() if rich else None, presentation=presentation
        )

    def credential(self, key, device, token):
        sub = self.sub
        self.authorize(sub)
        credential = self.tokens.get(key)
        if (
            not credential
            or device != self.device
            or credential[1] <= time.time()
            or credential[2] is not sub
            or not hmac.compare_digest(credential[0], token)
        ):
            raise ValueError("permission_denied")

        return credential

    def _receipt(self, key, device, token, answer, rich, *, starting=False, presentation=None):
        credential = self.credential(key, device, token)
        sub = credential[2]
        game = self.game
        if game and game.key == key:
            game.require_available()
            if not starting:
                game.answer(answer, rich)
            return Response(request_id=key, state="running" if starting else "answered")

        def save(db):
            self.authorize(sub)
            if self.tokens.get(key) != credential:
                raise ValueError("cancelled")
            row = db.execute(
                "SELECT state,expires,answer,rich,presentation FROM requests WHERE id=? AND device=?",
                (key, device),
            ).fetchone()
            if (
                not row
                or row["expires"] <= time.time()
                or row["state"] not in ("pending", "sent", "running", "answered")
            ):
                raise ValueError("cancelled")
            if row["state"] == "answered":
                if not starting and (row["answer"] != answer or row["rich"] != rich):
                    raise ValueError("conflict")
                if presentation and row["presentation"] and json.loads(row["presentation"]) != presentation:
                    raise ValueError("conflict")
                return "answered", False
            state = "running" if starting else "answered"
            if row["state"] == state:
                return state, False
            if starting:
                db.execute(
                    "UPDATE requests SET state=?,started_at=? WHERE id=?",
                    (state, time.time(), key),
                )
            else:
                notice = "popup" if prefs(db).auto_show_answers else "history"
                db.execute(
                    """UPDATE requests SET state=?,answer=?,rich=?,answered_at=?,notice=?,presentation=? WHERE id=?""",
                    (state, answer, rich, time.time(), notice, json.dumps(presentation) if presentation else None, key),
                )
            return state, True

        state, changed = self.service.store.run(save)
        if state == "answered":
            self.service.flush_request_results()
        if changed:
            self.service.record("request." + state, key)
        return Response(request_id=key, state=state)

    def cancel_pending(self, reason):
        super().cancel_pending(reason)
        terminal = "lease_expired" if reason == "expired" else reason
        self.service.store.run(lambda db: db.execute(
            """UPDATE requests SET state=?,notice='history'
               WHERE state IN ('pending','sent','running')""", (terminal,)))

    def server_mode(self, connected, binding=""):
        """Park the direct consent and lease. Only the exact pairing may resume its own."""
        if self.isolated:
            return
        paused = connected and not binding
        if paused:
            # Even offline, revocation must never select the parked direct lease.
            binding = self.transport or "offline"
        for channel in (self, self.briefings, self.proactive):
            if channel.transport == binding and channel.transport_paused == paused:
                continue
            channel.transport_paused = True
            channel.cancel_pending("module_disabled")
            channel.reset(forget=False)
            channel.transport = binding
            path = channel.direct_file
            channel.file.path = path.with_name(path.name + ".server-" + binding) if binding else path
            channel.load_consent()
            channel.parked = channel.saved_lease()
            channel.transport_paused = paused

    def suspend(self):
        for channel in (self, self.briefings, self.proactive):
            channel.cancel_pending("module_disabled")
            channel.reset(forget=False)

    async def close(self):
        self.proactive.reset(forget=False)
        self.briefings.reset(forget=False)
        self.reset(forget=False)
        if self.jobs:
            await asyncio.gather(*self.jobs, return_exceptions=True)
