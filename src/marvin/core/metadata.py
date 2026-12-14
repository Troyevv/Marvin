"""Wire format shared by the trusted console, Desktop and the metadata listener."""

from base64 import b64decode, b64encode
from hashlib import sha256
from typing import Annotated, Literal

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import Field, field_validator, model_validator

from .config import Model

LINK_PORT = 8768
LINK_HOST = f"127.0.0.1:{LINK_PORT}"
PORT = 8767
ACCOUNT = "marvin-metadata"
HOST = f"127.0.0.1:{PORT}"
DeviceID = Annotated[str, Field(pattern=r"^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Label = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[\p{L}\p{N}][\p{L}\p{N} _.-]*$")]


def public_key(key):
    return key.public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode()


def checked_key(value):
    if not value.startswith("ssh-ed25519 ") or len(value) != 80:
        raise ValueError("invalid_key")
    key = serialization.load_ssh_public_key(value.encode())
    if not isinstance(key, Ed25519PublicKey) or public_key(key) != value:
        raise ValueError("invalid_key")
    return value


def fingerprint(key):
    blob = b64decode(checked_key(key).split()[1], validate=True)
    return "SHA256:" + b64encode(sha256(blob).digest()).decode().rstrip("=")


def proof(server, client, token, target, timestamp):
    return f"marvin-metadata-v1\n{server}\n{client}\n{token}\nGET {target}\n{timestamp}".encode()


class Request(Model):
    version: Literal[1, 2] = 1
    device_id: DeviceID
    label: Label
    key: str
    validate_key = field_validator("key")(checked_key)


class Invitation(Model):
    version: Literal[1] = 1
    client: Request
    device_id: DeviceID
    host_key: str
    port: int = Field(ge=1, le=65535)
    token: str = Field(pattern=r"^md1_[a-f0-9]{64}$", repr=False)
    validate_key = field_validator("host_key")(checked_key)
    link_token: str | None = Field(default=None, pattern=r"^sc1_[a-f0-9]{64}$", repr=False, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def check_scope(self):
        if (self.client.version == 2) != bool(self.link_token):
            raise ValueError("wrong_scope")
        return self


class Device(Model):
    version: Literal[1]
    device_id: DeviceID
    instance_id: DeviceID
    label: Label
    state: Literal["connected", "degraded"]
    observed_at: str


class Tool(Model):
    name: str = Field(min_length=1, max_length=128)
    title: str = Field(max_length=256)
    description: str = Field(max_length=8192)
    permissions: list[str]
    effect: Literal["read", "change"]
    input_schema: dict
    output_schema: dict


class Page(Model):
    version: Literal[1]
    device_id: DeviceID
    catalogue_revision: Digest
    items: list[Tool] = Field(max_length=20)
    next_cursor: Digest | None
