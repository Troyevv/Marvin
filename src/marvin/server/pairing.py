"""Owner-only provisioning via the existing Debian installer, never via MCP."""

from marvin.core.language import entrypoint, tr

import os
import secrets
import stat
from hashlib import sha256
from pathlib import Path

from marvin.core.config import Model
from marvin.core.metadata import ACCOUNT, HOST, LINK_HOST, Digest, Invitation, Request

SSH = Path("/etc/ssh")
CLIENTS = SSH / "marvin-desktops.json"
KEYS = SSH / "marvin-desktops.keys"


class Desktop(Request):
    digest: Digest
    link_digest: Digest | None = None


class Desktops(Model):
    devices: list[Desktop]


def devices(path=CLIENTS, owner=0):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (info.st_uid != owner or info.st_nlink != 1 or info.st_mode != stat.S_IFREG | 0o640
                or info.st_size > 256 * 1024):
            raise PermissionError
        return Desktops.model_validate_json(stream.read()).devices


def add(rows, request, server, host_key, port):
    # Only a new owner-approved invitation can extend the scope of a P4 key.
    if request.version == 2:
        rows = [r for r in rows if r.key != request.key or (r.version == 2 and r.device_id != request.device_id)]
    if (server == request.device_id or any(
            row.device_id == request.device_id or row.key == request.key for row in rows)):
        raise ValueError(tr("server.pairing", "Device or key already registered. Revoke previous access first."))
    reply = Invitation(client=request, device_id=server, host_key=host_key, port=port,
                       token="md1_" + secrets.token_hex(32),
                       link_token="sc1_" + secrets.token_hex(32) if request.version == 2 else None)
    row = Desktop(**request.model_dump(), digest=sha256(reply.token.encode()).hexdigest(),
                  link_digest=sha256(reply.link_token.encode()).hexdigest() if reply.link_token else None)
    return [*rows, row], reply


def save(rows, gid, directory=SSH):
    from tempfile import NamedTemporaryFile

    def targets(row):
        return f',permitopen="{LINK_HOST}"' if row.link_digest else ""

    keys = "".join(f'restrict,port-forwarding,permitopen="{HOST}"{targets(row)} {row.key} {row.device_id}\n'
                   for row in rows)
    data = Desktops(devices=rows).model_dump_json().encode()
    if len(data) > 256 * 1024:
        raise ValueError(tr("server.pairing", "Device list full"))
    # Invalidate a revoked token before removing its SSH key. Never send an
    # invitation until both files have been published under the installer lock.
    for name, value, mode in ((CLIENTS.name, data, 0o640), (KEYS.name, keys.encode(), 0o644)):
        with NamedTemporaryFile(dir=directory, delete_on_close=False) as tmp:
            tmp.write(value)
            tmp.flush()
            os.fchown(tmp.fileno(), -1, gid)
            os.fchmod(tmp.fileno(), mode)
            os.fsync(tmp.fileno())
            os.replace(tmp.name, directory / name)


def restrictions():
    return f"""
# Marvin Server metadata
Match User {ACCOUNT}
    AuthenticationMethods publickey
    PubkeyAuthentication yes
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    AuthorizedKeysFile {KEYS}
    AuthorizedKeysCommand none
    TrustedUserCAKeys none
    AllowTcpForwarding local
    PermitOpen {HOST} {LINK_HOST}
    PermitListen none
    AllowStreamLocalForwarding no
    MaxSessions 0
    ForceCommand /usr/sbin/nologin
    AllowAgentForwarding no
    X11Forwarding no
    PermitTTY no
    PermitTunnel no
    PermitUserRC no
"""


def configure_ssh():
    import subprocess
    from tempfile import NamedTemporaryFile

    # A Match inside Debian's early conf.d Include would consume later global
    # settings. Append only at EOF, validate the candidate before replacing it.
    path = SSH / "sshd_config"
    info = path.lstat()
    if (info.st_uid or info.st_mode & 0o022 or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
        raise ValueError(tr("server.pairing", "Check sshd_config permissions"))
    data = path.read_bytes()
    block = restrictions().encode()
    original = data
    legacy = block.replace(f"PermitOpen {HOST} {LINK_HOST}".encode(), f"PermitOpen {HOST}".encode())
    if data.endswith(legacy):
        data = data[:-len(legacy)] + block
    if ACCOUNT.encode() in data and not data.endswith(block):
        raise ValueError(tr("server.pairing", "Check existing Marvin rules in sshd_config"))
    if not data.endswith(block):
        data += block
    with NamedTemporaryFile(dir=SSH, delete_on_close=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fchmod(tmp.fileno(), stat.S_IMODE(info.st_mode))
        check = ["/usr/sbin/sshd", "-f", tmp.name]
        subprocess.run([*check, "-t"], check=True)
        output = subprocess.check_output([*check, "-T", "-C", f"user={ACCOUNT},host=desktop,addr=192.168.1.1"],
                                         text=True)
        actual = output.lower().splitlines()
        for rule in restrictions().splitlines():
            if rule.startswith("    ") and rule.strip().lower() not in actual:
                raise ValueError(tr("server.pairing", "OpenSSH configuration conflict. Check ") + rule.split()[0])
        ports = [int(line.split()[1]) for line in actual if line.startswith("port ")]
        if len(ports) != 1 or "hostkey /etc/ssh/ssh_host_ed25519_key" not in actual:
            raise ValueError(tr("server.pairing", "One SSH port and a standard Ed25519 host key required"))
        if original != path.read_bytes():
            raise ValueError(tr("server.pairing", "SSH settings changed. Repeat setup."))
        if data != original:
            os.replace(tmp.name, path)
    if original != data:
        try:
            subprocess.run(["systemctl", "reload", "ssh.service"], check=True)
        except subprocess.CalledProcessError:
            with NamedTemporaryFile(dir=SSH, delete_on_close=False) as tmp:
                tmp.write(original)
                tmp.flush()
                os.fchmod(tmp.fileno(), stat.S_IMODE(info.st_mode))
                os.replace(tmp.name, path)
            raise
    return ports[0]


@entrypoint
def console(account, server):
    from marvin.core import language
    profile = language.server_profile()
    language.activate(language.resolve(profile) if (profile / language.FILE).is_file() else "ru")
    import pwd

    try:
        rows = devices()
    except FileNotFoundError:
        rows = []
    gid = pwd.getpwnam("marvin").pw_gid
    print(tr("server.pairing", "Marvin Server · Desktop devices"))
    for index, row in enumerate(rows, 1):
        print(index, row.label, row.device_id, "Server Connected" if row.link_digest else tr("server.pairing", "Catalogue"))
    action = input(tr("server.pairing", "Enter + to connect or a number to revoke. Enter cancels > ")).strip()
    if action == "+":
        from marvin.core.metadata import fingerprint

        request = Request.model_validate_json(input(tr("server.pairing", "Paste request from Marvin Desktop > ")))
        print(tr("server.pairing", "Compare with Desktop"), request.label, request.device_id, fingerprint(request.key))
        scope = tr("server.pairing", "catalogue access")
        if request.version == 2:
            scope = tr("server.pairing", "catalogue and calls on this Desktop via shared Gateway")
            if any(row.key == request.key for row in rows):
                print(tr("server.pairing", "Previous credentials for this key will be revoked."))
        if input(tr("server.pairing", "Configure restricted SSH and allow {0}? [yes] > ").format(scope)).strip().lower() not in ("да", "yes"):
            return
        host = " ".join((SSH / "ssh_host_ed25519_key.pub").read_text().split()[:2])
        # Do not provision an account on a duplicate or invalid request.
        rows, reply = add(rows, request, server, host, 22)
        account(ACCOUNT, not CLIENTS.exists())
        if not CLIENTS.exists():
            save([], gid)
        reply.port = configure_ssh()
        save(rows, gid)
        print(tr("server.pairing", "Secret response. Share only with the specified Desktop and clear the clipboard."))
        print(reply.model_dump_json())
        print(tr("server.pairing", "Verify the server fingerprint separately using this console"), fingerprint(host))
    elif action.isdecimal() and 1 <= int(action) <= len(rows):
        row = rows.pop(int(action) - 1)
        if input(tr("server.pairing", "Revoke access for {0} ({1})? [yes] > ").format(row.label, row.device_id)).strip().lower() in ("да", "yes"):
            save(rows, gid)
            print(tr("server.pairing", "Access revoked."))
