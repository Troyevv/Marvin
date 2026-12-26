"""Validate Android display data on the addressed link, without a server outbox."""

from hashlib import sha256

from pydantic import Field, model_validator

from marvin.core.config import Model
from marvin.core.link import encode
from marvin.core.metadata import DeviceID
from marvin.core.rich_response import RichResponse, Update
from . import editions


class Status(Model):
    profile_id: DeviceID
    message_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")


class Message(Status):
    title: str = Field(min_length=1, max_length=80)
    source: str = Field(min_length=1, max_length=64)
    content_markdown: str | None = Field(default=None, min_length=1, max_length=2048)
    rich_response: RichResponse | None = None

    @model_validator(mode="after")
    def has_content(self):
        if not (self.content_markdown or "").strip() and not (self.rich_response and self.rich_response.blocks):
            raise ValueError("invalid_argument")
        return self


class Revision(Status):
    revision: int = Field(ge=1, le=256)
    update: Update


TOOLS = {
    "marvin_show_message": Message,
    "marvin_get_message_status": Status,
    "marvin_update_message": Revision,
    "marvin_get_stream_status": Status,
}


def scope(db, family, row):
    if getattr(row, "kind", None) not in ("phone", "tablet"):
        return None
    profile = family.group(row)["profile_id"]
    if profile:
        # The existing detach marker also changes on A -> B -> A while the handset is offline.
        marker = db.execute("SELECT value FROM local_preferences WHERE name=?",
                            (editions.CUTOFF + row.device_id,)).fetchone()
        return dict(profile_id=profile, assignment=marker[0] if marker else "initial")


def prepare(call, owner):
    model = TOOLS[call["name"]]
    if not owner or call["arguments"].get("profile_id") != owner["profile_id"]:
        raise ValueError("permission_denied")
    try:
        value = model.model_validate(call["arguments"])
        payload = value.model_dump(mode="json", exclude_none=True)
        if model is not Status:
            call["payload_digest"] = sha256(encode(payload)).hexdigest()
    except (ValueError, OverflowError):
        raise ValueError("invalid_argument") from None
    call["arguments"] = payload
    call["inbox"] = owner


def example(name, family, row):
    profile = family.group(row)["profile_id"]
    if not profile:
        raise ValueError("permission_denied")
    data = dict(profile_id=profile, message_id="report-1")
    if TOOLS[name] is Message:
        data.update(title="Report", source="ChatGPT", content_markdown="Ready")
    elif TOOLS[name] is Revision:
        data.update(revision=1, update=dict(op="create", title="Report", source="ChatGPT",
                                           response=dict(version=1, blocks=[])))
    return data
