"""Debian dev check only. Run unprivileged from the checkout with Server installed."""

import asyncio
from contextlib import ExitStack
import getpass
import os
from pathlib import Path
import socket
import subprocess
import tempfile
from unittest.mock import patch

from marvin.core.metadata import ACCOUNT, Request, fingerprint
from marvin.desktop import catalogue as desktop
from marvin.server.transport import local_server
from marvin.server.runtime import open_core
from marvin.server.metadata import listener
from marvin.server.pairing import CLIENTS, KEYS, add, devices, restrictions, save


def host_key(root, name):
    key = root / name
    subprocess.run(["ssh-keygen", "-q", "-N", "", "-t", "ed25519", "-f", key], check=True)
    return " ".join(key.with_suffix(".pub").read_text().split()[:2])


def launch(root, port, host="host"):
    config = root / "sshd_config"
    account = getpass.getuser()
    rules = restrictions().replace(ACCOUNT, account).replace(str(KEYS), str(root / KEYS.name))
    config.write_text(f"""Port {port}
ListenAddress 127.0.0.1
HostKey {root / host}
PidFile {root}/pid
UsePAM no
# Isolated fixture only. Its temporary parent is outside the account home.
StrictModes no
AllowUsers {account}
{rules}""")
    return subprocess.Popen(["/usr/sbin/sshd", "-D", "-e", "-f", str(config)], stdin=subprocess.DEVNULL)


def denied(root, port, key):
    private = root / "probe"
    private.write_bytes(key.private_bytes(desktop.serialization.Encoding.PEM,
                                          desktop.serialization.PrivateFormat.OpenSSH,
                                          desktop.serialization.NoEncryption()))
    private.chmod(0o600)
    args = ["ssh", "-F", "none", "-i", private, "-oBatchMode=yes", "-oIdentitiesOnly=yes",
            "-oStrictHostKeyChecking=yes", "-oHostKeyAlias=marvin-server", "-oGlobalKnownHostsFile=none",
            f"-oUserKnownHostsFile={root}/known_hosts", "-p", str(port)]
    for extra in [["-tt", "127.0.0.1"], ["127.0.0.1", "true"], ["-s", "127.0.0.1", "sftp"],
                  ["-N", "-oExitOnForwardFailure=yes", "-R", "0:127.0.0.1:8767", "127.0.0.1"],
                  *[["-W", f"127.0.0.1:{other}", "127.0.0.1"] for other in (22, 5678, 8766, 18767)]]:
        result = subprocess.run([*args, *extra], input=b"", capture_output=True, timeout=5)
        assert result.returncode, extra
        assert any(msg in result.stderr for msg in (
            b"administratively prohibited", b"open failed", b"remote port forwarding failed")), result.stderr
    private.unlink()


async def wait(client, state):
    async with asyncio.timeout(12):
        while client.state != state:
            if client.task.done():
                await client.task
                raise AssertionError((client.state, client.reason))
            await asyncio.sleep(.1)


async def main():
    if not os.getuid():
        raise RuntimeError("Run as a disposable non-root user")
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        root = Path(tmp)
        stack.enter_context(patch.object(desktop, "ACCOUNT", getpass.getuser()))
        stack.enter_context(patch.object(desktop, "protect_key", str.encode))
        stack.enter_context(patch.object(desktop, "read_key", lambda *args: args[-1].decode()))
        stack.enter_context(patch.object(desktop, "private_address", lambda addr: addr))
        children = []
        spawn = desktop.tunnel.spawn

        def track(*args):
            children.append(spawn(*args))
            return children[-1]

        stack.enter_context(patch.object(desktop.tunnel, "spawn", track))
        host = host_key(root, "host")
        host_key(root, "other")
        (root / "known_hosts").write_text(f"marvin-server {host}\n")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        core = stack.enter_context(open_core(root / "state"))
        async with (
            local_server(core, 0) as (app, _),
            listener(app.config.app, clients=lambda: devices(root / CLIENTS.name, os.getuid())),
        ):
            core.set_policy("server_read", "session")
            client = desktop.Catalogue(root / "windows")
            req = Request.model_validate_json(client.begin("ПК")["request"])
            rows, reply = add([], req, core.device_id, host, port)
            save(rows, os.getgid(), root)
            client.inspect("127.0.0.1", reply.model_dump_json())
            child = launch(root, port)
            try:
                await client.confirm(fingerprint(host))
                await wait(client, "connected")
                assert client.snapshot.items[0]["name"] == "marvin_server_get_info"
                await asyncio.to_thread(denied, root, port, client.key)
                print("Catalogue, shell, PTY, SFTP and forwarding checks passed")
                children[-1].terminate()
                await wait(client, "offline")
                assert client.snapshot.items
                await wait(client, "connected")
                assert len(children) > 1
                print("Dropped live SSH connection recovered without restarting Desktop")
                child.terminate()
                child.wait()
                await client.stop()
                client = desktop.Catalogue(root / "windows")
                client.start()
                await wait(client, "offline")
                assert client.snapshot.items
                child = launch(root, port)
                await wait(client, "connected")
                print("Offline snapshot, restart and automatic reconnect passed")
                child.terminate()
                child.wait()
                await client.stop()
                child = launch(root, port, "other")
                client.start()
                await wait(client, "offline")
                assert client.reason == "host", client.reason
                await client.stop()
                client = desktop.Catalogue(root / "windows")
                client.start()
                assert client.reason == "host" and not client.task
                print("Changed host key blocked across restart")
            finally:
                await client.stop()
                child.terminate()
                child.wait()


if __name__ == "__main__":
    asyncio.run(main())
