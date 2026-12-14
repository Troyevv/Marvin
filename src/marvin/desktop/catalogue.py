"""One outbound SSH connection for the catalogue and authorized Desktop calls."""

from marvin.core.language import messages, tr

import asyncio
import os
import socket
import time
from ipaddress import ip_address, ip_network
from pathlib import Path
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from marvin.core import tunnel
from marvin.core.config import Model, atomic_write, prepare_profile, protect_key, read_key
from marvin.core.metadata import (
    ACCOUNT, HOST, LINK_HOST, Device, DeviceID, Invitation, Page, Request, fingerprint, proof, public_key,
)
from marvin.core.tunnel_client import client_workspace
from marvin.core.link import profile_device
from marvin.pr_testing.isolation import is_test_profile
from .link import Link, Mismatch


class Degraded(Exception):
    """The authenticated Server currently cannot publish its catalogue."""


class Identity(Model):
    device_id: DeviceID
    private: str


class Connection(Model):
    invitation: Invitation
    address: str


class Snapshot(Model):
    device: Device
    items: list[dict]
    etag: str
    devices: list[dict] = []


def private_address(value):
    ip = ip_address(value.strip())
    if not any(ip in ip_network(net) for net in ("10.0.0.0/8", "192.168.0.0/16", "172.16.0.0/12", "fc00::/7")):
        raise ValueError(tr("desktop.catalogue", "Private network IP address required"))
    return str(ip)


def ssh_args(binary, address, port, local, link=None):
    args = [str(binary), "-F", "none", "-N", "-T", "-n", "-E", "ssh.log",
            "-p", str(port), "-i", "identity", "-L", f"127.0.0.1:{local}:{HOST}"]
    if link:
        args.extend(["-L", f"127.0.0.1:{link}:{LINK_HOST}"])
    for option in ("BatchMode=yes", "IdentitiesOnly=yes", "IdentityAgent=none", "ForwardAgent=no",
                   "UserKnownHostsFile=known_hosts", "GlobalKnownHostsFile=none", "HostKeyAlias=marvin-server",
                   "HostKeyAlgorithms=ssh-ed25519", "StrictHostKeyChecking=yes", "UpdateHostKeys=no",
                   "PreferredAuthentications=publickey", "ExitOnForwardFailure=yes",
                   "ConnectTimeout=8", "ServerAliveInterval=10", "ServerAliveCountMax=3"):
        args.extend(["-o", option])
    return [*args, "-l", ACCOUNT, address]


def ssh_binary():
    if os.name == "nt":
        import win32api

        return Path(win32api.GetSystemDirectory()) / "OpenSSH" / "ssh.exe"
    return Path("/usr/bin/ssh")


@messages
def TITLES():
    return {
        "get_info": tr("desktop.catalogue", "Server details"), "system_summary": tr("desktop.catalogue", "System summary"),
        "list_processes": tr("desktop.catalogue", "Processes"), "list_services": tr("desktop.catalogue", "Services"), "run_diagnostic": tr("desktop.catalogue", "Diagnostics"),
        "read_logs": tr("desktop.catalogue", "Service logs"), "network_summary": tr("desktop.catalogue", "Network status"), "list_ports": tr("desktop.catalogue", "Network ports"),
        "list_containers": tr("desktop.catalogue", "Docker containers"), "n8n_status": tr("desktop.catalogue", "n8n status"),
        "read_config": tr("desktop.catalogue", "Configuration settings"), "find_workflows": tr("desktop.catalogue", "Find n8n workflows"),
        "get_workflow_schema": tr("desktop.catalogue", "Workflow settings"), "run_workflow": tr("desktop.catalogue", "Run read-only workflow"),
        "prepare_workflow": tr("desktop.catalogue", "Prepare change"), "get_operation": tr("desktop.catalogue", "Operation status"),
        "list_operations": tr("desktop.catalogue", "List operations"), "cancel_operation": tr("desktop.catalogue", "Cancel operation"),
    }


@messages
def DESCRIPTIONS():
    return {
        "get_info": tr("desktop.catalogue", "Server version, capabilities and connection status"),
        "system_summary": tr("desktop.catalogue", "CPU usage, memory, disk space, uptime and temperature"),
        "list_processes": tr("desktop.catalogue", "Visible processes and their resource usage"),
        "list_services": tr("desktop.catalogue", "Status of Marvin and tunnel services"),
        "run_diagnostic": tr("desktop.catalogue", "Check uptime or system journal size"),
        "read_logs": tr("desktop.catalogue", "Recent service events from the past 24 hours"),
        "network_summary": tr("desktop.catalogue", "Network interfaces, IP addresses and default routes"),
        "list_ports": tr("desktop.catalogue", "Listening TCP ports and unconnected UDP sockets"),
        "list_containers": tr("desktop.catalogue", "Status and uptime of permitted containers"),
        "n8n_status": tr("desktop.catalogue", "Check whether the local n8n service is ready"),
        "read_config": tr("desktop.catalogue", "Selected configuration values and file checksum"),
        "find_workflows": tr("desktop.catalogue", "Search available n8n workflows"),
        "get_workflow_schema": tr("desktop.catalogue", "View workflow inputs and requirements"),
        "run_workflow": tr("desktop.catalogue", "Run a read-only n8n workflow"),
        "prepare_workflow": tr("desktop.catalogue", "Prepare a workflow change for approval"),
        "get_operation": tr("desktop.catalogue", "Check the status of a specific operation"),
        "list_operations": tr("desktop.catalogue", "Review server operations and their status"),
        "cancel_operation": tr("desktop.catalogue", "Request cancellation of an operation"),
    }


def display_item(row):
    # Cached snapshots and remote workflow metadata belong to the source.
    key = row["name"].removeprefix("marvin_server_")
    if not row["name"].startswith("marvin_server_") or key not in TITLES:
        return row
    return dict(row, title=TITLES[key], description=DESCRIPTIONS[key],
                source_description=row["description"])


def summary(tool):
    name = tool.name.removeprefix("marvin_server_")
    title = TITLES.get(name, tool.title)
    if name.startswith("wf_") and title == tool.name:
        title = tool.description.partition(". ")[0][:128] or name
    return dict(name=tool.name, title=title, description=tool.description[:1200],
                permissions=tool.permissions, effect=tool.effect,
                inputs=list(tool.input_schema.get("properties", {}))[:32])


async def fetch(http, invitation, key, previous):
    client = invitation.client.device_id

    async def get(target, etag=""):
        stamp = str(int(time.time()))
        message = proof(invitation.device_id, client, invitation.token, target, stamp)
        headers = {"Host": HOST, "Authorization": "Bearer " + invitation.token, "X-Marvin-Desktop": client,
                   "X-Marvin-Time": stamp, "X-Marvin-Proof": key.sign(message).hex(), "Accept-Encoding": "identity"}
        if etag:
            headers["If-None-Match"] = etag
        async with http.stream("GET", target, headers=headers) as response:
            if response.status_code == 403:
                raise Mismatch("access")
            if response.status_code == 503:
                raise Degraded
            if response.status_code in (304, 409):
                return response.status_code, None, ""
            response.raise_for_status()
            raw = bytearray()
            async for chunk in response.aiter_raw():
                raw.extend(chunk)
                if len(raw) > 4 * 1024 * 1024:
                    raise ValueError
            model = Device if target == "/v1/device" else Page
            data = model.model_validate_json(raw)
            if data.device_id != invitation.device_id:
                raise Mismatch("device")
            return 200, data, response.headers.get("etag", "")

    _, device, _ = await get("/v1/device")
    if device.state != "connected":
        raise Degraded
    for attempt in range(2):
        cursor = revision = None
        items = []
        first_tag = ""
        for _ in range(32):
            target = "/v1/tools?limit=20" + ("&cursor=" + cursor if cursor else "")
            cached = previous.etag if previous and not cursor and not attempt else ""
            status, page, tag = await get(target, cached)
            if status == 304 and cached:
                return previous.model_copy(update={"device": device})
            if status == 409:
                break
            if status != 200:
                raise ValueError
            if revision and page.catalogue_revision != revision:
                break
            if not cursor:
                first_tag = tag
            revision = page.catalogue_revision
            items.extend(summary(tool) for tool in page.items)
            cursor = page.next_cursor
            if not cursor:
                return Snapshot(device=device, items=items, etag=first_tag)
        else:
            raise ValueError
    raise ConnectionError


class Catalogue:
    def __init__(self, profile):
        self.isolated = is_test_profile(profile)
        self.path = profile / ("server-lab" if self.isolated else "server-catalogue")
        self.instance = str(uuid4())
        self.observed = 0
        self.action = self.problem = self.rename = ""
        self.connected_mode = False
        self.device_id = self.gateway = self.switch = None
        self.connection = self.snapshot = self.task = None
        self.pending = self.candidate = None
        self.refresh = asyncio.Event()
        self.state, self.reason = "unpaired", ""
        self.generation = 0
        self.retry_delay = 0

    def bind(self, core, gateway, switch):
        self.gateway, self.switch = gateway, switch
        self.connected_mode = (self.path / "connected").exists()
        # A PR Testing copy must never use the original profile's ID or SSH credentials.
        self.device_id = profile_device(core, isolated=self.isolated)

    def view(self, query="", page=0, target=""):
        invite = self.connection.invitation if self.connection else None
        device = self.snapshot.device if self.snapshot else None
        items = self.snapshot.items if self.snapshot else []
        rows = self.snapshot.devices if self.snapshot else []
        selected = next((row for row in rows if row["device_id"] == target), None)
        if target:
            items = selected.get("catalogue", []) if selected else []
        label = invite.client.label if invite else ""
        if invite and self.snapshot:
            label = next((row["label"] for row in self.snapshot.devices if row["device_id"] == invite.client.device_id), label)
        term = query.strip().casefold()
        matches = [row for row in map(display_item, items) if not term or any(
            term in row[k].casefold() for k in ("name", "title", "description"))]
        size = 8
        page = min(page, max(0, (len(matches) - 1) // size))
        return dict(state=self.state, reason=self.reason, generation=self.generation,
                    connected_mode=self.connected_mode, action=self.action, problem=self.problem,
                    link=bool(getattr(invite, "link_token", None)), isolated=self.isolated,
                    devices=[{k: v for k, v in row.items() if k != "catalogue"} for row in rows],
                    source=selected["label"] if selected else "", unavailable=bool(target and not items),
                    retry=self.retry_delay, refreshing=self.refresh.is_set(),
                    server_id=invite.device_id if invite else "", label=device.label if device else "Marvin Server",
                    client=label, client_id=invite.client.device_id if invite else "",
                    observed_at=device.observed_at if device else "", total=len(items), count=len(matches),
                    items=matches[page * size:(page + 1) * size], page=page, more=(page + 1) * size < len(matches))

    async def command(self, cmd):
        # Management serializes panel requests. No network waits on that path.
        try:
            if cmd.op in ("server_mode", "server_rename", "server_revoke"):
                if self.action or not self.switch:
                    raise ValueError
                if cmd.op == "server_mode" and cmd.mode == "standalone":
                    if self.connected_mode:
                        await self.switch(False)
                        self.problem = ""
                        self.refresh.set()
                        self.generation += 1
                    return self.view()
                if not self.connection or not self.connection.invitation.link_token or self.state != "connected":
                    raise ValueError
                if cmd.op in ("server_revoke", "server_mode") and self.connected_mode:
                    raise ValueError
                self.action = {"server_mode": "check", "server_rename": "rename", "server_revoke": "revoke"}[cmd.op]
                self.rename = getattr(cmd, "label", "")
                self.problem = ""
                self.generation += 1
                self.refresh.set()
                return self.view()
            if (self.connected_mode or self.action) and cmd.op not in ("server_catalogue", "server_refresh"):
                raise ValueError
            if cmd.op == "server_pair_begin":
                return await asyncio.to_thread(self.begin, cmd.label)
            if cmd.op == "server_pair_inspect":
                return self.inspect(cmd.address, "".join(cmd.answer.splitlines()))
            if cmd.op == "server_pair_confirm":
                await self.confirm(cmd.fingerprint)
            elif cmd.op == "server_forget":
                await self.forget()
            elif cmd.op in ("server_catalogue", "server_refresh"):
                if cmd.op == "server_refresh" and self.task and not self.task.done() and self.state not in ("connecting", "reconnecting"):
                    self.refresh.set()
                return self.view(cmd.query, cmd.page, cmd.device)
            else:
                raise ValueError
            return self.view()
        except (OSError, tunnel.NativeError):
            raise ValueError(tr("desktop.catalogue", "Could not save connection details in Windows profile.")) from None
        except ValueError:
            raise ValueError({
                "server_pair_begin": tr("desktop.catalogue", "Start with a letter or digit. Spaces, dots, hyphens and underscores are allowed."),
                "server_pair_inspect": tr("desktop.catalogue", "Check the private IP and full server response for this PC."),
                "server_pair_confirm": tr("desktop.catalogue", "Verify the fingerprint in the trusted console or pair again."),
            }.get(cmd.op, tr("desktop.catalogue", "Could not read connection details."))) from None

    def seal(self, name, model):
        atomic_write(self.path / name, protect_key(model.model_dump_json()))

    def load(self, name, model):
        return model.model_validate_json(read_key(self.path, "metadata", None, (self.path / name).read_bytes()))

    def identity(self):
        prepare_profile(self.path)
        if not (self.path / "desktop").exists():
            key = Ed25519PrivateKey.generate()
            private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                        serialization.NoEncryption())
            self.seal("desktop", Identity(device_id=self.device_id or str(uuid4()), private=private.decode()))
        identity = self.load("desktop", Identity)
        self.key = serialization.load_ssh_private_key(identity.private.encode(), password=None)
        return identity.device_id

    def begin(self, name):
        self.pending = self.candidate = None
        existing = self.identity()
        self.pending = Request(version=2 if self.gateway else 1, device_id=self.device_id or existing,
                               label=name.strip(), key=public_key(self.key.public_key()))
        return {"request": self.pending.model_dump_json(), "id": self.pending.device_id,
                "fingerprint": fingerprint(self.pending.key)}

    def inspect(self, address, answer):
        self.candidate = None
        invitation = Invitation.model_validate_json(answer)
        if self.pending is None or invitation.client != self.pending or invitation.device_id == self.pending.device_id:
            raise ValueError(tr("desktop.catalogue", "Response does not match this PC"))
        self.candidate = Connection(invitation=invitation, address=private_address(address))
        return {"fingerprint": fingerprint(invitation.host_key), "id": invitation.device_id}

    async def confirm(self, verified):
        if not self.candidate or verified.strip() != fingerprint(self.candidate.invitation.host_key):
            raise ValueError(tr("desktop.catalogue", "Fingerprint mismatch. Check the trusted server console."))
        await self.stop()
        self.seal("connection", self.candidate)
        self.problem = ""
        (self.path / "blocked").unlink(missing_ok=True)
        (self.path / "snapshot").unlink(missing_ok=True)
        self.pending = self.candidate = self.snapshot = None
        self.start()

    async def forget(self):
        await self.stop()
        self.clear_pair()

    def clear_pair(self):
        for name in ("connection", "snapshot", "blocked"):
            (self.path / name).unlink(missing_ok=True)
        self.connection = self.snapshot = self.pending = self.candidate = None
        self.problem = ""
        self.update("unpaired")

    def update(self, state, reason=""):
        self.state, self.reason = state, reason
        self.retry_delay = 0
        self.generation += 1

    def start(self):
        if not (self.path / "connection").exists():
            return
        try:
            self.connection = self.load("connection", Connection)
            invitation = self.connection.invitation
            legacy = self.identity()
            expected = self.device_id if invitation.link_token else legacy
            if (expected != invitation.client.device_id or public_key(self.key.public_key()) != invitation.client.key
                    or self.connection.address != private_address(self.connection.address)):
                raise ValueError
            if (self.path / "snapshot").exists():
                try:
                    snapshot = self.load("snapshot", Snapshot)
                    if snapshot.device.device_id == invitation.device_id:
                        self.snapshot = snapshot
                except (ValueError, OSError):
                    pass
            if (self.path / "blocked").exists():
                self.update("offline", (self.path / "blocked").read_text())
                return
            self.update("connecting")
            self.task = asyncio.create_task(self.run())
        except (ValueError, OSError, tunnel.NativeError):
            self.update("offline", "profile")

    async def stop(self):
        self.refresh.clear()
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    async def run(self):
        delay = 1
        while True:
            self.refresh.clear()
            if self.state != "connecting":
                self.update("reconnecting")
            try:
                await self.session()
                if self.state == "unpaired":
                    return
            except Mismatch as error:
                self.refresh.clear()
                self.action = ""
                self.update("offline", str(error))
                try:
                    atomic_write(self.path / "blocked", str(error).encode())
                except OSError:
                    (self.path / "connection").unlink(missing_ok=True)
                return
            except Degraded:
                self.update("degraded", "server")
            except (OSError, ValueError, httpx.HTTPError, tunnel.NativeError):
                if self.state == "connected":
                    delay = 1
                self.update("offline", "network" if ssh_binary().is_file() else "openssh")
            if self.action:
                self.action, self.problem = "", "network"
            self.retry_delay = delay
            try:
                await asyncio.wait_for(self.refresh.wait(), timeout=delay)
            except TimeoutError:
                pass
            delay = min(delay * 2, 60)

    async def session(self):
        invite = self.connection.invitation
        with client_workspace(dir=self.path) as workspace:
            root = Path(workspace)
            atomic_write(root / "identity", self.key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()))
            atomic_write(root / "known_hosts", f"marvin-server {invite.host_key}\n".encode())
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                local = sock.getsockname()[1]
                link = None
                if invite.link_token:
                    with socket.socket() as other:
                        other.bind(("127.0.0.1", 0))
                        link = other.getsockname()[1]
            args = ssh_args(ssh_binary(), self.connection.address, invite.port, local, link)
            child = tunnel.spawn(args, tunnel.client_environment(), root)
            try:
                async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{local}", timeout=5,
                                             trust_env=False) as http:
                    deadline = time.monotonic() + 12
                    while child.poll() is None:
                        try:
                            async with asyncio.timeout(25):
                                snapshot = await fetch(http, invite, self.key, self.snapshot)
                        except httpx.ConnectError:
                            if time.monotonic() >= deadline:
                                raise
                            await asyncio.sleep(.2)
                            continue
                        if child.poll() is not None:
                            break
                        (root / "identity").unlink(missing_ok=True)
                        self.save_snapshot(snapshot)
                        if link and (self.action or self.connected_mode):
                            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{link}", trust_env=False) as peer:
                                await self.link_session(Link(peer, invite, self.key, self.instance, self.gateway), child, http)
                            if self.state == "unpaired":
                                return
                            if self.connected_mode:
                                continue
                        self.update("connected")
                        while child.poll() is None:
                            try:
                                await asyncio.wait_for(self.refresh.wait(), timeout=1)
                                self.refresh.clear()
                                break
                            except TimeoutError:
                                pass
            finally:
                await asyncio.to_thread(tunnel.terminate, child)
                if (root / "ssh.log").exists():
                    errors = (root / "ssh.log").read_bytes()
                    if any(marker in errors for marker in (b"Host key verification failed",
                                                           b"HOST IDENTIFICATION HAS CHANGED",
                                                           b"no matching host key type")):
                        raise Mismatch("host")
                    if b"Permission denied (publickey" in errors:
                        raise Mismatch("access")
            raise ConnectionError

    def save_snapshot(self, snapshot):
        if self.snapshot:
            snapshot.devices = self.snapshot.devices
        self.seal("snapshot", snapshot)
        self.snapshot = snapshot

    async def refresh_snapshot(self, http):
        # A failed catalogue read leaves the last snapshot usable. Authentication
        # failures (Mismatch) still stop the session and block automatic retries.
        try:
            async with asyncio.timeout(25):
                snapshot = await fetch(http, self.connection.invitation, self.key, self.snapshot)
            self.save_snapshot(snapshot)
            self.problem = ""
        except (Degraded, OSError, ValueError, httpx.HTTPError, tunnel.NativeError):
            self.problem = "catalogue"
        self.generation += 1

    async def link_session(self, link, child, http):
        self.refresh.clear()
        hello = await link.exchange("open")
        self.roster(hello)
        if self.action == "revoke":
            await link.exchange("revoke")
            self.action = ""
            self.clear_pair()
            return
        reading = None
        try:
            if self.action == "check" or self.connected_mode:
                if not await link.check():
                    self.problem = "probe"
                    if self.connected_mode:
                        raise Degraded
                elif not hello.get("addressed"):
                    self.problem = "upgrade"
                    if self.connected_mode:
                        raise Degraded
                else:
                    self.problem = ""
                    if not self.connected_mode:
                        await self.switch(True)
                self.action = ""
            if self.connected_mode and link.requests:
                link.requests.server_mode(True, link.binding)
            self.update("connected")
            while child.poll() is None:
                if self.action == "rename":
                    self.roster(await link.exchange("rename", label=self.rename))
                    self.action = ""
                    self.generation += 1
                if not self.connected_mode:
                    break
                if self.refresh.is_set() and not self.action:
                    self.refresh.clear()
                    if reading is None:
                        # One UI request, scoped to this session. Keep the receiver
                        # available even while metadata pages are still arriving.
                        reading = asyncio.create_task(self.refresh_snapshot(http))
                reply = await link.announce("poll")
                if reading and reading.done():
                    reading.result()
                    reading = None
                if call := reply.get("call"):
                    await link.respond(call, lambda: self.connected_mode and self.state == "connected")
                else:
                    self.roster(reply)
        finally:
            if self.connected_mode and link.requests:
                link.requests.server_mode(True)
            if reading:
                reading.cancel()
                await asyncio.gather(reading, return_exceptions=True)
            if child.poll() is None:
                try:
                    async with asyncio.timeout(1):
                        await link.exchange("close")
                except (TimeoutError, httpx.HTTPError, ValueError, Mismatch):
                    pass

    def roster(self, reply):
        devices = reply["devices"]
        def summary(rows):
            return [{k: v for k, v in row.items() if k != "last_seen"} for row in rows]

        if summary(self.snapshot.devices) != summary(devices) or time.monotonic() - self.observed >= 60:
            self.observed = time.monotonic()
            self.snapshot.devices = devices
            self.generation += 1
            self.seal("snapshot", self.snapshot)
