"""Dot tools use the runtime Gateway and grants shared by connected MCP clients."""

import asyncio
from typing import Annotated, Literal

from mcp.types import CallToolResult
from pydantic import Field

from marvin.core.rich_response import RichResponse
from marvin.dot.contracts import (
    BriefingStatus,
    Category,
    Context,
    Cursor,
    Key,
    Limit,
    Page,
    Published,
    RemoteSettings,
    Report,
    Severity,
    VisionInfo,
)
from marvin.dot.events import Response
from marvin.dot.generation import Correlation
from marvin.dot.vision import DotVisionProvider

from .gateway import ArgumentIssue
from .probe import READ, WRITE

ReplyToken = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{43}$", description="43-character Base64URL reply_token from this request event.")]


def register(mcp, service, requests, probe):
    vision = DotVisionProvider(probe)

    def guard(name):
        epoch = probe.check(name)
        return lambda: probe.check(name, epoch)

    @mcp.guarded("dot_read", annotations=READ)
    async def dot_get_settings() -> RemoteSettings:
        """Return categories approved locally and whether monitoring is enabled."""
        return await asyncio.to_thread(service.settings)

    @mcp.guarded("dot_read", annotations=READ)
    async def dot_get_context() -> Context:
        """Latest permitted aggregate per category. Null means no observation."""
        return await asyncio.to_thread(service.context, guard("dot_read"))

    @mcp.guarded("dot_read", annotations=READ)
    async def dot_get_events(
        cursor: Cursor = 0,
        limit: Limit = 20,
        category: Category | None = None,
        severity: Severity | None = None,
    ) -> Page:
        """Read stable events after cursor in ascending order. Save cursor per set of filters."""
        return await asyncio.to_thread(
            service.event_page, cursor, limit, category, severity, guard("dot_read")
        )

    @mcp.guarded("dot_read", annotations=READ)
    async def dot_get_briefing_status() -> BriefingStatus:
        """Return the latest permitted publication receipt and current freshness."""
        return await asyncio.to_thread(service.status)

    @mcp.guarded("dot_publish", annotations=WRITE, conditions=(('correlation supplied', 'dot_events', 'additional'),))
    async def dot_publish_briefing(report: Report, correlation: Correlation | None = None) -> Published:
        """Publish one versioned report using its stable briefing_id. Provide only approved categories."""
        correlate = None
        if correlation is not None:
            def correlate(db, briefing_id, already_published):
                requests.briefings.complete(db, correlation, briefing_id, already_published)
        return await asyncio.to_thread(service.publish, report, guard("dot_publish"), correlate)

    @mcp.guarded("dot_events", annotations=WRITE)
    async def dot_acknowledge_briefing(correlation: Correlation) -> Response:
        """Optionally confirm actual start of work on a marvin.briefing.requested event."""
        return await asyncio.to_thread(requests.briefings.acknowledge, correlation)

    @mcp.guarded("dot_events", annotations=WRITE)
    async def dot_acknowledge_request(
        request_id: Key,
        device_id: Key,
        reply_token: ReplyToken,
    ) -> Response:
        """Optionally report that this receiver began work on the correlated request."""
        return await asyncio.to_thread(
            requests.started, request_id, device_id, reply_token
        )

    @mcp.guarded("dot_events", annotations=WRITE)
    async def dot_answer_request(
        request_id: Key,
        device_id: Key,
        reply_token: ReplyToken,
        answer: Annotated[str, Field(min_length=1, max_length=4096)] | None = None,
        rich_response: RichResponse | None = None,
    ) -> Response:
        """Answer one marvin.request.created event on this device. Copy request_id, device_id
        and the 43-character reply_token from that event into three top-level arguments.
        Include answer (plain text), rich_response (version 1 with blocks), or both.
        Identical retries return the existing receipt. A different second answer is a conflict.
        """
        if not answer and rich_response is None:
            raise ArgumentIssue("answer / rich_response", "one_required")
        return await asyncio.to_thread(
            requests.complete, request_id, device_id, reply_token, answer, rich_response
        )

    @mcp.guarded("dot_read", annotations=READ)
    async def dot_get_vision_provider() -> VisionInfo:
        """Discover the synthetic single-image provider and local consent requirement."""
        return vision.describe()

    @mcp.guarded("dot_image", annotations=READ)
    async def dot_get_probe_image(
        response_format: Literal["image", "with_metadata"] = "image",
    ) -> CallToolResult:
        """Request one new synthetic visual code. Each transfer needs local consent. Read it from pixels."""
        return await asyncio.to_thread(vision.capture, response_format)
