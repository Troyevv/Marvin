"""Authenticated request/response frames inside the pinned Desktop SSH forward."""

import hashlib
import hmac
import json
import re
import unicodedata
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from .config import Model
from .metadata import DeviceID, Digest, Label
from .rich_response import RichResponse
from .phone_access import Decision

PATH = "/v1/link"
LIMIT = 8 * 1024 * 1024
STATUS = "marvin_get_status"
# Separate sequence from long polling so a slow file cannot stall commands.
FILE_CHUNK = 512 * 1024
FILE_LIMIT = 1024 ** 3


def filename(name):
    if (not isinstance(name, str) or not name.strip() or name[-1] in ". " or len(name.encode()) > 240
            or any(c in '<>:"/\\|?*' or unicodedata.category(c).startswith("C") for c in name)
            or re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]",
                            name.split(".")[0].rstrip(), re.IGNORECASE)):
        raise ValueError("filename")
    return name


class Measurement(Model):
    observed: float = Field(ge=0, le=253402300799)
    battery: float | None = Field(None, ge=0, le=100)
    charging: bool | None = None
    ram: float | None = Field(None, ge=0, le=100)
    cpu: float | None = Field(None, ge=0, le=100)
    gpu: float | None = Field(None, ge=0, le=100)
    disk: float | None = Field(None, ge=0, le=100)
    battery_c: float | None = Field(None, ge=-80, le=250)
    cpu_c: float | None = Field(None, ge=-80, le=250)
    gpu_c: float | None = Field(None, ge=-80, le=250)
    cpu_c_observed: float | None = Field(None, ge=0, le=253402300799)
    disk_read_bps: float | None = Field(None, ge=0, le=1e15)
    disk_write_bps: float | None = Field(None, ge=0, le=1e15)
    rx_bps: float | None = Field(None, ge=0, le=1e15)
    tx_bps: float | None = Field(None, ge=0, le=1e15)
    network: Literal["wifi", "mobile", "vpn", "other", "offline"] | None = None


class ReaderCard(Model):
    category: Literal["calendar", "system", "projects", "edgpt", "news", "tasks", "recommendations", "steam", "server", "devices"]
    title: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=650)
    provenance: str = Field(min_length=1, max_length=100)
    severity: Literal["info", "warning", "critical"]
    availability: Literal["available", "last_known", "unavailable"]
    observed: float | None = Field(default=None, ge=0, le=253402300799)
    expires: float | None = Field(default=None, ge=0, le=253402300799)
    rich_response: RichResponse | None = None


class Edition(Model):
    briefing_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    generated: float = Field(ge=0, le=253402300799)
    valid_until: float = Field(ge=0, le=253402300799)
    cards: list[ReaderCard] = Field(min_length=1, max_length=10)


class DesktopDot(Model):
    """Only consent and availability metadata, never a copy of the PC context."""
    profile_id: DeviceID
    generation: int = Field(ge=0)
    categories: list[Literal["calendar", "system", "projects", "edgpt", "news", "tasks",
                             "recommendations", "steam", "server"]] = Field(max_length=9)
    frequency: Literal["daily", "always", "new"]


class Publication(Model):
    generation: int = Field(ge=0)
    profile_id: DeviceID
    edition: Edition | None = None


TaskKind = Literal["backup", "verify_storage", "edgpt_import", "gaming_import", "operation", "codex",
                   "system_diagnostics", "system_file_analysis", "system_disk_scan", "other"]


class TaskLine(Model):
    kind: TaskKind
    state: Literal["queued", "running", "succeeded", "cancelled", "failed", "interrupted"]
    updated: float = Field(ge=0, le=253402300799)
    done: int = Field(ge=0, le=2**63 - 1)
    total: int | None = Field(default=None, ge=1, le=2**63 - 1)


class AgentRequest(Model):
    """Only a view or one explicit action. Link supplies identity and assignment."""
    action: Literal["sync", "list", "read", "send", "cancel", "approve", "deny"]
    scope: Digest | None = None
    known: Digest | None = None
    thread: DeviceID | None = None
    id: DeviceID | None = None
    request: DeviceID | None = None
    text: str | None = Field(default=None, min_length=1, max_length=6000)
    model: str | None = Field(default=None, min_length=1, max_length=160)
    ticket: Digest | None = None

    @model_validator(mode="after")
    def exact(self):
        expected = {"action", "scope"}
        if self.action == "sync" and self.scope is None:
            expected.remove("scope")
        if self.action not in ("list", "sync"):
            expected.add("thread")
        if self.action in ("sync", "list", "read"):
            if self.known and self.scope:
                expected.add("known")
        else:
            expected.add("request")
            if self.action == "send":
                expected.update(("text", "model"))
                if not self.text or not self.text.strip() or len(self.text.encode("utf-16-le")) > 12000:
                    raise ValueError("invalid_message")
            else:
                expected.add("id")
                if self.action != "cancel":
                    expected.add("ticket")
        if set(self.model_dump(exclude_none=True)) != expected:
            raise ValueError("invalid_action")
        return self


class Frame(Model):
    version: Literal[1, 2] = 2
    server: DeviceID
    device: DeviceID
    instance: DeviceID
    nonce: DeviceID = Field(default_factory=lambda: str(uuid4()))
    session: DeviceID | None = None
    sequence: int = Field(ge=0)
    action: Literal["open", "check", "poll", "reply", "rename", "revoke", "close", "heartbeat", "files"]
    label: Label | None = None
    revision: Digest | None = None
    portal_request: DeviceID | None = None
    phone_point: str | None = Field(default=None, pattern=r"^04[a-f0-9]{128}$")
    phone_decision: Decision | None = None
    agent: AgentRequest | None = None
    pc_review: dict | None = None
    task_reader: bool | None = None
    task_source: bool | None = None
    task_lines: list[TaskLine] | None = Field(default=None, max_length=20)
    briefing_reader: bool | None = None
    known_briefing: Digest | None = None
    known_findings: Digest | None = None
    briefing_refresh: DeviceID | None = None
    briefing_profile: DeviceID | None = None
    publication: Publication | None = None
    desktop_dot: DesktopDot | None = None
    measurement_generation: int | None = Field(None, ge=0)
    measurement: Measurement | None = None
    withdraw_measurements: bool | None = None
    known_catalogues: dict[DeviceID, Digest] | None = Field(default=None, max_length=256)
    events: list[str] = Field(default_factory=list, max_length=3)
    tools: list[dict] | None = Field(default=None, max_length=512)
    result: dict | None = None


def canonical(value):
    return str(UUID(value))


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def revision(tools, session=None):
    return hashlib.sha256(encode([session, tools] if session else tools)).hexdigest()


def proof(digest, body, request=b""):
    # The bearer secret never traverses the forward. A response authenticates
    # the exact signed request (including the fresh Desktop nonce).
    return hmac.digest(bytes.fromhex(digest), b"marvin-link-v1\0" +
                       hashlib.sha256(request).digest() + body, "sha256").hex()


def profile_device(core, legacy=None, *, isolated=False):
    """Import the existing Dot UUID once. A disabled Dot is not a dependency."""
    def read(db):
        name = "desktop.lab_id" if isolated else "desktop.id"
        stored = db.execute("SELECT value FROM local_preferences WHERE name=?", (name,)).fetchone()
        if stored:
            return canonical(stored[0])
        value = canonical(legacy) if legacy else str(uuid4())
        db.execute("INSERT INTO local_preferences VALUES (?,?)", (name, value))
        return value

    return core.run(read)
