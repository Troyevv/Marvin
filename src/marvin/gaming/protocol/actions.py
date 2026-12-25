"""One named effect per immutable host plan. Receipt lookups never submit an effect."""

import asyncio
import time
from typing import Literal
from uuid import uuid4

import httpx
from pydantic import Field

from marvin.core.config import Model
from marvin.core.operations import GamingPlan, GamingStep, Id, Digest, canonical
from .collect import receive, signed
from .live_tools import Select, Origin, origin
from .models import Key, Number
from .domain import EFFECT, EFFECTS, Effect, Arguments, describe
from .stream import Position, current


class ActionSelect(Select):
    scope: Key | None = Field(default=None, description="For a Stellaris game assistant turn use its active scope.")


class Discover(ActionSelect):
    pass


class Capability(Model):
    effect: Key
    title: str
    schema_version: Literal[1] = 1
    arguments_schema: str


class Offer(Model):
    origin: Origin
    capabilities: list[Capability]
    expires_in_seconds: Literal[300] = 300


class Prepare(ActionSelect):
    effect: Key
    subject: Key
    value: Number | None = None
    arguments: Arguments | None = None
    view_revision: Id
    idempotency_key: Key


class Lookup(ActionSelect):
    operation_id: Id


class Receipt(Model):
    operation_id: Id
    digest: Digest
    status: Literal["accepted", "applied", "rejected", "unknown"]
    revision: Position | None
    evidence: Key | None = Field(None, exclude_if=lambda value: value is None)


class Status(Model):
    source_id: Key
    operation_id: Id
    digest: Digest
    expires: int
    effect: Effect
    state: str
    error: str | None
    receipt: Receipt | None


ACTIONS = {
    "list_actions": (Discover, Offer, "Discover permitted actions for this world. Empty if unavailable."),
    "prepare_action": (Prepare, Status, "Prepare one effect for local owner approval. Requires operations and "
        "the named action permit. Use the current view_revision and the arguments_schema from list_actions. "
        "Same key and intent returns the original plan. TTL 300 seconds. "
        "Conflict on key reuse, stale_target after world change. No approval or effect here."),
    "get_action": (Lookup, Status, "Read scoped operation, expiry in Unix seconds and authoritative receipt "
        "when available. accepted is not applied. For needs_review only look up the receipt, never retry the effect."),
}


def decode(step):
    if not step.arguments_json:
        return EFFECT.validate_python(dict(effect=step.effect, subject=step.subject, value=step.value))
    typed = EFFECT.validate_json(step.arguments_json)
    title = describe(typed)
    if ((typed.effect, typed.subject) != (step.effect, step.subject)
            or not (step.description == title or typed.effect.startswith("x4_") and step.description.startswith(title + " · "))):
        raise ValueError("conflict")
    return typed


class Actions:
    def __init__(self, host, operations, *, instance=None, operation_grant="operations"):
        self.host = host
        self.ops = operations
        self.instance = instance or uuid4().hex
        self.operation_grant = operation_grant
        operations.register_provider("gaming_action", self)

    def inspect(self, plan):
        registry = self.host.connections
        item = registry.resolve(plan.source_id, plan.stream)
        if (not item or item.epoch != plan.permit or registry.device != plan.device_id
                or (item.game, item.target.producer, item.target.stream) != (plan.game, plan.producer, plan.stream)):
            raise ValueError("permission_denied")
        registry.authorize(item, "external")
        registry.authorize(item, plan.steps[0].effect)
        return item

    def authorize(self, plan, epoch):
        item = self.inspect(plan)
        registry = self.host.connections
        if plan.instance_id != self.instance or plan.policy_epoch != epoch or plan.expires <= time.time():
            raise ValueError("expired_plan")
        registry.access.require(registry.grant, epoch)
        registry.access.require(self.operation_grant, epoch)
        registry.authorize(item, "collect")
        point = current(registry, item)
        step = decode(plan.steps[0])
        if item.adapter == "stellaris_live":
            registry.stellaris.authorize(item, point, plan, step)
            return
        if item.adapter == "x4_live" and plan.steps[0].precondition:
            from .x4_guard import control
            if not point or registry.freshness(item, point)[1]:
                raise ValueError("x4_disconnected")
            if point.world() != (plan.campaign, plan.branch, plan.session) or point.stream_epoch != plan.stream_epoch:
                raise ValueError("x4_world")
            point, (proof, _, _) = control(registry, item, step)
            if point.world() != (plan.campaign, plan.branch, plan.session) or point.stream_epoch != plan.stream_epoch:
                raise ValueError("x4_world")
            if (point.revision < plan.revision or proof != plan.steps[0].precondition
                    or point.revision == plan.revision and point.view_revision != plan.view_revision):
                raise ValueError("stale_target")
            if step.effect not in origin(registry, item, point).actions:
                raise ValueError("x4_unavailable")
            return
        if (not point or point.view_revision != plan.view_revision or point.revision != plan.revision
                or point.world() != (plan.campaign, plan.branch, plan.session)
                or point.stream_epoch != plan.stream_epoch or step.effect not in origin(registry,item,point).actions):
            raise ValueError("stale_target")

    def request(self, item, query):
        reg = self.host.connections
        epoch = reg.access.require(self.operation_grant)
        if isinstance(query, Discover):
            info = origin(reg, item, current(reg, item))
            return Offer(origin=info, capabilities=[Capability(effect=name, title=EFFECTS[name][1],
                arguments_schema=canonical(EFFECTS[name][0].model_json_schema())) for name in info.actions])
        if isinstance(query, Prepare):
            typed = EFFECT.validate_python(query.model_dump(
                include={"effect","subject","value","arguments"}, exclude_none=True))
            reg.authorize(item, typed.effect)
            if item.adapter == "stellaris_live":
                reg.stellaris.validate(typed)
            step = GamingStep(effect=typed.effect, subject=typed.subject,
                              arguments_json=canonical(typed.model_dump()), description=describe(typed))

            def build(oid, profile, expires):
                point = current(reg, item)
                if not point or not all(point.world()) or query.view_revision != point.view_revision:
                    raise ValueError("stale_target")
                intent = step
                if item.adapter == "stellaris_live":
                    intent = reg.stellaris.intent(item, point, typed, step)
                if item.adapter == "x4_live":
                    from .x4_guard import control
                    point, (proof, caption, summary) = control(reg, item, typed)
                    if point.view_revision != query.view_revision or step.effect not in origin(reg, item, point).actions:
                        raise ValueError("stale_target")
                    intent = step.model_copy(update=dict(precondition=proof, caption=caption, summary=summary))
                return GamingPlan(operation_id=oid, profile=profile, device_id=reg.device,
                    instance_id=self.instance, grants=(self.operation_grant, reg.grant),
                    policy_epoch=epoch, expires=expires, source_id=item.source, permit=item.epoch,
                    game=item.game, producer=item.target.producer, stream=item.target.stream,
                    stream_epoch=point.stream_epoch, campaign=point.campaign, branch=point.branch,
                    session=point.session, revision=point.revision, view_revision=point.view_revision,
                    steps=(intent,), idempotency_key=query.idempotency_key)

            op = self.ops.prepare_provider("gaming_action", item.epoch + "." + query.idempotency_key,
                                           query.model_dump(exclude={"scope"}), build, epoch)
        else:
            op = self.ops.get(query.operation_id)
        if not isinstance(op.plan, GamingPlan) or self.inspect(op.plan) is not item:
            raise ValueError("permission_denied")
        receipt = None
        if item.adapter == "stellaris_live":
            receipt = reg.stellaris.receipt(op)
        elif isinstance(query, Lookup) and op.state in ("needs_review", "succeeded") and item.permit.collect:
            try:
                receipt = asyncio.run(self.exchange(op.plan, "receipt", lambda: self.inspect(op.plan)))
            except (OSError, ValueError, httpx.HTTPError):
                pass
        return Status(source_id=item.source, operation_id=op.plan.operation_id, expires=op.plan.expires,
                      digest=op.digest, effect=decode(op.plan.steps[0]), state=op.state, error=op.error, receipt=receipt)

    async def exchange(self, plan, route, authorize):
        item = self.inspect(plan)
        digest = self.ops.get(plan.operation_id).digest
        payload = dict(operation_id=plan.operation_id, digest=digest)
        if route == "action":
            payload.update(epoch=plan.stream_epoch, campaign=plan.campaign, branch=plan.branch,
                           session=plan.session, revision=plan.revision, expires=plan.expires,
                           effect=decode(plan.steps[0]).model_dump())
        options, verify = signed(item, route, payload, self.host.connections)
        async with asyncio.timeout(5), httpx.AsyncClient(trust_env=False, timeout=4) as client:
            authorize()
            async with client.stream("POST", **options) as response:
                receipt = Receipt.model_validate_json(verify(response, await receive(response)))
        if (receipt.operation_id != plan.operation_id or receipt.digest != digest
                or receipt.status == "applied" and (receipt.revision is None or receipt.revision < plan.revision)):
            raise ValueError("needs_review")
        return receipt

    def apply(self, plan, index, authorize):
        if plan.steps[index].effect == "stellaris_command":
            return self.host.connections.stellaris.apply(self.inspect(plan), plan, decode(plan.steps[index]), authorize)
        sent = False

        def guard():
            nonlocal sent
            authorize()
            sent = True

        try:
            receipt = asyncio.run(self.exchange(plan, "action", guard))
        except (ValueError, httpx.HTTPError, OSError) as exc:
            if not sent:
                raise
            try:
                receipt = asyncio.run(self.exchange(plan, "receipt", lambda: self.inspect(plan)))
            except (ValueError, httpx.HTTPError, OSError):
                raise ValueError("needs_review") from exc
        if receipt.status == "rejected":
            raise ValueError("x4_refused" if plan.steps[0].precondition else "stale_target")
        if receipt.status != "applied":
            raise ValueError("needs_review")
        return "applied"

    def reconcile(self, plan, index):
        # Recovery holds the Core writer. Query the receipt through scoped status outside it.
        return "unknown"

    def discard(self, oid):
        pass

    def rollback(self, *args):
        raise ValueError("unsupported")
