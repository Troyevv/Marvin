"""Public diagnostics for the explicitly requested, read-only NTFS accelerator."""

from typing import Literal
from pydantic import Field
from marvin.core.config import Model


class IndexAccelerationStatus(Model):
    state: Literal["available", "not_installed", "awaiting_uac", "scanning", "finished", "declined", "unavailable"]
    first_report_seconds: float | None = Field(None, ge=0, description="From local request through UAC to the first returned report using a revalidated MFT candidate.")
    first_folder_seconds: float | None = Field(None, ge=0, description="From the local request to the first report containing a complete independently rechecked folder selected by the MFT reader.")
    enumerate_seconds: float | None = Field(None, ge=0, description="Elapsed time collecting and selecting NTFS layout records.")
    verify_seconds: float | None = Field(None, ge=0, description="Time verifying visibility and identity under the initiating Windows token.")
    size_seconds: float | None = Field(None, ge=0, description="Time obtaining current verified sizes.")
    aggregate_seconds: float | None = Field(None, ge=0, description="Time spent selecting report candidates and grouping verified file names for presentation.")
    exhausted: bool | None = Field(None, description="The helper reached the end of its candidates. Does not establish index completeness.")
