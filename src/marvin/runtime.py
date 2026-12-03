"""Per-profile bootstrap shared by development and packaged entry points."""

import argparse
import asyncio
import json
import logging
import multiprocessing
import os
import re
import secrets
import socket
import threading
import time
from contextlib import AsyncExitStack, closing, nullcontext
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pysqlite3
import uvicorn
from PySide6.QtCore import QCoreApplication, QLockFile

from .updates import transaction as update_tx
from .updates.service import Updates
from .core import ipc
from .core.component import Components
from .core.config import load, prepare_profile, save
from .core.history import History
from .core.jobs import Jobs
from uuid import uuid4
from .core.modules import EventBus, Registry
from .core.operations import Operations
from .core.storage import SCHEMAS, Outbox, PermissionJournal, Store
from .core.tunnel import Tunnel
from .mcp.access import LocalAccess
from .mcp.fixture import Fixture
from .mcp.probe import Probe, create_server
from .mcp.window import ProbeWindow
from .ui.panel import run_panel

logger = logging.getLogger(__name__)


class PanelHost:
    durable_messages = True

    def __init__(self, profile, access):
        self.profile, self.access = profile, access
        self.opened = multiprocessing.get_context("spawn").Event()
        self.current = None

    @property
    def process(self):
        return self

    def is_alive(self):
        return bool(self.current and self.current.process.is_alive())

    def open(self):
        if self.is_alive():
            self.focus.set()
        else:
            self.close()
            context = multiprocessing.get_context("spawn")
            self.focus = context.Event()
            self.shutdown = context.Event()
            self.panel_token = secrets.token_hex(32)
            self.access.restore_policy()
            self.current = ProbeWindow(
                self.access,
                run_panel,
                (self.profile, self.focus, self.shutdown, self.panel_token, self.opened),
            )

    def call(self, *args):
        if not self.is_alive():
            raise ValueError("source_unavailable")
        return self.current.call(*args)

    def close(self):
        self.access.configure(set())
        if self.current:
            self.shutdown.set()
            self.current.close(grace=12)
            self.current = None


class Management:
    def __init__(self, profile, server, windows, tunnel, registry, jobs):
        self.profile, self.server, self.windows = profile, server, windows
        self.tunnel, self.registry, self.jobs = tunnel, registry, jobs
        self.components = Components(profile)
        self.settings = load(profile)
        self.last_prune = 0
        self.closing = False
        self.maintenance = False
        self.active_requests = 0
        self.probe_nonce = None
        self.update_exit = None
        self.active = asyncio.Lock()
        self.transitions = {}
        self.connecting = None
        self.cancel = threading.Event()
        self.wake_monitor = asyncio.Event()
        self.observed = None

    def connect(self):
        if self.settings.connect_at_start:
            self.cancel.clear()
            self.wake_monitor.clear()
            self.connecting = asyncio.create_task(self.supervise())

    async def supervise(self):
        backoff = 2
        while not self.cancel.is_set():
            await asyncio.to_thread(self.tunnel.start, self.settings, self.cancel)
            while not self.cancel.is_set():
                self.observed = await asyncio.to_thread(
                    self.tunnel.status, self.settings
                )
                running = self.observed["process"] == "running"
                if self.observed["channel"] == "connected":
                    backoff = 2
                delay = 4 if running else backoff
                if not running:
                    self.observed["retry_seconds"] = delay
                    backoff = min(60, backoff * 2)
                try:
                    await asyncio.wait_for(self.wake_monitor.wait(), delay)
                except TimeoutError:
                    pass
                if not running:
                    break

    async def disconnect(self):
        self.cancel.set()
        self.wake_monitor.set()
        if self.connecting:
            await self.connecting
            self.connecting = None
        await asyncio.to_thread(self.tunnel.stop)
        self.observed = None

    async def configure(self, settings):
        if settings.tunnel_id != self.settings.tunnel_id:
            if getattr(self, "requests", None):
                self.requests.reset()
                self.requests.briefings.reset()
            await asyncio.to_thread(self.windows.access.revoke_policy)
        self.windows.access.configure(set())
        await self.disconnect()
        await asyncio.to_thread(save, self.profile, settings)
        route_changed = self.settings.route != settings.route
        self.settings = settings
        codex = self.registry.modules.get("codex")
        if route_changed and hasattr(codex, "configure_route"):
            await codex.configure_route(settings.route, inherited=True)
        if settings.connect_at_start:
            self.windows.access.restore_policy()
        self.connect()

    async def dot_panel(self, cmd):
        briefings = self.requests.briefings
        if cmd.action == "briefing_noticed":
            await asyncio.to_thread(briefings.noticed, cmd.key)
            return {}
        if cmd.action == "request_history":
            return await asyncio.to_thread(self.dot.request_history, cmd.key)
        if cmd.action == "settings":
            if await asyncio.to_thread(self.dot.configure, cmd.changes):
                self.windows.access.invalidate_tickets()
        elif cmd.action == "test":
            await asyncio.to_thread(self.dot.test_event)
        elif cmd.action == "seen":
            await asyncio.to_thread(self.dot.seen, cmd.key)
        elif cmd.action == "request":
            if not 1 <= len(cmd.key.strip()) <= 500:
                raise ValueError("invalid_argument")
            await self.requests.submit(cmd.key)
        elif cmd.action == "cancel":
            await asyncio.to_thread(self.requests.cancel, cmd.key)
        elif cmd.action == "refresh_briefing":
            if self.registry.modules["dot"].state != "running":
                raise ValueError("module_disabled")
            await asyncio.to_thread(briefings.request, True)
            briefings.wake.set()
        elif cmd.action in {"approve_briefing", "approve_callback"}:
            if not self.windows.access.enabled("dot"):
                raise ValueError("module_disabled")
            try:
                self.windows.access.require("dot_events")
            except ValueError:
                raise ValueError("Требуется разрешение dot_events") from None
            if cmd.action == "approve_callback":
                self.requests.approve(cmd.key)
            else:
                briefings.approve(cmd.key)
                briefings.wake.set()
        elif cmd.action == "forget_callback":
            self.requests.reset()
        elif cmd.action == "forget_briefing":
            briefings.reset()
        data = await asyncio.to_thread(
            self.dot.local_snapshot, cmd.key if cmd.action == "read" else None
        )
        ed = self.registry.modules.get("edgpt")
        data["sources"] = {
            "system": self.registry.modules["system"].state,
            "edgpt": "unavailable" if ed is None else ed.state
            if ed.state != "running"
            else "available"
            if ed.available is True
            else "unavailable"
            if ed.available is False
            else "unknown",
        }
        data["enabled"] = self.registry.modules["dot"].state == "running"
        data["briefing_subscription"] = briefings.describe()
        data["generation"] = await asyncio.to_thread(briefings.snapshot)
        data["registration"] = list(self.requests.diagnostics)
        data["tunnel_version"] = (self.observed or {}).get("client_version")
        data["callback_route"] = self.settings.route.mode
        data.update(self.requests.describe())
        if self.windows.access.enabled("dot"):
            try:
                self.windows.access.require("dot_events")
            except ValueError:
                data["missing_permission"] = "dot_events"
                data["briefing_subscription"]["missing_permission"] = "dot_events"
        return data

    async def handle(self, cmd):
        if self.probe_nonce:
            if cmd.op == "status":
                return {"nonce": self.probe_nonce}
            raise ValueError("runtime_busy")
        if self.closing or self.maintenance and cmd.op not in {"status", "update_action"}:
            raise ValueError("runtime_stopping")
        async with self.active:
            if self.closing or self.maintenance and cmd.op not in {"status", "update_action"}:
                raise ValueError("runtime_stopping")
            return await self.dispatch(cmd)

    def update_blocker(self):
        if self.active.locked() or self.transitions or self.active_requests:
            return "активный запрос Marvin"
        if self.components.worker and self.components.worker.is_alive():
            return "установка машинного компонента"
        if self.requests:
            owners = (self.requests, self.requests.briefings)
            briefing = self.requests.briefings.snapshot()
            if (briefing.get("state") in {"retry", "sending", "delivered", "running"} and briefing.get("expires", 0) > time.time()
                    or any(owner.jobs or any(ticket[1] > time.time() for ticket in owner.tokens.values()) for owner in owners)):
                return "ответ или доставка Dot"
        if self.windows.current and self.windows.current.lock.locked():
            return "локальное действие в панели"
        def pending(db):
            job = db.execute("SELECT kind FROM jobs WHERE kind<>'edgpt_import' AND state IN ('queued','running') LIMIT 1").fetchone()
            if job:
                return "задача " + job[0]
            if db.execute("SELECT 1 FROM operations WHERE state IN ('approved','running','awaiting_approval') LIMIT 1").fetchone():
                return "решение по системной операции"
            return ""
        return self.jobs.core.run(pending)

    async def configure_module(self, name, running):
        try:
            await self.registry.configure(name, running)
        except Exception as exc:
            module = self.registry.modules[name]
            self.windows.access.module(name, False)
            module.state, module.error = "degraded", type(exc).__name__
            logging.getLogger(__name__).exception("Module transition failed: %s", name)
        finally:
            self.transitions.pop(name, None)

    def module_status(self, module):
        status = self.registry.health(module)
        pending = self.transitions.get(module.manifest.name)
        if pending:
            status["state"] = "starting" if pending[0] else "stopping"
        return status

    async def dispatch(self, cmd):
        if hasattr(cmd, "panel_token") and (
            not self.windows.is_alive()
            or not secrets.compare_digest(cmd.panel_token, self.windows.panel_token)
        ):
            raise ValueError("permission_denied")
        if cmd.op.startswith("codex_"):
            codex = self.registry.modules.get("codex")
            if not hasattr(codex, "connection_view"):
                raise ValueError("source_unavailable")
        match cmd.op:
            case "update_action":
                self.updates.action(cmd.action, cmd.value)
                return {}
            case "dot_panel":
                if not self.dot:
                    raise ValueError("source_unavailable")
                return await self.dot_panel(cmd)
            case "open_ui":
                await asyncio.to_thread(self.windows.open)
                self.components.start()
            case "component_retry":
                self.components.start(retry=True)
            case "status":
                await asyncio.to_thread(self.windows.journal.record)
                tunnel = (
                    self.tunnel.describe(self.observed)
                    if self.observed
                    else await asyncio.to_thread(self.tunnel.status, self.settings)
                )
                history = History(self.jobs.core)
                if time.monotonic() - self.last_prune > 3600:
                    await asyncio.to_thread(history.prune)
                    self.last_prune = time.monotonic()
                sizes = await asyncio.to_thread(
                    lambda: [
                        {"name": name, "bytes": store.path.stat().st_size}
                        for name, store in self.jobs.stores.items()
                    ]
                )
                return {
                    "updates": self.updates.view.copy(),
                    "retention": await asyncio.to_thread(history.settings),
                    "storage": sizes,
                    "pid": os.getpid(),
                    "ui_pid": self.windows.current.process.pid
                    if self.windows.is_alive()
                    else None,
                    "settings": self.settings.model_dump(),
                    "sqlite": pysqlite3.sqlite_version,
                    "last_call": getattr(self.windows, "last_call", None),
                    "mcp": "listening"
                    if self.server.started and not self.server.should_exit
                    else "starting",
                    "tunnel": tunnel,
                    "modules": [self.module_status(m) for m in self.registry.modules.values()],
                    "counts": await asyncio.to_thread(
                        self.jobs.core.run,
                        lambda db: {
                            "finished": db.execute(
                                "SELECT count(*) FROM jobs WHERE owner=? AND state='succeeded'",
                                (self.jobs.owner,),
                            ).fetchone()[0],
                            "active": db.execute(
                                "SELECT count(*) FROM jobs WHERE owner=? AND state IN ('queued','running')",
                                (self.jobs.owner,),
                            ).fetchone()[0],
                            "pending": db.execute(
                                "SELECT count(*) FROM operations WHERE state='awaiting_approval'"
                            ).fetchone()[0],
                        },
                    ),
                    "jobs": await asyncio.to_thread(self.jobs.recent),
                    "helper": self.components.status(),
                    "policy_problem": self.windows.access.policy_problem,
                    "operation_activity": await asyncio.to_thread(
                        self.jobs.operations.activity
                    ),
                    "pending_operation": await asyncio.to_thread(
                        self.jobs.operations.pending
                    ),
                }
            case "retention":
                await asyncio.to_thread(
                    History(self.jobs.core).set_days, cmd.category, cmd.days
                )
            case "journal_folder":
                await self.registry.set_journal_folder(Path(cmd.path))
            case "panel_events":
                categories = []
                if getattr(self, "dot", None) and not cmd.watch_id:
                    try:
                        self.windows.access.require("dot_notify")
                        categories = await asyncio.to_thread(
                            self.dot.notification_categories
                        )
                    except ValueError:
                        pass
                return {
                    "pending": await asyncio.to_thread(self.jobs.operations.pending),
                    "message": await asyncio.to_thread(History(self.jobs.core).message, cmd.watch_id,
                                                       cmd.revision if cmd.watch_id else None, cmd.state, cmd.resume, categories),
                    "resumed": cmd.resume,
                    "desktop": {
                        "phase": self.windows.desktop.phase,
                        "current": dict(self.windows.desktop.current),
                        "history": [{k: v for k, v in entry.items() if k != "metadata"}
                                    for entry in list(self.windows.desktop.recent)[:8]],
                    },
                    "dot_proposals": {channel.name: channel.proposal_until for channel in
                        (self.requests, self.requests.briefings) if channel.pending_url and channel.proposal_until > time.monotonic()}
                        if getattr(self, "requests", None) else {},
                    "briefing_ready": await asyncio.to_thread(self.requests.briefings.notice)
                        if getattr(self, "requests", None) and self.registry.modules["dot"].state == "running" else {},
                }
            case "task_list":
                return await asyncio.to_thread(
                    self.jobs.local_page, cmd.before, cmd.category
                )
            case "history":
                return await asyncio.to_thread(
                    History(self.jobs.core).page,
                    cmd.before,
                    cmd.kind,
                    cmd.module,
                    cmd.query,
                )
            case "message_get":
                return await asyncio.to_thread(History(self.jobs.core).message, cmd.id)
            case "message_state":
                await asyncio.to_thread(
                    History(self.jobs.core).delivery, cmd.id, cmd.state
                )
            case "operation_get":
                return (
                    await asyncio.to_thread(self.jobs.operations.get, cmd.id)
                ).model_dump(mode="json")
            case "operation_rollback":
                epoch = self.windows.access.require("operations")
                result = await asyncio.to_thread(
                    self.jobs.operations.rollback, cmd.id, uuid4().hex, epoch
                )
                return result.model_dump(mode="json")
            case "configure":
                await self.configure(cmd.settings)
            case "disconnect":
                if getattr(self, "requests", None):
                    self.requests.reset()
                    self.requests.briefings.reset()
                try:
                    await asyncio.to_thread(self.windows.access.revoke_policy)
                finally:
                    # Stop the live channel even if the profile has become read-only.
                    await self.disconnect()
                    self.tunnel.user_disconnected = True
                    self.settings = self.settings.model_copy(
                        update={"connect_at_start": False}
                    )
                    await asyncio.to_thread(save, self.profile, self.settings)
            case "audit":
                return await asyncio.to_thread(
                    self.jobs.operations.history, cmd.cursor, cmd.limit
                )
            case "module":
                module = self.registry.modules.get(cmd.name)
                if module is None:
                    raise ValueError("unsupported")
                previous = self.transitions.get(cmd.name)
                if previous:
                    if previous[0] == cmd.running and not cmd.wait:
                        return self.module_status(module)
                    await asyncio.shield(previous[1])
                if (
                    cmd.name == "dot"
                    and not cmd.running
                    and getattr(self, "requests", None)
                ):
                    self.requests.reset()
                    self.requests.briefings.reset()
                if not getattr(cmd, "wait", True):
                    if not cmd.running:
                        self.windows.access.module(cmd.name, False)
                    task = asyncio.create_task(self.configure_module(cmd.name, cmd.running))
                    self.transitions[cmd.name] = (cmd.running, task)
                    return self.module_status(module)
                return await self.registry.configure(cmd.name, cmd.running)
            case "operation_decide":
                await asyncio.to_thread(
                    self.jobs.operations.decide, cmd.id, cmd.digest, cmd.allow
                )
                self.jobs.wake.set()
            case "job_start":
                id_ = await asyncio.to_thread(self.jobs.submit, cmd.kind, cmd.key)
                self.jobs.wake.set()
                return {"task_id": id_}
            case "job_get":
                return await asyncio.to_thread(self.jobs.get, cmd.id)
            case "codex_page":
                return await codex.page(cmd.before, cmd.model_offset)
            case "codex_task":
                return await codex.status(cmd.id, local=True)
            case "codex_refresh":
                codex.refresh()
                return codex.connection_view()
            case "codex_route":
                await codex.configure_route(cmd.route)
            case "codex_selection":
                await codex.configure_selection(cmd.model, cmd.effort)
            case "job_cancel":
                codex = self.registry.modules.get("codex")
                if getattr(codex, "active", None) and codex.active.id == cmd.id:
                    return await codex.cancel(cmd.id, local=True)
                return await asyncio.to_thread(self.jobs.cancel, cmd.id)
            case "shutdown":
                self.windows.access.configure(set())
                self.server.should_exit = True
        return {}


async def run(profile, headless, port):
    async with AsyncExitStack() as stack:
        listener = stack.enter_context(closing(socket.socket()))
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen()
        stores = {}
        for name in SCHEMAS:
            try:
                stores[name] = Store(profile, name)
            except (pysqlite3.Error, OSError, ValueError) as exc:
                if name == "core":
                    raise
                logger.error(
                    "Module storage unavailable: %s (%s)", name, type(exc).__name__
                )
            else:
                stack.callback(stores[name].close)
        access = LocalAccess(profile)
        windows = PanelHost(profile, access)
        windows.journal = PermissionJournal(stores["core"], access)
        await asyncio.to_thread(windows.journal.record)
        stack.push_async_callback(asyncio.to_thread, windows.close)
        probe = Probe(
            Fixture(profile / "fixture"), windows, access, Outbox(stores["core"])
        )
        from .desktop.service import DesktopCapture

        windows.desktop = probe.desktop = DesktopCapture(windows, probe.check)
        jobs = Jobs(stores, profile)
        settings = await asyncio.to_thread(load, profile)
        registry = Registry(stores, EventBus(), access, jobs, probe, settings.route)
        operations = Operations(
            stores["core"],
            stores.get("system"),
            lambda epoch: probe.check("operations", epoch),
            imported_from=default_profile(False) if profile == update_tx.PROFILE else None,
        )
        jobs.operations = operations
        dot_module = registry.modules.get("dot")
        dot = getattr(dot_module, "service", None)
        requests = getattr(dot_module, "requests", None)
        gateway = create_server(
            probe,
            port,
            jobs=jobs,
            operations=operations,
            registry=registry,
            dot=dot,
            requests=requests,
        )
        app = gateway.streamable_http_app()
        for module in registry.modules.values():
            if not getattr(module, "registration_error", None):
                try:
                    app = module.wrap_mcp(app, gateway)
                except Exception as exc:
                    module.registration_error = type(exc).__name__
                    module.state, module.error = "degraded", module.registration_error
                    access.module(module.manifest.name, False)
        module_app = app

        async def protected_app(scope, receive, send):
            if scope["type"] != "http":
                return await module_app(scope, receive, send)
            if management.maintenance:
                await send({"type": "http.response.start", "status": 503, "headers": []})
                await send({"type": "http.response.body", "body": b"Marvin is updating"})
                return
            if scope.get("method") == "GET":
                return await module_app(scope, receive, send)
            management.active_requests += 1
            try:
                await module_app(scope, receive, send)
            finally:
                management.active_requests -= 1

        server = uvicorn.Server(
            uvicorn.Config(
                protected_app, log_level="warning", access_log=False, timeout_graceful_shutdown=4
            )
        )
        saved = await asyncio.to_thread(registry.settings)
        async def start_modules():
            await jobs.start()
            stack.push_async_callback(jobs.stop)
            for name in registry.modules:
                await registry.change(name, saved.get(name, access.catalog.modules[name].default_enabled))
                stack.push_async_callback(registry.change, name, False)

        candidate = os.environ.get("MARVIN_UPDATE_PROBE")
        if not candidate:
            await start_modules()
        tunnel = Tunnel(profile, port, os.environ.pop("CONTROL_PLANE_API_KEY", ""))
        windows.tunnel = tunnel
        management = Management(profile, server, windows, tunnel, registry, jobs)
        management.probe_nonce = candidate
        management.maintenance = bool(candidate)
        management.dot, management.requests = dot, requests
        if requests:
            requests.route = requests.briefings.route = lambda: management.settings.route
        stack.push_async_callback(management.disconnect)
        ipc_server = ipc.Server(profile, management.handle)
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started and not serving.done():
                await asyncio.sleep(0.02)
            if not server.started:
                raise RuntimeError("MCP startup failed")
            if candidate:
                await asyncio.to_thread(ipc_server.start)
                stack.push_async_callback(ipc_server.close)
                state = update_tx.read(update_tx.JOURNAL)
                healthy = {m for m, module in registry.modules.items() if not getattr(module, "registration_error", None)}
                if set(stores) != set(SCHEMAS) or not set(state["modules"]).issubset(healthy):
                    raise RuntimeError("Новая версия не открыла все ожидаемые хранилища или модули")
                await verify_update_start(profile, windows, stores, state)
                await start_modules()
                management.probe_nonce = None
                management.maintenance = False
            # A trial runtime starts before commit and can still see the result
            # of an earlier rollback. Read the coordinator's durable result now.
            management.updates = Updates(management, port)
            stack.push_async_callback(management.updates.close)
            management.updates.start()
            management.connect()
            if not candidate:
                if not headless:
                    await asyncio.to_thread(windows.open)
                await asyncio.to_thread(ipc_server.start)
                stack.push_async_callback(ipc_server.close)
            if not headless:
                management.components.start()
            logger.info("Runtime ready; SQLite %s", pysqlite3.sqlite_version)
            await serving
        finally:
            access.configure(set())
            management.closing = True
            server.should_exit = True
            await serving
            # A caller timeout must not tear down storage while its native operation is in flight.
            async with management.active:
                await asyncio.gather(*(task for _, task in management.transitions.values()))

    # AsyncExitStack has completed all provider stops, worker joins and Store.close.
    # A process exit or an expired PID alone cannot authorize switching packages.
    if management.update_exit:
        transaction, nonce, previous = management.update_exit
        stopped = all(registry.modules[name].state == "stopped"
                      and registry.modules[name].error in {None, error} for name, error in previous.items())
        if stopped:
            update_tx.write(transaction / "stopped", {"nonce": nonce})


async def verify_update_start(profile, windows, stores, state):
    from .version import application_version
    nonce = os.environ["MARVIN_UPDATE_PROBE"]
    if profile != update_tx.PROFILE or state["nonce"] != nonce or state["phase"] != "probe":
        raise RuntimeError("Неверная транзакция проверки запуска")
    txn = update_tx.WORK / state["id"]
    await asyncio.to_thread(windows.open)
    for _ in range(300):
        if (txn / "panel-ready").is_file() and windows.is_alive():
            break
        if not windows.is_alive() or (txn / "abort").exists():
            raise RuntimeError("Не запустилось окно Marvin")
        await asyncio.sleep(.1)
    else:
        raise RuntimeError("Окно не подтвердило готовность")
    update_tx.write(txn / "ready", dict(nonce=nonce, version=application_version(),
                                        revision=(update_tx.CURRENT / "REVISION.txt").read_text().strip(),
                                        schemas={name: store.db.execute("PRAGMA user_version").fetchone()[0]
                                                 for name, store in stores.items()}))
    for _ in range(900):
        if (txn / "abort").exists():
            raise RuntimeError("Установка отменена")
        if not update_tx.JOURNAL.exists():
            if update_tx.read(update_tx.WORK / "installed.json")["sha256"] == state["new"]["sha256"]:
                break
            raise RuntimeError("Обновление отозвано")
        await asyncio.sleep(.1)
    else:
        raise RuntimeError("Координатор не подтвердил установку")
    os.environ.pop("MARVIN_UPDATE_PROBE", None)


def default_profile(dev):
    from hashlib import sha256

    checkout = os.path.normcase(str(Path(__file__).resolve().parent))
    return (
        Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share"))
        / "Marvin"
        / ("dev-" + sha256(os.fsencode(checkout)).hexdigest()[:12] if dev else "user")
    )


def main():
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser()
    parser.add_argument("--dev", action="store_true")
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--status", action="store_true")
    actions.add_argument("--stop", action="store_true")
    actions.add_argument("--audit", type=int, metavar="AFTER_EVENT_ID")
    actions.add_argument("--module", nargs=2, metavar=("NAME", "on|off"))
    actions.add_argument("--restore", nargs=2, metavar=("DATABASE", "BACKUP_ID"))
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("invalid MCP port")
    managed = update_tx.installed()
    profile = (args.profile or (update_tx.PROFILE if managed and not args.dev else default_profile(args.dev))).resolve()
    if managed and (args.dev or profile != update_tx.PROFILE):
        parser.error("Установленная копия использует только собственный профиль")
    if profile.is_relative_to(update_tx.WORK) or (
        profile.is_relative_to(update_tx.PROFILE.parent) and (not managed or args.dev or profile != update_tx.PROFILE)
    ) or (args.dev and profile == default_profile(False).resolve()):
        parser.error("Установленный и dev-профили должны быть раздельными")
    if args.dev:
        os.environ["MARVIN_DEV_RUN"] = "1"
    app = QCoreApplication.instance() or QCoreApplication([])
    if managed:
        prepare_profile(update_tx.WORK)
    with update_tx.exclusive(update_tx.WORK / "entry.lock", 45000) if managed else nullcontext():
        if managed and profile == update_tx.PROFILE:
            if update_tx.JOURNAL.exists() and not os.environ.get("MARVIN_UPDATE_PROBE"):
                update_tx.restart_pending()
                return
            if os.environ.get("MARVIN_UPDATE_PROBE"):
                state = update_tx.read(update_tx.JOURNAL)
                if state["phase"] != "probe" or state["nonce"] != os.environ["MARVIN_UPDATE_PROBE"]:
                    raise ValueError("Неизвестный сеанс проверки")
                update_tx.require_databases(profile, state["databases"])
            update_tx.first_profile(default_profile(False))
        prepare_profile(profile)
        lock = QLockFile(str(profile / "runtime.lock"))
        lock.setStaleLockTime(0)
        acquired = False
        if args.audit is None and not (args.module or args.status or args.stop):
            acquired = lock.tryLock(0)
    if args.audit is not None:
        print(json.dumps(ipc.request(profile, "audit", cursor=args.audit)))
        return
    if args.module:
        name, mode = args.module
        if mode not in {"on", "off"}:
            parser.error("--module NAME on|off")
        print(
            json.dumps(ipc.request(profile, "module", name=name, running=mode == "on"))
        )
        return
    if args.status or args.stop:
        print(
            json.dumps(
                ipc.request(profile, "status" if args.status else "shutdown"),
                ensure_ascii=True,
            )
        )
        return
    if not acquired:
        if args.restore:
            raise ValueError("Перед восстановлением завершите Marvin")
        for attempt in range(30):
            try:
                ipc.request(profile, "status" if args.headless else "open_ui")
                return
            except (ConnectionError, FileNotFoundError):
                time.sleep(0.1)
        raise RuntimeError("Профиль занят, но runtime не ответил")
    try:
        handler = RotatingFileHandler(
            profile / "runtime.log", maxBytes=512000, backupCount=3, encoding="utf8"
        )
        logging.basicConfig(
            level=logging.INFO,
            handlers=[handler, logging.StreamHandler()],
            format="%(asctime)s %(levelname)s %(message)s",
        )
        if args.restore:
            name, backup = args.restore
            if name not in SCHEMAS or not re.fullmatch(
                "[0-9a-f]{32}|before-restore|before-v[1-9][0-9]*", backup
            ):
                parser.error("Укажите имя БД и ID резервной копии")
            with closing(Store(profile, name)) as store:
                store.restore(profile / "backups" / backup / store.path.name)
            logger.info("Restored %s", name)
        else:
            asyncio.run(run(profile, args.headless, args.port))
    finally:
        lock.unlock()
        del app
