"""One outbound SSH or private TLS connection for the catalogue and authorized Desktop calls."""

import asyncio
import hashlib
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
from marvin.core.server_watch import EditionFacts, ServerWatch
from marvin.core.config import Model, atomic_write, prepare_profile, protect_key, read_key
from marvin.core.metadata import (
    ACCOUNT, HOST, LINK_HOST, Device, DeviceID, Invitation, Page, Request, fingerprint, proof, public_key,
)
from marvin.core.tunnel_client import client_workspace
from marvin.core.link import profile_device
from marvin.pr_testing.isolation import is_test_profile
from .link import Link, Mismatch
from . import enroll
from .transfers import Transfers


class Degraded(Exception):
    """The authenticated Server currently cannot publish its catalogue."""


class Identity(Model):
    device_id: DeviceID
    private: str


class Connection(Model):
    invitation: Invitation | enroll.PrivateInvitation
    address: str


class Snapshot(Model):
    device: Device
    items: list[dict]
    etag: str
    funnel: str = ""
    devices: list[dict] = []
    profiles: dict[str, str] = {}
    server_watch: ServerWatch | None = None


def private_address(value):
    ip = ip_address(value.strip())
    if not any(ip in ip_network(net) for net in ("10.0.0.0/8", "192.168.0.0/16", "172.16.0.0/12", "fc00::/7")):
        raise ValueError("Требуется IP-адрес в частной сети")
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


def ssh_environment():
    env = tunnel.client_environment()
    if os.name == "nt":
        # Windows OpenSSH needs its system data directory even with -F none.
        data = os.environ.get("ProgramData")
        if not data:
            from win32com.shell import shell, shellcon

            data = shell.SHGetFolderPath(0, shellcon.CSIDL_COMMON_APPDATA, None, 0)
        env["ProgramData"] = data
    return env


def write_identity(path, data):
    if os.name != "nt":
        atomic_write(path, data)
        return

    import ntsecuritycon
    import win32api
    import win32con
    import win32file
    import win32security as sec

    token = sec.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        user = sec.GetTokenInformation(token, sec.TokenUser)[0]
    finally:
        token.Close()

    # Create exclusively in the per-session workspace. No inherited ACEs,
    # intermediate plaintext file or interval between writing and securing it.
    sid = sec.ConvertSidToStringSid(user)
    attributes = sec.SECURITY_ATTRIBUTES()
    attributes.bInheritHandle = False
    attributes.SECURITY_DESCRIPTOR = sec.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"O:{sid}D:P(A;;FA;;;{sid})", sec.SDDL_REVISION_1)
    handle = win32file.CreateFile(str(path), win32con.GENERIC_WRITE, 0, attributes,
                                  win32con.CREATE_NEW, win32con.FILE_ATTRIBUTE_TEMPORARY, None)
    try:
        # Fail closed on filesystems which don't enforce the requested security.
        sd = sec.GetSecurityInfo(handle, sec.SE_FILE_OBJECT,
                                 sec.OWNER_SECURITY_INFORMATION | sec.DACL_SECURITY_INFORMATION)
        acl = sd.GetSecurityDescriptorDacl()
        if (sd.GetSecurityDescriptorOwner() != user
                or not sd.GetSecurityDescriptorControl()[0] & sec.SE_DACL_PROTECTED
                or acl is None or acl.GetAceCount() != 1
                or acl.GetAce(0) != ((sec.ACCESS_ALLOWED_ACE_TYPE, 0), ntsecuritycon.FILE_ALL_ACCESS, user)):
            raise PermissionError("Не удалось ограничить доступ к ключу OpenSSH")
        if win32file.WriteFile(handle, data) != (0, len(data)):
            raise OSError("Не удалось записать ключ OpenSSH")
    finally:
        handle.Close()


TITLES = {
    "get_info": "Сведения о сервере", "system_summary": "Сводка системы",
    "list_processes": "Процессы", "list_services": "Службы", "run_diagnostic": "Диагностика",
    "read_logs": "Журналы служб", "network_summary": "Состояние сети", "list_ports": "Сетевые порты",
    "list_containers": "Контейнеры Docker", "n8n_status": "Состояние n8n",
    "read_config": "Параметры конфигурации", "find_workflows": "Поиск сценариев n8n",
    "get_workflow_schema": "Параметры сценария", "run_workflow": "Запуск сценария чтения",
    "prepare_workflow": "Подготовка изменения", "get_operation": "Состояние операции",
    "list_operations": "Список операций", "cancel_operation": "Отмена операции",
}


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
        host = http.base_url.netloc.decode() if isinstance(invitation, enroll.PrivateInvitation) else HOST
        headers = {"Host": host, "Authorization": "Bearer " + invitation.token, "X-Marvin-Desktop": client,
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
        self.transfers = Transfers()
        self.watch_changed = lambda: None
        self.path = profile / ("server-lab" if self.isolated else "server-catalogue")
        self.instance = str(uuid4())
        self.observed = 0
        self.metrics = {}
        self.action = self.problem = self.rename = ""
        self.connected_mode = False
        self.device_id = self.gateway = self.switch = None
        self.connection = self.snapshot = self.task = None
        self.pending = self.candidate = None
        self.refresh = asyncio.Event()
        self.state, self.reason = "unpaired", ""
        self.generation = 0
        self.retry_delay = 0
        self.joining = self.offer = None
        self.join_error = ""
        self.last_phone_panel = None
        self.portal = False

    def bind(self, core, gateway, switch):
        from .phone_review import Phone
        self.phone = None if self.isolated else Phone(core)
        self.gateway, self.switch = gateway, switch
        self.connected_mode = (self.path / "connected").exists()
        # A PR Testing copy must never use the original profile's ID or SSH credentials.
        self.device_id = profile_device(core, isolated=self.isolated)

    def dot_watch(self):
        if self.isolated or not self.connected_mode or self.state != "connected":
            return None
        snapshot, connection = self.snapshot, self.connection
        if snapshot and connection and connection.invitation.device_id == snapshot.device.device_id:
            return snapshot.server_watch

    def server_edition(self):
        snapshot = self.snapshot
        connection = self.connection
        if not (self.connected_mode and connection and not self.isolated and snapshot
                and connection.invitation.device_id == snapshot.device.device_id):
            return None
        watch = snapshot.server_watch
        if not watch or watch.paused or not watch.facts:
            return None
        stale = self.state != "connected" or not -30 <= time.time() - watch.facts.observed <= 120
        revision = hashlib.sha256((connection.invitation.device_id + watch.generation).encode()).hexdigest()
        latest = watch.findings[0] if watch.findings else None
        return EditionFacts(revision=revision, facts=watch.facts, stale=stale, incidents=watch.history,
                            last_report_title=latest.title if latest else None)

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
        matches = [row for row in items if not term or any(
            term in row[k].casefold() for k in ("name", "title", "description"))]
        size = 8
        page = min(page, max(0, (len(matches) - 1) // size))
        return dict(state=self.state, reason=self.reason, generation=self.generation,
                    server_watch=(self.snapshot.server_watch.model_dump(mode="json", exclude={"findings"}) if self.connected_mode
                                  and self.snapshot and self.snapshot.server_watch else None),
                    connected_mode=self.connected_mode, action=self.action, problem=self.problem,
                    portal=self.portal and self.connected_mode and self.state == "connected",
                    link=bool(getattr(invite, "link_token", None)), isolated=self.isolated,
                    joining=bool(self.joining), join_error=self.join_error,
                    offer_pin=self.offer.pin if self.offer else "", offer_host=self.offer.host if self.offer else "",
                    metrics=self.metrics if self.connected_mode and self.state == "connected" else {},
                    phone_access=self.phone.panel() if getattr(self,"phone",None) else {},
                    profiles=getattr(self.snapshot, "profiles", {}),
                    devices=[{k: v for k, v in row.items() if k != "catalogue"} for row in rows],
                    source=selected["label"] if selected else "", unavailable=bool(target and not items),
                    retry=self.retry_delay, refreshing=self.refresh.is_set(),
                    server_id=invite.device_id if invite else "", label=device.label if device else "Marvin Server",
                    client=label, client_id=invite.client.device_id if invite else "",
                    observed_at=device.observed_at if device else "", total=len(items), count=len(matches),
                    items=matches[page * size:(page + 1) * size], page=page, more=(page + 1) * size < len(matches))

    async def command(self, cmd):
        if cmd.op == "server_transfer":
            return self.transfers.command(cmd)
        # Management serializes panel requests. No network waits on that path.
        try:
            if self.joining and cmd.op not in ("server_catalogue", "server_refresh"):
                raise ValueError
            if cmd.op == "server_portal":
                if self.action or not self.portal or not self.connected_mode or self.state != "connected":
                    raise ValueError
                self.action, self.problem = "portal", ""
                self.generation += 1
                return self.view()
            if cmd.op == "server_phone" and self.phone:
                await asyncio.to_thread(self.phone.trust,cmd.pin,cmd.enable)
                return self.view()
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
            if cmd.op == "server_pair_quick":
                if self.connection or not self.gateway or (self.path / "connection").exists():
                    raise ValueError
                self.join_error = ""
                self.joining = asyncio.create_task(self.quick(cmd))
                self.generation += 1
                return self.view()
            if cmd.op == "server_pair_begin":
                self.offer = None
                self.join_error = ""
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
            raise ValueError("Не удалось сохранить данные подключения в профиле Windows.") from None
        except ValueError:
            raise ValueError({
                "server_pair_quick": "Сначала отключите прежнюю привязку компьютера.",
                "server_pair_begin": "Начните название с буквы или цифры. Допустимы пробел, точка, дефис и подчёркивание.",
                "server_pair_inspect": "Проверьте частный IP и полный ответ сервера для этого компьютера.",
                "server_pair_confirm": "Проверьте отпечаток по доверенной консоли или начните сопряжение заново.",
            }.get(cmd.op, "Не удалось прочитать данные подключения.")) from None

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
            raise ValueError("Ответ не соответствует этому компьютеру")
        self.candidate = Connection(invitation=invitation, address=private_address(address))
        return {"fingerprint": fingerprint(invitation.host_key), "id": invitation.device_id}

    async def quick(self, cmd):
        try:
            if not cmd.invite:
                self.offer = None
                self.offer = await enroll.discover()
                return
            if cmd.pin:
                if not self.offer or cmd.pin != self.offer.pin:
                    raise ValueError
                offer, code = self.offer, cmd.invite
            else:
                offer, code = enroll.parse_link(cmd.invite)
            await asyncio.to_thread(self.begin, cmd.label)
            async with asyncio.timeout(7):
                pem = await enroll.certificate(offer)
            if not pem:
                raise ValueError("certificate")
            invitation, body = enroll.claim(offer, code, self.pending, self.key, pem)
            connection = Connection(invitation=invitation, address=offer.address())
            # Persist only durable credentials before the one-shot claim. If the
            # acknowledgement is lost, probe the signed channel, never replay the code.
            for name in ("blocked", "snapshot"):
                (self.path / name).unlink(missing_ok=True)
            self.seal("connection", connection)
            try:
                async with asyncio.timeout(8):
                    await enroll.register(offer, invitation, body)
            except ValueError:
                (self.path / "connection").unlink(missing_ok=True)
                raise
            except (OSError, httpx.HTTPError):
                pass
            self.offer = self.pending = self.candidate = self.snapshot = None
            self.problem = ""
            self.start()
            if self.state == "connecting" and self.switch:
                self.action = "check"
        except (OSError, ValueError, httpx.HTTPError, tunnel.NativeError) as err:
            if not cmd.invite:
                self.join_error = "Сервер не найден. Создайте приглашение в той же сети или вставьте ссылку."
            elif str(err) == "invalid_code":
                self.join_error = "Код не принят. Проверьте срок приглашения и список устройств на сервере."
            elif str(err) == "certificate":
                self.offer = None
                self.join_error = "Сервер не прошёл проверку. Получите новую ссылку на странице владельца."
            elif isinstance(err, ValueError):
                self.join_error = "Проверьте название компьютера и приглашение. Вставьте ссылку целиком."
            else:
                self.join_error = "Связь прервалась. Проверьте список устройств на сервере перед повторной попыткой."
        finally:
            self.joining = None
            self.generation += 1

    async def confirm(self, verified):
        if not self.candidate or verified.strip() != fingerprint(self.candidate.invitation.host_key):
            raise ValueError("Отпечаток не совпадает. Сверьте его по доверенной консоли сервера.")
        await self.stop()
        self.seal("connection", self.candidate)
        self.problem = ""
        (self.path / "blocked").unlink(missing_ok=True)
        (self.path / "snapshot").unlink(missing_ok=True)
        self.pending = self.candidate = self.snapshot = None
        self.start()
        # A newly confirmed v2 pair opts into the normal addressed read check.
        # Ordinary startup must respect a manually selected direct route.
        if self.state == "connecting" and self.connection.invitation.link_token and self.switch:
            self.action = "check"

    async def forget(self):
        await self.stop()
        self.clear_pair()

    def clear_pair(self):
        for name in ("connection", "snapshot", "blocked"):
            (self.path / name).unlink(missing_ok=True)
        self.connection = self.snapshot = self.pending = self.candidate = self.offer = None
        self.problem = self.join_error = ""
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
        if self.joining and self.joining is not asyncio.current_task():
            self.joining.cancel()
            await asyncio.gather(self.joining, return_exceptions=True)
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
                private = isinstance(self.connection.invitation, enroll.PrivateInvitation)
                self.update("offline", "network" if private or ssh_binary().is_file() else "openssh")
            if self.action:
                self.action, self.problem = "", "network"
            self.retry_delay = delay
            try:
                await asyncio.wait_for(self.refresh.wait(), timeout=delay)
            except TimeoutError:
                pass
            delay = min(delay * 2, 60)

    async def private_session(self, invite):
        url = f"https://{self.connection.address}:{enroll.PORT}"
        async with httpx.AsyncClient(base_url=url, verify=invite.context(), trust_env=False, timeout=5) as http:
            try:
                async with asyncio.timeout(25):
                    snapshot = await fetch(http, invite, self.key, self.snapshot)
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, TimeoutError):
                host = getattr(self.snapshot, "funnel", "")
                if not self.connected_mode or not enroll.FUNNEL.fullmatch(host):
                    raise
                # Never send catalogue credentials or replay an operation over the public route.
                async with httpx.AsyncClient(base_url="https://" + host, verify=invite.remote_context(
                        self.connection.address), trust_env=False, timeout=8) as external:
                    link = Link(external, invite, self.key, self.instance, self.gateway)
                    link.remote = invite
                    await self.link_session(link, None, None)
                    return
            self.save_snapshot(snapshot)
            if self.action or self.connected_mode:
                await self.link_session(Link(http, invite, self.key, self.instance, self.gateway), None, http)
                if self.state == "unpaired" or self.connected_mode:
                    return
            self.update("connected")
            try:
                await asyncio.wait_for(self.refresh.wait(), 30)
            except TimeoutError:
                pass

    async def session(self):
        invite = self.connection.invitation
        if isinstance(invite, enroll.PrivateInvitation):
            return await self.private_session(invite)
        with client_workspace(dir=self.path) as workspace:
            root = Path(workspace)
            write_identity(root / "identity", self.key.private_bytes(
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
            child = tunnel.spawn(args, ssh_environment(), root)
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
            snapshot.profiles = getattr(self.snapshot, "profiles", {})
            snapshot.server_watch = self.snapshot.server_watch
            snapshot.funnel = getattr(self.snapshot, 'funnel', '')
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
        self.portal = False
        if self.snapshot and isinstance(self.connection.invitation, enroll.PrivateInvitation):
            if http is not None:
                host = hello.get("device_funnel") or ""
                if not isinstance(host, str) or host and not enroll.FUNNEL.fullmatch(host):
                    raise ValueError
                if self.snapshot.funnel != host:
                    self.snapshot.funnel = host
                    self.seal("snapshot", self.snapshot)
            self.portal = bool(self.snapshot.funnel and hello.get("portal") == 1 and not self.isolated)
        self.roster(hello)
        if self.action == "revoke":
            await link.exchange("revoke")
            self.action = ""
            self.clear_pair()
            return
        reading = None
        commands = getattr(self.gateway, "commands", None)

        def open_channel():
            return child is None or child.poll() is None

        def allowed():
            return self.connected_mode and self.state == "connected" and open_channel()

        intentional = False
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
                link.requests.briefings.family_mode(getattr(link, "server_briefing", False))
                link.requests.server_mode(True, link.binding)
            self.update("connected")
            if self.connected_mode and commands:
                commands.server_link = (link.command_generation, allowed)
                if hello.get("phone_access") == 1:
                    link.phone = getattr(self,"phone",None)
            while open_channel():
                if self.action == "rename":
                    self.roster(await link.exchange("rename", label=self.rename))
                    self.action = ""
                    self.generation += 1
                if not self.connected_mode:
                    intentional = True
                    break
                if self.refresh.is_set() and not self.action:
                    self.refresh.clear()
                    if reading is None and not getattr(link, "remote", None):
                        # One UI request, scoped to this session. Keep the receiver
                        # available even while metadata pages are still arriving.
                        reading = asyncio.create_task(self.refresh_snapshot(http))
                opening = self.action == "portal" and self.portal
                if opening:
                    link.portal_request = str(uuid4())
                reply = await link.announce("poll")
                if opening:
                    try:
                        url = enroll.portal_url(self.snapshot.funnel, link.portal_request, reply.get("portal_ticket"))
                        if allowed() and self.action == "portal":
                            await asyncio.to_thread(os.startfile, url)
                    except (ValueError, OSError):
                        self.problem = "portal"
                    finally:
                        link.portal_request = None
                        self.action = ""
                        self.generation += 1
                if reading and reading.done():
                    reading.result()
                    reading = None
                if call := reply.get("call"):
                    await link.respond(call, allowed)
                else:
                    self.roster(reply)
                    if getattr(link, "files", False):
                        self.transfers.poll(link, allowed, reply)
        except asyncio.CancelledError:
            intentional = True
            raise
        finally:
            self.portal = False
            if self.action == "portal":
                self.action, self.problem = "", "portal"
            self.metrics = {}
            await self.transfers.disconnect()
            if commands and commands.server_link and commands.server_link[0] == link.command_generation:
                if getattr(link,"phone",None):
                    link.phone.clear()
                commands.server_link = None
                await asyncio.to_thread(commands.session_state)
            if self.connected_mode and link.requests:
                link.requests.server_mode(True)
            if reading:
                reading.cancel()
                await asyncio.gather(reading, return_exceptions=True)
            if intentional and open_channel():
                try:
                    async with asyncio.timeout(1):
                        await link.exchange("close")
                except (TimeoutError, httpx.HTTPError, ValueError, Mismatch):
                    pass

    def roster(self, reply):
        if getattr(self,"phone",None):
            panel = self.phone.panel()
            if panel != self.last_phone_panel:
                self.last_phone_panel = panel
                self.generation += 1
        metrics = reply.get("metrics", {})
        if self.metrics != metrics:
            self.metrics = metrics
            self.generation += 1
        devices = reply["devices"]
        def summary(rows):
            return [{k: v for k, v in row.items() if k != "last_seen"} for row in rows]

        current_profiles = getattr(self.snapshot, "profiles", {})
        profiles = reply.get("profiles", current_profiles)
        watch = self.snapshot.server_watch
        if "server_watch" in reply:
            try:
                watch = ServerWatch.model_validate(reply["server_watch"]) if reply["server_watch"] else None
            except ValueError:
                watch = None
        if (profiles != current_profiles or watch != self.snapshot.server_watch or summary(self.snapshot.devices) != summary(devices)
                or time.monotonic() - self.observed >= 60):
            changed = self.snapshot.server_watch != watch
            self.snapshot.server_watch = watch
            if changed:
                self.watch_changed()
            self.observed = time.monotonic()
            self.snapshot.profiles = profiles
            self.snapshot.devices = devices
            self.generation += 1
            self.seal("snapshot", self.snapshot)
