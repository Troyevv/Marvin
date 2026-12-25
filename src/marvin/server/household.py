"""Owner-managed grouping for existing paired devices. Never an access grant."""

from typing import Literal
from uuid import uuid4

from pydantic import Field

from marvin.core.config import Model
from marvin.core.metadata import DeviceID, Digest, Label
from marvin.core.storage import audit
from . import editions, measurements


class Assignment(Model):
    credential: Digest
    owner: DeviceID | Literal["shared"]


class Household(Model):
    version: Literal[1] = 1
    generation: int = Field(default=0, ge=0)
    profiles: dict[DeviceID, Label] = Field(default_factory=dict, max_length=32)
    assignments: dict[DeviceID, Assignment] = Field(default_factory=dict)

    def group(self, row):
        entry = self.assignments.get(row.device_id)
        owner = entry.owner if entry and entry.credential == row.digest else None
        return dict(shared=owner == "shared", profile_id=owner if owner in self.profiles else None)


def read(db):
    value = db.execute("SELECT value FROM local_preferences WHERE name='server.household'").fetchone()
    return Household.model_validate_json(value[0]) if value else Household()


def change(db, generation, credentials, action, target, value):
    current = read(db)
    if current.generation != generation:
        raise ValueError("stale_revision")
    previous = current.assignments
    current.assignments = {key: item for key, item in current.assignments.items()
                           if credentials.get(key) == item.credential}
    if action in ("create", "rename"):
        if action == "create":
            target = str(uuid4())
        elif target not in current.profiles:
            raise ValueError("invalid_argument")
        name = value.strip()
        if any(other.casefold() == name.casefold() and key != target for key, other in current.profiles.items()):
            raise ValueError("duplicate_name")
        current.profiles[target] = name
    elif action == "remove" and target in current.profiles:
        if any(item.owner == target for item in current.assignments.values()):
            raise ValueError("profile_in_use")
        del current.profiles[target]
    elif action == "assign" and target in credentials:
        if value == "":
            current.assignments.pop(target, None)
        elif value in current.profiles or value == "shared":
            current.assignments[target] = Assignment(credential=credentials[target], owner=value)
        else:
            raise ValueError("invalid_argument")
    else:
        raise ValueError("invalid_argument")
    for device, entry in previous.items():
        if current.assignments.get(device) != entry:
            editions.detach(db, device, entry.owner)
            measurements.discard(db, device)
    current.generation += 1
    checked = Household.model_validate(current.model_dump())
    db.execute("INSERT OR REPLACE INTO local_preferences VALUES ('server.household', ?)",
               (checked.model_dump_json(),))
    audit(db, "household." + action, target)
