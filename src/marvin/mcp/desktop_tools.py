"""Gateway bindings for the built-in Desktop subsystem."""

from marvin.core.language import tr

import asyncio
import base64
import json
from typing import Literal
from uuid import uuid4

from mcp.types import CallToolResult, ImageContent, TextContent

from marvin.desktop.contracts import Destination, Display, Id, Snapshot, Target, Window

from .probe import READ, Result, result


class MCPRecipient:
    def __init__(self, response_format):
        self.label = tr("mcp.desktop_tools", "Unknown recipient · response to the current MCP request")
        self.response_format = response_format
        self.destination = Destination("mcp_reply", uuid4().hex, self.label)

    def require_available(self):
        pass  # Bound to the current request. MCP supplies no authenticated client name.

    async def deliver(self, frame, authorize_transfer):
        encoded = await asyncio.to_thread(base64.b64encode, frame.png)
        image = ImageContent(
            type="image", mimeType="image/png", data=encoded.decode("ascii")
        )
        meta = frame.metadata
        if self.response_format == "image":
            reply = CallToolResult(
                content=[image], _meta={"snapshot_id": meta.snapshot_id}
            )
        else:
            document = result(
                meta, meta.source_id, meta.captured_at.isoformat(), meta.revision
            )
            reply = CallToolResult(
                content=[
                    TextContent(type="text", text=document.model_dump_json()),
                    image,
                ],
                structuredContent=document.model_dump(mode="json"),
            )
        await authorize_transfer()
        return reply


def register(mcp, desktop):
    @mcp.guarded("desktop_metadata", annotations=READ)
    async def desktop_list_displays() -> Result[list[Display]]:
        """List physical display bounds, effective DPI and topology revision. No pixels."""
        state = await desktop.inventory(False)
        return result(
            state.displays,
            "windows_displays",
            revision=state.displays[0].revision if state.displays else None,
        )

    @mcp.guarded("desktop_metadata", annotations=READ)
    async def desktop_list_windows() -> Result[list[Window]]:
        """List visible top-level windows with process, geometry and lifetime IDs. Titles are private."""
        inventory = await desktop.inventory()
        response = result(inventory.windows, "windows_windows")
        if inventory.skipped_windows:
            response.meta.completeness = "partial"
            response.meta.limitations.append(f"windows_unavailable:{inventory.skipped_windows}")
        return response

    @mcp.guarded("desktop_metadata", annotations=READ)
    async def desktop_get_active_window() -> Result[Window]:
        """Get the permitted Windows foreground window, or source_unavailable."""
        w = next((w for w in (await desktop.inventory()).windows if w.foreground), None)
        if w is None:
            raise ValueError("source_unavailable")
        return result(w, "windows_foreground")

    @mcp.guarded("desktop_capture", annotations=READ)
    async def desktop_get_screenshot(
        target: Target, response_format: Literal["image", "with_metadata"] = "image"
    ) -> CallToolResult:
        """Capture one approved Windows target in physical pixels. Use a listed ID or selector.
        Render the image block to inspect it. If pixels are unavailable, report that limitation.
        """
        return await desktop.deliver(target, MCPRecipient(response_format))

    @mcp.guarded("desktop_metadata", annotations=READ)
    async def desktop_get_snapshot_metadata(snapshot_id: Id) -> Result[Snapshot]:
        """Read metadata for a recent MCP snapshot by its receipt ID. Contains no image data."""
        for entry in desktop.recent:
            if (
                entry["snapshot_id"] == snapshot_id
                and entry.get("route") == "mcp_reply"
                and "metadata" in entry
            ):
                meta = Snapshot.model_validate_json(json.dumps(entry["metadata"]))
                return result(
                    meta, meta.source_id, meta.captured_at.isoformat(), meta.revision
                )
        raise ValueError("source_unavailable")
