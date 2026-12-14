"""R3.1 public read contracts. Unit suffixes belong to the wire format."""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from marvin.core.observations import Facts

Category = Literal[
    "hardware",
    "resources",
    "gpu",
    "storage",
    "temperatures",
    "processes",
    "applications",
    "services",
    "scheduler",
    "startup",
    "adapters",
    "connections",
    "reachability",
    "events",
]
Id = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Name = Annotated[str, Field(max_length=512)]
Unit = Literal[
    "bytes", "percent", "celsius", "seconds", "count", "MHz", "ms", "Mbps", "hours", "volts", "rpm", "watts"
]
Reason = Literal[
    "not_reported",
    "access_denied",
    "source_unavailable",
    "unsupported",
    "timeout",
    "size_limit",
    "invalid_source_data",
    "no_sensor",
    "namespace_missing",
    "class_missing",
    "component_missing",
    "component_incompatible",
    "driver_unavailable",
]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class EventFilter(Model):
    """UTC-offset timestamps, at most seven days. Defaults to the last hour."""

    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    provider: (
        Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[\w .()/-]+$")]
        | None
    ) = None
    level: Literal[1, 2, 3, 4, 5] | None = Field(
        None, description="1 critical, 2 error, 3 warning, 4 information, 5 verbose."
    )

    def bounds(self):
        end = self.end or datetime.now(UTC)
        start = self.start or end - timedelta(hours=1)
        if not timedelta(0) < end - start <= timedelta(days=7):
            raise ValueError("invalid_argument")
        return {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "provider": self.provider,
            "level": self.level,
        }

    @model_validator(mode="after")
    def validate_period(self):
        self.bounds()
        return self


class Metric(Model):
    """A null reading always includes its source-specific reason."""

    name: Literal[
        "cpu_load",
        "ram_total",
        "ram_available",
        "logical_processors",
        "cores",
        "clock",
        "gpu_load",
        "vram_total",
        "vram_used",
        "temperature",
        "voltage",
        "fan_speed",
        "power",
        "capacity",
        "free",
        "working_set",
        "latency",
        "link_speed",
        "cpu_sample_duration",
        "cpu_min_interval_load",
        "uptime",
        "wear",
        "power_on",
        "read_uncorrected",
        "write_uncorrected",
        "kernel_cpu_time",
        "user_cpu_time",
    ]
    value: float | int | None
    unit: Unit
    reason: Reason | None = None

    @model_validator(mode="after")
    def consistent(self):
        if (self.value is None) != (self.reason is not None):
            raise ValueError("invalid_source_data")
        return self


class Observation(Model):
    """One source record. Event time is distinct from the source read time."""

    name: Name
    observed_at: AwareDatetime
    source: str
    metrics: list[Metric] = Field(default_factory=list, max_length=20)


class MemoryModule(Model):
    """One populated SMBIOS entry. Rates in MT/s, data width in bits, capacity in metrics."""

    slot: Name | None
    bank: Name | None
    memory_type: Name | None
    form_factor: Name | None
    speed_mt_s: int | None = Field(gt=0)
    configured_mt_s: int | None = Field(gt=0)
    data_width_bits: int | None = Field(gt=0)


class MonitorIdentity(Model):
    """Active EDID display. Manufacturer is the EDID code. No serial or instance path."""

    product_code: Name | None
    manufacture_year: int | None = Field(ge=1990, le=2245)


class PlugAndPlay(Model):
    """Present device. Hardware.version holds driver version. Signed is the Windows report."""

    device_class: Name | None
    status: Name | None
    problem_code: int | None = Field(ge=0)
    driver_provider: Name | None
    driver_date: date | None
    signed: bool | None
    driver_reason: Reason | None


class PhysicalDrive(Model):
    manufacturer: Name | None
    media_type: Name | None
    bus_type: Name | None
    firmware: Name | None


class NetworkCard(Model):
    model: Name | None
    driver_provider: Name | None
    driver_version: Name | None


class Hardware(Observation):
    """Use source for component identity. Missing inventory values mean not_reported unless a specific issue is supplied."""

    dimm: MemoryModule | None = Field(None, exclude_if=lambda value: value is None)
    monitor: MonitorIdentity | None = Field(None, exclude_if=lambda value: value is None)
    pnp: PlugAndPlay | None = Field(None, exclude_if=lambda value: value is None)
    bios_date: date | None = Field(None, exclude_if=lambda value: value is None)
    socket: Name | None = Field(None, exclude_if=lambda value: value is None)
    sensor_group: Name | None = None
    kind: Literal["os", "computer", "cpu", "memory", "graphics", "sensor"]
    version: Name | None = None
    manufacturer: Name | None = None

    @model_validator(mode="after")
    def check_monitor_year(self):
        # Older snapshots accepted the entire EDID byte range, including 1990 + 0xff.
        if self.monitor and self.monitor.manufacture_year and self.monitor.manufacture_year > self.observed_at.year:
            self.monitor = self.monitor.model_copy(update={"manufacture_year": None})
        return self


VolumeRole = Literal["user", "system", "service", "recovery", "unknown"]
DriveLetter = Annotated[str, Field(pattern=r"^[A-Z]:$")]


class Disk(Observation):
    physical: PhysicalDrive | None = Field(None, exclude_if=lambda value: value is None)
    disk_number: int | None = None
    drive_letter: DriveLetter | None = None
    volume_role: VolumeRole = "unknown"
    kind: Literal["disk", "volume"]
    device_id: Name | None = None
    filesystem: Name | None = None
    health: Literal["Healthy", "Warning", "Unhealthy", "Unknown"] | None = None
    health_reason: Reason | None = None


class Process(Observation):
    kind: Literal["process"]
    pid: int
    created_at: AwareDatetime | None


class Application(Observation):
    registry_key: Name | None = None
    kind: Literal["application"]
    version: Name | None
    publisher: Name | None


class Service(Observation):
    display_name: Name | None = None
    kind: Literal["service", "scheduled_task", "startup"]
    location: Name | None = None
    state: Name | None
    start_mode: Name | None = None


class Network(Observation):
    interface_index: int | None = Field(None, exclude_if=lambda value: value is None)
    adapter: NetworkCard | None = Field(None, exclude_if=lambda value: value is None)
    medium: Literal["ethernet", "wifi", "bluetooth", "other"] | None = None
    virtual: bool | None = None
    kind: Literal["adapter", "tcp", "udp", "ping"]
    state: Name | None = None
    local_address: Name | None = None
    local_port: int | None = None
    remote_address: Name | None = None
    remote_port: int | None = None
    pid: int | None = None


class Event(Observation):
    kind: Literal["event"]
    record_id: int
    event_id: int
    level: int
    event_time: AwareDatetime


Row = Annotated[
    Hardware | Disk | Process | Application | Service | Network | Event,
    Field(discriminator="kind"),
]


class UnavailableField(Model):
    field: Literal[
        "temperature",
        "voltage",
        "fan_speed",
        "power",
        "vram_total",
        "vram_used",
        "gpu_load",
        "health",
        "wear",
        "power_on",
        "read_uncorrected",
        "write_uncorrected",
    ]
    value: None = None
    unit: Unit | None
    reason: Reason


class SourceReport(Model):
    native_codes: list[Annotated[str, Field(pattern=r"^0x[0-9A-F]{8}$")]] = Field(default_factory=list, max_length=8)
    source: str
    coverage: str
    observed_at: AwareDatetime
    rows: int
    issues: list[Reason]
    unavailable_fields: list[UnavailableField] = Field(default_factory=list)


class VolumeFacts(Facts):
    drive_letter: DriveLetter | None = None
    volume_role: VolumeRole = "unknown"
    free_bytes: int
    capacity_bytes: int


class FreeSpaceDropFacts(VolumeFacts):
    lost_bytes: int = Field(gt=0)
    interval_seconds: float = Field(gt=0)


class FolderGrowthFacts(Facts):
    scope_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    logical_growth_bytes: int = Field(gt=0)
    interval_seconds: float = Field(gt=0)


class ResourceFacts(Facts):
    metric: Literal["cpu_percent", "ram_percent", "gpu_temperature_c", "memory_growth_mib_s"]
    value: float
    threshold: float
    duration_seconds: float
    application: str | None = Field(default=None, max_length=256)


class LoadFacts(Facts):
    minimum_percent: float
    interval_seconds: float


class ErrorFacts(Facts):
    event_id: int
    level: int


class HealthFacts(Facts):
    health: Literal["Healthy", "Warning", "Unhealthy"]


class Evidence(Model):
    schema_version: Literal[1] = 1
    source_event_id: str
    subject_id: str
    kind: Literal[
        "system.volume_space",
        "system.cpu_load",
        "system.log_error",
        "system.disk_health",
    ]
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    transition: Literal["point", "measurement"]
    position: Annotated[int, Field(ge=0, le=2**63 - 1)]
    historical: bool
    facts: VolumeFacts | LoadFacts | ErrorFacts | HealthFacts
    parent_event_id: None = None


class SnapshotInfo(Model):
    schema_version: Literal["1"] = "1"
    snapshot_id: Id
    category: Category
    completed_at: AwareDatetime
    status: Literal["complete", "partial", "unavailable"]
    rows: int
    sources: list[SourceReport]


class Page(Model):
    snapshot: SnapshotInfo
    items: list[Row]
    next_offset: int | None


class HistoryPage(Model):
    items: list[SnapshotInfo]
    before: int | None


class EvidencePage(Model):
    snapshot: SnapshotInfo
    items: list[Evidence]
    next_offset: int | None
