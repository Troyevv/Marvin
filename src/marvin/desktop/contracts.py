"""Single-frame Desktop contracts. Geometry is always in physical desktop pixels."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal, Protocol

from pydantic import ConfigDict, Field

from marvin.core.config import Model

MAX_PIXELS = 16_777_216
MAX_BYTES = 8 * 1024 * 1024
Id = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Dimension = Annotated[int, Field(gt=0, le=16384)]


class Frozen(Model):
    model_config = ConfigDict(frozen=True)


class Rect(Frozen):
    x: int = Field(ge=-(2**31), lt=2**31)
    y: int = Field(ge=-(2**31), lt=2**31)
    width: Dimension
    height: Dimension

    def intersection(self, other):
        x, y = max(self.x, other.x), max(self.y, other.y)
        w = min(self.x + self.width, other.x + other.width) - x
        h = min(self.y + self.height, other.y + other.height) - y
        return Rect(x=x, y=y, width=w, height=h) if min(w, h) > 0 else None

    def check_size(self):
        if self.width * self.height > MAX_PIXELS:
            raise ValueError("size_limit")


class Display(Frozen):
    display_id: Id
    name: str
    primary: bool
    bounds: Rect
    work_area: Rect
    dpi: int
    orientation_degrees: Literal[0, 90, 180, 270]
    active_window_display: bool
    revision: Id


class Window(Frozen):
    window_id: Id
    pid: int
    process: str
    title: None = None  # Titles can contain document names and secrets.
    display_id: Id
    bounds: Rect
    dpi: int
    visible: bool
    minimized: bool
    foreground: bool


class ByDisplay(Frozen):
    kind: Literal["display"]
    display_id: Id
    revision: Id


class ByWindow(Frozen):
    kind: Literal["window"]
    window_id: Id


class Selector(Frozen):
    kind: Literal["primary", "active_window_display", "foreground_window"]


class Region(Frozen):
    kind: Literal["region"]
    bounds: Rect
    revision: Id


Target = Annotated[
    ByDisplay | ByWindow | Selector | Region, Field(discriminator="kind")
]


class Inventory(Frozen):
    skipped_windows: int = 0
    displays: list[Display]
    windows: list[Window]


class Bound(Frozen):
    """Resolved target. Neither confirmation nor capture resolves foreground again."""

    kind: Literal["window", "display", "region"]
    source_id: Id
    revision: Id
    bounds: Rect
    displays: tuple[Display, ...]
    window: Window | None = None  # Also anchors active_window_display.
    label: str


class Snapshot(Frozen):
    schema_version: Literal["1"] = "1"
    snapshot_id: Id
    source_id: Id
    kind: Literal["window", "display", "region"]
    bounds: Rect
    captured_at: datetime
    frame_times: list[datetime]
    display_dpi: dict[str, int]
    window_dpi: int | None
    revision: Id
    png_bytes: int
    limitations: list[str]


@dataclass(frozen=True)
class VisionFrame:
    png: bytes
    metadata: Snapshot


@dataclass(frozen=True)
class Destination:
    route: Literal["mcp_reply", "vision_provider"]
    session_id: str  # Opaque local binding. Never a caller-supplied identity.
    label: str


class VisionRecipient(Protocol):
    """Implemented by a trusted, capability-checked local provider adapter."""

    @property
    def destination(self) -> Destination: ...

    def require_available(self) -> None: ...

    async def deliver(
        self, frame: VisionFrame, authorize_transfer: Callable[[], Awaitable[None]]
    ): ...
