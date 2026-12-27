"""Short-lived decisions over Link. No command bodies, proofs or challenges are stored on disk."""
import hashlib
import json
import re
import secrets
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from pydantic import Field

from .config import Model
from .metadata import DeviceID, Digest
from .storage import audit


class Decision(Model):
    target: DeviceID
    ticket: Digest
    choice: str = Field(pattern=r"^(once|deny|open|root|stop)$")
    signature: str = Field(pattern=r"^[a-f0-9]{16,144}$")


def fingerprint(point):
    if not re.fullmatch("04[0-9a-f]{128}", point):
        raise ValueError("invalid_key")
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(point))
    return hashlib.sha256(point.encode()).hexdigest()


def read(db):
    row = db.execute("SELECT value FROM local_preferences WHERE name='phone.approver'").fetchone()
    return json.loads(row[0]) if row else None


def write(db, value):
    if value:
        db.execute("INSERT OR REPLACE INTO local_preferences VALUES ('phone.approver',?)", (json.dumps(value),))
    else:
        db.execute("DELETE FROM local_preferences WHERE name='phone.approver'")
    audit(db, "phone.trust" if value else "phone.revoke", "approver")


def raw_signature(point, message, encoded):
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(point))
    try:
        signature = bytes.fromhex(encoded)
        public.verify(signature, message, ec.ECDSA(hashes.SHA256()))
        return b"".join(v.to_bytes(32, "big") for v in utils.decode_dss_signature(signature)).hex()
    except (InvalidSignature, ValueError):
        raise ValueError("invalid_signature") from None


class Tickets:
    """One view per target, consumed before action. A stale prompt cannot authorize a different view."""
    def __init__(self):
        self.invalidate()

    def invalidate(self):
        self.binding = self.view = self.extra = None
        self.until = 0

    def current(self, binding):
        return self.view is not None and self.binding == binding and self.until > time.monotonic() and self.view["expires"] > time.time()

    def issue(self, binding, target, info, choices, *, expires=None, extra=None):
        self.binding = binding
        self.extra = extra
        self.until = time.monotonic() + 180
        self.view = dict(info, target=target, ticket=secrets.token_hex(32),
                         expires=min(int(time.time())+180, expires or 2**53), choices={})
        for choice, message in choices.items():
            self.view["choices"][choice] = (message.decode() if message else "marvin-phone-v1\n" +
                json.dumps(dict(target=target, ticket=self.view["ticket"], choice=choice,
                                           command_hash=hashlib.sha256(info.get("command","").encode()).hexdigest()), sort_keys=True,
                           separators=(",", ":")))
        return self.view

    def consume(self, binding, point, decision):
        if (not self.current(binding) or decision.ticket != self.view["ticket"]
                or decision.target != self.view["target"] or decision.choice not in self.view["choices"]):
            raise ValueError("stale_target")
        msg = self.view["choices"][decision.choice]
        proof = raw_signature(point, msg.encode(), decision.signature)
        extra = self.extra
        self.invalidate()
        return proof, extra
