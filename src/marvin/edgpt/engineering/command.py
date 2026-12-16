"""Private Command IPC uses the same queries and mutation as the Gateway."""
import time
from uuid import uuid4

from pydantic import TypeAdapter

from ..paging import signature
from .budget import catalog
from .contracts import Change
from .tools import confirmation

COMMAND = TypeAdapter(Change)


def run(service, cmd, authorize):
    authorize()
    if cmd.action == "overview":
        return {"ships": service.ships(), **service.listing(),
                "material_groups": {k:m["group"] for k,m in catalog()["materials"].items()},
                "engineers": {k:e["display_name"] for k,e in catalog()["engineers"].items()},
                "blueprints": {k:b["name"] for k,b in catalog()["blueprints"].items()},
                "effects": {k:e["display_name"] for k,e in catalog()["effects"].items()}, "pilot": service.read(lambda s: signature(s.scope))}
    if cmd.action == "options":
        return service.options(cmd.ship_id, cmd.slot_id)
    if cmd.action == "detail":
        return service.detail(cmd.plan_id, cmd.section, cmd.cursor)
    change = COMMAND.validate_json(cmd.body)
    if cmd.action == "preview":
        plan_id = uuid4().hex if change.op == "create" else change.plan_id
        def preview(s):
            if signature(s.scope) != cmd.pilot:
                raise ValueError("conflict")
            intent = service.intent(s, change, plan_id)
            return dict(confirmation(intent), digest=signature(intent), proposed_id=plan_id,
                        deadline=time.monotonic() + 30, key=uuid4().hex)
        return service.read(preview)

    def verify(intent):
        if signature(intent["scope"]) != cmd.pilot or signature(intent) != cmd.digest:
            raise ValueError("conflict")

    def current():
        authorize()
        if time.monotonic() >= cmd.deadline:
            raise ValueError("timeout")
    if not all((cmd.digest, cmd.key, cmd.proposed_id, cmd.deadline)):
        raise ValueError("invalid_argument")
    return service.change(cmd.key, change, current, verify, proposed_id=cmd.proposed_id)
