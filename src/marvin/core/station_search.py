"""Optional equipment query shared by panel IPC and EDGPT without loading the game package."""
from typing import Annotated

from pydantic import ConfigDict, Field, StringConstraints

from .config import Model

TypeName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80,
                                          pattern=r"^[A-Za-z0-9][A-Za-z0-9 ./'&+()-]*$")]


class ModuleFilter(Model):
    model_config = ConfigDict(serialize_by_alias=True)
    name: TypeName = Field(description="Exact English base name, e.g. Frame Shift Drive or Fuel Scoop.")
    size: int = Field(alias="class", ge=0, le=8, description="Equipment class, unrelated to landing pad size.")
    rating: str = Field(pattern="^[A-Z]$", description="One uppercase rating letter, e.g. A.")
    variant: TypeName | None = Field(None, description="Exact variant, e.g. SCO. Omit for the base model.")

    @property
    def full_name(self):
        return f"{self.name} ({self.variant})" if self.variant else self.name

    def matches(self, item):
        return (item is not None and self.name.casefold() == item.name.casefold()
                and self.size == item.size and self.rating == item.rating
                and (self.variant or "").casefold() == (item.variant or "").casefold())
