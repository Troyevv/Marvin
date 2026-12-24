"""Bounded facts shared by the authenticated link and a Desktop edition."""

from typing import Annotated, Literal

from pydantic import Field

from .config import Model
from .rich_response import RichResponse


class Reading(Model):
    target: str = Field(pattern=r"^[a-z0-9_-]{1,48}$")
    state: Literal["active", "failed", "inactive", "unknown", "ready", "not_ready",
                   "not_configured", "online", "offline", "planned"]


class Facts(Model):
    observed: float = Field(ge=0, le=253402300799)
    cpu: float | None = Field(None, ge=0, le=100)
    ram: float | None = Field(None, ge=0, le=100)
    disk: float | None = Field(None, ge=0, le=100)
    temperature: float | None = Field(None, ge=-80, le=250)
    readings: list[Reading] = Field(max_length=32)


class Incident(Model):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    group: Literal["services", "resources", "devices", "n8n"]
    first_attempt_at: float | None = None
    delivered_at: float | None = None
    investigated_at: float | None = None
    observed: float
    target: str = Field(pattern=r"^[a-z0-9_-]{1,48}$")
    phase: Literal["queued", "retry", "delivered", "investigating", "reported", "expired", "resolved", "cancelled"]


class Finding(Model):
    incident: Incident
    title: str = Field(min_length=1, max_length=100)
    response: RichResponse
    received: float


class ServerWatch(Model):
    generation: str = Field(pattern="^[a-f0-9]{32}$")
    paused: bool
    subscribed: bool
    remaining: int = Field(ge=0, le=8)
    quiet: bool
    facts: Facts | None
    history: list[Incident] = Field(max_length=8)
    findings: list[Finding] = Field(default_factory=list, max_length=8)


class EditionFacts(Model):
    """Server snapshot at publication. No callback address, credentials or message content."""
    revision: str = Field(pattern="^[a-f0-9]{64}$")
    facts: Facts
    stale: bool
    incidents: list[Incident] = Field(max_length=8)
    last_report_title: Annotated[str, Field(max_length=100)] | None
