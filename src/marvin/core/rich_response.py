"""Versioned, inert display data shared by the Gateway, outbox and native UI."""

import hashlib
import json
import time
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .models import Receipt

Label = Annotated[str, Field(min_length=1, max_length=120)]
Text = Annotated[str, Field(max_length=4096)]
Number = Annotated[float, Field(ge=-1e15, le=1e15, allow_inf_nan=False)]
Value = Annotated[str, Field(max_length=512)] | Number
Tone = Literal["info", "success", "warning", "error"]
Unit = Annotated[str, Field(max_length=24)]


class DisplayModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Markdown(DisplayModel):
    type: Literal["markdown"]
    text: Text


class Heading(DisplayModel):
    type: Literal["heading"]
    text: Label
    level: Annotated[int, Field(ge=1, le=3)] = 2


class Metric(DisplayModel):
    label: Label
    value: Value
    unit: Unit = ""


class Metrics(DisplayModel):
    type: Literal["metrics"]
    items: Annotated[list[Metric], Field(min_length=1, max_length=8)]


class Table(DisplayModel):
    type: Literal["table"]
    columns: Annotated[list[Label], Field(min_length=1, max_length=12)]
    rows: Annotated[
        list[Annotated[list[Value | None], Field(max_length=12)]], Field(max_length=64)
    ]

    @model_validator(mode="after")
    def rectangular(self):
        if any(len(row) != len(self.columns) for row in self.rows):
            raise ValueError("row width must match columns")
        return self


class Series(DisplayModel):
    name: Label
    values: Annotated[list[Number | None], Field(min_length=1, max_length=160)]


class Chart(DisplayModel):
    type: Literal["chart"]
    kind: Literal["line", "bar", "horizontal", "donut"]
    title: Label
    unit: Unit = ""
    labels: Annotated[list[Label], Field(min_length=1, max_length=160)]
    series: Annotated[list[Series], Field(min_length=1, max_length=6)]

    @model_validator(mode="after")
    def dimensions(self):
        if any(len(s.values) != len(self.labels) for s in self.series):
            raise ValueError("series length must match labels")
        if self.kind == "donut" and (
            len(self.series) != 1
            or len(self.labels) > 12
            or any(v is not None and v < 0 for v in self.series[0].values)
        ):
            raise ValueError(
                "donut requires one nonnegative series and at most 12 categories"
            )
        return self


class Progress(DisplayModel):
    type: Literal["progress"]
    label: Label
    value: Annotated[float, Field(ge=0, le=100)]


class Status(DisplayModel):
    type: Literal["status"]
    tone: Tone
    text: Label


class Step(DisplayModel):
    label: Label
    state: Literal["pending", "running", "success", "error", "skipped"]
    detail: Annotated[str, Field(max_length=320)] = ""


class Steps(DisplayModel):
    type: Literal["steps"]
    items: Annotated[list[Step], Field(min_length=1, max_length=16)]


class Comparison(DisplayModel):
    type: Literal["comparison"]
    label: Label
    before: Value
    after: Value
    unit: Unit = ""


class Code(DisplayModel):
    type: Literal["code"]
    language: Annotated[str, Field(max_length=32)] = ""
    text: Text


class Divider(DisplayModel):
    type: Literal["divider"]


Block = Annotated[
    Markdown
    | Heading
    | Metrics
    | Table
    | Chart
    | Progress
    | Status
    | Steps
    | Comparison
    | Code
    | Divider,
    Field(discriminator="type"),
]
Blocks = Annotated[list[Block], Field(max_length=32)]


class RichResponse(DisplayModel):
    version: Literal[1]
    blocks: Blocks

    @field_validator("version", mode="before")
    @classmethod
    def exact_version(cls, version):
        if type(version) is not int:
            raise ValueError("version must be an integer")
        return version

    @model_validator(mode="after")
    def byte_budget(self):
        if len(self.model_dump_json().encode()) > 16384:
            raise ValueError("response exceeds 16 KiB")
        return self


class Create(DisplayModel):
    op: Literal["create"]
    title: Annotated[str, Field(min_length=1, max_length=80)]
    source: Annotated[str, Field(min_length=1, max_length=64)]
    persistent: bool = False
    related_task_id: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")] | None = (
        None
    )
    response: RichResponse


class Append(DisplayModel):
    op: Literal["append"]
    blocks: Annotated[list[Block], Field(min_length=1, max_length=32)]


class Replace(DisplayModel):
    op: Literal["replace"]
    index: Annotated[int, Field(ge=0, lt=32)]
    block: Block


class End(DisplayModel):
    op: Literal["finish", "error", "cancel"]
    detail: Annotated[str, Field(max_length=320)] = ""


Update = Annotated[Create | Append | Replace | End, Field(discriminator="op")]


class StreamReceipt(Receipt):
    revision: int
    stream_state: Literal["open", "complete", "error", "cancelled", "timeout"]


def effective_state(payload, clock):
    stream = payload.get("stream")
    if not stream:
        return "complete"
    if stream["state"] == "open" and clock >= stream["deadline"]:
        return "timeout"
    return stream["state"]


def update_message(store, mid, revision, change, authorize, clock=time.time):
    digest = hashlib.sha256(change.model_dump_json().encode()).hexdigest()

    def commit(db):
        authorize()
        db.execute("BEGIN IMMEDIATE")
        moment = clock()
        row = db.execute(
            "SELECT payload, delivery FROM messages WHERE id=?", (mid,)
        ).fetchone()
        data = json.loads(row[0]) if row else {}
        stream = data.get("stream", {})
        retry = db.execute(
            "SELECT digest FROM message_revisions WHERE id=? AND revision=?",
            (mid, revision),
        ).fetchone()
        if retry:
            if retry[0] != digest or not stream:
                raise ValueError("conflict")
        else:
            if revision != stream.get("revision", 0) + 1:
                raise ValueError("conflict")
            if isinstance(change, Create):
                if (
                    row
                    or db.execute(
                        "SELECT 1 FROM expired_messages WHERE id=?", (mid,)
                    ).fetchone()
                ):
                    raise ValueError("conflict")
                data = change.model_dump(exclude={"op", "response"})
                data.update(
                    rich_response=change.response.model_dump(), content_markdown=""
                )
                state = "open"
            else:
                if not stream or effective_state(data, moment) != "open":
                    raise ValueError("conflict")
                blocks = data["rich_response"]["blocks"]
                state = "open"
                if isinstance(change, Append):
                    blocks.extend(b.model_dump() for b in change.blocks)
                elif isinstance(change, Replace):
                    if change.index >= len(blocks):
                        raise ValueError("invalid_argument")
                    blocks[change.index] = change.block.model_dump()
                else:
                    state = {
                        "finish": "complete",
                        "error": "error",
                        "cancel": "cancelled",
                    }[change.op]
                RichResponse.model_validate(data["rich_response"])
            if revision == 256 and state == "open":
                raise ValueError("invalid_argument")
            data["stream"] = dict(
                revision=revision,
                state=state,
                deadline=moment + 120,
                detail=change.detail if isinstance(change, End) else "",
            )
            raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            authorize()
            if row:
                db.execute("UPDATE messages SET payload=? WHERE id=?", (raw, mid))
            else:
                from .storage import audit

                db.execute("INSERT INTO messages VALUES (?,?,'queued')", (mid, raw))
                audit(db, "message.accept", mid)
            db.execute(
                "INSERT INTO message_revisions VALUES (?,?,?)", (mid, revision, digest)
            )
        return StreamReceipt(
            message_id=mid,
            status="accepted",
            delivery=row[1] if row else "queued",
            revision=data["stream"]["revision"],
            stream_state=effective_state(data, moment),
        )

    return store.run(commit)
