"""Typed effects accepted on the existing root socket, independent of signed scripts."""
from typing import Annotated, Literal

from pydantic import Field, model_validator

from marvin.core.config import Model
from marvin.core.operations import Digest, Id, canonical, sha

Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9]{1,23}$")]
Image = Annotated[str, Field(max_length=220, pattern=r"^(docker\.io|ghcr\.io)/[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)+@sha256:[0-9a-f]{64}$")]


class Ensure(Model, frozen=True):
    action: Literal["ensure"]
    component: Literal["docker", "n8n", "diagnostics", "backup"]
    update: bool = Field(default=False, description="Refresh signed Debian dependencies. Never upgrade n8n data implicitly.")


class Setting(Model, frozen=True):
    name: str = Field(pattern=r"^[A-Z][A-Z0-9_]{0,47}$")
    value: str = Field(max_length=256, pattern=r"^[A-Za-z0-9.:_ /,+-]*$")


class Deploy(Model, frozen=True):
    action: Literal["deploy"]
    name: Name
    image: Image
    port: int = Field(ge=1024, le=65535, description="Container HTTP port, exposed on loopback only")
    local_port: int = Field(ge=21000, le=21999)
    memory_mb: int = Field(default=1024, ge=128, le=8192)
    settings: list[Setting] = Field(default_factory=list, max_length=24, description="Non-secret container variables")
    previous: Digest | None = Field(default=None, description="Required current deployment fingerprint when replacing")

    @model_validator(mode="after")
    def names(self):
        names = {pair.name for pair in self.settings}
        if len(names) != len(self.settings) or self.name == "n8n" or any(any(word in k for word in ("SECRET", "TOKEN", "PASS", "KEY", "CREDENTIAL"))
                                    for k in names):
            raise ValueError("invalid_argument")
        return self


class Service(Model, frozen=True):
    action: Literal["start", "restart", "status", "backup"]
    name: Name = Field(description="n8n or a Marvin-managed application, never an arbitrary unit")


class Journal(Model, frozen=True):
    action: Literal["journal"]
    source: Literal["marvin_server", "marvin_tunnel", "n8n"]
    limit: int = Field(default=25, ge=1, le=50)


class Directory(Model, frozen=True):
    action: Literal["directory"]
    name: Name = Field(description="Single app directory below /srv/marvin-apps, owned by root")
    mode: Literal["0700", "0750", "0755"]


class Batch(Model, frozen=True):
    steps: list[Annotated[Ensure | Deploy | Service | Journal | Directory, Field(discriminator="action")]] = Field(
        min_length=1, max_length=8, description="Ordered actions. Stop on first failure. No scripts or host paths.")
    timeout_seconds: int = Field(default=1800, ge=10, le=3600)

    def fingerprint(self):
        return sha(canonical(self.model_dump(exclude_none=True)))


class AdminRequest(Batch):
    idempotency_key: str = Field(min_length=1, max_length=128)


class Standard(Model, frozen=True):
    operation_id: Id
    challenge: Digest
    command: Batch
    digest: Digest
