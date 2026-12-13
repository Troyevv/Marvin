"""Optional equipment query shared by panel IPC and EDGPT without loading the game package."""
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StringConstraints, field_validator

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


ShipName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64,
                                          pattern=r"^[A-Za-z0-9][A-Za-z0-9 _.-]*$")]

AtlasText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=96,
                                           pattern=r"^[^\x00-\x1f]+$")]


class SystemFilter(Model):
    name: AtlasText | None = Field(None, description="System name. A non-exact search returns candidates.")
    system_address: str | None = Field(None, pattern=r"^[1-9][0-9]{0,19}$", description="Exact decimal SystemAddress.")
    body_id: str | None = Field(None, pattern=r"^(0|[1-9][0-9]{0,9})$", description="BodyID within this system, including 0.")
    body_type: Literal["star", "planet", "moon"] | None = None
    body_name: AtlasText | None = Field(None, description="Case-insensitive substring within the selected system.")

    @field_validator("system_address")
    @classmethod
    def address_range(cls, v):
        if v and int(v) >= 2**64:
            raise ValueError("SystemAddress exceeds uint64")
        return v
