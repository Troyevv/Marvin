"""Read contract for trusted local discovery views, including the future GitHub module."""

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict


class RepositoryRoute(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str
    analysis: bool
    code_write: bool
    create_pr: bool
    reason: str


class DiscoveryView(Protocol):
    """Dot owns the records. Other local modules delegate reads and decisions here."""

    def page(self, before: int = 0, limit: int = 20) -> dict: ...
    def details(self, did: str) -> dict: ...
    def decide(self, did: str, action: Literal["defer", "delete", "send"]) -> None: ...
