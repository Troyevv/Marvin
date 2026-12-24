"""Loopback-only MCP and small local probes for the Linux composition."""

import asyncio
import os
import secrets
import socket
import stat
from contextlib import asynccontextmanager
from functools import partial
from importlib.metadata import version
from typing import Literal

import pysqlite3 as sql
import uvicorn
from mcp.types import ToolAnnotations
from starlette.datastructures import Headers
from starlette.responses import JSONResponse, Response

from marvin.core.config import Model, atomic_write
from marvin.core.modules import Module
from marvin.mcp.groups import ProviderTool

from .credentials import read_key, service_secret
from .linux import Linux
from .runtime import Core, check_device, server_policy, profile_path
from .shell import Shell, admin_session, gateway_shell


class Empty(Model):
    pass


Phase = Literal["running", "stopped", "degraded", "not_configured"]


class Status(Model):
    core: bool
    policy: bool
    gateway: bool
    transport: Literal["loopback", "unavailable"]
    tunnel: Literal["not_configured"] = "not_configured"
    linux: Phase
    n8n: Phase

    @property
    def ready(self):
        return self.core and self.policy and self.gateway and self.transport == "loopback"


class Info(Model):
    device_id: str
    label: str
    instance_id: str
    version: str
    catalogue_revision: str
    sources: Status


def route_secret(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
            raise PermissionError("Небезопасный файл секрета маршрута")
        return read_key(stream)


def check_core(core, read_secret, key):
    store, access = core.registry.core, core.registry.access
    with access.lock:
        try:
            database = store.path.is_file() and store.run(check_device) == core.device_id
        except (sql.Error, OSError, ValueError):
            database = False
        try:
            disk = server_policy(access.policy_file)
            policy = not access.policy_problem and disk.allowed == {
                name for name, flag in access.permanent.items() if flag.value
            }
        except (ValueError, OSError):
            policy = False
        try:
            route = secrets.compare_digest(key, read_secret())
        except (ValueError, OSError, sql.Error):
            route = False
        return database, policy, route


class LocalMCP:
    def __init__(self, core: Core, module: Module, port: int, *, systemd: bool):
        self.core = core
        self.module = module
        self.gateway = core.registry.gateway
        self.host = f"127.0.0.1:{port}"
        if systemd:
            self.read_secret = partial(service_secret, core.registry.core)
        else:
            path = core.registry.core.path.parent / "mcp-route.key"
            # Create once under the profile lock. Never re-key a live listener.
            if not path.exists():
                atomic_write(path, secrets.token_hex(32).encode())
            self.read_secret = partial(route_secret, path)
        self.key = self.read_secret()
        self.shell = None
        self.admin_key = None
        self.app = self.gateway.streamable_http_app()
        self.events = None
        self.version = version("marvin-server")

    def enable_shell(self):
        def trusted():
            try:
                return secrets.compare_digest(self.key, self.read_secret())
            except (OSError, ValueError, sql.Error):
                return False
        self.shell = Shell(self.core, trusted, unified=True)
        return self.shell

    def enable_admin(self, directory):
        self.admin_path = profile_path(directory / "admin-route")
        self.admin_key = route_secret(self.admin_path)
        if secrets.compare_digest(self.key, self.admin_key):
            raise ValueError("conflict")
        self.shell = Shell(self.core, self.admin_valid)
        return self.shell

    def admin_valid(self):
        try:
            return secrets.compare_digest(self.admin_key, route_secret(self.admin_path))
        except (ValueError, OSError):
            return False

    def phase(self, name):
        if name == "n8n" and self.core.registry.workflow_problem:
            return "degraded"
        module = self.core.registry.modules.get(name)
        if module is None:
            return "not_configured"
        return module.state if module.state in ("running", "stopped") else "degraded"

    async def publish_info(self):
        # The group's lifetime belongs to Registry. It can disappear on stop,
        # and a closed grant cannot register a replacement.
        self.core.registry.check("server_read")
        if any(t.name == "marvin_server_get_info" for t in await self.gateway.list_tools()):
            return
        self.gateway.replace_group(self.module, (ProviderTool(
            "marvin_server_get_info", "server_read",
            "Read server identity, version, source states and visible catalogue revision. "
            "Pass {}. Requires server_read. Safe to repeat, no changes. "
            "Errors: permission_denied, invalid_argument, source_unavailable.",
            self.get_info, annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
        ),))

    async def status(self):
        database, policy, route = await asyncio.to_thread(check_core, self.core, self.read_secret, self.key)
        worker = self.core.jobs.worker
        gateway = self.module.state == "running" and self.core.registry.access.enabled("core")
        if database and policy and route and gateway:
            try:
                await self.publish_info()
            except ValueError as exc:
                if str(exc) != "permission_denied":
                    gateway = False
        return Status(core=database and worker is not None and not worker.done(),
                      policy=policy, gateway=gateway, transport="loopback" if route else "unavailable",
                      linux=self.phase("linux"), n8n=self.phase("n8n"))

    async def get_info(self, query: Empty) -> Info:
        sources = await self.status()
        if not sources.ready:
            raise ValueError("source_unavailable")
        return Info(device_id=self.core.device_id, instance_id=self.core.instance_id,
                    label="Marvin Server", version=self.version, sources=sources,
                    catalogue_revision=self.gateway.catalogue_revision())

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        if path == "/mcp":
            # Official tunnel discovery carries this ingress metadata. Never trust
            # or forward it. The route credential below is still mandatory.
            scope = dict(scope, headers=[h for h in scope["headers"] if h[0] != b"x-forwarded-client-cert"])
        headers = Headers(scope=scope)
        if (headers.getlist("host") != [self.host]
                or headers.getlist("origin") not in ([], ["http://" + self.host])
                or any(name in ("x-marvin-transport", "forwarded", "x-real-ip")
                       or name.startswith("x-forwarded-") for name in headers)):
            response = Response(status_code=403)
        elif path == "/healthz" and scope["method"] == "GET":
            response = JSONResponse({"alive": True})
        elif path == "/readyz" and scope["method"] == "GET":
            status = await self.status()
            response = JSONResponse(status.model_dump(), status_code=200 if status.ready else 503)
        elif path == "/mcp":
            keys = headers.getlist("x-marvin-origin")
            key = keys[0].encode("latin-1") if len(keys) == 1 else b""
            admin = self.admin_key is not None and secrets.compare_digest(key, self.admin_key)
            if admin and not await asyncio.to_thread(self.admin_valid):
                self.shell.close("revoked")
                response = Response(status_code=403)
            elif not admin and not secrets.compare_digest(key, self.key):
                response = Response(status_code=403)
            elif not (await self.status()).ready:
                response = Response(status_code=503)
            else:
                # The origin credential is for this boundary only.
                scope = dict(scope, headers=[h for h in scope["headers"] if h[0] != b"x-marvin-origin"])
                if admin:
                    self.shell.expire()
                session = (self.shell.session or "") if admin else None
                token = admin_session.set(session)
                unified = self.shell is not None and self.shell.unified
                if unified:
                    session = self.shell.current_permission()
                permission = gateway_shell.set(session if unified else None)
                try:
                    gaming = self.core.registry.modules.get("gaming")
                    if gaming and gaming.state == "running":
                        try:
                            await asyncio.to_thread(gaming.publish)
                        except ValueError:
                            self.gateway.remove_group("gaming")
                            gaming.visible = None
                    linux = self.core.registry.modules.get("linux")
                    if isinstance(linux, Linux):
                        try:
                            await asyncio.to_thread(linux.publish, session)
                        except ValueError:
                            if session:
                                return await Response(status_code=403)(scope, receive, send)
                            # Gateway rechecks grants even if publication raced a revoke.
                    if not admin and self.events:
                        return await self.events(scope, receive, send)
                    return await self.app(scope, receive, send)
                finally:
                    gateway_shell.reset(permission)
                    admin_session.reset(token)
        else:
            response = Response(status_code=404)
        await response(scope, receive, send)


@asynccontextmanager
async def local_server(core: Core, port: int, *, systemd=False):
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        registry = core.registry
        async with registry.provider(Module(registry.catalog.modules["core"], {})) as module:
            app = LocalMCP(core, module, listener.getsockname()[1], systemd=systemd)
            server = uvicorn.Server(uvicorn.Config(
                app, proxy_headers=False, access_log=False, log_level="warning",
                ws="none", lifespan="on", timeout_graceful_shutdown=4,
            ))
            await core.jobs.start()
            try:
                yield server, listener
            finally:
                await core.jobs.stop()
