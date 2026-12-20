"""Bounded scalars common to snapshot and live contracts."""

from typing import Annotated

from pydantic import Field

Id = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.:-]{1,128}$")]
Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
Number = Annotated[int, Field(ge=-(2**53 - 1), le=2**53 - 1)]
Timestamp = Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|\+00:00)$")]
Position = Annotated[int, Field(ge=0, le=2**53-1)]
