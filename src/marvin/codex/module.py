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

from marvin.core.models import now
from marvin.core.modules import Manifest, Module
from marvin.core.rich_response import Code, RichResponse
from marvin.core.storage import audit
from marvin.core.vision import AuthorizedFrame, VisionCapabilities

from .app_server import ERRORS, MAX_PNG, TURN_TIMEOUT, AppServer

PROBE_PROMPT = "Read the six hexadecimal characters from the image. Return the code and a short observation."
DIAGNOSTICS = {
    **ERRORS,
    "module_disabled": "Модуль Codex выключен.",
    "timeout": "Истёк срок ожидания App Server.",
    "permission_denied": "Локальный доступ отозван.",
    "source_unavailable": "Источник недоступен.",
    "needs_review": "Требуется сверить результат.",
}
TTL = 90


@dataclass
class Run:
    id: str
    session: str
    stop: asyncio.Event
    partial: str = ""
    reason: str = "cancelled"
    task: asyncio.Task | None = None


class Codex(Module):
    def __init__(self, store, jobs, probe, client=AppServer):
        super().__init__(Manifest("codex", "1", ("delegate", "single_image")), {})
        self.store, self.jobs, self.probe, self.client = store, jobs, probe, client
        self.lock = asyncio.Lock()
        self.discovery = self.active = None
        self.checked = 0
        self.observation = {}
        self.selection = {"model": None, "effort": None}

    async def start(self):
        if self.state == "running":
            return
        if self.store is None:
            raise ValueError("storage_unavailable")
        self.selection.update(
            await asyncio.to_thread(
                self.store.run,
                lambda db: dict(db.execute("SELECT name,value FROM preferences")),
            )
        )
        await super().start()
        self.refresh()

    async def stop(self):
        self.state = "stopped"
        if self.discovery:
            self.discovery.cancel()
            await asyncio.gather(self.discovery, return_exceptions=True)
        async with self.lock:
            if self.active:
                self.active.stop.set()
                await self.active.task
        self.checked = 0
        self.observation = {}
        await super().stop()

    def refresh(self):
        if (
            self.state == "running"
            and not self.active
            and (not self.discovery or self.discovery.done())
        ):
            self.discovery = asyncio.create_task(self.inspect())

    async def inspect(self):
        client = self.client()
        data = {}
        try:
            async with asyncio.timeout(35), client:
                data = await client.discover()
                if not data["reason"]:
                    model = self.choose(data, None, None, False)[0]
                    await client.open_thread(model, image=True)
        except Exception as exc:  # noqa: BLE001 - isolate optional provider failures
            data.setdefault("version", client.version)
            data["reason"] = safe_error(exc)
        self.record(data)

    def record(self, data):
        self.checked = time.monotonic()
        self.observation = dict(data, observed_at=now())

    def reason(self):
        if self.state != "running":
            return "module_disabled"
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

    def availability(self):
        return dict(
            self.observation,
            ready=self.reason() is None,
            reason=self.reason(),
            diagnostic=DIAGNOSTICS.get(self.reason()),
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
        self.probe.check("codex", epoch)
        if image:
            self.probe.check("image", epoch)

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
    ):
        if not 0 < len(prompt) <= 4096 or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", key):
            raise ValueError("invalid_argument")
        epoch = self.probe.check("codex")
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
                    else None,
                ],
                ensure_ascii=False,
            ).encode()
        ).hexdigest()
        # A disconnected MCP caller can retry its key even if it lost the receipt
        # while SQLite was committing. Finish attaching the in-memory worker.
        return await asyncio.shield(
            self.enqueue(
                epoch, key, digest, prompt, model, effort, session, image, frame
            )
        )

    async def enqueue(
        self, epoch, key, digest, prompt, model, effort, session, image, frame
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
            run = Run(ticket["task_id"], ticket["session_id"], asyncio.Event())
            self.active = run
            run.task = asyncio.create_task(
                self.execute(run, epoch, prompt, model, effort, session, image, frame)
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

    async def execute(self, run, epoch, prompt, model, effort, session, image, frame):
        client = self.client()

        def check():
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
                if image and not actual:
                    check()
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

                answer = await client.run_turn(
                    prompt, level, actual, check, progress, accepted
                )
                try:
                    display_result(answer)
                except ValidationError:
                    raise ValueError("codex_output") from None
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
            if error in ERRORS or error == "timeout":
                self.record(dict(self.observation, reason=error))
        finally:
            if not work.done():
                work.cancel()
            await asyncio.gather(work, return_exceptions=True)
            try:
                await asyncio.to_thread(self.jobs.finish_codex, run.id, state, error)
            finally:
                self.active = None

    async def cancel(self, task_id, local=False):
        if self.active and self.active.id == task_id:
            self.active.stop.set()
        return await self.status(task_id, local=local)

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
        if not local and row and row["image"]:
            self.probe.check("image")
        result = (
            json.loads(row["result"])
            if job["state"] == "succeeded" and row and row["result"]
            else None
        )
        if local and result:
            result = {"text": result["text"]}
        if result and not local:
            result["rich_response"] = display_result(result["text"]).model_dump()
        view = {
            "task_id": task,
            "session_id": row["session"] if row else None,
            "state": job["state"],
            "error": job["error"],
            "diagnostic": DIAGNOSTICS.get(job["error"]),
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
        if self.reason() == "codex_stale":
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
        }
        else "codex_transport"
    )
