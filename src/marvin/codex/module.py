"""Codex lifecycle, session ownership and durable task coordination."""

import asyncio
import hashlib
import json
import re
import secrets
import time
from dataclasses import asdict, dataclass
from uuid import uuid4

from pydantic import ValidationError

from marvin.core.config import CodexRoute, Route
from marvin.core.models import now
from marvin.core.modules import Module
from .descriptor import DESCRIPTOR
from .setup import Setup
from marvin.core.rich_response import Code, RichResponse
from marvin.core.storage import audit
from marvin.core.vision import AuthorizedFrame, VisionCapabilities

from .app_server import ERRORS, MAX_PNG, TURN_TIMEOUT, AppServer, PolicyFailure

PROBE_PROMPT = "Read the six hexadecimal characters from the image. Return the code and a short observation."
DIAGNOSTICS = {
    **ERRORS,
    "codex_checking": "Выполняется проверка соединения.",
    "module_disabled": "Модуль Codex выключен.",
    "timeout": "Истёк срок ожидания App Server.",
    "stale_target": "После подтверждения изменился источник снимка.",
    "size_limit": "Размер снимка превышает предел Desktop.",
    "permission_denied": "Локальный доступ отозван.",
    "source_unavailable": "Источник недоступен.",
    "needs_review": "Требуется сверить результат.",
}
TTL = 90
CHECK_INTERVAL = 60
BACKOFF = (2, 4, 8, 16, 32, 60)
STAGES = {
    "proxy": "Проверка прокси",
    "locating": "Поиск Codex",
    "version": "Проверка версии",
    "starting": "Запуск App Server",
    "handshake": "Инициализация протокола",
    "account": "Проверка авторизации",
    "models": "Получение моделей и reasoning",
    "limits": "Получение лимитов",
    "sandbox": "Проверка безопасного режима",
    "ready": "Готов к работе",
    "reconnecting": "Переподключение",
    "error": "Проверка завершена",
    "off": "Модуль выключен",
}
CHECK_HELP = {
    "startup.config": "App Server отклонил конфигурацию Codex при запуске. Проверьте config.toml штатным CLI.",
    "startup.access": "App Server сообщил об отказе в доступе при запуске. Проверьте права текущего пользователя.",
    "process.elevated": "Запустите Marvin из обычной пользовательской сессии Windows.",
    "account.route": "Конфигурация меняет маршрут учётной записи. Требуется штатный провайдер OpenAI.",
    "config.notify": "App Server сохранил команду уведомления после отключения уведомлений для процесса Marvin.",
    "config.plugins_enabled": "App Server сохранил активный плагин после отключения плагинов для процесса Marvin.",
    "config.mcp_enabled": "App Server не подтвердил отключение пользовательских инструментов в дочернем процессе.",
    "config.mcp_names": "Регистрацию MCP невозможно безопасно отключить для этого процесса.",
    "thread.mcp_inventory": "Поток сообщил о доступном или неподтверждённом инструменте MCP.",
    "thread.cwd": "Рабочий каталог потока отличается от выделенного Marvin.",
    "thread.sandbox": "Поток не подтвердил доступ только для чтения без сети.",
    "windows.update_required": "Штатный Windows sandbox сообщает, что требуется обновление через Codex.",
    "windows.not_ready": "Windows sandbox не готов. Проверьте состояние sandbox в Codex.",
}


@dataclass
class Run:
    id: str
    session: str
    stop: asyncio.Event
    image: int = 0
    partial: str = ""
    reason: str = "cancelled"
    task: asyncio.Task | None = None


def select_sol(data, preferred=None):
    if data.get("reason"):
        raise ValueError(data["reason"])
    candidates = [m for m in data["models"] if m["image"] and m["id"].lower().endswith("-sol")]
    selected = [m for m in candidates if m["id"] == preferred] or candidates
    if len(selected) == 1:
        row = selected[0]
        for effort in ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"):
            if effort in row["efforts"]:
                return row["id"], effort
    raise ValueError("codex_model")


class Codex(Module):
    assistant_account = None

    def sol_account(self):
        if self.reason():
            raise ValueError(self.reason())
        if self.active:
            raise ValueError("busy")
        select_sol(self.observation, self.selection.get("model"))
        if not self.assistant_account:
            raise ValueError("codex_account")
        return self.assistant_account

    async def ask_sol(self, turn):
        async with self.lock:
            if self.sol_account() != turn.identity:
                raise ValueError("codex_account")
            self.active = Run(turn.id, turn.id, turn.stop, image=2, task=turn.task)

        async def open_session(client):
            await client.__aenter__()
            data = await client.discover()
            if client.account != turn.identity:
                raise ValueError("codex_account")
            model, effort = select_sol(data, self.selection.get("model"))
            await turn.gather_context()
            turn.require_available()
            await client.open_thread(model, image=True, game_tools=turn.tools.values())
            return model, effort

        try:
            client = turn.client = self.new_client()
            setup = asyncio.create_task(open_session(client))
            capture = asyncio.create_task(turn.capture())
            try:
                (model, effort), _ = await asyncio.gather(setup, capture)
                turn.require_available()
                frame = turn.take()
                authorized = AuthorizedFrame(
                    frame.png, frame.metadata.source_id, frame.metadata.snapshot_id,
                    turn.stamp, "codex", turn.deadline, turn.require_available, turn.verify_frame,
                )

                async def accepted():
                    turn.transferred()

                def progress(text):
                    if not turn.stop.is_set():
                        turn.require_available()
                        turn.mark("stream", text)

                return await client.run_turn(
                    turn.prompt, effort, authorized, turn.require_available,
                    progress, accepted, assistant=True, query=turn.query,
                )
            finally:
                for operation in (setup, capture):
                    if not operation.done():
                        operation.cancel()
                await asyncio.gather(setup, capture, return_exceptions=True)
                await client.close()
        finally:
            self.active = None

    def register_tools(self, gateway):
        from .tools import register
        register(gateway, self)

    def __init__(self, store, jobs, probe, client=AppServer):
        super().__init__(DESCRIPTOR, {})
        self.route = CodexRoute()
        self.inherited_route = Route()
        self.providers = None
        self.store, self.jobs, self.probe, self.client = store, jobs, probe, client
        self.lock = asyncio.Lock()
        self.discovery = self.active = None
        self.checked = 0
        self.observation = {}
        self.supervised = False
        self.connection = self.timer = None
        self.failures = self.attempt = 0
        self.retry_at = self.last_connected = self.detail_code = None
        self.stage = "off"
        self.check_trigger = None
        self.trace = []
        self.selection = {"model": None, "effort": None}
        self.setup = Setup(self)

    async def start(self):
        if self.state == "running":
            return
        if self.store is None:
            raise ValueError("storage_unavailable")
        preferences = await asyncio.to_thread(
            self.store.run,
            lambda db: dict(db.execute("SELECT name,value FROM preferences")),
        )
        self.setup.load(preferences)
        self.selection.update({key: preferences.get(key) for key in self.selection})
        if "route" in preferences:
            self.route = CodexRoute.model_validate_json(preferences["route"])
        await super().start()
        self.supervised = True
        self.refresh("startup")

    async def stop(self):
        await self.setup.stop()
        self.state = "stopped"
        self.supervised = False
        self.cancel_timer()
        if self.discovery:
            self.discovery.cancel()
            await asyncio.gather(self.discovery, return_exceptions=True)
        if self.connection:
            connection, self.connection = self.connection, None
            await connection.close()
        self.stage = "off"
        self.detail_code = self.last_connected = None
        self.trace = []
        self.failures = 0
        async with self.lock:
            if self.active:
                self.active.stop.set()
                await self.active.task
        self.checked = 0
        self.observation = {}
        await super().stop()

    def new_client(self):
        client = self.client()
        if isinstance(client, AppServer) and self.store:
            client.profile = self.store.path.parent
        client.route = self.route.resolve(self.inherited_route).model_copy()
        return client

    async def configure_route(self, route, *, inherited=False):
        async with self.lock:
            if inherited:
                self.inherited_route = route
                if self.route.mode != "inherit":
                    return
                if self.active:
                    self.active.stop.set()
                    await self.active.task
            else:
                if self.active:
                    raise ValueError("busy")
                await asyncio.to_thread(
                    self.store.run,
                    lambda db: db.execute(
                        "INSERT OR REPLACE INTO preferences VALUES ('route', ?)",
                        (route.model_dump_json(),),
                    ),
                )
                self.route = route
            self.cancel_timer()
            if self.discovery and not self.discovery.done():
                self.discovery.cancel()
                await asyncio.gather(self.discovery, return_exceptions=True)
            if self.connection:
                previous, self.connection = self.connection, None
                await previous.close()
            self.checked = 0
            self.observation = {}
            self.last_connected = None
            self.failures = 0
            if self.supervised:
                self.refresh()

    def cancel_timer(self):
        if self.timer:
            self.timer.cancel()
        self.timer = self.retry_at = None

    def schedule(self, delay, trigger="scheduled"):
        self.cancel_timer()
        if self.supervised:
            self.retry_at = time.monotonic() + delay
            self.timer = asyncio.get_running_loop().call_later(delay, self.refresh, trigger)

    def refresh(self, trigger="requested"):
        if self.state != "running" or (self.discovery and not self.discovery.done()):
            return
        if self.active:
            self.schedule(2, trigger)
            return
        self.cancel_timer()
        self.check_trigger = trigger
        self.attempt += 1
        self.trace = []
        self.transition("locating")
        self.discovery = asyncio.create_task(self.inspect())

    def transition(self, stage):
        self.stage = stage
        if not self.trace or self.trace[-1]["stage"] != stage:
            self.trace.append({"stage": stage, "label": STAGES[stage], "at": now()})

    def lost(self, client):
        if self.connection is not client or not self.supervised:
            return
        self.record(dict(self.observation, reason=client.failure or "codex_transport"))
        self.detail_code = "stdio.closed"
        if client.failure in (None, "codex_transport"):
            self.retry()
        else:
            self.transition("error")
            self.schedule(CHECK_INTERVAL)

    def retry(self):
        delay = BACKOFF[min(self.failures, len(BACKOFF) - 1)]
        self.failures = min(self.failures + 1, len(BACKOFF))
        self.transition("reconnecting")
        self.schedule(delay, "retry")

    async def inspect(self):
        client = self.new_client()
        client.report = self.transition
        data = {}
        self.detail_code = None
        keep = False
        try:
            if self.connection:
                previous, self.connection = self.connection, None
                await previous.close()
            async with asyncio.timeout(45):
                await client.__aenter__()
                self.last_connected = client.public_data["connected_at"]
                data = await client.discover()
                if not data["reason"]:
                    model = self.choose(data, None, None, False)[0]
                    await client.open_thread(model, image=True)
                    self.assistant_account = getattr(client, "account", None)
                if self.supervised and not client.failure:
                    self.connection = client
                    keep = True
                    client.reader.add_done_callback(lambda _: self.lost(client))
        except Exception as exc:  # noqa: BLE001 - isolate optional provider failures
            data.update(client.public_data)
            data["reason"] = safe_error(exc)
            self.detail_code = (
                exc.check
                if isinstance(exc, PolicyFailure)
                else client.startup_check or client.last_rpc or self.stage
            )
        finally:
            if not keep:
                await client.close()
        self.record(data)
        if self.supervised and data.get("reason") in {
            "codex_transport",
            "timeout",
            "codex_proxy",
            "codex_proxy_upstream",
        }:
            self.retry()
        else:
            self.failures = 0
            self.transition("error" if data.get("reason") else "ready")
            self.schedule(CHECK_INTERVAL)

    def connection_view(self):
        return {
            "stage": self.stage,
            "label": STAGES[self.stage],
            "attempt": self.attempt,
            "trigger": self.check_trigger,
            "checking": self.stage not in {"ready", "error", "off", "reconnecting"},
            "last_connected_at": self.last_connected,
            "check": self.detail_code,
            "trace": self.trace.copy(),
            "retry_in": max(0, round(self.retry_at - time.monotonic()))
            if self.stage == "reconnecting" and self.retry_at
            else None,
        }

    def record(self, data):
        self.checked = time.monotonic()
        self.observation = dict(data, observed_at=now())

    def reason(self):
        if self.state != "running":
            return "module_disabled"
        if self.supervised and self.stage not in {
            "ready",
            "off",
            "error",
            "reconnecting",
        }:
            return "codex_checking"
        if not self.checked or time.monotonic() - self.checked > TTL:
            return "codex_stale"
        return self.observation.get("reason")

    def capabilities(self):
        reason = self.reason()
        if not reason:
            try:
                self.choose(self.observation, None, None, True)
            except ValueError as exc:
                reason = str(exc)
        return VisionCapabilities(
            "codex",
            not reason,
            ("single_image",) if not reason else (),
            reason,
            MAX_PNG,
            TURN_TIMEOUT,
            1,
        )

    def health(self):
        return dict(
            super().health(),
            ready=self.reason() is None,
            reason=self.reason(),
            server_version=self.observation.get("version"),
            vision=asdict(self.capabilities()),
        )

    def diagnostic(self):
        reason = self.reason()
        base = DIAGNOSTICS.get(reason)
        if base and self.detail_code:
            detail = CHECK_HELP.get(self.detail_code)
            if ".feature." in self.detail_code:
                detail = (
                    "Не подтверждено отключение возможности "
                    + self.detail_code.rsplit(".", 1)[-1]
                    + "."
                )
            elif not detail and self.detail_code.startswith("config."):
                detail = (
                    "App Server не подтвердил значение "
                    + self.detail_code[7:]
                    + " для процесса Marvin."
                )
            return " ".join(
                part for part in (base, detail, f"[{self.detail_code}]") if part
            )
        return base

    def repository_route(self):
        # open_thread enforces an empty temporary cwd, readOnly/no network and an empty tool list.
        from marvin.core.discoveries import RepositoryRoute
        return RepositoryRoute(provider="codex_app_server",analysis=False,code_write=False,create_pr=False,
                    reason="module_disabled" if self.state != "running" else "isolated_text_thread")

    def availability(self):
        return dict(
            self.observation,
            ready=self.reason() is None,
            reason=self.reason(),
            diagnostic=self.diagnostic(),
            connection=self.connection_view(),
            selection=self.selection,
            vision=asdict(self.capabilities()),
        )

    def choose(self, data, model, effort, image):
        chosen = model or self.selection["model"]
        models = data["models"]
        row = (
            next((r for r in models if r["id"] == chosen), None)
            if chosen
            else next((r for r in models if r["default"]), None)
        )
        level = effort or self.selection["effort"]
        if (
            not row
            or (level and level not in row["efforts"])
            or (image and not row["image"])
        ):
            raise ValueError("codex_model")
        return row["id"], level

    async def configure_selection(self, model, effort):
        selected = {"model": model or None, "effort": effort or None}
        if model or effort:
            available = self.observation.get("models", [])
            row = next(
                (r for r in available if (r["id"] == model if model else r["default"])),
                None,
            )
            if not row or (effort and effort not in row["efforts"]):
                raise ValueError("codex_model")
        await asyncio.to_thread(
            self.store.run,
            lambda db: db.executemany(
                "INSERT OR REPLACE INTO preferences VALUES (?,?)", selected.items()
            ),
        )
        self.selection = selected
        self.refresh()

    def check(self, epoch, image=False):
        if self.state != "running":
            raise ValueError("permission_denied")
        self.probe.check("codex", epoch[0] if image == 2 else epoch)
        if image:
            self.probe.check("desktop_capture" if image == 2 else "image", epoch[1] if image == 2 else epoch)

    async def analyze(
        self, frame: AuthorizedFrame, *, request_key: str, prompt: str
    ) -> dict:
        frame.authorize()
        if (
            frame.recipient != "codex"
            or frame.deadline <= time.monotonic()
            or not 0 < len(frame.png) <= MAX_PNG
        ):
            raise ValueError("permission_denied")
        return await self.submit(request_key, prompt, image=True, frame=frame)

    async def submit(
        self,
        key,
        prompt,
        *,
        model=None,
        effort=None,
        session=None,
        image=False,
        frame=None,
        target=None,
        authorize=None,
    ):
        if not 0 < len(prompt) <= 4096 or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", key):
            raise ValueError("invalid_argument")
        if authorize:
            authorize()
        epoch = self.probe.check("codex")
        if target is not None:
            epoch = (epoch, self.probe.check("desktop_capture"))
            image = 2  # persisted turns.image: 0 text, 1 probe, 2 Desktop
            if (getattr(self.probe, "desktop", None) is None or not self.providers
                    or self.providers.select("codex", "single_image") is not self):
                raise ValueError("source_unavailable")
        self.check(epoch, image)
        digest = hashlib.sha256(
            json.dumps(
                [
                    prompt,
                    model,
                    effort,
                    session,
                    image,
                    [
                        frame.snapshot_id,
                        frame.source,
                        hashlib.sha256(frame.png).hexdigest(),
                    ]
                    if frame
                    else target.model_dump(mode="json") if target is not None else None,
                ],
                ensure_ascii=False,
            ).encode()
        ).hexdigest()
        # A disconnected MCP caller can retry its key even if it lost the receipt
        # while SQLite was committing. Finish attaching the in-memory worker.
        return await asyncio.shield(
            self.enqueue(
                epoch, key, digest, prompt, model, effort, session, image, frame, target, authorize
            )
        )

    async def enqueue(
        self, epoch, key, digest, prompt, model, effort, session, image, frame, target, authorize
    ):
        async with self.lock:
            self.check(epoch, image)
            old = await asyncio.to_thread(self.jobs.find_codex, key, digest)
            if old:
                return old
            if self.active:
                raise ValueError("busy")
            if session:
                await asyncio.to_thread(self.session_thread, session)
            ticket = await asyncio.to_thread(
                self.jobs.reserve_codex,
                key,
                digest,
                session or uuid4().hex,
                lambda: self.check(epoch, image),
            )
            run = Run(ticket["task_id"], ticket["session_id"], asyncio.Event(), image=image)
            self.active = run
            run.task = asyncio.create_task(
                self.execute(run, epoch, prompt, model, effort, session, image, frame, target, authorize)
            )
            return ticket

    def session_thread(self, session):
        row = self.store.run(
            lambda db: db.execute(
                "SELECT thread,account,task FROM turns WHERE session=? ORDER BY rowid DESC LIMIT 1",
                (session,),
            ).fetchone()
        )
        if (
            not row
            or not row["thread"]
            or self.jobs.get(row["task"])["state"] != "succeeded"
        ):
            raise ValueError("source_unavailable")
        return row

    async def execute(self, run, epoch, prompt, model, effort, session, image, frame, target, authorize=None):
        client = self.new_client()
        stage = "starting"

        def report(value):
            nonlocal stage
            stage = value

        client.report = report

        def check():
            if authorize:
                authorize()
            self.check(epoch, image)
            if run.stop.is_set():
                raise ValueError(run.reason)
            if frame:
                frame.authorize()
                if not client.dispatched and frame.deadline <= time.monotonic():
                    raise ValueError("timeout")

        def progress(text):
            check()
            run.partial = text

        async def perform():
            check()
            async with client:
                data = await client.discover()
                if data["reason"]:
                    self.record(data)
                    raise ValueError(data["reason"])
                selected, level = self.choose(data, model, effort, image)
                previous = (
                    await asyncio.to_thread(self.session_thread, session)
                    if session
                    else None
                )
                if previous and (
                    not client.account or previous["account"] != client.account
                ):
                    raise ValueError("codex_account")
                check()
                report("thread")
                thread = await client.open_thread(
                    selected, previous["thread"] if previous else None, image
                )
                self.record(data)
                await asyncio.to_thread(
                    self.store.run,
                    lambda db: db.execute(
                        "INSERT INTO turns(task,session,thread,account,model,image,created) VALUES (?,?,?,?,?,?,?)",
                        (
                            run.id,
                            run.session,
                            None if image else thread,
                            client.account or "",
                            selected,
                            image,
                            now(),
                        ),
                    ),
                )
                actual = frame
                expected = None
                if target is not None:
                    from .desktop import DesktopRecipient
                    recipient = DesktopRecipient(self.providers, self, check)
                    report("desktop.resolving")
                    actual = await self.probe.desktop.deliver(target, recipient, progress=report)
                elif image and not actual:
                    check()
                    report("probe.consent")
                    png, meta = await asyncio.to_thread(
                        self.probe.window.call, "image", epoch, {"recipient": "codex"}
                    )
                    expected = meta.get("probe_code")
                    if not expected or not re.fullmatch(r"[0-9A-F]{6}", expected):
                        raise ValueError("codex_probe")
                    actual = AuthorizedFrame(
                        png,
                        meta["source"],
                        meta["snapshot_id"],
                        meta["captured_at"],
                        "codex",
                        time.monotonic() + 10,
                        check,
                    )
                check()
                if actual:
                    await asyncio.to_thread(
                        self.jobs.core.run, audit, "codex.transfer_authorized", run.id
                    )
                    if actual.deadline <= time.monotonic():
                        raise ValueError("timeout")

                async def accepted():
                    await asyncio.to_thread(
                        self.jobs.core.run, audit, "codex.turn_accepted", run.id
                    )

                report("transfer")
                answer = await client.run_turn(
                    prompt, level, actual, check, progress, accepted
                )
                try:
                    display_result(answer)
                except ValidationError:
                    raise ValueError("codex_output") from None
                report("result")
                result = {"text": answer, "model": selected, "provider": "codex"}
                if actual:
                    try:
                        value = json.loads(answer)
                        fields = (
                            {"code", "observation"}
                            if actual.source == "marvin_probe_window"
                            else {"observation"}
                        )
                        if set(value) != fields or not all(
                            isinstance(v, str) for v in value.values()
                        ):
                            raise TypeError
                    except (ValueError, TypeError):
                        raise ValueError("codex_output") from None
                    if expected and not secrets.compare_digest(
                        value["code"].upper().encode(), expected.encode()
                    ):
                        raise ValueError("codex_probe")
                    result.update(
                        observations=value,
                        code_verified=True if expected else None,
                        source=actual.source,
                        snapshot_id=actual.snapshot_id,
                        captured_at=actual.captured_at,
                    )
                if actual and actual.metadata:
                    result["snapshot"] = actual.metadata
                    result["text"] = result["observations"]["observation"]
                check()
                await asyncio.to_thread(
                    self.store.run,
                    lambda db: db.execute(
                        "UPDATE turns SET result=? WHERE task=?",
                        (json.dumps(result, ensure_ascii=False), run.id),
                    ),
                )

        work = asyncio.create_task(perform())
        state, error = "failed", None
        try:
            deadline = time.monotonic() + TURN_TIMEOUT
            while not work.done():
                try:
                    check()
                    if time.monotonic() >= deadline:
                        raise ValueError("timeout")
                    await asyncio.wait({work}, timeout=0.2)
                except ValueError as exc:
                    run.reason = safe_error(exc)
                    run.stop.set()
                    await client.interrupt()
                    if client.turn and not work.done():
                        await asyncio.wait({work}, timeout=1)
                    raise
            await work
            check()
            state = "succeeded"
        except (Exception, asyncio.CancelledError) as exc:  # noqa: BLE001 - finalize the durable task
            error = safe_error(exc)
            state = (
                "cancelled"
                if error == "cancelled"
                and (not client.dispatched or client.interrupted)
                else "interrupted"
                if client.dispatched
                and error
                in {
                    "cancelled",
                    "permission_denied",
                    "timeout",
                    "codex_transport",
                    "codex_protocol",
                    "codex_account",
                    "source_unavailable",
                }
                else "failed"
            )
            if (error in ERRORS or error == "timeout") and error not in {"codex_rpc_argument", "codex_rpc_error"}:
                self.detail_code = (
                    exc.check
                    if isinstance(exc, PolicyFailure)
                    else client.last_rpc or "starting"
                )
                self.record(dict(self.observation | client.public_data, reason=error))
        finally:
            if not work.done():
                work.cancel()
            await asyncio.gather(work, return_exceptions=True)
            try:
                context = None
                if error:
                    context = {"stage": stage, "rpc": client.last_rpc,
                               "rpc_error_code": client.rpc_error_code, "exit_code": client.exit_code,
                               "terminated_by_marvin": client.terminated_by_marvin,
                               "stderr_category": client.startup_check}
                await asyncio.to_thread(self.jobs.finish_codex, run.id, state, error, context)
            finally:
                self.active = None

    async def cancel(self, task_id, local=False):
        view = await self.status(task_id, local=local)
        if self.active and self.active.id == task_id:
            self.active.stop.set()
        return view

    async def status(self, task, local=False):
        job = await asyncio.to_thread(self.jobs.get, task)
        if job["kind"] != "codex":
            raise ValueError("source_unavailable")
        row = await asyncio.to_thread(
            self.store.run,
            lambda db: db.execute(
                "SELECT session,model,image,result FROM turns WHERE task=?", (task,)
            ).fetchone(),
        )
        active = self.active if self.active and self.active.id == task else None
        mode = row["image"] if row else active.image if active else 0
        if not local and mode:
            self.probe.check("desktop_capture" if mode == 2 else "image")
        result = (
            json.loads(row["result"])
            if job["state"] == "succeeded" and row and row["result"]
            else None
        )
        if local and result:
            result = {"text": result["text"]}
        if result and not local:
            result["rich_response"] = display_result(result["text"]).model_dump()
        failure = job["result"] if job["error"] and isinstance(job["result"], dict) else None
        message = DIAGNOSTICS.get(job["error"])
        if failure:
            fields = [failure["stage"], failure.get("rpc"), failure.get("stderr_category")]
            if failure.get("rpc_error_code") is not None:
                fields.append(f"RPC {failure['rpc_error_code']}")
            if failure.get("exit_code") is not None:
                fields.append(f"exit {failure['exit_code']}")
            message = (message or job["error"]) + " · " + " / ".join(filter(None, fields))
        view = {
            "task_id": task,
            "failure_context": failure,
            "session_id": row["session"] if row else None,
            "state": job["state"],
            "error": job["error"],
            "diagnostic": message,
            "result": result,
            "partial": self.active.partial
            if self.active and self.active.id == task
            else None,
        }
        if local and row:
            view.update(
                model=row["model"], input_mode="image" if row["image"] else "text"
            )
        return view

    async def page(self, before=0, model_offset=0):
        if not self.supervised and self.reason() == "codex_stale":
            self.refresh()
        rows = await asyncio.to_thread(
            self.jobs.core.run,
            lambda db: [
                dict(r)
                for r in db.execute(
                    "SELECT rowid,id,state,error,updated,params FROM jobs WHERE kind='codex' AND owner=? "
                    "AND (?=0 OR rowid<?) ORDER BY rowid DESC LIMIT 13",
                    (self.jobs.owner, before, before),
                )
            ],
        )
        for r in rows:
            r["session_id"] = json.loads(r.pop("params"))["session"]
        snapshot = self.availability()
        catalog = snapshot.get("models", [])
        batch = catalog[model_offset : model_offset + 16]
        # Keep the currently selected model visible while paging the rest of the catalog.
        for model in catalog:
            if (
                model["default"] or model["id"] == self.selection["model"]
            ) and model not in batch:
                batch.append(model)
        return dict(
            snapshot,
            setup=self.setup.view(),
            route=self.route.model_dump(),
            effective_route=self.route.resolve(self.inherited_route).model_dump(),
            models=batch,
            more_models=model_offset + 16 < len(catalog),
            model_offset=model_offset,
            tasks=rows[:12],
            next=rows[11]["rowid"] if len(rows) > 12 else 0,
            active=self.active.id if self.active else None,
            partial=self.active.partial if self.active else "",
        )


def display_result(text):
    return RichResponse(
        version=1, blocks=[Code(type="code", language="text", text=text)]
    )


def safe_error(exc):
    if isinstance(exc, TimeoutError):
        return "timeout"
    code = str(exc)
    return (
        code
        if code in ERRORS
        or code
        in {
            "busy",
            "timeout",
            "cancelled",
            "permission_denied",
            "invalid_argument",
            "source_unavailable",
            "stale_target",
            "size_limit",
        }
        else "codex_transport"
    )


def build(context):
    if context.probe is None:
        return None
    module = Codex(context.stores.get("codex"), context.jobs, context.probe)
    if context.jobs:
        from marvin.core.observations import Observation, enqueue
        from datetime import UTC, datetime, timedelta

        def completed(db, identifier):
            if context.registry.observation_receiver is None:
                return
            row = db.execute("SELECT request_key,created FROM jobs WHERE id=?", (identifier,)).fetchone()
            if not row or row["request_key"].startswith("codex-dot-delegate-"):
                return
            observed = datetime.now(UTC)
            enqueue(db, Observation(schema_version=1,source_event_id=identifier,kind="codex.task_completed",
                subject_id=identifier,position=1,observed_at=observed,expires_at=observed+timedelta(minutes=15),
                transition="point",historical=False,
                facts={"duration_seconds": max(0.0,(observed-datetime.fromisoformat(row["created"])).total_seconds())}))
        context.jobs.codex_completed = completed
    module.inherited_route = context.route
    module.providers = context.registry.vision_providers
    module.providers.register(module)
    return module
