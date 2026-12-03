"""Optional producer binding to the shared observation contract introduced in PR #58."""

from pydantic import BaseModel, ConfigDict

try:
    from marvin.core.observations import (
        Facts,
        EventKind,
        Observation,
        enqueue,
        drain_outbox,
        OUTBOX_SCHEMA,
    )
except ModuleNotFoundError as exc:
    if exc.name != "marvin.core.observations":
        raise

    # Main before #58 can serve identical typed evidence locally.
    class Facts(BaseModel):
        model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    EventKind = None
    # Reserve the v1 layout in standalone builds too, so the same profile can
    # move between the two branches without a divergent SQLite user_version.
    OUTBOX_SCHEMA = """CREATE TABLE observation_outbox (
        source_id TEXT PRIMARY KEY, digest TEXT NOT NULL, observation TEXT, status TEXT NOT NULL
    )"""


def manifest_fields():
    if EventKind is None:
        return {}
    from .contracts import ErrorFacts, HealthFacts, LoadFacts, VolumeFacts

    return {
        "event_kinds": (
            EventKind(
                "system.volume_space",
                "system",
                "system_inventory",
                ("measurement",),
                VolumeFacts,
            ),
            EventKind(
                "system.cpu_load",
                "system",
                "system_inventory",
                ("measurement",),
                LoadFacts,
            ),
            EventKind(
                "system.disk_health",
                "system",
                "system_inventory",
                ("measurement",),
                HealthFacts,
            ),
            EventKind(
                "system.log_error",
                "system",
                "system_event_metadata",
                ("point",),
                ErrorFacts,
            ),
        )
    }


def record(db, item):
    if EventKind is not None:
        enqueue(db, Observation.model_validate(item.model_dump(mode="json")))
