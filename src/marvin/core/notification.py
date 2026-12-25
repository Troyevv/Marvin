from typing import Literal
from .observations import Id
from typing import Annotated
from pydantic import Field
from pydantic import AwareDatetime, BaseModel, ConfigDict

Category = Literal[
    "calendar", "system", "projects", "edgpt", "news", "tasks", "recommendations"
]

class Notification(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, hide_input_in_errors=True)
    category: Category
    priority: Literal["info", "warning"] = "info"
    expires_at: AwareDatetime


class SteamFinding(BaseModel):
    """Optional finding for an investigated Steam initiative. Supply a conclusion, not credentials."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["deal", "interesting_update", "return_to_game", "store_recommendation"]
    title: str = Field(min_length=1, max_length=140)
    summary: str = Field(min_length=1, max_length=360)
    app_id: int | None = Field(
        None, strict=True, ge=1, le=4294967295, exclude_if=lambda value: value is None,
        description="Required only for steam.research_requested. Copy the verified Steam Store AppID.",
    )


class InitiativeCorrelation(BaseModel):
    """Copy only from data in the signed significant-event webhook on this device."""
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    event_id: Id
    device_id: Id
    reply_token: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class DotRequestCorrelation(BaseModel):
    """Credentials copied from the original marvin.request.created webhook."""
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    request_id: Id
    device_id: Id
    reply_token: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{43}$")]
