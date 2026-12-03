from typing import Literal
from pydantic import AwareDatetime, BaseModel, ConfigDict

Category = Literal[
    "calendar", "system", "projects", "edgpt", "news", "tasks", "recommendations"
]

class Notification(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, hide_input_in_errors=True)
    category: Category
    priority: Literal["info", "warning"] = "info"
    expires_at: AwareDatetime
