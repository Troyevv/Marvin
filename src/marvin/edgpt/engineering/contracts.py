"""Typed Planning & MCP contract. The local profile supplies the game scope."""
from typing import Annotated, Literal

from pydantic import Field, model_validator

from marvin.core.config import Model
from ..contracts import Short

Revision = Annotated[int, Field(ge=1, strict=True)]
FocusRevision = Annotated[int, Field(ge=0, strict=True)]
Status = Literal["draft", "active", "paused", "blocked", "revalidating", "completed", "cancelled"]
Section = Literal["configuration", "materials", "progress", "history"]


class Target(Model):
    slot_id: Short
    expected_module_symbol: Short
    blueprint_id: Short
    grade: Annotated[int, Field(ge=1, le=5, strict=True)]
    experimental_effect_id: Short | None = Field(default=None, description="Omit to retain the observed compatible effect. Null explicitly requests no effect.")
    snapshot_id: Short | None = None
    engineer: Short | None = None


class Targets(Model):
    catalog_version: Short
    targets: list[Target] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def unique_slots(self):
        if len({t.slot_id.casefold() for t in self.targets}) != len(self.targets):
            raise ValueError("duplicate slot")
        return self


class Focus(Model):
    select_for_guidance: bool = False
    expected_focus_revision: FocusRevision | None = None

    @model_validator(mode="after")
    def focus_revision(self):
        if self.select_for_guidance != (self.expected_focus_revision is not None):
            raise ValueError("selection requires the current focus revision")
        return self


class Create(Targets, Focus):
    op: Literal["create"]
    ship_id: Short
    title: Annotated[str, Field(min_length=1, max_length=100)]
    priority: Annotated[int, Field(ge=0, le=100, strict=True)] = 0
    activate: bool = False

    @model_validator(mode="after")
    def active_focus(self):
        if self.select_for_guidance and not self.activate:
            raise ValueError("selection requires activation")
        return self


class Existing(Model):
    plan_id: Short
    expected_revision: Revision


class Edit(Existing, Targets):
    op: Literal["edit_targets"]


class Activate(Existing, Focus):
    op: Literal["activate"]


class Select(Existing):
    op: Literal["select"]
    expected_focus_revision: FocusRevision


class Transition(Existing):
    op: Literal["pause", "resume", "cancel", "release_reserve"]


Change = Annotated[Create | Edit | Activate | Select | Transition, Field(discriminator="op")]


class Header(Model):
    plan_id: str
    revision: int
    title: str
    ship_id: str
    priority: int
    status: Status
    catalog_version: str
    reserve_held: bool
    selected: bool


class PlanList(Model):
    plans: list[Header]
    focused_plan_id: str | None
    focus_revision: int
    next_cursor: str | None


class Engineer(Model):
    display_name: str
    system: str | None = None
    base: str | None = None
    source: str
    unlock: str | None = None
    name: str
    max_grade: int = Field(description="Highest grade verified in this catalog for this specialization. Actual capability may be higher.")
    rank: int | None
    access: str | None


class Option(Model):
    blueprint_id: str
    name: str
    grades: list[int]
    effects: list[str]
    effect_labels: dict[str, str]
    engineers: list[Engineer]


class Options(Model):
    ship_id: str
    slot_id: str
    module_symbol: str | None
    snapshot_id: str | None
    source_time: str | None
    catalog_version: str
    options: list[Option]
    reason: str | None
    next_cursor: str | None


class Material(Model):
    grade: int
    inventory_limit: int
    gathering: str | None
    exchange: str | None = Field(default=None, description="Offline material trader ratios, offered units to received units, by source grade and group.")
    material_id: str
    name: str
    category: str
    needed: int
    stock: int | None
    other_reserve: int
    available: int | None
    deficit: int | None


class Comparison(Model):
    label: str
    before: float
    after: float
    unit: str


class Progress(Model):
    ingredients: dict[str, int]
    comparison: list[Comparison]
    slot_id: str
    engineer: Engineer | None
    current_grade: int | None
    current_effect: str | None
    current_blueprint: str | None
    current_quality: float | None = Field(description="Observed grade quality from 0 to 1, null if unknown.")
    grade_complete: bool
    effect_complete: bool | None = Field(description="True when satisfied or no change requested. Null when unverified.")
    complete: bool
    plannable: bool = Field(description="Slot permits planning. Rank or stock can still limit execution.")
    reasons: list[str]


class History(Model):
    status: Status
    reserve: dict[str, int]
    focus: str | None
    revision: int
    op: str
    time: str
    catalog_version: str
    targets: list[Target]


class Details(Model):
    plan: Header
    section: Section
    targets: list[Target] = []
    materials: list[Material] = []
    progress: list[Progress] = []
    history: list[History] = []
    needed: int | None = Field(description="Known units only when exact is false. Null means no reliable amount.")
    deficit: int | None
    exact: bool
    next_action: str
    source_time: str | None
    next_cursor: str | None


class Receipt(Model):
    receipt_id: str
    plan_id: str
    revision: int
    status: Status
    focused_plan_id: str | None
    focus_revision: int
    reserve_held: bool
    needed: int | None = Field(description="Known units only when exact is false. Null means no reliable amount.")
    exact: bool
    deficit: int | None
    next_action: str
