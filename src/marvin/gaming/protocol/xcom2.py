"""Read-only Global Resistance projection emitted by the WotC mod."""

import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from marvin.core.config import Model
from .models import Key

GAME = "steam:268500"
PRODUCER = "global_resistance"
MARKER = re.compile(rb"^(?:\[[^\]\r\n]{1,64}\]\s*)?(?:[A-Za-z0-9_]+:\s*)?MARVIN_GR_V([12]) ")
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


class Estimate(Model, frozen=True):
    region: Key
    as_of: Counter
    band: Literal[-1, 0, 1]
    resistance_min: int = Field(ge=0, le=20, multiple_of=5, description="Lower bound of a five-person band")
    advent_min: int = Field(ge=0, le=20, multiple_of=5, description="Lower bound of a five-person band")
    fighting: bool


class Contact(Model, frozen=True):
    region: Key
    control: int = Field(ge=-100, le=100)
    conflict: Counter
    round: int = Field(ge=0, le=6)
    advantage: int = Field(ge=-24, le=24)
    forces: list[Annotated[list[Counter], Field(min_length=4, max_length=4)]] = Field(
        min_length=4, max_length=4,
        description="Resistance line, reserve, ADVENT line, reserve. Each row is ID, living, ready, dead.")


class Theater(Model, frozen=True):
    """One bounded, player-visible frame. No roster or exact fields on estimates."""

    schema_id: Literal["xcom2.global_resistance.war.v2"]
    revision: Counter
    step: Counter
    capacity: int = Field(ge=8, le=12)
    weapon: Literal[0, 1, 2]
    armor: Literal[0, 1, 2]
    force_level: int = Field(ge=0, le=100)
    supply_pct: int = Field(ge=-35, le=35, description="Forecast only, never a resource grant")
    regions: list[Contact | Estimate] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def consistent(self):
        if len({r.region for r in self.regions}) != len(self.regions):
            raise ValueError("invalid_regions")
        ids, battles = set(), set()
        for region in self.regions:
            if isinstance(region, Estimate):
                if region.as_of > self.step:
                    raise ValueError("future_report")
                continue
            if region.conflict:
                if region.conflict in battles:
                    raise ValueError("conflict")
                battles.add(region.conflict)
            elif region.round or region.advantage:
                raise ValueError("inactive_conflict")
            for number, living, ready, _ in region.forces:
                if not number or number in ids or not ready <= living <= self.capacity:
                    raise ValueError("invalid_formation")
                ids.add(number)
        return self


class FrameV2(Theater, frozen=True):
    schema_id: Literal["xcom2.global_resistance.war.v2"] = "xcom2.global_resistance.war.v2"
    version: Literal[2]
    campaign: UUID
    session: UUID


def theater_summary(data):
    contacts = [r for r in data.regions if isinstance(r, Contact)]
    return (f"Global Resistance · шаг {data.step} · контакт {len(contacts)}/{len(data.regions)}"
            f" · подтверждено боёв {sum(bool(r.conflict) for r in contacts)}"
            f" · прогноз снабжения {data.supply_pct:+d}%")


def summary(data):
    conflicts = sum(bool(region.conflict) for region in data.regions)
    return f"Global Resistance · шаг {data.step} · активных конфликтов: {conflicts}"


def is_log(game, producer):
    return game == GAME and producer == PRODUCER


def batch_from_frame(frame, point, stream, seen):
    from .stream import Batch

    campaign, session = frame.campaign.hex, frame.session.hex
    revision = frame.revision if isinstance(frame, FrameV2) else frame.step * 2 + int(frame.magnetic)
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


def start_offset(stream, offset, size):
    """Align the bounded tail with a real line boundary, even during appends."""
    if size - offset <= MAX_SCAN:
        return offset
    stream.seek(size - MAX_SCAN - 1)
    if stream.read(1) != b"\n":
        if not stream.readline(MAX_SCAN).endswith(b"\n"):
            return offset
    return stream.tell()
