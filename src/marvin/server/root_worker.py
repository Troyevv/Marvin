"""Root-only, one connection, one fresh challenge and at most one signed script."""

import fcntl
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import time
from typing import Annotated
import unicodedata

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from pydantic import Field, field_validator, model_validator

from marvin.core.config import Model
from marvin.core.operations import Digest, canonical, sha
from .operations import RootPlan
from .shell_worker import Output, execute

ROOT_SOCKET = "/run/marvin-root.sock"
APPROVERS = Path("/etc/marvin-server/approvers")
WINDOW = 300
DOMAIN = b"marvin-root-v1\n"


class Script(Model, frozen=True):
    script: str = Field(min_length=1, max_length=16384)
    args: tuple[Annotated[str, Field(max_length=1024)], ...] = Field(max_length=32)
    cwd: str = Field(min_length=1, max_length=4096, pattern="^/")
    timeout_seconds: int = Field(ge=1, le=7200)

    @field_validator("args", mode="before")
    @classmethod
    def freeze(cls, value):
        return tuple(value) if isinstance(value, list) else value

    @model_validator(mode="after")
    def visible(self):
        if not self.script.strip():
            raise ValueError("invalid_argument")
        for value in (self.script, self.cwd, *self.args):
            if any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} and c not in "\n\t" for c in value):
                raise ValueError("invalid_argument")
        return self

    def parameters(self):
        return canonical(dict(interpreter="/bin/sh", args=self.args, cwd=self.cwd,
                              timeout_seconds=self.timeout_seconds))

    def fingerprint(self):
        return sha(canonical(self.model_dump()))

    def verify(self, plan):
        if (plan.steps != (self.fingerprint(),) or plan.script_sha256 != sha(self.script)
                or plan.parameters_sha256 != sha(self.parameters())
                or plan.expires != plan.approve_by + 7200):
            raise ValueError("conflict")


class Review(Model, frozen=True):
    plan: RootPlan
    command: Script
    form_nonce: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{43}$")]


class Proof(Model, frozen=True):
    key_id: Digest
    signature: Annotated[str, Field(pattern=r"^[a-f0-9]{128}$")]


class SignedScript(Model, frozen=True):
    plan: RootPlan
    command: Script
    proof: Proof


def signing_bytes(plan):
    return DOMAIN + canonical(plan.model_dump(mode="json")).encode()


def verify(request, challenge, deadline):
    plan, proof = request.plan, request.proof
    request.command.verify(plan)
    now = time.time()
    if plan.challenge != challenge or not now < plan.approve_by <= now + WINDOW:
        raise ValueError("permission_denied")
    # Open a fresh pin at use, never accept a public key supplied by Marvin.
    fd = os.open(APPROVERS / proof.key_id, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError("permission_denied")
        pin = stream.read(132).removesuffix(b"\n")
    if not re.fullmatch(b"04[0-9a-f]{128}", pin) or sha(pin.decode()) != proof.key_id:
        raise ValueError("permission_denied")
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(pin.decode()))
    signature = bytes.fromhex(proof.signature)
    der = utils.encode_dss_signature(int.from_bytes(signature[:32]), int.from_bytes(signature[32:]))
    public.verify(der, signing_bytes(plan), ec.ECDSA(hashes.SHA256()))
    if time.monotonic() >= deadline or time.time() >= plan.approve_by:
        raise ValueError("expired_plan")


def run_script(control, command):
    # No path lookup of a staged file. Avoid putting the script into /proc/*/cmdline.
    with os.fdopen(os.memfd_create("marvin", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING), "wb") as file:
        file.write(command.script.encode())
        file.flush()
        # Debian amd64 linux/fcntl.h. The bundled CPython lacks these names.
        # F_ADD_SEALS = F_LINUX_SPECIFIC_BASE + 9, SEAL | SHRINK | GROW | WRITE.
        fcntl.fcntl(file, 1024 + 9, 0x0F)
        return execute(control, command, script_fd=file.fileno())


def serve(control, group):
    challenge = secrets.token_hex(32)
    deadline = time.monotonic() + WINDOW
    control.settimeout(WINDOW)
    control.sendall(f"{group} {challenge}\n".encode())
    with control.makefile("rb") as stream:
        line = stream.readline(73729)
        if not line.endswith(b"\n") or len(line) > 73728:
            return
        try:
            request = SignedScript.model_validate_json(line)
            verify(request, challenge, deadline)
        except (InvalidSignature, ValueError, OSError):
            result = Output(status="approval_invalid")
        else:
            result = run_script(control, request.command)
        control.settimeout(5)
        control.sendall(result.model_dump_json().encode() + b"\n")


if __name__ == "__main__":
    import pwd
    import struct

    if os.geteuid() != 0:
        raise SystemExit(1)
    with socket.socket(fileno=0) as connection:
        peer = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        if struct.unpack("3i", peer)[1] != pwd.getpwnam("marvin").pw_uid:
            raise SystemExit(1)
        try:
            serve(connection, Path("/proc/self/cgroup").read_text().strip().removeprefix("0::"))
        except (ValueError, OSError):
            raise SystemExit(1) from None
