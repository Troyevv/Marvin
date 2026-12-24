"""Root-only, one connection, one fresh challenge and at most one signed script."""

from contextlib import contextmanager, ExitStack
import fcntl
import os
from pathlib import Path
import re
import secrets
import select
import socket
import stat
import subprocess
from threading import Thread
import time
from typing import Annotated
import unicodedata

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, utils
from pydantic import Field, field_validator, model_validator

from marvin.core.config import Model
from marvin.core.operations import Digest, Id, canonical, sha
from . import root_recovery as recovery
from .maintenance import Standard
from .operations import RootPlan
from .shell_worker import Output, execute

ROOT_SOCKET = "/run/marvin-root.sock"
APPROVERS = Path("/etc/marvin-server/approvers")
WINDOW = 300
DOMAIN = b"marvin-root-v1\n"


# Catch common accidental shortcuts. Shell is a general language. These diagnostics
# cannot classify arbitrary code or replace review of the complete signed input.
MANAGEMENT = re.compile(
    r"\b(?:nft|iptables|ip6tables|ufw|firewall-cmd|nmcli|networkctl|wg-quick|netplan|tailscale|"
    r"wg\s+(?:set|sync)|ip\s+(?:-\S+\s+)*(?:route|link|addr|rule)|systemctl\s+(?!(?:is-active|is-enabled|status|show)\b)|service\s+\S+\s+(?:start|stop|re))"
    r"|/etc/(?:network|systemd|ssh|wireguard|openvpn|nftables|NetworkManager|marvin-server)|/opt/marvin-server/"
)
DOWNLOAD_EXEC = re.compile(
    r"\b(?:curl|wget)\b[^\n;]*\|\s*(?:sudo\s+)?(?:/[\w/]+/)?(?:ba|da|z|k)?sh\b"
    r"|\b(?:ba|da|z|k)?sh\s+(?:-c\s+)?[\"']?(?:<|\$)\(\s*(?:curl|wget)\b"
    r"|\b(?:curl|wget)\b.*(?:;|\n|&&)\s*(?:(?:ba|da|z|k)?sh\s+|chmod\s+\+x\b|\./)"
    r"|\b(?:ba|da|z|k)?sh\s+(?:/tmp/|/var/tmp/|/var/lib/marvin-shell/|/dev/stdin\b|\./)"
    r"|(?:^|[\n;&|])\s*(?:/tmp/|/var/tmp/|/var/lib/marvin-shell/|\./)\S+\.sh\b", re.S
)


class Script(Model, frozen=True):
    script: str = Field(min_length=1, max_length=16384)
    args: tuple[Annotated[str, Field(max_length=1024)], ...] = Field(max_length=32)
    cwd: str = Field(min_length=1, max_length=4096, pattern="^/")
    timeout_seconds: int = Field(ge=1, le=7200)
    guard: recovery.Guard | None = None
    external_sha256: Digest | None = Field(
        default=None, description="For external scripts paste the exact reviewed UTF-8 snapshot into script "
        "and supply its independently obtained lowercase SHA-256. No download at execution.")

    @field_validator("args", mode="before")
    @classmethod
    def freeze(cls, value):
        return tuple(value) if isinstance(value, list) else value

    @model_validator(mode="after")
    def visible(self):
        scripts = (self.script, *(self.guard.scripts() if self.guard else ()))
        if self.external_sha256 is not None and sha(self.script) != self.external_sha256:
            raise ValueError("conflict")
        if self.guard and self.timeout_seconds > 120:
            raise ValueError("invalid_argument")
        if not self.guard and MANAGEMENT.search(" ".join((self.script, *self.args))):
            raise ValueError("guard_required")
        for text in scripts:
            if not text.strip() or DOWNLOAD_EXEC.search(text):
                raise ValueError("invalid_argument")
        for value in (*scripts, self.cwd, *self.args):
            if any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} and c not in "\n\t" for c in value):
                raise ValueError("invalid_argument")
        return self

    def parameters(self):
        return canonical(dict(interpreter="/bin/sh", **self.model_dump(exclude={"script"}, exclude_none=True)))

    def fingerprint(self):
        return sha(canonical(self.model_dump(exclude_none=True)))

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


SESSION_SECONDS = 2 * 60 * 60
SESSION_PREFIX = b"session-v1 "
REVIEW_CHANNEL = b"session-channel-v1\n"


class RootGrant(Model, frozen=True):
    """The owner delegates to one in-memory key, never to an MCP argument."""
    device_id: str
    instance_id: str
    session: Id
    public_key: Digest
    issued: int
    nonce: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{43}$")]
    pending: Id | None = None

    @property
    def expires(self):
        return self.issued + SESSION_SECONDS

    def start_by(self, plan):
        # A browser offer may include one pre-existing immutable plan. That
        # form must still have been valid when the owner session was issued.
        if self.pending == plan.operation_id:
            if not self.issued < plan.approve_by <= self.issued + WINDOW:
                raise ValueError("permission_denied")
        elif plan.approve_by != self.expires:
            raise ValueError("permission_denied")
        return self.expires

    def message(self):
        return b"marvin-root-session-7200-v1\n" + canonical(self.model_dump(mode="json")).encode()


class SignedGrant(Model, frozen=True):
    grant: RootGrant
    owner: Proof

    def verify(self, opening=False):
        verify_owner(self.owner, self.grant.message())
        age = time.time() - self.grant.issued
        if not 0 <= age < (WINDOW if opening else SESSION_SECONDS):
            raise ValueError("expired_plan")


class Delegated(Model, frozen=True):
    permit: SignedGrant
    signature: Annotated[str, Field(pattern=r"^[a-f0-9]{128}$")]

    def verify(self, plan, challenge):
        grant = self.permit.grant
        if ((plan.device_id, plan.instance_id, plan.session) != (grant.device_id, grant.instance_id, grant.session)
                or plan.grants != ("server_command",)):
            raise ValueError("permission_denied")
        self.permit.verify()
        public = ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(grant.public_key))
        public.verify(bytes.fromhex(self.signature), delegated_bytes(plan, challenge))


class SignedScript(Model, frozen=True):
    plan: RootPlan
    command: Script
    proof: Proof | Delegated


def signing_bytes(plan):
    return DOMAIN + canonical(plan.model_dump(mode="json")).encode()


def delegated_bytes(plan, challenge):
    # The durable plan includes its queue nonce. Also bind execution to the
    # one-use challenge from the worker selected after the wait.
    return b"marvin-root-dispatch-v1\n" + challenge.encode("ascii") + b"\n" + signing_bytes(plan)


def verify(request, challenge, deadline):
    plan, proof = request.plan, request.proof
    request.command.verify(plan)
    now = time.time()
    if isinstance(proof, Delegated):
        start_by = proof.permit.grant.start_by(plan)
        proof.verify(plan, challenge)
    else:
        start_by = plan.approve_by
        if plan.challenge != challenge or not now < start_by <= now + WINDOW:
            raise ValueError("permission_denied")
        verify_owner(proof, signing_bytes(plan))
    if time.monotonic() >= deadline or time.time() >= start_by:
        raise ValueError("expired_plan")


def verify_owner(proof, message):
    # Open a fresh pin at use, never accept a public key supplied by Marvin.
    owner = os.geteuid()
    try:
        fd = os.open(APPROVERS / proof.key_id, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        if owner != 0:
            raise
        import pwd
        owner = pwd.getpwnam("marvin-review").pw_uid
        fd = os.open(Path("/var/lib/marvin-review") / proof.key_id, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1 or info.st_mode & 0o022:
            raise ValueError("permission_denied")
        pin = stream.read(132).removesuffix(b"\n")
    if not re.fullmatch(b"04[0-9a-f]{128}", pin) or sha(pin.decode()) != proof.key_id:
        raise ValueError("permission_denied")
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(pin.decode()))
    signature = bytes.fromhex(proof.signature)
    der = utils.encode_dss_signature(int.from_bytes(signature[:32]), int.from_bytes(signature[32:]))
    public.verify(der, message, ec.ECDSA(hashes.SHA256()))


def run_script(control, command):
    # No path lookup of a staged file. Avoid putting the script into /proc/*/cmdline.
    with os.fdopen(os.memfd_create("marvin", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING), "wb") as file:
        file.write(command.script.encode())
        file.flush()
        # Debian amd64 linux/fcntl.h. The bundled CPython lacks these names.
        # F_ADD_SEALS = F_LINUX_SPECIFIC_BASE + 9, SEAL | SHRINK | GROW | WRITE.
        fcntl.fcntl(file, 1024 + 9, 0x0F)
        return execute(control, command, script_fd=file.fileno())


def standard(control, request, challenge, deadline):
    if (request.challenge != challenge or request.digest != request.command.fingerprint()
            or time.monotonic() >= deadline or recovery.DIRECTORY.exists()):
        return Output(status="precheck_failed")
    with os.fdopen(os.memfd_create("marvin-admin", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING), "w+b") as stream:
        stream.write(request.model_dump_json().encode())
        stream.seek(0)
        fcntl.fcntl(stream, 1024 + 9, 0x0F)
        return execute(control, request.command, admin_fd=stream.fileno())


def guarded(control, request, group, challenge, deadline):
    command, oid = request.command, request.plan.operation_id
    guard = command.guard

    def check(text):
        step = command.model_copy(update=dict(script=text, args=(), cwd="/", external_sha256=None,
                                                timeout_seconds=recovery.CHECK_SECONDS))
        return run_script(control, step)

    if select.select([control], [], [], 0)[0]:
        return Output(status="cancelled")
    before = check(guard.precheck)
    if before.exit_code != 0:
        before.status = "precheck_failed"
        return before
    try:
        verify(request, challenge, deadline)
        recovery.arm(oid, group, command)
    except (InvalidSignature, ValueError, OSError, subprocess.SubprocessError):
        return Output(status="guard_unavailable")
    # Once armed, every exit except a fresh, timely acknowledgement leaves the
    # local timer intact. Neither loss of the peer nor process death needs IPC.
    try:
        verify(request, challenge, deadline)
        if select.select([control], [], [], 0)[0]:
            return Output(status="recovery_pending")
        result = run_script(control, command)
        if result.exit_code == 0:
            health = check(guard.verify)
            if health.exit_code != 0:
                health.status = "verification_failed"
                return health
            token = secrets.token_hex(32)
            until = time.monotonic() + recovery.ACCESS_SECONDS
            control.settimeout(recovery.ACCESS_SECONDS)
            control.sendall(b"access " + token.encode() + b"\n")
            reply = bytearray()
            while len(reply) < 65:
                control.settimeout(max(0, until - time.monotonic()))
                try:
                    block = control.recv(65 - len(reply))
                except (TimeoutError, BlockingIOError):
                    break
                if not block:
                    break
                reply.extend(block)
            if (secrets.compare_digest(reply, token.encode() + b"\n")
                    and time.monotonic() < until):
                recovery.commit(oid)
                return result
        result.status = "recovery_pending"
        return result
    except (InvalidSignature, ValueError, OSError):
        return Output(status="needs_review")


def syntax_valid(command):
    scripts = (command.script, *(command.guard.scripts() if command.guard else ()))
    try:
        for text in scripts:
            subprocess.run(["/bin/sh", "-n"], input=text.encode(), check=True, timeout=2,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={})
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def check_sessions(sock):
    # This socket accepts only owner permits. Never read or run a command here.
    try:
        while packet := sock.recv(4097):
            try:
                if len(packet) > 4096:
                    raise ValueError("invalid_argument")
                permit = SignedGrant.model_validate_json(packet)
                permit.verify(opening=True)
                reply = permit.grant.nonce.encode()
            except (InvalidSignature, ValueError, OSError):
                reply = b"denied"
            sock.sendall(reply)
    except OSError:
        return


@contextmanager
def session_channel(control):
    # MaxConnections=1. Pass a private endpoint over the existing authenticated
    # socket. Approval traffic cannot consume script bytes, cancellation or ACKs.
    local, remote = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with local:
        with remote:
            if socket.send_fds(control, [b"V"], [remote.fileno()]) != 1:
                raise OSError("session channel")
        reader = Thread(target=check_sessions, args=(local,), daemon=True)
        reader.start()
        try:
            yield
        finally:
            try:
                local.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            reader.join(timeout=1)


def serve(control, group):
    challenge = secrets.token_hex(32)
    deadline = time.monotonic() + WINDOW
    control.settimeout(WINDOW)
    control.sendall(f"{group} {challenge}\n".encode())
    with control.makefile("rb") as stream, ExitStack() as stack:
        line = stream.readline(73729)
        if line == REVIEW_CHANNEL:
            stack.enter_context(session_channel(control))
            control.settimeout(max(0.001, deadline - time.monotonic()))
            line = stream.readline(73729)
        if not line.endswith(b"\n") or len(line) > 73728:
            return
        from .linux import protected

        if line.startswith(protected.PREFIX):
            control.settimeout(5)
            control.sendall(protected.reply(line[len(protected.PREFIX):]) + b"\n")
            return
        try:
            if line.startswith(SESSION_PREFIX):
                SignedGrant.model_validate_json(line[len(SESSION_PREFIX):]).verify(opening=True)
                control.sendall(b"verified\n")
                return
            if line.startswith(b"admin-v1 "):
                request = Standard.model_validate_json(line[9:])
                result = standard(control, request, challenge, deadline)
                control.sendall(result.model_dump_json().encode() + b"\n")
                return
            request = SignedScript.model_validate_json(line)
            verify(request, challenge, deadline)
            command = request.command
            if recovery.DIRECTORY.exists():
                result = Output(status="recovery_blocked")
            elif (command.guard or command.external_sha256) and not syntax_valid(command):
                result = Output(status="precheck_failed")
            else:
                if command.guard or command.external_sha256:
                    verify(request, challenge, deadline)
                result = None
        except (InvalidSignature, ValueError, OSError):
            result = Output(status="approval_invalid")
        if result is None:
            result = guarded(control, request, group, challenge, deadline) if command.guard else run_script(control, command)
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
