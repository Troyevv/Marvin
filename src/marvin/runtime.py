"""Per-profile bootstrap shared by development and packaged entry points."""

import argparse
import asyncio
import json
import logging
import multiprocessing
import os
import re
import base64
import secrets
import socket
import sys
import threading
import time
from contextlib import AsyncExitStack, closing, nullcontext, suppress
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pysqlite3
import uvicorn
from PySide6.QtCore import QCoreApplication, QLockFile

from .updates import transaction as update_tx
from .updates.service import Updates
from .core import ipc, responsiveness as ui_trace
from .core.onboarding import ConnectionCommit, Onboarding, project_preview, recover_connection, user_profile
from .core.component import Components
from .core.connection_timing import clock_ms, mark, measure, recording
from .core.config import atomic_write, load, prepare_profile, repair_settings, save
from .core.discoveries import ProjectQuery, ProjectSelection, catalog_revision, project_page
from .core.history import History
from .core.jobs import Jobs
from uuid import uuid4
from .core.modules import EventBus, Registry
from .core.operations import Operations
from .core.storage import SCHEMAS, Outbox, PermissionJournal, Store, WalUnavailable
from .core.tunnel import Tunnel
from .mcp.access import LocalAccess
from .mcp.fixture import Fixture
from .mcp.listener import GatewayServer
from .mcp.probe import Probe, create_server
from .mcp.window import ProbeWindow
from .ui.panel import run_panel

logger = logging.getLogger(__name__)


class RuntimeFormatter(logging.Formatter):
    def format(self, record):
        # HTTPX renders the full redirect target. HTTPStatusError repeats it
        # in tracebacks, so sanitize the final text for both output handlers.
        return re.sub(r"(?i)(https?://[^\s?<>]+)\?[^\s<>]*", r"\1?[redacted]", super().format(record))


class PanelHost:
    durable_messages = True

    def __init__(self, profile, access):
        self.profile, self.access = profile, access
        self.opened = multiprocessing.get_context("spawn").Event()
        # Coalescing wake-up only. Data and commands still require the panel token.
        self.media_dirty = multiprocessing.get_context("spawn").Event()
        from .core.flight_feed import FlightFeed
        self.flight_feed = FlightFeed(multiprocessing.get_context("spawn"))
        self.current = self.observer = None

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
            # close() joined the prior panel and disarmed its generation.
            # Do not clear any pending policy revocation on a relaunch.
            self.access.restore_policy()
            self.access.capture_blocked.value = False
            self.access.panel_closing.value = False
            block = ui_trace.Block(context)
            args = (self.profile, self.focus, self.shutdown, self.panel_token, self.opened, self.media_dirty, self.flight_feed)
            self.current = ProbeWindow(self.access, ui_trace.panel_entry, (block, run_panel, args))
            if block is not None:
                self.observer = ui_trace.Observer(self.profile, block, self.current.process)
                self.observer.thread.start()

    def call(self, *args):
        if not self.is_alive():
            raise ValueError("source_unavailable")
        if args and args[0] == "system_file_read":
            if project_preview.get():
                grant, epoch, fields = args
                args = (grant, epoch, {**fields, "recipient": "Предпросмотр в Marvin перед передачей в OpenAI Codex"})
        return self.current.call(*args)

    def close(self):
        self.access.panel_closing.value = True
        self.access.configure(set())
        if self.observer:
            self.observer.stop.set()
            self.observer.thread.join()
            self.observer = None
        if self.current:
            self.shutdown.set()
            self.current.close(grace=12)
            self.current = None


class Management:
    def __init__(self, profile, server, windows, tunnel, registry, jobs):
        self.profile, self.server, self.windows = profile, server, windows
        self.tunnel, self.registry, self.jobs = tunnel, registry, jobs
        from .desktop.catalogue import Catalogue

        self.catalogue = Catalogue(profile)
        self.components = Components(profile)
        self.settings = load(profile)
        self.last_prune = 0
        self.dot_read_failure = None
        self.closing = False
        self.maintenance = False
        self.active_requests = 0
        self.probe_nonce = None
        self.pr_exit = None
        self.pr_retry = os.environ.pop("MARVIN_PR_RETRY", None)
        self.update_exit = None
        self.active = asyncio.Lock()
        self.readers = set()
        self.status_lock = asyncio.Lock()
        self.transitions = {}
        self.trial = None
        self.trial_cancel = threading.Event()
        self.trial_status = {}
        self.connection_timing = {}
        self.connecting = None
        self.cancel = threading.Event()
        self.wake_monitor = asyncio.Event()
        self.observed = None
        self.gateway_check = None
        self.gateway_lock = asyncio.Lock()

    def connect(self, *, verified=False):
        if self.settings.connect_at_start and not self.catalogue.connected_mode:
            self.cancel.clear()
            self.wake_monitor.clear()
            with recording(None):
                self.connecting = asyncio.create_task(self.supervise(verified))

    async def switch_mode(self, connected):
        if self.closing or self.maintenance or self.trial and not self.trial.done():
            raise ValueError("runtime_busy")
        marker = self.catalogue.path / "connected"
        if connected:
            from .core.config import atomic_write
            atomic_write(marker, b"1")
        else:
            marker.unlink(missing_ok=True)
        self.catalogue.connected_mode = connected
        self.windows.access.invalidate_tickets()
        if getattr(self, "requests", None):
            self.requests.server_mode(connected)
        # A standalone catalogue can switch routes without hosting HTTP.
        if self.server is not None:
            self.setup.local_ready = False
        if connected:
            await self.disconnect()
        else:
            if self.server is not None:
                await self.refresh_gateway()
            self.connect()

    async def supervise(self, verified=False):
        backoff = 2
        while not self.cancel.is_set():
            if not verified:
                await asyncio.to_thread(self.tunnel.start, self.settings, self.cancel)
            trial_start = self.connection_timing.get("runtime") if verified else None
            verified = False
            startup_delay = 0.3
            while not self.cancel.is_set():
                self.observed = await asyncio.to_thread(
                    self.tunnel.status, self.settings
                )
                if trial_start is not None:
                    if "first_poll_ms" in self.observed:
                        logger.info("First poll runtime=%d ms=%s", trial_start, self.observed["first_poll_ms"])
                    trial_start = None
                running = self.observed["process"] == "running"
                if self.observed["channel"] == "connected":
                    backoff = 2
                delay = 4 if running else backoff
                if running and self.observed["channel"] == "unknown":
                    delay = startup_delay
                    startup_delay = min(4, startup_delay * 2)
                else:
                    startup_delay = 4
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
        operations = self.jobs.operations if self.jobs is not None else None
        commands = operations.providers.get("windows_command") if operations else None
        if commands:
            await asyncio.to_thread(commands.stop_session)
        self.cancel.set()
        self.wake_monitor.set()
        if self.connecting:
            await self.connecting
            self.connecting = None
        await asyncio.to_thread(self.tunnel.stop)
        self.observed = None

    async def cancel_trial(self):
        if self.trial and not self.trial.done():
            self.trial_cancel.set()
            await self.trial

    async def check_connection(self, cmd):
        self.connection_timing = {"runtime": clock_ms(), "route": cmd.settings.route.mode}
        with recording(self.connection_timing):
            try:
                await Management.run_trial(self, cmd)
            except Exception:
                self.trial_status = {"state": "error", "message": "Не удалось проверить действующее подключение."}
            mark("finished")
        logger.info("Connection timing %s", json.dumps(self.connection_timing))

    async def run_trial(self, cmd):
        # The active configuration and DPAPI blob are untouched until a successful poll.
        changed_transport = (self.settings.route != cmd.settings.route
                             or self.settings.client_path != cmd.settings.client_path)
        committed = verified = False
        probe = None
        sealed = base64.b64decode(cmd.sealed_key, validate=True)
        if (self.settings == cmd.settings and getattr(self, "connecting", None) and not self.connecting.done()
                and self.observed and self.observed["channel"] == "connected"):
            self.trial_status = {"state": "checking", "stage": "Проверяем действующее соединение…"}
            child = self.tunnel.child
            if child and await asyncio.to_thread(self.tunnel.same_client, cmd.settings, sealed):
                state = await asyncio.to_thread(self.tunnel.status, cmd.settings)
                if (self.tunnel.child is child and state["channel"] == "connected" and not state["error"]
                        and state["client_readiness"] != "not_ready" and not self.trial_cancel.is_set()):
                    if (not await self.refresh_gateway() or self.trial_cancel.is_set()
                            or self.tunnel.child is not child or child.poll() is not None):
                        self.trial_status = {"state": "error", "message": "Проверка локального MCP Gateway не пройдена."}
                        return
                    self.observed = state
                    mark("reused")
                    self.trial_status = {"state": "succeeded"}
                    return
        self.tunnel.testing = True
        try:
            self.trial_status = {"state": "checking", "stage": "Останавливаем прежнее подключение…"}
            with measure("disconnect"):
                await self.disconnect()
            mark("stopped")
            self.trial_status = {"state": "checking", "route": cmd.settings.route.model_dump()}
            await asyncio.to_thread(self.tunnel.start, cmd.settings, self.trial_cancel, sealed)
            waiting = "Клиент запущен. Ждём подтверждения связи с OpenAI…"
            self.trial_status["stage"] = waiting
            until = time.monotonic() + 45
            proxy = None
            while not self.trial_cancel.is_set():
                state = await asyncio.to_thread(self.tunnel.status, cmd.settings, startup=True, proxy=proxy)
                self.observed = state
                if state["error"]:
                    raise ValueError(state["error"])
                self.trial_status["stage"] = state.get("stage") or waiting
                proxy = state.get("proxy")
                if probe is None:
                    # Local list_tools does not depend on the long poll. Tool calls
                    # remain blocked until both checks and publication succeed.
                    probe = asyncio.create_task(Management.verify_gateway(self))
                if state["channel"] == "connected":
                    mark("remote")
                    if "first_poll_ms" in state:
                        self.connection_timing["first_poll_ms"] = state["first_poll_ms"]
                    self.trial_status["stage"] = "Проверяем инструменты локального MCP Gateway…"
                    if not await probe or not self.gateway_ready():
                        raise ValueError("Проверка инструментов Marvin не прошла.")
                    break
                if probe.done():
                    if not probe.result():
                        raise ValueError("Проверка инструментов Marvin не прошла.")
                if time.monotonic() >= until:
                    if state.get("control_plane") == "unknown/starting":
                        raise ValueError(state.get("stage") or "Клиент не начал опрос OpenAI.")
                    raise ValueError("OpenAI не ответил. Проверьте интернет и выбранный маршрут.")
                await asyncio.sleep(0.3)
            if self.trial_cancel.is_set():
                raise ValueError("Проверка отменена.")
            self.trial_status["stage"] = "Сохраняем проверенные настройки…"
            mark("commit_begin")
            # Revoke old-recipient authorities before making a new identity durable.
            if self.settings.tunnel_id != cmd.settings.tunnel_id:
                if self.requests:
                    self.requests.reset()
                    self.requests.briefings.reset()
                    self.requests.proactive.reset()
                await asyncio.to_thread(self.windows.access.revoke_policy)
            entry = ConnectionCommit(settings=cmd.settings, sealed_key=cmd.sealed_key)
            await asyncio.to_thread(atomic_write, self.profile / "connection-commit.json", entry.model_dump_json().encode())
            committed = True
            await asyncio.to_thread(entry.publish, self.profile)
            mark("published")
            changed_route = self.settings.route != cmd.settings.route
            self.settings = cmd.settings
            codex = self.registry.modules.get("codex")
            if changed_route and hasattr(codex, "configure_route"):
                await codex.configure_route(self.settings.route, inherited=True)
            verified = True
            self.trial_status = {"state": "succeeded"}
        except Exception as exc:
            self.trial_status = {"state": "error", "message": str(exc) if isinstance(exc, ValueError)
                                 else "Не удалось завершить проверку. Повторите её или откройте диагностику."}
        finally:
            if probe is not None and not probe.done():
                probe.cancel()
                await asyncio.gather(probe, return_exceptions=True)
            elif probe is not None and not probe.cancelled():
                probe.exception()
            # Keep the verified child and its transport tag. Admission remains closed
            # through the local probe, recipient revocation and durable publication.
            if not verified:
                await asyncio.to_thread(self.tunnel.stop)
                self.observed = None
            self.tunnel.testing = False
            if verified:
                self.connect(verified=True)
            elif not committed and changed_transport:
                # Keep the last verified profile intact. Never silently launch a
                # different executable or route after rejecting an explicit edit.
                self.tunnel.user_disconnected = True
                self.trial_status["message"] = (
                    "Проверка не пройдена. Изменения не сохранены. Туннель остановлен. "
                    + self.trial_status.get("message", "Проверка прервана.")
                )
                if self.settings.tunnel_id == cmd.settings.tunnel_id:
                    self.trial_status.update(route=cmd.settings.route.model_dump(), client_path=cmd.settings.client_path)
            elif not committed:
                self.connect()

    async def verify_gateway(self):
        mark("gateway_begin")
        try:
            async with asyncio.timeout(5), self.gateway_lock:
                # A failed accept may coincide with the connection wizard.
                # Serialize publication so an older failure cannot undo recovery.
                self.setup.local_ready = await self.setup.probe(self.tunnel.port)
                return self.setup.local_ready
        except Exception as exc:
            self.setup.local_ready = False
            cause = exc
            while isinstance(cause, BaseExceptionGroup):
                cause = cause.exceptions[0]
            if isinstance(cause.__cause__, OSError):
                cause = cause.__cause__
            logger.warning("Gateway probe failed port=%s error=%s code=%s", self.tunnel.port,
                           type(cause).__name__, getattr(cause, "winerror", None))
            raise ValueError("Локальный MCP Gateway не ответил на проверку инструментов.") from exc
        finally:
            mark("gateway_end")

    async def refresh_gateway(self):
        try:
            return await self.verify_gateway()
        except ValueError:
            return False

    def recover_gateway(self):
        self.setup.local_ready = False
        if self.closing or self.maintenance or self.catalogue.connected_mode:
            return
        if not self.gateway_check or self.gateway_check.done():
            self.gateway_check = asyncio.create_task(self.check_recovery())

    async def check_recovery(self):
        ready = await self.refresh_gateway()
        logger.info("Gateway recovery pid=%d port=%d failures=%d ready=%s",
                    os.getpid(), self.tunnel.port, self.server.failures, self.gateway_ready())
        return ready

    def gateway_ready(self):
        return (self.server.started and self.server.accepting and not self.server.should_exit
                and not self.maintenance and not self.catalogue.connected_mode and self.setup.local_ready)

    def connection_view(self):
        # A save must not wait for the operations centre, history or module snapshots.
        tunnel = self.tunnel.describe(self.observed or self.tunnel.initial_status(self.settings))
        if self.tunnel.testing or (self.connecting and not self.observed):
            stage = self.trial_status.get("stage") or self.tunnel.stage or "Запускаем tunnel-client…"
            tunnel.update(channel="connecting", phase="connecting", stage=stage, retry_seconds=None)
        elif tunnel["channel"] == "connected" and not self.gateway_ready():
            tunnel.update(channel="degraded", phase="degraded", error="Локальный MCP Gateway недоступен.")
        onboarding = dict(self.setup.view(), local_ready=self.gateway_ready())
        return {"tunnel": tunnel, "connection_check": dict(self.trial_status), "onboarding": onboarding,
                "settings": self.settings.model_dump(), "connection_timing": dict(self.connection_timing)}

    async def configure(self, settings):
        if settings.tunnel_id != self.settings.tunnel_id:
            if getattr(self, "requests", None):
                self.requests.reset()
                self.requests.briefings.reset()
                self.requests.proactive.reset()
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

    def initiative_presentation(self, message):
        """Resolve overlay actions against their owners, independently of the visible queue page."""
        if not message or not (message.get("discovery_id") or message.get("event_id")):
            return {}
        engine = self.requests.proactive
        view = {"id": message["id"]}
        if did := message.get("discovery_id"):
            row = engine.service.store.run(lambda db: db.execute(
                "SELECT state, category, source FROM discovery_queue WHERE id=?", (did,)
            ).fetchone())
            view["finding_source"] = row["source"] if row else None
            view["finding_state"] = row["state"] if row else "unavailable"
            view["activity_category"] = row["category"] if row else None
        if oid := message.get("operation_id"):
            try:
                operation = self.jobs.operations.get(oid)
                if operation.digest == message.get("plan_digest"):
                    view["operation_state"] = operation.state
            except ValueError:
                pass
        if eid := message.get("event_id"):
            category = engine.service.store.run(lambda db: db.execute(
                "SELECT category FROM significant_events WHERE id=?", (eid,)
            ).fetchone())
            view["activity_category"] = category[0] if category else None
        if message.get("event_id") and message.get("related_task_id"):
            task = engine.delegation.lookup(message["event_id"])
            if task and task["task_id"] == message["related_task_id"]:
                view["task"] = {"state": task["state"], "finished": task["finished"]}
        return view

    async def dot_panel(self, cmd):
        briefings = self.requests.briefings
        engine = self.requests.proactive
        if cmd.action == "reject_receiver":
            for channel in (self.requests, briefings, engine):
                if channel.name == cmd.changes.get("event_name"):
                    channel.reject(cmd.key, cmd.changes.get("proposal_token"))
                    break
            else:
                raise ValueError("stale_target")
        if cmd.action == "permission_changed":
            grant = cmd.key
            if grant not in {self.requests.permission, engine.permission}:
                raise ValueError("invalid_argument")
            access = self.windows.access
            for channel in (self.requests, briefings, engine):
                if channel.permission != grant:
                    continue
                with access.lock:
                    live = bool(access.live[grant].value)
                    retained = bool(access.permanent[grant].value)
                if not (live or retained):
                    channel.reset()
                elif live:
                    channel.reconcile()
            briefings.wake.set()
            engine.signal()
            return {}
        if cmd.action == "discovery_archive" or (cmd.action == "discovery_defer" and cmd.changes.get("source") == "steam"):
            await asyncio.to_thread(engine.discoveries.decide, cmd.key, cmd.action.removeprefix("discovery_"), steam=True)
            return {}
        if cmd.action == "findings":
            return await asyncio.to_thread(engine.discoveries.findings, cmd.changes.get("source"), int(cmd.key or 0))
        if cmd.action == "github_projects":
            if self.registry.modules["dot"].state != "running":
                return {"state": "unavailable"}
            return await project_page(self.registry.modules, ProjectQuery.model_validate(cmd.changes))
        if cmd.action == "add_github_projects":
            selection = ProjectSelection.model_validate(cmd.changes)
            if self.registry.modules["dot"].state != "running" or catalog_revision(self.registry.modules) != selection.revision:
                raise ValueError("Подключение GitHub изменилось. Откройте список заново.")
            await asyncio.to_thread(engine.configure, {}, add_repositories=selection.repositories)
        if cmd.action == "connect_initiative":
            from .dot.proactive import CONNECTION_PROMPT
            status = engine.describe()
            if status["state"] not in {"registered", "approved", "verifying"} and not status["pending_url"]:
                await self.requests.submit(CONNECTION_PROMPT, initiative_setup=True)
        if cmd.action in {"discovery_defer","discovery_delete","discovery_send"}:
            await asyncio.to_thread(engine.discoveries.decide,cmd.key,cmd.action.removeprefix("discovery_"))
        if cmd.action == "initiative_settings":
            await asyncio.to_thread(engine.configure, cmd.changes)
        elif cmd.action == "approve_initiative":
            engine.approve(cmd.key, cmd.changes.get("proposal_token"))
        elif cmd.action == "forget_initiative":
            engine.reset()
        elif cmd.action == "follow_initiative":
            await self.requests.submit(cmd.changes.get("question",""), parent_event_id=cmd.key)
        elif cmd.action == "cancel_delegation":
            await engine.delegation.cancel(cmd.key)
        if cmd.action == "briefing_displayed":
            await asyncio.to_thread(self.dot.briefing_displayed, cmd.key)
            return {}
        if cmd.action == "briefing_noticed":
            await asyncio.to_thread(briefings.noticed, cmd.key)
            return {}
        if cmd.action == "request_history":
            return await asyncio.to_thread(self.dot.request_history, cmd.key)
        if cmd.action == "settings":
            await asyncio.to_thread(
                self.dot.configure, cmd.changes, on_restrict=self.windows.access.invalidate_tickets
            )
            if monitor := getattr(self.registry.modules["dot"], "local_monitor", None):
                monitor.wake.set()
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
                self.requests.approve(cmd.key, cmd.changes.get("proposal_token"))
            else:
                briefings.approve(cmd.key, cmd.changes.get("proposal_token"))
                briefings.wake.set()
        elif cmd.action == "forget_callback":
            self.requests.reset()
        elif cmd.action == "forget_briefing":
            briefings.reset()
        stage = "local_snapshot"
        try:
            data = await asyncio.to_thread(
                self.dot.local_snapshot, cmd.key if cmd.action == "read" else None,
                steam=self.registry.modules.get("steam") if self.registry.modules["dot"].state == "running" else None,
            )
            stage = "projection"
            result = await self.dot_projection(cmd, data)
        except Exception as exc:
            # Validation errors can contain private inputs. Never log the exception text.
            failure = (stage, type(exc).__name__)
            if self.dot_read_failure != failure:
                logger.warning("dot_panel stage=%s code=%s", *failure)
                self.dot_read_failure = failure
            raise
        self.dot_read_failure = None
        return result

    async def dot_projection(self, cmd, data):
        briefings = self.requests.briefings
        engine = self.requests.proactive
        ed = self.registry.modules.get("edgpt")
        data["sources"] = {
            "steam": data["steam"]["state"],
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
        monitor = getattr(self.registry.modules["dot"], "local_monitor", None)
        data["local_monitor"] = (monitor.snapshot(data["preferences"]["monitoring"]) if monitor else
                                 {"state": "stopped", "last_sample_at": None, "failed_sources": []})
        for source in data["local_monitor"]["failed_sources"]:
            data["sources"][source] = "degraded"
        data["briefing_subscription"] = briefings.describe()
        data["initiative"] = await asyncio.to_thread(engine.snapshot)
        data["initiative"]["github_project_revision"] = catalog_revision(self.registry.modules)
        data["initiative"]["discoveries"] = await asyncio.to_thread(engine.discoveries.page,
                                                               int(cmd.key) if cmd.action=="discovery_page" else 0)
        if cmd.action in {"discovery_details","discovery_send","discovery_defer"}:
            data["initiative"]["selected_discovery"] = await asyncio.to_thread(engine.discoveries.details,cmd.key)
        data["initiative"]["subscription"] = engine.describe()
        before = int(cmd.key) if cmd.action == "initiative_page" else 0
        if not 0 <= before < 2**63:
            raise ValueError("invalid_argument")
        data["initiative"]["operations"] = await asyncio.to_thread(
            self.jobs.operations.center, False, before,
            pending_only=cmd.changes.get("pending_only") is True and cmd.action in {"read", "initiative_page"},
        )
        data["initiative"]["pending_operations"] = (
            data["initiative"]["operations"] if cmd.changes.get("pending_only") and cmd.action in {"read", "initiative_page"}
            else await asyncio.to_thread(self.jobs.operations.center, False, pending_only=True)
        )
        data["generation"] = await asyncio.to_thread(briefings.snapshot)
        if getattr(briefings, "family_active", False):
            briefings.project_family(data, cmd.key if cmd.action == "read" else None)
        data["registration"] = list(self.requests.diagnostics)
        data["tunnel_version"] = (self.observed or {}).get("client_version")
        data["callback_route"] = self.settings.route.mode
        data.update(self.requests.describe())
        try:
            self.requests.check("dot_read")
            data["gateway_read_available"] = True
        except ValueError:
            data["gateway_read_available"] = False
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
        # Event waits must never hold the management gate or delay revocation.
        if cmd.op == "game_assistant":
            return await self.dispatch(cmd)
        queued = ui_trace.ms()
        async def dispatch():
            ui_trace.mark("admit", queued, depth=len(self.readers))
            admitted = ui_trace.ms()
            try:
                return await self.dispatch(cmd)
            finally:
                ui_trace.mark("dispatch", admitted)

        # FIFO admission. A writer keeps the gate while draining previous
        # reads. Concurrent status builders could both prune, so serialize them.
        async with self.active:
            if self.closing or self.maintenance and cmd.op not in {"status", "update_action"}:
                raise ValueError("runtime_stopping")
            if not ipc.read_only(cmd.op, getattr(cmd, "action", None)):
                if self.readers:
                    await asyncio.wait(self.readers)
                if self.closing or self.maintenance and cmd.op != "update_action":
                    raise ValueError("runtime_stopping")
                return await dispatch()
            done = asyncio.get_running_loop().create_future()
            self.readers.add(done)
        try:
            if cmd.op == "status":
                async with self.status_lock:
                    if self.closing:
                        raise ValueError("runtime_stopping")
                    return await dispatch()
            return await dispatch()
        finally:
            self.readers.remove(done)
            done.set_result(None)

    def update_blocker(self, *, owns_request=False):
        if getattr(self, "assistant", None) and self.assistant.busy:
            return "вопрос игрового ассистента"
        if (self.active.locked() and not owns_request) or getattr(self, "readers", None) or self.transitions or self.active_requests:
            return "активный запрос Marvin"
        if self.trial and not self.trial.done():
            return "проверка подключения Marvin"
        if (self.profile / "connection-commit.json").exists():
            return "требуется перезапуск для завершения сохранения подключения"
        if self.components.worker and self.components.worker.is_alive():
            return "установка машинного компонента"
        sensors = getattr(self.registry.modules.get("system"), "sensor_package", None)
        if sensors and sensors.task and not sensors.task.done():
            return "установка компонента аппаратных датчиков"
        if self.requests:
            owners = (self.requests, self.requests.briefings, self.requests.proactive)
            briefing = self.requests.briefings.snapshot()
            if (briefing.get("state") in {"retry", "sending", "delivered", "running"} and briefing.get("expires", 0) > time.time()
                    or any(owner.jobs or any(ticket[1] > time.time() for ticket in owner.tokens.values()) for owner in owners)):
                return "ответ или доставка Dot"
        codex = self.registry.modules.get("codex")
        if getattr(codex, "active", None):
            return "активная задача Codex"
        setup_job = getattr(getattr(codex, "setup", None), "job", None)
        if setup_job and not setup_job.done():
            return "настройка Codex"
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

    async def configure_module(self, name, running, temporary):
        try:
            transition = self.registry.temporary if temporary else self.registry.configure
            await transition(name, running)
        except Exception as exc:
            module = self.registry.modules[name]
            self.windows.access.module(name, False)
            module.state, module.error = "degraded", type(exc).__name__
            logging.getLogger(__name__).exception("Module transition failed: %s", name)
        finally:
            self.transitions.pop(name, None)

    def module_status(self, module):
        status = self.registry.health(module)
        status["paused"] = module.manifest.name in self.registry.paused
        pending = self.transitions.get(module.manifest.name)
        if pending:
            status["state"] = "starting" if pending[0] else "stopping"
        return status

    async def dispatch(self, cmd):
        if getattr(cmd, "panel_token", None) is not None:
            if not self.windows.is_alive():
                raise ValueError("permission_denied")
            if not secrets.compare_digest(cmd.panel_token, self.windows.panel_token):
                from .pr_testing.session import retry_allowed
                if cmd.op != "pr_handoff" or not retry_allowed(cmd.panel_token, self.pr_retry):
                    raise ValueError("permission_denied")
        if cmd.op == "game_assistant":
            return await self.assistant.command(cmd)
        if cmd.op.startswith("codex_"):
            codex = self.registry.modules.get("codex")
            if not hasattr(codex, "connection_view"):
                raise ValueError("source_unavailable")
        if cmd.op in {"check_connection", "configure", "disconnect"} and (
                self.catalogue.connected_mode or self.catalogue.action):
            raise ValueError("Завершите проверку подключения и переключитесь на прямой резерв.")
        match cmd.op:
            case "server_phone" | "server_transfer" | "server_mode" | "server_rename" | "server_revoke" | "server_pair_begin" | "server_pair_quick" | "server_pair_inspect" | "server_pair_confirm" | "server_forget" | "server_catalogue" | "server_refresh" | "server_portal":
                if not getattr(cmd, "panel_token", None):
                    raise ValueError("permission_denied")
                return await self.catalogue.command(cmd)
            case "pr_handoff":
                from .pr_testing.session import ACTIVE, ROOT

                if not self.updates.enabled or not ACTIVE.exists() or update_tx.read(ACTIVE)["id"] != cmd.session:
                    raise ValueError("Нет активного сеанса приёмки")
                busy = self.update_blocker(owns_request=True)
                if busy or self.updates.view["phase"] in {"preflight", "download", "verify", "prepare", "waiting", "install"} or update_tx.JOURNAL.exists():
                    raise ValueError("Переключение отложено: " + (busy or "идёт обновление"))
                self.pr_exit = (ROOT / (cmd.session + ".stopped"),
                                {k: v.error for k, v in self.registry.modules.items() if v.state == "running"})
                self.maintenance = self.closing = self.server.should_exit = True
                return {"port": self.tunnel.port, "stores": list(self.jobs.stores)}
            case "update_action":
                self.updates.action(cmd.action, cmd.value)
                return {}
            case "dot_panel":
                if not self.dot:
                    raise ValueError("source_unavailable")
                return await self.dot_panel(cmd)
            case "open_ui":
                await asyncio.to_thread(self.windows.open)
                if getattr(self, "requests", None):
                    self.requests.proactive.signal()
                self.components.start()
            case "component_retry":
                self.components.start(retry=True)
            case "connection_status":
                return self.connection_view()
            case "status":
                await asyncio.to_thread(self.windows.journal.record)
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
                center = await asyncio.to_thread(self.jobs.operations.center, True)
                counts = await asyncio.to_thread(self.jobs.dashboard_counts)
                last_diagnostic = getattr(self.registry.modules.get("system"), "dashboard_snapshot", None)
                modules = [self.module_status(m) for m in self.registry.modules.values()]
                ui_pid = self.windows.current.process.pid if self.windows.is_alive() else None
                listening = self.gateway_ready()
                retention = await asyncio.to_thread(history.settings)
                view = self.connection_view()
                if self.observed is None and not self.tunnel.testing and not self.connecting:
                    view["tunnel"] = await asyncio.to_thread(self.tunnel.status, self.settings)
                tunnel = view["tunnel"]
                return {
                    "updates": self.updates.snapshot(listening or self.catalogue.connected_mode, bool(ui_pid), modules, tunnel),
                    "retention": retention,
                    "storage": sizes,
                    **view,
                    "server_connected": self.catalogue.connected_mode,
                    "server_state": self.catalogue.state,
                    "server_generation": self.catalogue.generation,
                    "pid": os.getpid(),
                    "ui_pid": ui_pid,
                    "sqlite": pysqlite3.sqlite_version,
                    "last_call": getattr(self.windows, "last_call", None),
                    "mcp": "listening" if listening else "starting",
                    "modules": modules,
                    "counts": dict(counts, pending=center["pending"]),
                    "system_snapshot": await asyncio.to_thread(last_diagnostic) if last_diagnostic else None,
                    "jobs": await asyncio.to_thread(self.jobs.recent),
                    "helper": self.components.status(),
                    "policy_problem": self.windows.access.policy_problem,
                    "action_center": center,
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
            case "edgpt_engineering" | "edgpt_plan":
                module = self.registry.modules.get("edgpt")
                def available():
                    if not module or module.state != "running":
                        raise ValueError("source_unavailable")
                available()
                if cmd.op == "edgpt_plan":
                    from .edgpt.planning import command
                    return await asyncio.to_thread(command, module, cmd, available)
                from .edgpt.engineering.command import run
                return await asyncio.to_thread(run, module.engineering, cmd, available)
            case "edgpt_station_search":
                module = self.registry.modules.get("edgpt")
                if not module or module.state != "running":
                    raise ValueError("source_unavailable")
                return await module.galaxy.command(cmd)
            case "gaming":
                module = self.registry.modules.get("gaming")
                if not module or module.state != "running":
                    raise ValueError("source_unavailable")
                return await asyncio.to_thread(module.command, cmd)
            case "steam":
                from .pr_testing.isolation import is_test_profile
                if not cmd.panel_token and not is_test_profile(self.profile):
                    raise ValueError("permission_denied")
                module = self.registry.modules.get("steam")
                if not module or module.state != "running":
                    raise ValueError("source_unavailable")
                return await module.command(cmd)
            case "media":
                if not getattr(self, "media", None):
                    return {"error": "Хранилище музыки недоступно."}
                return await self.media.handle(cmd)
            case "edgpt_cockpit":
                module = self.registry.modules.get("edgpt")
                if not hasattr(module, "read_cockpit"):
                    return {"version": 1, "revision": 0, "context": "", "cards": [], "reset": True}
                reply = await asyncio.to_thread(module.read_cockpit, cmd)
                if "flight" in reply and hasattr(module, "galaxy"):
                    module.galaxy.guidance.attach(reply["flight"])
                return reply
            case "file_analysis":
                from .system.panel import analysis_view
                system = self.registry.modules.get("system")
                if not system or system.state != "running":
                    raise ValueError("source_unavailable")
                if cmd.elevated:
                    from .system.analysis_uac import local_view
                    return await local_view(system.files, cmd, self.windows)
                return await analysis_view(system, cmd)
            case "system_sensor_component":
                system = self.registry.modules.get("system")
                if not system or system.state != "running":
                    raise ValueError("source_unavailable")
                if cmd.action != "status":
                    system.check("temperatures")
                return await system.sensor_package.command(cmd.action)
            case "system_monitor" | "system_monitor_setting":
                module = self.registry.modules.get("system")
                if not module or module.state != "running":
                    raise ValueError("source_unavailable")
                monitor = module.monitor
                if cmd.op == "system_monitor_setting":
                    monitor.configure(cmd.category, cmd.enabled)
                    return {"settings": dict(monitor.settings)}
                if cmd.page == "settings":
                    return {"settings": dict(monitor.settings)}
                if cmd.page == "history":
                    return await monitor.history(cmd.period, cmd.query)
                return monitor.dashboard(cmd.period)
            case "system_inspection" | "local_file_action":
                from .system.panel import inspect, file_action
                system = self.registry.modules.get("system")
                if not system or system.state != "running":
                    raise ValueError("source_unavailable")
                return await (inspect(system, cmd) if cmd.op == "system_inspection" else file_action(system, cmd))
            case "game_projection":
                module = self.registry.modules.get("edgpt")
                if cmd.tab == 5 and module:
                    return module.read_sources()
                if not module or module.state != "running":
                    raise ValueError("source_unavailable")
                epoch = self.windows.access.require("edgpt_game")
                from .edgpt.panel import project
                page = await asyncio.to_thread(project, module.game, cmd.tab, cmd.offset, cmd.period, cmd.query, cmd.material_type)
                self.windows.access.require("edgpt_game", epoch)
                return page
            case "system_control_targets" | "system_lifecycle_plan":
                service = getattr(self.registry.modules.get("system"), "lifecycle", None)
                if service is None:
                    raise ValueError("source_unavailable")
                if cmd.op == "system_control_targets":
                    if cmd.live and cmd.kind == "processes":
                        return await service.process_page(cmd.query, cmd.offset, cmd.order)
                    page = await service.page(cmd.kind, cmd.query, cmd.offset, cmd.snapshot, panel=True)
                    return page if isinstance(page, dict) else page.model_dump(mode="json")
                plan = await asyncio.to_thread(service.prepare, cmd.key, cmd.method, cmd.target_id)
                return {"id": plan.plan.operation_id}
            case "cleanup_targets":
                def read_targets():
                    op=self.jobs.operations.get(cmd.id,remote=True)
                    if op.digest!=cmd.digest or op.plan.action!="file_changes":
                        raise ValueError("conflict")
                    return self.jobs.operations.providers[op.plan.action].targets(op.plan,cmd.offset)
                return await asyncio.to_thread(read_targets)
            case "file_scope_revoke" | "file_fixed_list" | "file_fixed_confirm":
                system = self.registry.modules.get("system")
                if not system or system.state != "running":
                    raise ValueError("source_unavailable")
                scope = system.files.scope
                if cmd.op == "file_fixed_list":
                    return {"paths":await asyncio.to_thread(scope.fixed_disks)}
                if cmd.op == "file_scope_revoke":
                    await asyncio.to_thread(scope.revoke,cmd.id)
                else:
                    await asyncio.to_thread(scope.confirm_fixed,cmd.paths)
                return {"scopes":scope.list()}
            case "file_folder":
                system = self.registry.modules.get("system")
                if not system or system.state != "running":
                    raise ValueError("source_unavailable")
                await asyncio.to_thread(system.files.scope.select, cmd.path)
                return {"folder": cmd.path}
            case "journal_folder":
                await self.registry.set_journal_folder(Path(cmd.path))
            case "panel_events":
                if cmd.media_mixer and getattr(self, "media", None):
                    self.media.mixing_until = time.monotonic()+3
                commands = self.jobs.operations.providers.get("windows_command")
                categories = []
                if getattr(self, "dot", None) and not cmd.watch_id:
                    try:
                        self.windows.access.require("dot_notify")
                        categories = await asyncio.to_thread(
                            self.dot.notification_categories
                        )
                        categories.extend(await asyncio.to_thread(self.requests.proactive.discoveries.visible))
                        self.windows.access.require("dot_proactive")
                        categories.extend(await asyncio.to_thread(self.requests.proactive.visible_categories))
                        from .dot.server_findings import visible
                        categories.extend(await asyncio.to_thread(visible, self.requests.proactive))
                    except ValueError:
                        pass
                history = History(self.jobs.core)
                message = await asyncio.to_thread(history.message, cmd.watch_id, cmd.revision if cmd.watch_id else None,
                                                  cmd.state, cmd.resume, categories, cmd.pending_receipts)
                reference = message
                if not reference and cmd.watch_id and cmd.watch_id.startswith("notify:"):
                    reference = await asyncio.to_thread(history.initiative_reference, cmd.watch_id)
                initiative_view = await asyncio.to_thread(self.initiative_presentation, reference) if reference else {}
                return {
                    **({"activity": self.jobs.activity.since(cmd.activity_epoch, cmd.activity_cursor)}
                       if cmd.activity_cursor is not None else {}),
                    "media_revision": getattr(getattr(self, "media", None), "revision", -1),
                    "server_files": self.catalogue.transfers.view() if getattr(self, "catalogue", None) else {},
                    "command_session": await asyncio.to_thread(commands.session_state)
                        if commands and commands.session else {},
                    "pending": await asyncio.to_thread(
                        self.jobs.operations.pending, cmd.review_id, local_details=True
                    ),
                    "message": message,
                    "initiative_view": initiative_view,
                    "resumed": cmd.resume,
                    "desktop": {
                        "phase": self.windows.desktop.phase,
                        "current": dict(self.windows.desktop.current),
                        "history": [{k: v for k, v in entry.items() if k != "metadata"}
                                    for entry in list(self.windows.desktop.recent)[:8]],
                    },
                    "dot_proposals": {channel.name: channel.proposal_until for channel in
                        (self.requests, self.requests.briefings, self.requests.proactive) if channel.pending_url and channel.proposal_until > time.monotonic()}
                        if getattr(self, "requests", None) else {},
                    "briefing_ready": await asyncio.to_thread(self.requests.briefings.notice)
                        if getattr(self, "requests", None) and self.registry.modules["dot"].state == "running" else {},
                }
            case "edgpt_notebook":
                module = self.registry.modules.get("edgpt")
                if not hasattr(module, "read_notebook"):
                    raise ValueError("source_unavailable")
                return await asyncio.to_thread(module.read_notebook, cmd.text, cmd.archived, cmd.cursor)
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
                return await asyncio.to_thread(self.jobs.operations.local_details, cmd.id)
            case "operation_rollback":
                epoch = self.windows.access.require("operations")
                result = await asyncio.to_thread(
                    self.jobs.operations.rollback, cmd.id, uuid4().hex, epoch
                )
                return result.model_dump(mode="json")
            case "configure":
                await self.cancel_trial()
                await self.configure(cmd.settings)
            case "disconnect":
                await self.cancel_trial()
                if getattr(self, "requests", None):
                    self.requests.reset()
                    self.requests.briefings.reset()
                    self.requests.proactive.reset()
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
            case "module" | "module_pause":
                temporary = cmd.op == "module_pause"
                module = self.registry.modules.get(cmd.name)
                if module is None:
                    raise ValueError("unsupported")
                previous = self.transitions.get(cmd.name)
                if previous:
                    if previous[:2] == (cmd.running, temporary) and not cmd.wait:
                        return self.module_status(module)
                    await asyncio.shield(previous[2])
                self.registry.check_transition(cmd.name, cmd.running, temporary=temporary)
                if (cmd.running and module.manifest.preserve_grants_on_disable
                        and not cmd.panel_token and self.windows.access.has_saved_grants(cmd.name)):
                    # The legacy generic IPC switch is usable for an unprivileged module,
                    # but restoring saved authority is an action of the local panel.
                    raise ValueError("permission_denied")
                if not getattr(cmd, "wait", True):
                    if not cmd.running:
                        self.windows.access.module(cmd.name, False)
                    task = asyncio.create_task(self.configure_module(cmd.name, cmd.running, temporary))
                    self.transitions[cmd.name] = (cmd.running, temporary, task)
                    return self.module_status(module)
                transition = self.registry.temporary if temporary else self.registry.configure
                await transition(cmd.name, cmd.running)
                return self.module_status(module)
            case "command_session_stop" | "command_session_extend":
                commands = self.jobs.operations.providers.get("windows_command")
                if not commands:
                    raise ValueError("unsupported")
                if cmd.op == "command_session_extend":
                    await asyncio.to_thread(commands.extend_session, cmd.id, cmd.revision, cmd.minutes)
                else:
                    await asyncio.to_thread(commands.session_state, stop=cmd.id)
            case "operation_decide":
                await asyncio.to_thread(
                    self.jobs.operations.decide, cmd.id, cmd.digest, cmd.allow,
                    start_session=cmd.start_session, minutes=cmd.minutes,
                )
                self.jobs.wake.set()
            case "job_start":
                id_ = await asyncio.to_thread(self.jobs.submit, cmd.kind, cmd.key)
                self.jobs.wake.set()
                return {"task_id": id_}
            case "check_connection":
                if (self.profile / "connection-commit.json").exists():
                    raise ValueError("Перезапустите Marvin для завершения сохранения подключения.")
                if self.trial and not self.trial.done():
                    raise ValueError("Проверка уже выполняется.")
                if cmd.previous_id != self.settings.tunnel_id or not cmd.settings.tunnel_id or not cmd.settings.connect_at_start:
                    raise ValueError("Параметры подключения изменились. Откройте настройку ещё раз.")
                self.trial_status = {"state": "checking"}
                self.trial_cancel.clear()
                self.trial = asyncio.create_task(self.check_connection(cmd))
                return {"state": "checking"}
            case "onboarding":
                if cmd.action == "restart":
                    await asyncio.to_thread(self.setup.restart)
                if cmd.action in {"probe", "local"}:
                    if not await self.refresh_gateway():
                        raise ValueError("Сервер Marvin не ответил. Повторите проверку.")
                if cmd.action == "confirm":
                    if self.tunnel.check_result != "succeeded":
                        raise ValueError("Сначала получите ответ Marvin в чате.")
                    if not self.gateway_ready():
                        raise ValueError("Локальный MCP Gateway недоступен.")
                    await asyncio.to_thread(self.setup.save, "ready", "connected")
                elif cmd.action == "local":
                    self.trial_cancel.set()
                    await asyncio.to_thread(self.setup.save, "ready", "local")
                elif cmd.action in {"visit", "pause"}:
                    await asyncio.to_thread(self.setup.save, cmd.step, "paused" if cmd.action == "pause" else "active")
                    if cmd.action == "pause":
                        self.trial_cancel.set()
                    if cmd.action == "visit" and cmd.step == "test":
                        self.tunnel.begin_check()
                return self.setup.view()
            case "job_get":
                job = await asyncio.to_thread(self.jobs.get, cmd.id)
                if job["kind"] == "system_file_analysis":
                    system = self.registry.modules.get("system")
                    if system and system.state == "running":
                        with suppress(OSError,ValueError):
                            job["scan_progress"] = await asyncio.to_thread(system.files.measurements, cmd.id)
                return job
            case "codex_setup":
                if codex.state != "running":
                    raise ValueError("Включите модуль Codex.")
                setup = codex.setup
                if cmd.action in {"install", "login", "preview"}:
                    setup.start(cmd.action, getattr(self.registry.modules.get("system"), "files", None), cmd.path)
                elif cmd.action == "open_login":
                    return {"url": setup.login_url or ""}
                elif cmd.action == "cancel":
                    await setup.stop()
                elif cmd.action in {"select", "remove"}:
                    await setup.select(cmd.path, cmd.action == "remove")
                elif cmd.action == "repeat_test":
                    return await setup.submit(cmd.key, retry_of=cmd.key)
                elif cmd.action in {"test", "send"}:
                    return await setup.submit(cmd.key, cmd.key if cmd.action == "send" else "")
                elif cmd.action == "discard":
                    setup.preview = None
                return {}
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
        port = listener.getsockname()[1]
        if not os.environ.get("MARVIN_UPDATE_PROBE"):
            await asyncio.to_thread(recover_connection, profile)
        installed = user_profile(profile)
        from .pr_testing.isolation import is_test_profile
        if installed or is_test_profile(profile):
            os.environ.pop("CONTROL_PLANE_API_KEY", None)
        setup = Onboarding(profile, first_open=installed and not os.environ.get("MARVIN_UPDATE_PROBE"))
        from .system.file_analytics_migration import preflight_legacy_index, retire_legacy_index, cleanup_retired_index
        await asyncio.to_thread(preflight_legacy_index, profile)
        stores = {}
        for name in SCHEMAS:
            try:
                stores[name] = Store(profile, name)
            except (pysqlite3.Error, OSError, ValueError, WalUnavailable) as exc:
                if name == "core":
                    raise
                logger.error(
                    "Module storage unavailable: %s (%s)", name, type(exc).__name__
                )
            else:
                stack.callback(stores[name].close)
        if "system" in stores:
            await asyncio.to_thread(retire_legacy_index, stores["system"], profile)
            if not os.environ.get("MARVIN_UPDATE_PROBE") and not update_tx.JOURNAL.exists():
                await asyncio.to_thread(cleanup_retired_index, profile)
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
        from .core.initiative import review
        operations.review_observation = review
        jobs.operations = operations
        for module in registry.modules.values():
            if bind := getattr(module, "bind_operations", None):
                bind(operations)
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
        if requests and (profile / "server-catalogue" / "connected").exists():
            requests.server_mode(True)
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
            if management.maintenance or management.catalogue.connected_mode:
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

        server = GatewayServer(
            uvicorn.Config(
                protected_app, log_level="warning", access_log=False, timeout_graceful_shutdown=4
            ), listener
        )
        edgpt = registry.modules.get("edgpt")
        if hasattr(edgpt, "flight_feed"):
            edgpt.flight_feed = windows.flight_feed
        saved = await asyncio.to_thread(registry.settings)
        async def start_modules():
            await jobs.start()
            stack.push_async_callback(jobs.stop)
            for name in registry.modules:
                await registry.change(name, saved.get(name, access.catalog.modules[name].default_enabled))
                stack.push_async_callback(registry.change, name, False)
            # The local rule belongs to the device session, including boots
            # with the optional Dot module disabled. Stop it before its stores.
            if monitor := getattr(dot_module, "local_monitor", None):
                monitor.start()
                stack.push_async_callback(monitor.close)

        candidate = os.environ.get("MARVIN_UPDATE_PROBE")
        if not candidate:
            await start_modules()
        tunnel = Tunnel(profile, port, os.environ.pop("CONTROL_PLANE_API_KEY", ""))
        windows.tunnel = tunnel
        from .core.activity import Activity
        tunnel.activity = jobs.activity = Activity()
        management = Management(profile, server, windows, tunnel, registry, jobs)
        management.probe_nonce = candidate
        management.maintenance = bool(candidate)
        management.dot, management.requests = dot, requests
        from .desktop.assistant import Assistant
        management.assistant = windows.desktop.assistant = Assistant(
            windows.desktop, registry.modules, requests, gateway
        )
        stack.push_async_callback(management.assistant.close)
        management.catalogue.bind(stores["core"], gateway, management.switch_mode)
        if dot:
            dot.server_source = management.catalogue.server_edition
        if requests:
            requests.proactive.server_source = management.catalogue.dot_watch
            management.catalogue.watch_changed = requests.proactive.signal
            requests.proactive.operations = jobs.operations
            jobs.operations.proposal_check = requests.proactive.check_proposal
            requests.proactive.codex = registry.modules.get("codex")
            requests.route = requests.briefings.route = requests.proactive.route = lambda: management.settings.route
        stack.push_async_callback(management.disconnect)
        management.setup = setup
        management.components.explicit_install = installed and setup.progress.mode != "existing"
        stack.push_async_callback(management.cancel_trial)
        ipc_server = ipc.Server(profile, management.handle)
        serving = asyncio.create_task(server.serve_gateway(management.recover_gateway))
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
                await asyncio.to_thread(cleanup_retired_index, profile)
                await start_modules()
                management.probe_nonce = None
                management.maintenance = False
            if not management.catalogue.connected_mode:
                await management.refresh_gateway()
            # A trial runtime starts before commit and can still see the result
            # of an earlier rollback. Read the coordinator's durable result now.
            if "media" in stores:
                from .media.service import Media
                steam = registry.modules.get("steam")
                management.media = Media(stores["media"], windows.media_dirty, getattr(steam, "local_game", None))
                management.media.start()
                stack.push_async_callback(management.media.close)
            management.updates = Updates(management, port)
            stack.push_async_callback(management.updates.close)
            management.updates.start()
            if requests and getattr(dot_module, "local_monitor", None):
                from .core.initiative import Lifecycle
                dot_module.local_monitor.lifecycle = Lifecycle(management)
                dot_module.local_monitor.signal = requests.proactive.signal
            management.connect()
            stack.push_async_callback(management.catalogue.stop)
            management.catalogue.start()
            if candidate:
                # Reuse the panel's existing open request only when full status
                # is available. Probe replies intentionally contain no modules.
                windows.focus.set()
            if not candidate:
                # A published endpoint also signals that saved permissions can be
                # checked against a live panel process (Probe.check).
                if not headless:
                    await asyncio.to_thread(windows.open)
                await asyncio.to_thread(ipc_server.start)
                stack.push_async_callback(ipc_server.close)
            if not headless and requests:
                requests.proactive.signal()
            if not headless:
                management.components.start()
            logger.info("Runtime started pid=%d port=%d gateway_ready=%s SQLite %s",
                        os.getpid(), port, management.gateway_ready(), pysqlite3.sqlite_version)
            await serving
        finally:
            access.configure(set())
            management.closing = True
            server.should_exit = True
            if management.gateway_check:
                management.gateway_check.cancel()
                await asyncio.gather(management.gateway_check, return_exceptions=True)
            await serving
            # A caller timeout must not tear down storage while its native operation is in flight.
            async with management.active:
                if management.readers:
                    await asyncio.wait(management.readers)
                await asyncio.gather(*(task for _, _, task in management.transitions.values()))

    # AsyncExitStack has completed all provider stops, worker joins and Store.close.
    # A process exit or an expired PID alone cannot authorize switching packages.
    if management.pr_exit:
        marker, previous = management.pr_exit
        if all(registry.modules[name].state == "stopped" and registry.modules[name].error in {None, error}
               for name, error in previous.items()):
            marker.touch()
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
    # The previous release owns the updater. Keep the boundaries in this transaction;
    # only a committed transaction nominated by last.json may present them.
    preferences = update_tx.WORK / "preferences.json"
    try:
        channel = update_tx.read(preferences).get("channel") if preferences.exists() else None
    except (OSError, ValueError):
        channel = None
    update_tx.write(txn / "news.json", dict(previous=state["old"]["version"], sha256=state["new"]["sha256"],
                                            channel=channel if channel in ("Preview", "Stable") else "Stable"))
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
    from .dev_profiles import branch_profile, profile_home

    if dev:
        checkout = (
            os.environ.get("MARVIN_DEV_CHECKOUT") or Path(__file__).resolve().parents[2]
        )
        return branch_profile(checkout)
    return profile_home() / "user"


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
    actions.add_argument("--dev-profile-info", action="store_true")
    actions.add_argument(
        "--export-dev-seed",
        nargs=2,
        type=Path,
        metavar=("SOURCE_PROFILE", "NEW_BACKUP"),
    )
    actions.add_argument("--init-dev-profile", type=Path, metavar="BACKUP")
    args = parser.parse_args()
    if (
        args.dev_profile_info or args.export_dev_seed or args.init_dev_profile
    ) and not args.dev:
        parser.error("Эти команды доступны только для профилей разработки (--dev)")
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
    # Older supervisors could inherit a completed update from the panel.
    # An active installed journal is still validated under entry.lock below.
    if os.environ.get("MARVIN_UPDATE_PROBE"):
        if not managed:
            os.environ.pop("MARVIN_UPDATE_PROBE")
        else:
            try:
                update_tx.JOURNAL.stat()
            except FileNotFoundError:
                os.environ.pop("MARVIN_UPDATE_PROBE")
    from .updates.admin import handoff
    if handoff(args, profile, managed):
        return
    if args.dev:
        os.environ["MARVIN_DEV_RUN"] = "1"
    app = QCoreApplication.instance() or QCoreApplication([])
    if args.dev:
        from . import dev_profiles

        if args.export_dev_seed:
            dev_profiles.export_seed(*args.export_dev_seed)
            print("Создана согласованная копия:", args.export_dev_seed[1].resolve())
            return
        profile = dev_profiles.dev_destination(profile)
        if args.dev_profile_info:
            print(
                json.dumps(
                    {
                        "profile": str(profile),
                        "previous": str(dev_profiles.legacy_profile()),
                        "installed": str(update_tx.PROFILE if update_tx.PROFILE.exists() else default_profile(False)),
                    },
                    ensure_ascii=True,
                )
            )
            return
        if args.init_dev_profile:
            skipped = dev_profiles.initialize_from_seed(args.init_dev_profile, profile)
            print("Создан профиль разработки:", profile)
            if skipped:
                print("Требуют отдельного локального решения:", ", ".join(skipped))
            return
        if not (args.status or args.stop or args.audit is not None or args.module):
            print("Профиль разработки:", profile, file=sys.stderr)
    if managed:
        prepare_profile(update_tx.WORK)
    with update_tx.exclusive(update_tx.WORK / "entry.lock", 45000) if managed else nullcontext():
        if managed and profile == update_tx.PROFILE:
            if update_tx.JOURNAL.exists() and not os.environ.get("MARVIN_UPDATE_PROBE"):
                from .updates.admin import resume_probe
                resume_probe(args)
            if update_tx.JOURNAL.exists() and not os.environ.get("MARVIN_UPDATE_PROBE"):
                update_tx.restart_pending()
                return
            if os.environ.get("MARVIN_UPDATE_PROBE"):
                state = update_tx.read(update_tx.JOURNAL)
                if state["phase"] != "probe" or state["nonce"] != os.environ["MARVIN_UPDATE_PROBE"]:
                    raise ValueError("Неизвестный сеанс проверки")
                update_tx.require_databases(profile, state["databases"])
            if not (args.status or args.stop or args.audit is not None or args.module or os.environ.get("MARVIN_UPDATE_PROBE")):
                from .pr_testing.session import installed_entry
                if installed_entry():
                    return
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
        formatter = RuntimeFormatter("%(asctime)s %(levelname)s %(message)s")
        console = logging.StreamHandler()
        for output in (handler, console):
            output.setFormatter(formatter)
        logging.basicConfig(level=logging.INFO, handlers=[handler, console])
        logging.getLogger("httpx").setLevel(logging.WARNING)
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
            if os.name == "nt" and not args.headless and not os.environ.get("MARVIN_UPDATE_PROBE"):
                import ctypes

                def confirm_restore(message):
                    # MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2
                    return ctypes.windll.user32.MessageBoxW(None, message, "Marvin", 0x134) == 6

                repair_settings(profile, confirm_restore, lambda: LocalAccess(profile).revoke_policy())
            asyncio.run(run(profile, args.headless, args.port))
    finally:
        lock.unlock()
        del app
