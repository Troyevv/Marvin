"""Local management protocol. Each short-lived connection starts with a challenge."""

import asyncio
import hmac
import logging
import secrets
import threading
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field
from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QObject, Qt, Signal, QTimer, Slot
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from shiboken6 import delete

from . import responsiveness as ui_trace
from .command_plan import SessionMinutes
from .file_plan import Hash, Identifier
from .lifecycle_plan import Kind, Method
from .station_search import ModuleFilter, ShipName, SystemFilter
from .catalog import CATALOG
from .config import CodexRoute, Model, Settings, atomic_write

# Only owner reads without transitions or external effects. Everything else,
# including new commands and mixed read/write families, defaults to exclusive.
READ_OPS = frozenset({"status", "audit", "job_get", "task_list", "history", "message_get",
                      "connection_status", "edgpt_notebook", "game_projection", "system_monitor"})


def read_only(op, action=None):
    return (op in READ_OPS or (op == "gaming" and action == "read")
            or (op == "dot_panel" and action in {"read", "request_history"})
            or (op == "media" and action in {"view", "cover"}))


LIMIT = 32768
REPLY_LIMIT = 131072
# The authenticated panel joins a briefing with two pages of operation plans,
# discoveries and activity histories. Other replies and all requests keep their caps.
DOT_REPLY_LIMIT = 4 * 1024 * 1024
logger = logging.getLogger(__name__)
Id = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class Basic(Model):
    op: Literal["status", "open_ui", "disconnect", "shutdown"]


class Configure(Model):
    op: Literal["configure"]
    settings: Settings


class Submit(Model):
    op: Literal["job_start"]
    kind: Literal["verify_storage", "backup"]
    key: Id


class JobRequest(Model):
    op: Literal["job_get", "job_cancel"]
    id: Id


class ModuleRequest(Model):
    op: Literal["module"]
    panel_token: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None
    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
    running: bool
    wait: bool = True


class ModulePause(ModuleRequest):
    op: Literal["module_pause"]
    panel_token: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class AuditPage(Model):
    op: Literal["audit"]
    cursor: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0
    limit: Annotated[int, Field(ge=1, le=50)] = 25


class RetryComponent(Model):
    op: Literal["component_retry"]
    panel_token: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ServerPairBegin(RetryComponent):
    op: Literal["server_pair_begin"]
    label: str = Field(min_length=1, max_length=48)


class ServerPairQuick(RetryComponent):
    op: Literal["server_pair_quick"]
    label: str = Field(min_length=1, max_length=48)
    invite: str = Field(default="", max_length=512, repr=False)
    pin: str = Field(default="", max_length=64)


class ServerPhone(RetryComponent):
    op: Literal["server_phone"]
    pin: str = Field(pattern=r"^[a-f0-9]{64}$")
    enable: bool


class ServerTransfer(RetryComponent):
    op: Literal["server_transfer"]
    action: Literal["send", "accept", "decline", "cancel", "dismiss"]
    target: str = Field(default="", max_length=36)
    path: str = Field(default="", max_length=32767, repr=False)


class ServerMode(RetryComponent):
    op: Literal["server_mode"]
    mode: Literal["standalone", "server"]


class ServerRename(RetryComponent):
    op: Literal["server_rename"]
    label: str = Field(min_length=1, max_length=48, pattern=r"^[\p{L}\p{N}][\p{L}\p{N} _.-]*$")


class ServerPairInspect(RetryComponent):
    op: Literal["server_pair_inspect"]
    address: str = Field(min_length=1, max_length=64)
    answer: str = Field(min_length=1, max_length=4096, repr=False)


class ServerPairConfirm(RetryComponent):
    op: Literal["server_pair_confirm"]
    fingerprint: str = Field(min_length=1, max_length=80)


class ServerCatalogue(RetryComponent):
    op: Literal["server_catalogue", "server_refresh", "server_portal"]
    device: str = Field(default="", max_length=36)
    query: str = Field(default="", max_length=100)
    page: int = Field(default=0, ge=0, le=100)


class ServerForget(RetryComponent):
    op: Literal["server_forget", "server_revoke"]


class UpdateAction(RetryComponent):
    op: Literal["update_action"]
    action: Literal["check", "channel", "later", "notified", "install", "restart", "cancel", "autostart", "history", "news_page", "news_seen"]
    value: Annotated[str, Field(max_length=192)] = ""


class PrHandoff(RetryComponent):
    op: Literal["pr_handoff"]
    session: Id


class CodexPage(RetryComponent):
    op: Literal["codex_page", "codex_refresh"]
    before: Annotated[int, Field(ge=0, le=2**63-1)] = 0
    model_offset: Annotated[int, Field(ge=0, le=256)] = 0


class ConnectionStatus(RetryComponent):
    op: Literal["connection_status"]


class CheckConnection(RetryComponent):
    op: Literal["check_connection"]
    settings: Settings
    sealed_key: str = Field(default="", max_length=16384)
    previous_id: str = Field(max_length=140)


class SetupStep(RetryComponent):
    op: Literal["onboarding"]
    step: Literal["welcome", "account", "key", "connecting", "plugin", "test", "ready"]
    action: Literal["visit", "pause", "local", "confirm", "probe", "restart"]


class CodexSetup(RetryComponent):
    op: Literal["codex_setup"]
    action: Literal["install", "login", "open_login", "cancel", "select", "remove", "test", "repeat_test", "preview", "send", "discard"]
    path: str = Field("", max_length=2048)
    key: Id


class CodexTask(RetryComponent):
    op: Literal["codex_task"]
    id: Id


class CodexSelection(RetryComponent):
    op: Literal["codex_selection"]
    model: Annotated[str, Field(max_length=128)]
    effort: Annotated[str, Field(max_length=32)]


class CodexConnection(RetryComponent):
    op: Literal["codex_route"]
    route: CodexRoute


class ActivityRequest(RetryComponent):
    op: Literal["edgpt_plan"]
    action: Literal["overview", "preview", "apply"]
    operation: Literal["start", "revise", "pause", "resume", "cancel", "block", "unblock"] = "start"
    plan_id: str = Field("", max_length=64)
    engineering_id: str = Field("", max_length=64)
    obstacle: Literal["", "docking", "service", "materials", "board", "other"] = ""
    key: Id | None = None
    digest: str = Field("", max_length=64)
    context: str = Field("", max_length=128)
    pinned: str = Field("", max_length=64)
    selection: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(default_factory=list, max_length=24)
    revision: int = Field(0, ge=0)


class EngineeringRequest(RetryComponent):
    op: Literal["edgpt_engineering"]
    action: Literal["overview", "options", "detail", "preview", "apply"]
    ship_id: str = Field("", max_length=256)
    slot_id: str = Field("", max_length=256)
    plan_id: str = Field("", max_length=64)
    section: Literal["configuration", "materials", "progress", "history"] = "configuration"
    cursor: str | None = Field(None, max_length=180)
    body: str = Field("", max_length=32768)
    pilot: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")
    key: Id | None = None
    digest: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")
    proposed_id: Id | None = None
    deadline: float = Field(0, ge=0, allow_inf_nan=False)


class StationSearch(RetryComponent):
    op: Literal["edgpt_station_search"]
    action: Literal["start", "read", "cancel", "access", "status", "guide", "release", "clipboard",
                    "library", "favorite", "forget", "verify", "refine", "mark",
                    "expedition", "begin_expedition", "end_expedition"]
    trip_name: str = Field("", max_length=60)
    goal_cr: int | None = Field(None, strict=True, ge=1, le=999999999999999)
    stop_id: str | None = Field(None, pattern=r"^[1-9][0-9]{0,18}$")
    journal_tab: Literal["stops", "archive", "samples", "sales", "events", "bodies"] = "stops"
    body_id: str | None = Field(None, pattern=r"^(0|[1-9][0-9]{0,9})$")
    genus: str = Field("", max_length=128)
    skipped: bool | None = None
    pilot: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    remember: bool = False
    shelf: Literal["history", "favorite"] = "history"
    entry: str | None = Field(None, pattern=r"^[1-9][0-9]{0,18}$")
    offset: int = Field(0, ge=0)
    search_revision: Id | None = None
    target_id: Id | None = None
    system_address: str | None = Field(None, pattern=r"^[1-9][0-9]{0,19}$")
    market_id: str | None = Field(None, pattern=r"^[1-9][0-9]{0,19}$")
    copied: bool = False
    intent: Id
    access: Literal["off", "command", "mcp"] = "off"
    external: bool = False
    origin: str | None = Field(None, min_length=1, max_length=96, pattern=r"^[^\x00-\x1f]+$")
    services: list[Annotated[str, Field(max_length=32)]] = Field(default_factory=list, max_length=10)
    trader: Literal["raw", "manufactured", "encoded"] | None = None
    module: ModuleFilter | None = None
    ship: ShipName | None = None
    system: SystemFilter | None = None
    pad: Literal["auto", "S", "M", "L"] = "auto"
    max_ly: float | None = Field(None, ge=0, le=100000, allow_inf_nan=False)
    max_ls: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False)
    sort: Literal["distance_ly", "arrival_ls"] = "distance_ly"
    cursor: str | None = Field(None, max_length=180)


class GamingRequest(Model):
    op: Literal["gaming"]
    panel_token: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    action: Literal["read", "install", "allow", "revoke", "automatic", "remote", "budget", "cancel", "refresh",
                    "connect", "permit", "disconnect", "x4_install", "x4_remove", "x4_rollback",
                    "x4_access", "x4_enable", "x4_disable", "x4_focus", "x4_repair"]
    adapter: str | None = Field(None, max_length=64)
    producer: str = Field("", max_length=64)
    stream: str = Field("main", max_length=64)
    streams: list[str] = Field(default_factory=list, max_length=8)
    right: str | None = Field(None, max_length=64)
    game_id: str = Field("", max_length=128)
    source_id: str = Field("", max_length=128)
    snapshot_id: str = Field("", max_length=128)
    view_id: str = Field("", max_length=128)
    folder: str = Field("", max_length=1024, repr=False)
    enabled: bool | None = None
    budget: dict[str, int] | None = None
    catalog_revision: str = Field("", max_length=32)
    catalog_offset: int = Field(0, ge=0)
    tab: int = Field(0, ge=0, le=2)
    page: int = Field(0, ge=0, le=7500)
    search: str = Field("", max_length=128)
    condition: dict[str, str | int | bool] | None = None


class SteamRequest(Model):
    op: Literal["steam"]
    panel_token: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None
    action: Literal["detect", "connect", "key", "fx", "disconnect", "clear", "settings", "sync", "job", "view", "seen"]
    target: str = Field("", max_length=80)
    app_id: int = Field(0, ge=0, le=4294967295)
    options: dict = Field(default_factory=dict)
    sealed: str | None = Field(None, max_length=4096, repr=False)


class MediaRequest(RetryComponent):
    op: Literal["media"]
    action: Literal["view", "refresh", "cover", "select", "play", "pause", "toggle", "next", "previous", "seek",
                    "volume", "mute", "volume_up", "volume_down", "toggle_mute", "repeat", "shuffle", "collect", "delete", "report",
                    "games", "add_game", "remove_game"]
    source: str = Field("", max_length=32)
    track: str = Field("", max_length=32)
    value: float = Field(0, ge=0, le=100, allow_inf_nan=False)
    digest: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")
    period: Literal["day", "week", "month", "year", "all"] = "month"
    anchor: str = Field("", pattern=r"^([0-9]{4}-[0-9]{2}-[0-9]{2})?$")
    section: Literal["artists","albums","tracks","history","games"] = "tracks"
    filters: dict[Literal["artists","albums","tracks","games"], Id] = Field(default_factory=dict)
    offset: int = Field(0, ge=0, le=2**31-1)
    executable: str = Field("", max_length=512)
    title: str = Field("", max_length=80)


class CockpitRead(RetryComponent):
    op: Literal["edgpt_cockpit"]
    view: Literal["cockpit", "planets", "signals", "sets", "sales", "journal"] = "cockpit"
    offset: int = Field(0, ge=0, le=2**31-1)
    body: str = Field("", max_length=20)
    page_revision: str = Field("", max_length=64)
    after: Annotated[int, Field(ge=-1, le=2**63 - 1)] = -1
    context: Annotated[str, Field(max_length=64)] = ""
    checked_ms: Annotated[int, Field(ge=0, le=2**53 - 1)] = 0
    dashboard: bool = False
    mission_offset: Annotated[int, Field(ge=0, le=2**31 - 1)] = 0
    history_offset: Annotated[int, Field(ge=0, le=2**31 - 1)] = 0
    fuel: Annotated[int, Field(ge=1, le=10)] = 2
    hull: Annotated[int, Field(ge=10, le=90)] = 40


class AnalysisPage(Model):
    directory: str = Field(".", max_length=2048)
    view: Literal["children", "directories", "files"] = "directories"
    refresh: bool = False
    revision: int = Field(0, ge=0, le=2**53-1)
    offset: int = Field(0, ge=0, le=2**53-1)
    query: str = Field("", max_length=128)
    candidates: bool = False


class FileAnalysisView(RetryComponent, AnalysisPage):
    op: Literal["file_analysis"]
    elevated: bool = False
    action: Literal["read", "analyze", "cancel", "release"] = "read"
    scope_id: Id
    key: Id
    request_id: Id | None = None


class MonitorRead(RetryComponent):
    op: Literal["system_monitor"]
    page: Literal["dashboard", "history", "settings"] = "dashboard"
    period: int = Field(60, ge=1, le=604800)
    query: str = Field("", max_length=128)


class SensorComponent(RetryComponent):
    op: Literal["system_sensor_component"]
    action: Literal["status", "install", "remove"] = "status"


class MonitorSetting(RetryComponent):
    op: Literal["system_monitor_setting"]
    category: Literal["resources", "gpu", "temperatures", "processes", "network", "services", "applications", "disks"]
    enabled: bool


class SystemInspection(RetryComponent):
    known: Id | None = None
    scope_id: Id | None = None
    op: Literal["system_inspection"]
    category: Literal["hardware","resources","gpu","temperatures","storage","processes","applications","services","scheduler","startup","adapters","connections","reachability","events","files"]
    action: Literal["read","collect"] = "read"
    key: Id
    drive: str = Field("", max_length=2048)
    snapshot: Id | None = None
    job: Id | None = None
    query: str = Field("", max_length=128)
    offset: int = Field(0, ge=0, le=2**53-1)
    min_bytes: int = Field(0, ge=0, le=2**53-1)
    candidates: bool = False
    events: dict | None = None


class LocalFileAction(RetryComponent):
    scope_id: Id
    op: Literal["local_file_action"]
    method: Literal["read","copy","move","create_text","replace_text","recycle","delete","cleanup","empty_recycle"]
    key: Id
    root: str = Field(max_length=2048)
    path: str = Field(".", max_length=2048)
    destination: str | None = Field(None, max_length=2048)
    text: str | None = Field(None, max_length=8192)
    scan: Id | None = None
    offset: int = Field(0, ge=0, le=2**53-1)
    length: int = Field(4096, ge=1, le=8192)


class GameProjection(RetryComponent):
    op: Literal["game_projection"]
    query: str = Field("", max_length=128)
    material_type: Literal["", "Raw", "Manufactured", "Encoded"] = ""
    tab: int = Field(ge=0, le=5)
    offset: int = Field(0, ge=0, le=100000)
    period: Literal[0,7,30] = 7


class CleanupTargets(RetryComponent):
    op: Literal["cleanup_targets"]
    id: Id
    digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    offset: Annotated[int, Field(ge=0,le=2**63-1)]


class LifecycleInventory(RetryComponent):
    op: Literal["system_control_targets"]
    order: Literal["cpu","ram","io","gpu","name"] = "name"
    live: bool = False
    kind: Kind
    query: Annotated[str, Field(max_length=128)] = ""
    snapshot: Identifier | None = None
    offset: Annotated[int, Field(ge=0, le=100000)] = 0


class LifecycleRequest(RetryComponent):
    op: Literal["system_lifecycle_plan"]
    target_id: Hash
    method: Method
    key: Id


class FileScopeAction(RetryComponent):
    op: Literal["file_scope_revoke", "file_fixed_list", "file_fixed_confirm"]
    id: Id | None = None
    paths: list[str] = Field(default_factory=list, max_length=26)


class FileFolder(RetryComponent):
    op: Literal["file_folder"]
    path: Annotated[str, Field(max_length=2048)]


class JournalFolder(RetryComponent):
    op: Literal["journal_folder"]
    path: Annotated[str, Field(min_length=1, max_length=2048)]


class Retention(RetryComponent):
    op: Literal["retention"]
    category: Literal["audit", "messages"]
    days: Literal[7, 14, 30, 90, 180, 365]


# Panel-only receipt keys. Local Steam alerts retain the producer's full SHA-256
# (including rows queued by older builds). These are never public MCP message IDs.
PanelMessageId = Annotated[str, Field(
    max_length=80,
    pattern=r"^(?:[a-zA-Z0-9_-]{1,80}|notify:[a-f0-9]{64}|dot:[a-f0-9]{32}|local:alert-[a-f0-9]{32}|local:steam:[a-f0-9]{64})$",
)]
MAX_PENDING_RECEIPTS = 32


class PanelRead(RetryComponent):
    activity_epoch: Id | None = None
    activity_cursor: Annotated[int, Field(ge=0)] | None = None
    media_mixer: bool = False
    op: Literal["panel_events"]
    review_id: Id | None = None
    watch_id: Annotated[str, Field(max_length=80)] = ""
    pending_receipts: list[PanelMessageId] = Field(default_factory=list, max_length=MAX_PENDING_RECEIPTS)
    revision: Annotated[int, Field(ge=0, le=256)] = 0
    state: Literal["", "open", "complete", "error", "cancelled", "timeout"] = ""
    resume: bool = False


class DotCommand(RetryComponent):
    op: Literal["dot_panel"]
    action: Literal[
        "read", "settings", "test", "seen", "request", "cancel", "approve_callback", "reject_receiver", "request_history", "permission_changed",
        "refresh_briefing", "approve_briefing", "forget_briefing", "forget_callback", "briefing_noticed", "briefing_displayed", "initiative_settings", "initiative_page", "approve_initiative",
        "forget_initiative", "connect_initiative", "follow_initiative", "cancel_delegation", "discovery_details", "discovery_defer", "discovery_delete", "discovery_archive", "discovery_send", "discovery_page", "findings", "github_projects", "add_github_projects"
    ]
    key: str = Field("", max_length=2048)
    changes: dict = Field(default_factory=dict)


class NotebookPage(RetryComponent):
    op: Literal["edgpt_notebook"]
    archived: bool = False
    text: Annotated[str, Field(max_length=256)] = ""
    cursor: Annotated[str, Field(max_length=180)] | None = None


class TaskList(RetryComponent):
    op: Literal["task_list"]
    before: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0
    category: Literal["all", "active", "done", "attention"] = "all"


class HistoryPage(RetryComponent):
    op: Literal["history"]
    before: Annotated[int, Field(ge=0, le=2**63 - 1)] = 0
    kind: Literal["", "message", "action", "audit", "command"] = ""
    module: Annotated[str, Field(max_length=80)] = ""
    query: Annotated[str, Field(max_length=200)] = ""


class MessageRequest(RetryComponent):
    op: Literal["message_get", "message_state"]
    id: PanelMessageId
    state: Literal["displayed", "dismissed", "expired"] = "displayed"


class OperationRequest(RetryComponent):
    op: Literal["operation_get", "operation_rollback"]
    id: Id


class Decision(Model):
    op: Literal["operation_decide"]
    id: Id
    digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    panel_token: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    allow: bool
    start_session: bool = False
    minutes: SessionMinutes = 10


class AssistantCommand(RetryComponent):
    op: Literal["game_assistant"]
    action: Literal["open", "availability", "submit", "watch", "cancel", "reset"]
    generation: Id | None = None
    window_id: Id | None = None
    route: Literal["codex", "dot"] = "codex"
    question: str = Field("", max_length=4096)
    revision: int = Field(0, ge=0)


class StopCommandSession(Model):
    op: Literal["command_session_stop"]
    id: Id
    panel_token: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ExtendCommandSession(Model):
    op: Literal["command_session_extend"]
    id: Id
    revision: int = Field(ge=0)
    minutes: SessionMinutes
    panel_token: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


Command = Annotated[
    Basic
    | AssistantCommand
    | Configure
    | UpdateAction
    | ServerMode
    | ServerRename
    | ServerPairBegin
    | ServerPairQuick
    | ServerTransfer
    | ServerPhone
    | ServerPairInspect
    | ServerPairConfirm
    | ServerCatalogue
    | ServerForget
    | PrHandoff
    | Submit
    | JobRequest
    | ModuleRequest
    | ModulePause
    | Decision
    | StopCommandSession
    | ExtendCommandSession
    | Retention
    | SetupStep
    | ConnectionStatus
    | CheckConnection
    | CodexPage
    | CodexTask
    | CodexSetup
    | CodexConnection
    | CodexSelection
    | StationSearch
    | ActivityRequest
    | EngineeringRequest
    | GamingRequest
    | SteamRequest
    | MediaRequest
    | CockpitRead
    | LifecycleInventory
    | LifecycleRequest
    | FileAnalysisView
    | MonitorRead
    | MonitorSetting
    | SensorComponent
    | SystemInspection
    | LocalFileAction
    | GameProjection
    | CleanupTargets
    | FileScopeAction
    | FileFolder
    | JournalFolder
    | PanelRead
    | DotCommand
    | NotebookPage
    | TaskList
    | HistoryPage
    | MessageRequest
    | OperationRequest
    | AuditPage
    | RetryComponent,
    Field(discriminator="op"),
]


class Endpoint(Model):
    registry: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")
    name: str = Field(pattern=r"^marvin-[a-f0-9]{32}$")
    instance: Id


def proof(endpoint, role, nonce):
    return hmac.digest(
        bytes.fromhex(endpoint.instance), (role + nonce).encode(), "sha256"
    ).hex()


class Hello(Model):
    version: Literal[1]
    proof: str = Field(pattern=r"^[0-9a-f]{64}$")
    nonce: Id


class Request(Hello):
    id: Id
    command: Command


class Reply(Model):
    version: Literal[1]
    id: Id
    result: dict | None = None
    error: str | None = None


def encode(obj, reply_limit=REPLY_LIMIT):
    data = obj.model_dump_json().encode()
    if len(data) > (reply_limit if isinstance(obj, Reply) else LIMIT):
        raise ValueError("ipc_size")
    return len(data).to_bytes(4, "big") + data


def send(sock, obj, *, reply_limit=REPLY_LIMIT, drain=True):
    frame = encode(obj, reply_limit)
    if sock.write(frame) != len(frame):
        raise ConnectionError("ipc_write")
    sock.flush()
    while drain and sock.bytesToWrite():
        if not sock.waitForBytesWritten(1500):
            raise ConnectionError("ipc_write")


def receive(sock, model, timeout, *, reply_limit=REPLY_LIMIT):
    until = time.monotonic() + timeout

    def exact(count):
        data = bytearray()
        while len(data) < count:
            ms = int((until - time.monotonic()) * 1000)
            if ms <= 0 or (not sock.bytesAvailable() and not sock.waitForReadyRead(ms)):
                raise ConnectionError("ipc_timeout")
            data.extend(sock.read(count - len(data)))
        return data

    length = int.from_bytes(exact(4), "big")
    if not 0 < length <= (reply_limit if model is Reply else LIMIT):
        raise ValueError("ipc_size")
    return model.model_validate_json(bytes(exact(length)))


class Cancellation(QObject):
    """One lifetime per submission. Only the socket's own worker touches Qt I/O."""
    wake = Signal()

    def __init__(self):
        super().__init__()
        self.cancelled = False
        self.queued = ui_trace.ms()
        self.context = (secrets.randbits(48), 0)

    def cancel(self):
        self.cancelled = True
        self.wake.emit()


# Compound panel work (export, connection trial, artwork) uses the same transport.
panel_call = ContextVar("panel_call", default=None)


def read_frame(sock, model, limit):
    if sock.bytesAvailable() < 4:
        return None
    size = int.from_bytes(sock.peek(4), "big")
    if not 0 < size <= limit:
        raise ValueError("ipc_size")
    if sock.bytesAvailable() < 4 + size:
        return None
    start = ui_trace.ms()
    result = model.model_validate_json(bytes(sock.read(4 + size))[4:])
    if model is Reply:
        ui_trace.mark("decode", start, size=size)
    return result


class Client:
    """One non-reusable exchange, driven by a worker dispatcher, never the GUI."""
    def __init__(self, cancel, sock):
        self.cancel = cancel
        self.sock = sock
        self.loop = QEventLoop()
        self.timer = QTimer(self.loop)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setSingleShot(True)
        self.connections = [
            cancel.wake.connect(self.loop.quit, Qt.ConnectionType.QueuedConnection),
            *(signal.connect(self.loop.quit) for signal in
              (self.timer.timeout, sock.connected, sock.readyRead, sock.bytesWritten,
               sock.errorOccurred, sock.disconnected)),
        ]

    def close(self):
        # QObject::~QObject can call a PySide sender's disconnectNotify under
        # Qt's signal mutex. A QML binding may already hold the GIL and need
        # that mutex. Disconnect explicitly before either endpoint is destroyed.
        for connection in self.connections:
            QObject.disconnect(connection)
        delete(self.loop)

    def until(self, ms, check, code="ipc_timeout"):
        deadline = time.perf_counter() + ms / 1000
        self.timer.start(ms)
        try:
            while True:
                if self.cancel.cancelled:
                    raise ConnectionError("ipc_cancelled")
                if not self.timer.isActive() or time.perf_counter() >= deadline:
                    raise ConnectionError(code)
                result = check()
                if result is not None:
                    return result
                if self.sock.state() == QLocalSocket.LocalSocketState.UnconnectedState:
                    raise ConnectionError(code)
                self.loop.exec()
        finally:
            self.timer.stop()

    def exchange(self, endpoint, make_request, limit):
        sock = self.sock
        if self.cancel.cancelled:
            raise ConnectionError("ipc_cancelled")
        started = ui_trace.ms()
        sock.connectToServer(endpoint.name)
        self.until(1500, lambda: True if sock.state() == QLocalSocket.LocalSocketState.ConnectedState
                   else None, "runtime_unavailable")
        ui_trace.mark("connect", started)
        started = ui_trace.ms()
        hello = self.until(3000, lambda: read_frame(sock, Hello, LIMIT))
        ui_trace.mark("hello", started)
        started = ui_trace.ms()
        item = make_request(hello)
        frame = encode(item)
        if self.cancel.cancelled:
            raise ConnectionError("ipc_cancelled")
        if sock.write(frame) != len(frame):
            raise ConnectionError("ipc_write")
        self.until(1500, lambda: True if not sock.bytesToWrite() else None, "ipc_write")
        ui_trace.mark("write", started, size=len(frame))
        started = ui_trace.ms()
        reply = self.until(12000, lambda: read_frame(sock, Reply, limit))
        ui_trace.mark("reply", started)
        return item, reply


def request(profile: Path, op, **fields):
    endpoint = Endpoint.model_validate_json((profile / "instance.json").read_bytes())
    if op not in {"status", "shutdown"} and endpoint.registry != CATALOG.fingerprint:
        raise ValueError("Профиль открыт другой сборкой Marvin. Завершите её или выберите другой профиль.")
    sock = QLocalSocket()
    reply_limit = DOT_REPLY_LIMIT if op == "dot_panel" else REPLY_LIMIT
    sock.setReadBufferSize(reply_limit + 4)

    def make_request(hello):
        if not secrets.compare_digest(
            hello.proof, proof(endpoint, "server", hello.nonce)
        ):
            raise ConnectionError("instance_changed")
        return Request(
            version=1,
            nonce=hello.nonce,
            proof=proof(endpoint, "client", hello.nonce),
            id=f"{cancel.context[0]:012x}{secrets.token_hex(10)}" if cancel else uuid4().hex,
            command={"op": op, **fields},
        )

    try:
        cancel = panel_call.get()
        if cancel is not None:
            client = Client(cancel, sock)
            try:
                item, reply = client.exchange(endpoint, make_request, reply_limit)
            finally:
                # Tracebacks can retain the frame until after queued GUI delivery.
                # Destroy native objects here, in the thread that owns them.
                client.close()
        else:
            sock.connectToServer(endpoint.name)
            if not sock.waitForConnected(1500):
                raise ConnectionError("runtime_unavailable")
            item = make_request(receive(sock, Hello, 3))
            send(sock, item)
            reply = receive(sock, Reply, 12, reply_limit=reply_limit)
        if reply.id != item.id:
            raise ValueError("ipc_correlation")
        if reply.error:
            raise ValueError(reply.error)
        return reply.result
    finally:
        sock.abort()
        delete(sock)


def remove_endpoint(path):
    # An overlapping status read on Windows can briefly deny delete sharing.
    deadline = time.monotonic() + 1
    while True:
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) != 32 or time.monotonic() >= deadline:
                raise
            time.sleep(0.025)


class _Wakeup(QObject):
    stop = Signal()
    done = Signal(object)


class _Peer(QObject):
    """Single-use server connection. All calls, including release, run on the listener."""
    def __init__(self, owner, sock):
        super().__init__(owner)
        self.owner, self.sock = owner, sock
        sock.setParent(self)
        self.accepted = ui_trace.ms()
        self.nonce = uuid4().hex
        self.item = self.future = None
        self.sending = self.closed = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.timeout)
        sock.setReadBufferSize(LIMIT + 4)
        sock.readyRead.connect(self.read)
        sock.bytesWritten.connect(self.written)
        sock.disconnected.connect(self.close)
        sock.errorOccurred.connect(self.close)

    def start(self):
        self.timer.start(2000)
        data = encode(Hello(version=1, nonce=self.nonce,
                            proof=proof(self.owner.server.endpoint, "server", self.nonce)))
        if self.sock.write(data) != len(data):
            self.close()
        elif self.sock.bytesAvailable():
            self.read()

    @Slot()
    def read(self):
        if self.closed or self.item is not None:
            return
        server = self.owner.server
        try:
            item = read_frame(self.sock, Request, LIMIT)
            if item is None:
                return
            if (item.nonce != self.nonce or server.stop_event.is_set() or
                    not secrets.compare_digest(item.proof, proof(server.endpoint, "client", self.nonce))):
                self.close()
                return
            self.item = item
            if len(self.owner.pending) >= 12:
                self.reply(error="runtime_busy")
                return
            self.timer.start(10000)
            context = (int(item.id[:12], 16), ui_trace.code(ui_trace.OPERATIONS, item.command.op))
            token = ui_trace.trace.set(context)
            try:
                ui_trace.mark("accept", self.accepted, depth=len(self.owner.pending))
                self.future = asyncio.run_coroutine_threadsafe(server.handler(item.command), server.loop)
            finally:
                ui_trace.trace.reset(token)
            self.owner.pending[self.future] = self
            self.future.add_done_callback(server._wakeup.done.emit)
        except (ValueError, RuntimeError, OSError):
            self.close()

    @Slot()
    def timeout(self):
        if self.future is not None and not self.sending:
            self.reply(error="runtime_request_pending")
        else:
            self.close()

    def reply(self, result=None, error=None):
        if self.sending or self.closed:
            return
        self.sending = True
        self.timer.start(1500)
        try:
            reply = Reply(version=1, id=self.item.id, result=result, error=error)
            if isinstance(self.item.command, DotCommand):
                self.owner.server.send_dot_reply(self.sock, reply)
            else:
                send(self.sock, reply, drain=False)
            self.written()
        except (ValueError, OSError):
            self.close()

    @Slot()
    def written(self):
        if self.sending and not self.closed and not self.sock.bytesToWrite():
            self.close()

    @Slot()
    def close(self):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        self.owner.peers.discard(self)
        if self.future is not None and self.future in self.owner.pending:
            # A disconnect cannot undo an admitted mutation. Retain its slot until
            # the owner finishes, but never send a late result to another socket.
            self.owner.pending[self.future] = None
        self.sock.disconnectFromServer()
        self.deleteLater()


class _Listener(QObject):
    def __init__(self, server, qt_server):
        super().__init__(qt_server)
        self.server = server
        self.peers = set()
        self.pending = {}
        server._wakeup.done.connect(self.completed, Qt.ConnectionType.QueuedConnection)

    def accept(self, sock):
        if len(self.peers) >= 12:
            sock.abort()
            sock.deleteLater()
            return
        peer = _Peer(self, sock)
        self.peers.add(peer)
        peer.start()

    @Slot(object)
    def completed(self, future):
        peer = self.pending.pop(future, None)
        if peer is None:
            return
        try:
            result = future.result()
        except ValueError as exc:
            peer.reply(error=str(exc)[:180])
        except Exception:
            peer.reply(error="runtime_error")
        else:
            peer.reply(result)


class Server:
    def __init__(self, profile, handler):
        self.profile, self.handler = profile, handler
        self.endpoint = Endpoint(registry=CATALOG.fingerprint, name="marvin-" + uuid4().hex, instance=uuid4().hex)
        self.loop = asyncio.get_running_loop()
        self.stop_event = threading.Event()
        self._wakeup = _Wakeup()
        self.listening = threading.Event()
        self.ready = threading.Event()
        self.outstanding = ()
        self.failure = None
        self.dot_failure = None
        self.thread = threading.Thread(target=self.run, name="local-ipc")

    def _stop(self):
        self.stop_event.set()
        self._wakeup.stop.emit()

    def start(self):
        self.thread.start()
        if not self.listening.wait(5):
            self._stop()
            self.thread.join()
            raise RuntimeError("Локальный IPC не открыл канал вовремя") from self.failure
        # The listener is bound. Wait for the atomic endpoint publication (including fsync)
        # to finish before advertising readiness, even on a busy installation volume.
        self.ready.wait()
        if self.failure:
            raise RuntimeError("Ошибка запуска локального IPC") from self.failure

    def send_dot_reply(self, sock, reply):
        # Size and serialization failures happen before the first byte is written.
        # Return a correlated error instead of closing a successful handshake silently.
        try:
            send(sock, reply, reply_limit=DOT_REPLY_LIMIT, drain=False)
        except ValueError as exc:
            code = "ipc_size" if str(exc) == "ipc_size" else "ipc_encoding"
            if self.dot_failure != code:
                logger.warning("dot_panel stage=encode code=%s", code)
                self.dot_failure = code
            send(sock, Reply(version=1, id=reply.id, error=code), drain=False)
        except OSError:
            if self.dot_failure != "ipc_write":
                logger.warning("dot_panel stage=send code=ipc_write")
                self.dot_failure = "ipc_write"
            raise
        else:
            if reply.error is None:
                self.dot_failure = None

    def run(self):
        server = None
        try:
            # Create the thread dispatcher before listen() registers socket notifiers.
            idle = QEventLoop()
            server = QLocalServer()
            server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
            server.setMaxPendingConnections(12)
            if not server.listen(self.endpoint.name):
                raise RuntimeError(server.errorString())
            # Blocking Qt accept holds the GIL. Only dispatch events while idle,
            # and queue stop so it survives the gap between the check and exec().
            server.newConnection.connect(idle.quit)
            self._wakeup.stop.connect(idle.quit, Qt.ConnectionType.QueuedConnection)
            self.listening.set()
            if self.stop_event.is_set():
                return
            atomic_write(
                self.profile / "instance.json", self.endpoint.model_dump_json().encode()
            )
            listener = _Listener(self, server)
            self.ready.set()
            while not self.stop_event.is_set():
                if not server.hasPendingConnections():
                    idle.exec()
                    continue
                sock = server.nextPendingConnection()
                if sock is None:
                    continue
                listener.accept(sock)
                # Process completions, timeouts and deferred deletion even when
                # new clients arrive faster than the listener can accept them.
                idle.processEvents()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            for peer in tuple(listener.peers):
                peer.close()
            self.outstanding = tuple(listener.pending)
        except Exception as exc:
            self.failure = exc  # Propagate worker startup/serving errors to start() or close().
        finally:
            try:
                if server is not None:
                    server.close()
                    delete(server)
                remove_endpoint(self.profile / "instance.json")
            except (OSError, RuntimeError) as exc:
                self.failure = self.failure or exc
            finally:
                self.listening.set()
                self.ready.set()

    async def close(self):
        self._stop()
        await asyncio.to_thread(self.thread.join)
        if self.outstanding:
            await asyncio.gather(*(asyncio.wrap_future(f) for f in self.outstanding),
                                 return_exceptions=True)
        if self.failure:
            raise RuntimeError("Ошибка завершения локального IPC") from self.failure
