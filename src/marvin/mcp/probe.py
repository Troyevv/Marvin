"""R1.1 Streamable HTTP adapter, derived from EDGPT bin/mcp_server.py (MIT)."""

import argparse
import asyncio
import base64
import json
import os
import ssl
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

import anyio
import httpx
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from .access import SCOPE, Access, Grant, Settings, require_grant
from .fixture import Fixture, FixtureState, Marker, Receipt, now
from .window import ProbeWindow

Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]
READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
)


class Snapshot(BaseModel):
    window_id: str
    snapshot_id: str
    source: Literal["marvin_probe_window"]
    captured_at: str
    width: int
    height: int
    device_pixel_ratio: float


class Metadata(BaseModel):
    source: str
    source_time: str | None
    observed_at: str | None
    generated_at: str
    revision: str | None
    completeness: Literal["complete"]
    limitations: list[str]


class Result[T](BaseModel):
    schema_version: Literal["1"] = "1"
    request_id: str = Field(default_factory=lambda: uuid4().hex)
    status: Literal["ok"] = "ok"
    data: T
    meta: Metadata
    error: None = None


def result(data, source, observed_at=None, revision=None):
    return Result(
        data=data,
        meta={
            "source": source,
            "source_time": observed_at,
            "observed_at": observed_at,
            "generated_at": now(),
            "revision": revision,
            "completeness": "complete",
            "limitations": [] if observed_at else ["source_time_unavailable"],
        },
    )


class Probe:
    def __init__(self, fixture: Fixture, window: ProbeWindow, access: Access):
        self.fixture = fixture
        self.window = window
        self.access = access
        self.message_lock = asyncio.Lock()

    def check(self, grant: Grant) -> int:
        token = get_access_token()
        if (
            not token
            or token.subject != self.access.settings.subject
            or token.expires_at is None
        ):
            raise ValueError("permission_denied")
        require_grant(self.access.grants_file, grant, token.expires_at)
        return token.expires_at

    def state(self, key=None, marker=None):
        self.check("write" if key else "read")
        data = (
            self.fixture.write(key, marker, lambda: self.check("write"))
            if key
            else self.fixture.read()
        )
        return result(data, "probe_fixture", data.changed_at, str(data.revision))

    def capture(self):
        png, metadata = self.window.call("image", self.check("image"))
        snapshot = Snapshot(**metadata)
        response = result(
            snapshot, snapshot.source, snapshot.captured_at, snapshot.snapshot_id
        )
        return CallToolResult(
            content=[
                TextContent(type="text", text=response.model_dump_json()),
                ImageContent(
                    type="image",
                    mimeType="image/png",
                    data=base64.b64encode(png).decode("ascii"),
                ),
            ],
            structuredContent=response.model_dump(),
        )

    def show(self, message_id, payload):
        expiry = self.check("message")
        receipt = self.fixture.accept(
            message_id,
            json.dumps(payload, sort_keys=True),
            lambda: self.check("message"),
        )
        if receipt.delivery == "queued":
            try:
                self.window.call("message", expiry, payload)
            except ValueError as exc:
                if str(exc) not in {"timeout", "source_unavailable"}:
                    raise
            else:
                self.fixture.acknowledge(message_id)
                receipt.delivery = "displayed"
        return result(receipt, "probe_outbox")

    def status(self, message_id):
        self.check("message")
        return result(self.fixture.status(message_id), "probe_outbox")


def create_server(probe: Probe) -> FastMCP:
    settings = probe.access.settings
    # Preserve the upstream SDK, registration model, response mode and transport.
    mcp = FastMCP(
        "Marvin R1.1",
        stateless_http=True,
        json_response=True,
        host="127.0.0.1",
        port=settings.port,
        log_level="WARNING",
        max_request_body_size=64 * 1024,
        # The tunnel fetches metadata from this origin and rewrites its resource
        # to the hosted URL. Access.verify_token checks exactly that hosted audience.
        auth=AuthSettings(
            issuer_url=settings.issuer,
            resource_server_url=f"http://127.0.0.1:{settings.port}/mcp",
            required_scopes=[SCOPE],
            validate_token_resource=False,
        ),
        token_verifier=probe.access,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[f"127.0.0.1:{settings.port}", f"localhost:{settings.port}"],
            allowed_origins=[
                f"http://127.0.0.1:{settings.port}",
                f"http://localhost:{settings.port}",
            ],
        ),
        instructions="Use the tools only for the Marvin test fixture. To show requested text locally, "
        "call marvin_show_message and check its delivery receipt.",
    )

    @mcp.tool(annotations=READ)
    async def probe_get_state() -> Result[FixtureState]:
        """Read the marker and revision of the isolated R1.1 fixture."""
        return await anyio.to_thread.run_sync(probe.state)

    @mcp.tool(annotations=WRITE)
    async def probe_set_marker(
        idempotency_key: Key, marker: Marker
    ) -> Result[FixtureState]:
        """Set the marker in the probe fixture. Reuse the same key only for identical retries."""
        return await anyio.to_thread.run_sync(probe.state, idempotency_key, marker)

    @mcp.tool(annotations=READ)
    async def probe_get_image() -> Annotated[CallToolResult, Result[Snapshot]]:
        """Capture only the probe window. Read its visual code from the PNG."""
        return await anyio.to_thread.run_sync(probe.capture)

    @mcp.tool(annotations=WRITE)
    async def marvin_show_message(
        message_id: Key,
        title: Annotated[str, Field(min_length=1, max_length=80)],
        content_markdown: Annotated[str, Field(min_length=1, max_length=2048)],
        source: Annotated[str, Field(min_length=1, max_length=64)],
        related_task_id: Key | None = None,
        persistent: bool = False,
    ) -> Result[Receipt]:
        """Deliver literal text to the probe window. Reuse message_id for an identical retry."""
        payload = {
            "title": title,
            "content_markdown": content_markdown,
            "source": source,
            "related_task_id": related_task_id,
            "persistent": persistent,
        }
        async with probe.message_lock:
            # Requests may have waited behind another UI operation. Check online revocation again.
            token = get_access_token()
            if not token or not await probe.access.verify_token(token.token):
                raise ValueError("permission_denied")
            return await anyio.to_thread.run_sync(probe.show, message_id, payload)

    @mcp.tool(annotations=READ)
    async def marvin_get_message_status(message_id: Key) -> Result[Receipt]:
        """Read the local paint acknowledgement for a previously accepted message."""
        return await anyio.to_thread.run_sync(probe.status, message_id)

    return mcp


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args()
    settings = Settings.model_validate_json(args.config.read_bytes())
    profile = args.config.resolve().parent
    secret = os.environ.pop("MARVIN_INTROSPECTION_SECRET", "")
    if not secret:
        parser.error("MARVIN_INTROSPECTION_SECRET is required")
    asyncio.run(serve(settings, profile, secret))


async def serve(settings: Settings, profile: Path, secret: str):
    async with httpx.AsyncClient(
        auth=(settings.introspection_client_id, secret),
        verify=ssl.create_default_context(),
        timeout=4,
        trust_env=False,
    ) as client:
        access = Access(settings, profile / "grants.json", client)
        fixture = Fixture(
            profile / "fixture",
            (str(settings.issuer), settings.subject, str(settings.resource)),
        )
        window = ProbeWindow(access.grants_file)
        try:
            await create_server(
                Probe(fixture, window, access)
            ).run_streamable_http_async()
        finally:
            window.close()


if __name__ == "__main__":
    main()
