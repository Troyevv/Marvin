"""Read-only Global Resistance projection emitted by the WotC mod."""

import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from marvin.core.config import Model
from .models import Key

GAME = "steam:268500"
PRODUCER = "global_resistance"
MARKER = re.compile(rb"^(?:\[[^\]\r\n]{1,64}\]\s*)?(?:[A-Za-z0-9_]+:\s*)?MARVIN_GR_V1 ")
LOG_SUFFIX = ".log"
MAX_SCAN = 256 * 1024
Counter = Annotated[int, Field(ge=0, le=2**31 - 1)]


class Formation(Model, frozen=True):
    id: int = Field(ge=1, le=4, description="Persistent formation ID within this campaign")
    strength: int = Field(ge=0, le=12, description="Current combat-ready strength")
    experience: Counter
    losses: Counter
    recruits: Counter


class Region(Model, frozen=True):
    region: Key = Field(description="WotC region template name")
    control: int = Field(ge=-100, le=100, description="Negative favors ADVENT, positive favors Resistance")
    conflict: Counter = Field(description="Active conflict ID, zero when inactive")
    round: int = Field(ge=0, le=4, description="Completed strategic combat rounds in the active conflict")
    advantage: int = Field(ge=-24, le=24, description="Accumulated Resistance advantage")
    resistance_initiated: bool = Field(description="Resistance initiated the current conflict")
    last_conflict: Counter = Field(description="Last resolved conflict ID, zero before the first result")
    last_winner: Literal[-1, 0, 1] = Field(description="-1 ADVENT, 0 draw or no result, +1 Resistance")
    resistance: Formation
    advent: Formation


class War(Model, frozen=True):
    schema_id: Literal["xcom2.global_resistance.v1"]
    step: Counter = Field(description="Completed six-hour simulation steps since activation")
    magnetic: bool = Field(description="Whether XCOM completed MagnetizedWeapons")
    regions: list[Region] = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def consistent(self):
        if len({r.region for r in self.regions}) != 2 or {
            force.id for r in self.regions for force in (r.resistance, r.advent)
        } != {1, 2, 3, 4}:
            raise ValueError("invalid_regions")
        ids = set()
        for region in self.regions:
            if not region.conflict and (region.round or region.advantage or region.resistance_initiated):
                raise ValueError("inactive_conflict")
            if not region.last_conflict and region.last_winner:
                raise ValueError("missing_conflict")
            for number in (region.conflict, region.last_conflict):
                if number and number in ids:
                    raise ValueError("conflict")
                if number:
                    ids.add(number)
        return self


class Frame(War, frozen=True):
    schema_id: Literal["xcom2.global_resistance.v1"] = "xcom2.global_resistance.v1"
    version: Literal[1]
    campaign: UUID
    session: UUID


def summary(data):
    conflicts = sum(bool(region.conflict) for region in data.regions)
    return f"Global Resistance · шаг {data.step} · активных конфликтов: {conflicts}"


def is_log(game, producer):
    return game == GAME and producer == PRODUCER


def batch_from_line(raw, point, stream, seen):
    from .stream import Batch

    if len(raw) > 4096:
        raise ValueError("resource_limit")
    frame = Frame.model_validate_json(raw)
    campaign, session = frame.campaign.hex, frame.session.hex
    revision = frame.step * 2 + int(frame.magnetic)
    same_session = point and (campaign, session) == (point.campaign, point.session)
    if point and (revision < point.revision if same_session else seen(campaign, session)):
        return None
    position = (point.position if same_session and revision == point.revision
                else (point.position + 1 if point else 1))
    return Batch(
        version=1, game=GAME, producer=PRODUCER, stream=stream,
        campaign=campaign, branch=session, session=session, stream_epoch=1,
        through=position, revision=revision, snapshot=True, complete=True,
        records=[dict(version=1, position=position, subject="war", occurred_ms=None, kind="entity",
                      data=frame.model_dump(exclude={"version", "campaign", "session"}))],
    )


def next_frame(stream, offset, size, point, name, seen):
    """Scan only the bounded tail if the previous log cursor is unavailable."""
    if size - offset > MAX_SCAN:
        stream.seek(size - MAX_SCAN - 1)
        if stream.read(1) != b"\n":
            stream.readline(MAX_SCAN)
    else:
        stream.seek(offset)
    while stream.tell() < size:
        start = stream.tell()
        raw = stream.readline(MAX_SCAN)
        if not raw.endswith(b"\n"):
            return None, start
        marker = MARKER.match(raw.removeprefix(b"\xef\xbb\xbf"))
        if marker:
            found = batch_from_line(marker.string[marker.end():], point, name, seen)
            if found:
                return found, stream.tell()
    return None, stream.tell()
