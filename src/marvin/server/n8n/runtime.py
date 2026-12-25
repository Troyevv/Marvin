"""Opt-in registration and read execution for the existing n8n provider."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager, nullcontext
import errno
import logging
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
import socket
from time import monotonic

from pydantic import Field
import uvicorn

from marvin.core.config import Model
from marvin.core.storage import sql
from ..operator import operator_socket
from ..runtime import profile_path
from .catalogue import CatalogueError, WorkflowCatalogue
from .history import read_file
from .management import Management
from .manifest import Identifier
from .owner import Owner, origin
from .provider import WorkflowProvider
from .publication import _decode
from .registration import Publications
from .webhook import Webhook, _exchange


log = logging.getLogger(__name__)
PROBE_INTERVAL = 5
MAX_BACKOFF = 30
RETRYABLE = {errno.EADDRNOTAVAIL, errno.EADDRINUSE, errno.ENETDOWN, errno.ENETUNREACH}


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
async def serve(app, sock, *, limit_concurrency=16, **tls):
    server = PrivateServer(uvicorn.Config(app, **tls, proxy_headers=False, access_log=False,
                                         log_level="warning", ws="none", lifespan="off",
                                         limit_concurrency=limit_concurrency, timeout_graceful_shutdown=8))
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


def readiness_problem(port):
    # Same bounded loopback transport as publication GETs, without credentials.
    try:
        data = _exchange(port, "/healthz/readiness", {}, monotonic() + 2, nullcontext)
        if _decode(data).get("status") == "ok":
            return None
    except OSError:
        return "unreachable"
    except ValueError as exc:
        if exc.args == ("n8n_unavailable",):
            return "unreachable"
        if exc.args == ("workflow_timeout",):
            return "timeout"
    return "not_ready"


@asynccontextmanager
async def workflows(core, directory, provision=False, shell=None, *, policy_socket=None):
    if directory is None:
        async with operator_socket(None, policy_socket, core=core) if policy_socket else nullcontext():
            yield None
        return

    registry = core.registry
    registry.workflow_problem = True
    async with AsyncExitStack() as stack:
        # Attach exactly once. Keep local policy available even before the
        # Docker bridge has an address. Registration still requires the module.
        stage = "configuration"
        try:
            settings, reg, tokens = await asyncio.to_thread(configure, core, directory, provision)
            if settings.browser and not tokens:
                raise ValueError("invalid_argument")
            if settings.operator_socket:
                stage = "operator"
                path = Path(settings.operator_socket)
                if not path.is_absolute():
                    raise ValueError("invalid_argument")
                await stack.enter_async_context(operator_socket(reg, path, core=core if policy_socket else None))
        except (ValueError, OSError, sql.Error) as exc:
            log.warning("n8n degraded reason=%s", "catalogue" if isinstance(exc, CatalogueError) else stage)
            if policy_socket:
                await stack.enter_async_context(operator_socket(None, policy_socket, core=core))
            yield None
            return
        if policy_socket and not settings.operator_socket:
            await stack.enter_async_context(operator_socket(None, policy_socket, core=core))

        # Only the private listeners depend on local network addresses.
        # Roll back a partial attempt before sleeping or publishing any tools.
        active = await stack.enter_async_context(AsyncExitStack())
        stop = asyncio.Event()
        problem = None

        def report(reason):
            nonlocal problem
            registry.workflow_problem = reason is not None
            if reason != problem:
                if reason:
                    log.warning("n8n degraded reason=%s", reason)
                else:
                    log.warning("n8n recovered previous=%s", problem)
                problem = reason

        async def activate():
            endpoint = None
            stage = "management"
            try:
                if tokens:
                    endpoint = await active.enter_async_context(listener(reg, settings, *tokens))
                if settings.browser:
                    stage = "https"
                    await active.enter_async_context(browser_listener(endpoint[0], settings.browser, directory, shell))
                stage = "provider"
                provider = await active.enter_async_context(registry.provider(WorkflowProvider(reg.book)))
                if provider.state != "running":
                    raise ValueError("source_unavailable")
                return endpoint
            except (ValueError, OSError, sql.Error) as exc:
                await active.aclose()
                if stage != "provider" and isinstance(exc, OSError) and exc.errno in RETRYABLE:
                    report(stage + "_" + errno.errorcode[exc.errno])
                else:
                    report(stage)
                    stop.set()
                return None

        async def maintain():
            delay = 1
            while not stop.is_set():
                if registry.workflow_provider is not None:
                    # A container outage never unloads the catalogue or replays a POST.
                    report(await asyncio.to_thread(readiness_problem, settings.n8n_port))
                try:
                    await asyncio.wait_for(stop.wait(), delay if problem else PROBE_INTERVAL)
                    return
                except TimeoutError:
                    pass
                delay = min(delay * 2, MAX_BACKOFF) if problem else 1
                if "n8n" not in registry.modules and not stop.is_set():
                    await activate()

        endpoint = await activate()
        if stop.is_set():
            yield None
            return
        task = asyncio.create_task(maintain(), name="n8n-runtime")
        try:
            yield endpoint
        finally:
            stop.set()
            await task
