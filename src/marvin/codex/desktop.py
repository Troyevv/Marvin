"""Bind one Desktop consent and its transfer checks to one Codex task."""

from marvin.core.language import tr
import time
from uuid import uuid4

from marvin.core.vision import AuthorizedFrame
from marvin.desktop.contracts import Destination


class DesktopRecipient:
    def __init__(self, providers, provider, check):
        self.providers = providers
        self.provider = provider
        self.check = check
        self.destination = Destination("vision_provider", uuid4().hex, tr("codex.desktop", "OpenAI Codex · screenshot analysis"))

    def require_available(self):
        self.check()
        if self.providers.select("codex", "single_image") is not self.provider:
            raise ValueError("source_unavailable")

    async def deliver(self, frame, authorize_transfer):
        await authorize_transfer()
        meta = frame.metadata
        return AuthorizedFrame(
            frame.png, meta.source_id, meta.snapshot_id, meta.captured_at.isoformat(),
            "codex", time.monotonic() + 10, self.check,
            before_transfer=authorize_transfer, metadata=meta.model_dump(mode="json"),
        )
