"""R1.1 Streamable HTTP adapter, derived from EDGPT bin/mcp_server.py (MIT)."""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import signal
import socket
import time
from contextlib import asynccontextmanager
from getpass import getpass
from pathlib import Path
from typing import Annotated, Literal

import anyio
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from marvin.core.rich_response import RichResponse, StreamReceipt, Update, update_message
from marvin.core.config import Settings
from marvin.core.tunnel import init_client_profile, launch_spec

from marvin.core.notification import Notification, InitiativeCorrelation, DotRequestCorrelation, SteamFinding
from .access import Grant, LocalAccess
from .fixture import Fixture, FixtureState, Marker, Receipt, now
from .gateway import DEVICE_ROUTING, Gateway, call_id as call_id
from .results import Metadata as Metadata, Result as Result, result as result
from .window import ProbeWindow

Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]
READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
)


class Snapshot(BaseModel):
    window_id: str
    snapshot_id: str
    source: Literal["marvin_probe_window","marvin_dot_synthetic_probe"]
    captured_at: str
    width: int
    height: int
    device_pixel_ratio: float


class TaskId(BaseModel):
    task_id: str


class JobState(BaseModel):
    id: str
    kind: str
    state: str
    checkpoint: int
    total: int
    updated: str
    result: dict | list | str | None
    error: str | None


class Probe:
    def __init__(
        self, fixture: Fixture, window: ProbeWindow, access: LocalAccess, outbox=None
    ):
        self.fixture = fixture
        self.outbox = outbox or fixture
        self.window = window
        self.access = access
        self.message_lock = asyncio.Lock()

    def check(self, grant: Grant, epoch: int | None = None) -> int:
        if not self.window.process.is_alive():
            raise ValueError("permission_denied")
        return self.access.require(grant, epoch)

    def state(self, epoch, key=None, marker=None):
        grant = "write" if key else "read"
        self.check(grant, epoch)
        data = (
            self.fixture.write(key, marker, lambda: self.check(grant, epoch))
            if key
            else self.fixture.read()
        )
        return result(data, "probe_fixture", data.changed_at, str(data.revision))

    def capture(self, epoch, response_format, grant="image"):
        png, metadata = self.window.call(grant, epoch)
        self.check(grant, epoch)
        image = ImageContent(
            type="image",
            mimeType="image/png",
            data=base64.b64encode(png).decode("ascii"),
        )
        if response_format == "image":
            return CallToolResult(content=[image])
        snapshot = Snapshot(**metadata)
        response = result(
            snapshot, snapshot.source, snapshot.captured_at, snapshot.snapshot_id
        )
        return CallToolResult(
            content=[
                TextContent(type="text", text=response.model_dump_json()),
                image,
            ],
            structuredContent=response.model_dump(),
        )

    def show(self, epoch, message_id, payload, grant="message", policy_check=None):
        self.check(grant, epoch)
        receipt = self.outbox.accept(
            message_id,
            json.dumps(payload, sort_keys=True),
            lambda: self.check(grant, epoch),
            **({"before_insert": policy_check} if policy_check else {}),
        )
        if getattr(self.window, "durable_messages", False) is True:
            # The native panel consumes the committed outbox, including after restart.
            # Keep the accepted receipt useful when an overlay is pinned or the UI is offline.
            until = time.monotonic() + 0.85
            while (
                receipt.delivery == "queued"
                and self.window.process.is_alive()
                and time.monotonic() < until
            ):
                time.sleep(0.10)
                receipt = self.outbox.status(message_id)
            return result(receipt, "message_outbox")
        if receipt.delivery == "queued":
            try:
                self.window.call("message", epoch, payload)
            except ValueError as exc:
                if str(exc) not in {"timeout", "source_unavailable", "busy"}:
                    raise
            else:
                self.outbox.acknowledge(message_id)
                receipt.delivery = "displayed"
        return result(receipt, "probe_outbox")

    def status(self, epoch, message_id, grant="message"):
        self.check(grant, epoch)
        return result(self.outbox.status(message_id), "probe_outbox")


def create_server(
    probe: Probe, port: int = 8765, jobs=None, operations=None, registry=None, dot=None, requests=None
) -> FastMCP:
    # Preserve the upstream SDK, registration model, response mode and transport.
    mcp = Gateway(
        "Marvin" if jobs else "Marvin R1.1",
        probe=probe,
        stateless_http=True,
        json_response=True,
        host="127.0.0.1",
        port=port,
        log_level="WARNING",
        max_request_body_size=64 * 1024,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[f"127.0.0.1:{port}", f"localhost:{port}"],
            allowed_origins=[
                f"http://127.0.0.1:{port}",
                f"http://localhost:{port}",
            ],
        ),
        instructions="Use permitted diagnostics and prepare a concrete plan for supported system changes. "
        "Marvin shows local approval when required. Use the operation ID from the tool result to check progress "
        "and report the verified result. Never ask the user to find IDs, run commands "
        "or launch a helper. Sensitive reads need their own local consent. To show requested text locally, "
        "call marvin_show_message and check its delivery receipt."
        + (f" This is the direct Windows connection. {DEVICE_ROUTING}"
           " Local sessions cover ordinary commands and permitted screenshots on the approved Windows tunnel."
           " For a progressive local response, use marvin_update_message: create revision 1, then "
           "append or replace blocks with successive revisions under the same message_id, and finish, "
           "cancel or report an error. Read marvin_get_stream_status to resume. Each update is an explicit tool call."
           if jobs else ""),
    )

    @mcp.guarded("read", annotations=READ)
    async def probe_get_state() -> Result[FixtureState]:
        """Read the marker and revision of the isolated R1.1 fixture."""
        return await anyio.to_thread.run_sync(probe.state, probe.check("read"))

    @mcp.guarded("write", annotations=WRITE)
    async def probe_set_marker(
        idempotency_key: Key, marker: Marker
    ) -> Result[FixtureState]:
        """Set the marker in the probe fixture. Reuse the same key only for identical retries."""
        return await anyio.to_thread.run_sync(
            probe.state, probe.check("write"), idempotency_key, marker
        )

    @mcp.guarded("image", annotations=READ)
    async def probe_get_image(
        response_format: Literal["with_metadata", "image"] = "with_metadata",
    ) -> CallToolResult:
        """Capture the probe window after local consent. Read the code only from pixels.

        Find the image block in result.content and pass that block to the host's
        image viewer (in Code Mode: image(block)). structuredContent contains
        capture metadata only. Set response_format="image" for a PNG-only result.
        If pixels are unavailable, say so without guessing the code.
        """
        epoch = probe.check("image")
        reply = await anyio.to_thread.run_sync(probe.capture, epoch, response_format)
        probe.check("image", epoch)
        return reply

    @mcp.guarded("message", annotations=WRITE, conditions=(('notification supplied', 'dot_notify', 'instead_of_primary'), ('initiative supplied','dot_notify','instead_of_primary'), ('initiative supplied','dot_proactive','additional'),('dot_request supplied','dot_events','instead_of_primary'),))
    async def marvin_show_message(
        message_id: Key,
        title: Annotated[str, Field(min_length=1, max_length=80)],
        source: Annotated[str, Field(min_length=1, max_length=64)],
        content_markdown: Annotated[str, Field(min_length=1, max_length=2048)] | None = None,
        related_task_id: Key | None = None,
        persistent: bool = False,
        rich_response: RichResponse | None = None,
        notification: Notification | None = None,
        initiative: InitiativeCorrelation | None = None,
        finding: SteamFinding | None = None,
        dot_request: DotRequestCorrelation | None = None,
    ) -> Result[Receipt]:
        """Supply message_id, title, source and at least one of content_markdown or rich_response (version 1). Use notification for proactive delivery to an approved category with an expiry. For a significant event, pass initiative copied from event data plus rich_response. Requires dot_proactive, dot_notify and source access. Only one message per event; an identical retry returns its receipt. For a marvin.request.created answer, supply dot_request from its webhook and return the normal reply through the user's popup/history preference. A game_assistant answer goes only to the overlay after retrieving its invited frame. Do not mix delivery modes. Never include reply_token in display content.
        Optional finding requires a Steam initiative already read with dot_investigate_event, a rich_response and current source access.
        Use deal for prices, interesting_update for releases/news, return_to_game or store_recommendation for a supported conclusion.
        For steam.research_requested, include finding with kind store_recommendation, app_id, title,
        summary and cite https://store.steampowered.com/app/<appid>/ in rich_response. Omit app_id
        for other events. The same receipt links one discovery. A different retry conflicts."""
        if finding and not initiative:
            raise ValueError("invalid_argument")
        if content_markdown is None and rich_response is None:
            raise ValueError("invalid_argument")
        if dot_request is not None:
            if requests is None or notification or initiative or related_task_id or persistent:
                raise ValueError("invalid_argument")
            epoch = probe.check("dot_events")
            game = getattr(requests, "game", None)
            await asyncio.to_thread(requests.complete, dot_request.request_id, dot_request.device_id,
                dot_request.reply_token, content_markdown, rich_response,
                presentation={"source":source,"title":title})
            if game and game.key == dot_request.request_id:
                return result(Receipt(message_id="dot:"+game.key, status="accepted", delivery="queued"), "game_assistant")
            return await asyncio.to_thread(probe.status,epoch,"dot:"+dot_request.request_id,"dot_events")
        payload = {
            "title": title,
            "content_markdown": content_markdown,
            "source": source,
            "related_task_id": related_task_id,
            "persistent": persistent,
        }
        if rich_response is not None:
            payload["rich_response"] = rich_response.model_dump()
            payload["content_markdown"] = content_markdown or title
        grant, check = "message", None
        if initiative is not None:
            if requests is None or notification is not None or rich_response is None:
                raise ValueError("invalid_argument")
            engine = requests.proactive
            row = await anyio.to_thread.run_sync(engine.service.store.run, engine.correlated, initiative)
            research = row["kind"] == "steam.research_requested"
            if research:
                if (not finding or finding.kind != "store_recommendation" or not finding.app_id
                        or f"https://store.steampowered.com/app/{finding.app_id}/" not in rich_response.model_dump_json()):
                    raise ValueError("invalid_argument")
            elif finding and finding.app_id is not None:
                raise ValueError("invalid_argument")
            elif row["provider"] == "steam" and row["investigated_at"] and not finding:
                # Earlier clients may return the actual Dot report without
                # repeating its text in the optional discovery field.
                summary = content_markdown or next(
                    (b.text for b in rich_response.blocks if b.type == "markdown"), title
                )
                if title.strip() and summary.strip():
                    finding = SteamFinding(
                        kind="deal" if row["kind"] in {"steam.discount_started", "steam.price_dropped"}
                        else "interesting_update",
                        title=title.strip()[:140], summary=summary.strip()[:360],
                    )
            if finding:
                if row["provider"] != "steam" or not row["investigated_at"]:
                    raise ValueError("permission_denied")
                prices = {"steam.discount_started", "steam.price_dropped"}
                if ((finding.kind == "deal" and row["kind"] not in prices)
                        or (finding.kind == "interesting_update" and row["kind"] in prices)):
                    raise ValueError("invalid_argument")
                payload["finding"] = finding.model_dump()
            grant = "dot_notify"
            message_id = "notify:" + hashlib.sha256(("event."+row["id"]).encode()).hexdigest()
            payload.update(origin="remote_notification",source="Dot",event_id=row["id"],
                           initiative_reason=row["kind"],category="initiative."+row["id"],
                           priority=("info","warning","critical")[row["priority"]],expires_at=row["reply_by"],
                           operation_id=row["operation_id"], plan_digest=row["plan_digest"])
            def check(db):
                engine.notification_budget(db)
                def bind_executor(dot_db):
                    event = engine.correlated(dot_db, initiative)
                    if research:
                        engine.discoveries.check_recommendation(dot_db, event, finding.app_id)
                    # Runs under the serialized Core insert. A failed insert may retry
                    # with another executor. Only a committed receipt makes it a report.
                    dot_db.execute("UPDATE significant_events SET executor_source=? WHERE id=?",
                                   (source, event["id"]))
                engine.service.store.run(bind_executor)
        if notification is not None:
            if dot is None:
                raise ValueError("unsupported")
            grant = "dot_notify"
            message_id = "notify:" + hashlib.sha256(message_id.encode()).hexdigest()
            payload.update(
                origin="remote_notification",
                source="Удалённое уведомление MCP",
                priority=notification.priority,
                expires_at=notification.expires_at.timestamp(),
                category=notification.category,
            )
            check = lambda db: dot.check_notification(db, notification)
        epoch = probe.check(grant)
        async with probe.message_lock:
            response = await anyio.to_thread.run_sync(probe.show, epoch, message_id, payload, grant, check)
            if initiative is not None:
                await anyio.to_thread.run_sync(engine.commit_report, initiative.event_id, message_id, payload.get("finding"))
            return response

    @mcp.guarded("message", annotations=READ, conditions=(('message_id starts with notify:', 'dot_notify', 'instead_of_primary'),('message_id starts with dot:', 'dot_events', 'instead_of_primary')))
    async def marvin_get_message_status(message_id: Annotated[str,Field(pattern=r"^(?:[a-zA-Z0-9_-]{1,80}|notify:[a-f0-9]{64}|dot:[a-f0-9]{32})$")]) -> Result[Receipt]:
        """Read the local paint acknowledgement for a previously accepted message."""
        grant = "dot_notify" if message_id.startswith("notify:") else "dot_events" if message_id.startswith("dot:") else "message"
        return await anyio.to_thread.run_sync(
            probe.status, probe.check(grant), message_id, grant
        )

    if jobs:
        @mcp.guarded("message", annotations=WRITE)
        async def marvin_update_message(message_id: Key, revision: Annotated[int, Field(ge=1, le=256)],
                                        update: Update) -> Result[StreamReceipt]:
            """Deliver a revision to the same native response window. Start at revision 1 with create and response.version=1.
            Append markdown or typed blocks, replace by zero-based index, then finish, error or cancel.
            Reuse a revision only for an identical retry. This tool receives explicit blocks from its caller.
            """
            epoch = probe.check("message")
            receipt = await asyncio.to_thread(update_message, jobs.core, message_id, revision, update,
                                              lambda: probe.check("message", epoch))
            return result(receipt, "message_outbox")

        @mcp.guarded("message", annotations=READ)
        async def marvin_get_stream_status(message_id: Key) -> Result[StreamReceipt]:
            """Read the committed revision, delivery and lifecycle to resume an interrupted producer."""
            from marvin.core.history import History
            data = await asyncio.to_thread(History(jobs.core).message, message_id)
            if not data.get("stream"):
                raise ValueError("source_unavailable")
            stream = data["stream"]
            return result(StreamReceipt(message_id=message_id, status="accepted", delivery=data["delivery"],
                                        revision=stream["revision"], stream_state=stream["state"]), "message_outbox")


        @mcp.guarded("jobs", annotations=WRITE)
        async def marvin_verify_storage(idempotency_key: Key) -> Result[TaskId]:
            """Queue a local integrity check; poll its task ID after reconnecting."""
            epoch = probe.check("jobs")

            def submit():
                return jobs.submit(
                    "verify_storage",
                    "mcp-" + idempotency_key,
                    lambda: probe.check("jobs", epoch),
                )

            task_id = await anyio.to_thread.run_sync(submit)
            jobs.wake.set()
            return result({"task_id": task_id}, "task_manager")

        @mcp.guarded("jobs", annotations=READ, conditions=(('linked operation', 'operations', 'additional'),))
        async def marvin_get_task(
            task_id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")],
        ) -> Result[JobState]:
            """Read progress and result of a storage check submitted through MCP."""
            epoch = probe.check("jobs")
            task = await anyio.to_thread.run_sync(
                jobs.get, task_id, True, lambda: probe.check("operations", epoch)
            )
            probe.check("jobs", epoch)
            return result(task, "task_manager", task["updated"])

        @mcp.guarded("jobs", annotations=WRITE, conditions=(('linked operation', 'operations', 'additional'),))
        async def marvin_cancel_task(
            task_id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")],
        ) -> Result[JobState]:
            """Request cancellation of a storage check submitted through MCP."""
            epoch = probe.check("jobs")
            task = await anyio.to_thread.run_sync(
                jobs.cancel,
                task_id,
                True,
                lambda: probe.check("jobs", epoch),
                lambda: probe.check("operations", epoch),
            )
            return result(task, "task_manager", task["updated"])

    if dot and registry is None:
        from .dot_tools import register as register_dot

        register_dot(mcp, dot, requests, probe)
    mcp.dot = dot
    mcp.requests = requests
    mcp.commands = operations.providers.get("windows_command") if operations is not None else None
    if registry is None and getattr(probe, "desktop", None) is not None:
        from .desktop_tools import register as register_desktop

        register_desktop(mcp, probe.desktop)

    if operations is not None:
        from .operation_tools import register

        register(mcp, operations, registry, probe, jobs)
        registry.register_tools(mcp)
    return mcp


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--profile",
        type=Path,
        default=Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Marvin-R11-Probe",
    )
    parser.add_argument(
        "--tunnel-id",
        help="Run the official EDGPT-compatible tunnel-client alongside the probe",
    )
    args = parser.parse_args()
    key = os.environ.pop("CONTROL_PLANE_API_KEY", "")
    if args.tunnel_id and not key:
        key = getpass("Secure MCP Tunnel runtime key: ")
        if not key:
            parser.error("A tunnel runtime key is required")
    asyncio.run(serve(args.profile, args.tunnel_id, key))


async def serve(profile: Path, tunnel_id: str | None, key: str):
    port = 8765
    with socket.socket() as listener:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen()
        access = LocalAccess()
        fixture = Fixture(profile / "fixture")
        window = ProbeWindow(access)
        app = create_server(Probe(fixture, window, access), port).streamable_http_app()
        sdk_lifespan = app.router.lifespan_context
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        tunnel_error = None

        @asynccontextmanager
        async def lifespan(app):
            nonlocal tunnel_error
            async with sdk_lifespan(app):
                tunnel = None
                if tunnel_id:
                    settings = Settings(tunnel_id=tunnel_id)
                    directory = await asyncio.to_thread(
                        init_client_profile, "tunnel-client", settings, port, profile
                    )
                    args, env = launch_spec(
                        settings,
                        "tunnel-client",
                        key,
                        profile / "probe-health.url",
                        directory,
                    )
                    tunnel = await asyncio.create_subprocess_exec(*args, env=env)

                async def monitor():
                    nonlocal tunnel_error
                    while window.process.is_alive():
                        if tunnel and tunnel.returncode is not None:
                            tunnel_error = tunnel.returncode
                            break
                        await asyncio.sleep(0.2)
                    server.should_exit = True

                async with asyncio.TaskGroup() as group:
                    watcher = group.create_task(monitor())
                    try:
                        yield
                    finally:
                        watcher.cancel()
                        window.close()
                        if tunnel and tunnel.returncode is None:
                            tunnel.terminate()
                            try:
                                await asyncio.wait_for(tunnel.wait(), 3)
                            except TimeoutError:
                                tunnel.kill()
                                await tunnel.wait()

        app.router.lifespan_context = lifespan
        try:
            await server.serve(sockets=[listener])
            if not server.started or tunnel_error:
                raise SystemExit(
                    f"Probe startup or tunnel failed (tunnel exit: {tunnel_error})"
                )
        finally:
            window.close()


if __name__ == "__main__":
    # Let the interpreter release spawned-process resources after server shutdown.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        pass
