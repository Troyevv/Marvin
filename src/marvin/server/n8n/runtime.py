"""Opt-in registration and read execution for the existing n8n provider."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager, nullcontext
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
import socket

from pydantic import Field
import uvicorn

from marvin.core.config import Model
from marvin.core.storage import sql
from ..operator import operator_socket
from ..runtime import profile_path
from .catalogue import WorkflowCatalogue
from .history import read_file
from .management import Management
from .manifest import Identifier
from .owner import Owner, origin
from .provider import WorkflowProvider
from .publication import _decode
from .registration import Publications
from .webhook import Webhook


class Browser(Model):
    bind: str
    origin: str
    n8n_origin: str | None = None
    review_origin: str | None = None


class Settings(Model):
    operator_uid: int = Field(gt=0)
    operator_socket: str | None = None
    management_host: str | None = None
    management_peer: str | None = None
    management_port: int = Field(default=0, ge=0, le=65535)
    n8n_port: int = Field(default=5678, ge=1, le=65535)
    allowed_ids: list[Identifier] = Field(default_factory=list)
    home_template: bool = False
    read_execution: bool = False
    change_execution: bool = False
    browser: Browser | None = None
    header_ids: dict[Identifier, Identifier] = Field(min_length=1)
    max_registered_workflows: int = Field(default=32, ge=1, le=128)


class PrivateServer(uvicorn.Server):
    # SIGTERM/SIGINT belong to the main MCP listener.
    def capture_signals(self):
        return nullcontext()


def private(address):
    ip = IPv4Address(address)
    if not any(ip in IPv4Network(cidr) for cidr in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("invalid_argument")
    return str(ip)


@asynccontextmanager
async def listener(reg, settings, read_token, propose_token):
    host, peer = private(settings.management_host), private(settings.management_peer)
    with socket.socket() as sock:
        sock.bind((host, settings.management_port))
        port = sock.getsockname()[1]
        app = Management(reg, host=f"{host}:{port}", peer=peer, read_token=read_token,
                         propose_token=propose_token)
        async with serve(app, sock):
            try:
                yield app, port
            finally:
                app.revoke()


@asynccontextmanager
async def browser_listener(api, settings, directory, shell=None):
    if api and not settings.n8n_origin:
        raise ValueError("invalid_argument")
    if settings.review_origin:
        review = origin(settings.review_origin)
        if not shell or review.hostname in {origin(settings.origin).hostname,
                                            origin(settings.n8n_origin).hostname if settings.n8n_origin else None}:
            raise ValueError("invalid_argument")
        shell.review_origin = settings.review_origin
    app = Owner(api, settings.origin, settings.n8n_origin, read_file(directory / "owner-verifier"), shell)
    key = directory / "owner.key"
    read_file(key)
    with socket.socket() as sock:
        sock.bind((private(settings.bind), origin(settings.origin).port or 443))
        async with serve(app, sock, ssl_keyfile=str(key), ssl_certfile=str(directory / "owner.crt")):
            if api:
                api.owner = app
                api.reg.owner = app
            try:
                yield
            finally:
                with app.reg.ops.core.lock:
                    if api:
                        api.reg.owner = api.owner = None
                    app.revoke()


@asynccontextmanager
async def serve(app, sock, **tls):
    server = PrivateServer(uvicorn.Config(app, **tls, proxy_headers=False, access_log=False,
                                         log_level="warning", ws="none", lifespan="off",
                                         limit_concurrency=16, timeout_graceful_shutdown=8))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        while not server.started:
            if task.done():
                await task
                raise ValueError("source_unavailable")
            await asyncio.sleep(0.01)
        yield
    finally:
        server.should_exit = True
        await task


def configure(core, directory, provision):
    directory = profile_path(directory / "settings.json").parent
    settings = Settings.model_validate(_decode(read_file(directory / "settings.json")))
    if not settings.allowed_ids and not settings.home_template:
        raise ValueError("invalid_argument")
    source = Publications(port=settings.n8n_port, read_key=read_file(directory / "workflow-read"),
                          list_key=read_file(directory / "workflow-list"),
                          allowed_ids=settings.allowed_ids, home_template=settings.home_template, header_ids=settings.header_ids)
    tokens = ()
    if settings.management_host or settings.management_peer:
        tokens = read_file(directory / "manage-read"), read_file(directory / "manage-propose")
    webhook = None
    if settings.change_execution and not settings.browser:
        raise ValueError("invalid_argument")
    if settings.read_execution or settings.change_execution:
        # Provision once per Header Auth alias. Never take a path or a key from the workflow.
        keys = {alias: read_file(directory / f"webhook-{alias}") for alias in source.headers}
        if (len(set(keys.values())) != len(keys)
                or any(not 32 <= len(key) <= 512 or key in (*source.keys, *tokens) for key in keys.values())):
            raise ValueError("invalid_argument")
        webhook = Webhook(port=source.port, allowed_ids=source.allowed, header_ids=source.headers,
                          api_key=source.keys[0], execution_keys=keys, home_template=source.home_template)
    book = WorkflowCatalogue(core, credential_refs=frozenset(source.headers), webhook=webhook,
                             max_registered_workflows=settings.max_registered_workflows)
    book.execution.read_enabled = settings.read_execution
    book.execution.change_enabled = settings.change_execution
    book.connect(provision=provision)
    reg = core.operations.registration
    reg.attach(book, source, operator_uid=settings.operator_uid)
    return settings, reg, tokens


@asynccontextmanager
async def workflows(core, directory, provision=False, shell=None, *, policy_socket=None):
    if directory is None:
        async with operator_socket(None, policy_socket, core=core) if policy_socket else nullcontext():
            yield None
        return
    async with AsyncExitStack() as stack:
        shared = False
        try:
            settings, reg, tokens = await asyncio.to_thread(configure, core, directory, provision)
            if settings.operator_socket:
                path = Path(settings.operator_socket)
                if not path.is_absolute():
                    raise ValueError("invalid_argument")
                await stack.enter_async_context(operator_socket(reg, path, core=core if policy_socket else None))
                shared = True
            endpoint = None
            if tokens:
                endpoint = await stack.enter_async_context(listener(reg, settings, *tokens))
            if settings.browser:
                if endpoint is None:
                    raise ValueError("invalid_argument")
                await stack.enter_async_context(browser_listener(endpoint[0], settings.browser, directory, shell))
            provider = await stack.enter_async_context(core.registry.provider(WorkflowProvider(reg.book)))
            if provider.state != "running":
                raise ValueError("source_unavailable")
        except (ValueError, OSError, sql.Error):
            await stack.aclose()
            shared = False
            core.registry.workflow_problem = True
            endpoint = None
        if policy_socket and not shared:
            await stack.enter_async_context(operator_socket(None, policy_socket, core=core))
        yield endpoint
