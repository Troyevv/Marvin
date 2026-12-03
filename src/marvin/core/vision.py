"""Recipient-bound single-frame interface shared with Desktop providers."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal, Protocol

VisionMode = Literal["single_image", "background_analysis", "interactive_control"]


@dataclass(frozen=True)
class VisionCapabilities:
    provider: str
    ready: bool
    modes: tuple[VisionMode, ...]
    reason: str | None
    max_bytes: int
    timeout_seconds: int
    max_concurrent: int


@dataclass(frozen=True)
class AuthorizedFrame:
    png: bytes
    source: str
    snapshot_id: str
    captured_at: str
    recipient: str
    deadline: float  # monotonic, local runtime
    authorize: Callable[[], None]  # revalidate the original grant before transmission
    before_transfer: Callable[[], Awaitable[None]] | None = None
    metadata: dict | None = None


class VisionProvider(Protocol):
    def capabilities(self) -> VisionCapabilities: ...
    async def analyze(
        self, frame: AuthorizedFrame, *, request_key: str, prompt: str
    ) -> dict: ...
    async def cancel(self, task_id: str) -> dict: ...


class VisionProviders:
    """Resolve only the recipient explicitly named by the consent broker."""

    def __init__(self):
        self.providers: dict[str, VisionProvider] = {}

    def register(self, provider: VisionProvider):
        name = provider.capabilities().provider
        if name in self.providers:
            raise ValueError("conflict")
        self.providers[name] = provider

    def select(self, recipient: str, mode: VisionMode) -> VisionProvider:
        provider = self.providers.get(recipient)
        if provider is None:
            raise ValueError("source_unavailable")
        capability = provider.capabilities()
        if not capability.ready or mode not in capability.modes:
            raise ValueError(capability.reason or "unsupported")
        return provider
