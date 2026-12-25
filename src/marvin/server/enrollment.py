"""One-time owner invitation for a new private device connection."""

from base64 import b64decode, b64encode
import secrets
from time import monotonic
from typing import Literal

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from pydantic import Field, field_validator

from marvin.core.config import Model
from marvin.core.link import encode
from marvin.core.metadata import DeviceID, Digest, Label, checked_key
from marvin.core.storage import audit
from . import measurements


def public_key(value):
    if value.startswith("ssh-ed25519 "):
        return serialization.load_ssh_public_key(checked_key(value).encode())
    raw = b64decode(value, validate=True)
    key = serialization.load_der_public_key(raw)
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("invalid_key")
    if b64encode(key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode() != value:
        raise ValueError("invalid_key")
    return key


def verify(value, signature, data):
    key = public_key(value)
    if isinstance(key, ed25519.Ed25519PublicKey):
        key.verify(signature, data)
    else:
        key.verify(signature, data, ec.ECDSA(hashes.SHA256()))


class NewDevice(Model):
    device_id: DeviceID
    label: Label
    kind: Literal["windows", "phone", "tablet", "tv"]
    key: str = Field(max_length=180)

    @field_validator("key")
    @classmethod
    def validate_key(cls, value):
        public_key(value)
        return value


class Paired(NewDevice):
    version: Literal[2] = 2
    digest: Digest
    link_digest: Digest


class Claim(NewDevice):
    server: DeviceID
    invitation: Digest
    code: str = Field(pattern=r"^[0-9]{6}$", repr=False)
    digest: Digest
    link_digest: Digest
    signature: str = Field(pattern=r"^[0-9a-f]{128,144}$", repr=False)


def registered(db):
    value = db.execute("SELECT value FROM local_preferences WHERE name='server.enrollment'").fetchone()
    return Enrolled.model_validate_json(value[0]).devices if value else []


class Enrolled(Model):
    version: Literal[1] = 1
    devices: list[Paired] = Field(default_factory=list, max_length=64)


def save(db, devices):
    value = Enrolled(devices=devices)
    db.execute("INSERT OR REPLACE INTO local_preferences VALUES ('server.enrollment', ?)",
               (value.model_dump_json(),))


def admit(db, row, group, existing):
    from . import household

    peers = registered(db)
    if any(entry.key == row.key or entry.device_id == row.device_id for entry in [*existing, *peers]):
        raise ValueError("already_paired")
    save(db, [*peers, row])
    if group:
        family = household.read(db)
        credentials = {item.device_id: item.digest for item in [*existing, *peers, row]}
        household.change(db, family.generation, credentials, "assign", row.device_id, group)
    audit(db, "device.paired", row.device_id)


def forget(db, device, digest):
    peers = registered(db)
    remaining = [row for row in peers if not (row.device_id == device and row.digest == digest)]
    if len(remaining) == len(peers):
        raise ValueError("stale_revision")
    from . import editions, household
    editions.detach(db, device, household.read(db).group(next(r for r in peers if r.device_id == device))["profile_id"])
    measurements.discard(db, device)
    save(db, remaining)
    audit(db, "device.unpaired", device)


class Ticket:
    """Only the live process knows the code. A restart cancels pending invitations."""
    def __init__(self, server, group):
        self.server = server
        self.group = group
        self.code = f"{secrets.randbelow(1_000_000):06}"
        self.invitation = secrets.token_hex(32)
        self.deadline = monotonic() + 180
        self.remaining = 5

    @property
    def active(self):
        return self.remaining > 0 and monotonic() < self.deadline

    def redeem(self, claim, store, existing):
        if not self.active or claim.server != self.server or claim.invitation != self.invitation:
            raise ValueError("invalid_invitation")
        self.remaining -= 1
        if not secrets.compare_digest(claim.code, self.code) or claim.device_id == self.server:
            raise ValueError("invalid_invitation")
        body = claim.model_dump(exclude={"signature"})
        verify(claim.key, bytes.fromhex(claim.signature), b"marvin-join-v1\0" + encode(body))
        self.remaining = 0
        row = Paired(**claim.model_dump(include=set(Paired.model_fields)))
        store.run(admit, row, self.group, existing)
        return dict(version=1, server=self.server, device_id=row.device_id, accepted=True)
