"""Owner-created supply jobs. Only Operations can turn a suggestion into an X4 order."""
import time
from typing import Literal
from uuid import uuid4

from pydantic import Field

from marvin.core.config import Model
from marvin.core.operations import Id as OperationId
from ..protocol.models import Key, Position
from ..protocol.x4 import DetailQuery, ObjectID, SupplyCandidate, SupplyGoal, Transfer
from .supply import Allocation, stock


class Route(SupplyGoal):
    ship_ids: list[ObjectID] = Field(min_length=1, max_length=32)
    module_id: ObjectID | None = None

    def detail(self, ship):
        return DetailQuery(kind="detail", ship_id=ship, station_id=self.station_id,
                           destination_station_id=self.destination_station_id, ware_id=self.ware_id)


class Intent(Model):
    leg: Transfer
    cargo: Position
    station: Position
    transport: Key
    volume: Position
    request_key: Key | None = None


class Journey(Intent):
    stage: Literal["approval", "sending", "loading", "aboard", "transit", "unloading"]
    operation: OperationId
    order: ObjectID | None = None
    missing: int = 0
    in_space: bool = False
    pickup: "Journey | None" = None

    @property
    def loading(self):
        return self.leg.subject == self.leg.arguments.to_id

    @property
    def amount(self):
        return self.leg.arguments.quantity


class Entry(Model):
    at: int
    message: str
    operation: str = ""
    order: str = ""
    leg: Transfer | None = None


class Delivery(Model):
    id: Key = Field(default_factory=lambda: uuid4().hex)
    route: Route
    creation_key: Key | None = None
    initial_priority: int | None = None
    source: Key
    permit: Key
    campaign: Key
    branch: Key
    session: Key
    epoch: Position
    names: dict[str, str]
    priority: int = Field(ge=0, le=2)
    state: Literal["active", "paused", "blocked", "review", "completed", "stopped", "interrupted"] = "active"
    reason: str = ""
    current: Position | None = None
    shortfall: Position | None = None
    delivered: Position = 0
    trips: dict[ObjectID, Journey] = Field(default_factory=dict)
    intent: Intent | None = None
    history: list[Entry] = Field(default_factory=list)
    archives: list[OperationId] = Field(default_factory=list)
    recovering: bool = False
    problems: dict[ObjectID, str] = Field(default_factory=dict)

    @property
    def closed(self):
        return self.state in ("completed", "stopped")

    def record(self, message, trip=None):
        self.history.insert(0, Entry(at=int(time.time()), message=message, operation=trip.operation if trip else "",
                                     order=(trip.order or "") if trip else "", leg=trip.leg if trip else None))

    def halt(self, state, reason, trip=None):
        self.state, self.reason = state, reason
        if self.closed or state == "review":
            self.recovering = False
        self.record(reason, trip)

    def same_world(self, point):
        return (point.world() == (self.campaign, self.branch, self.session)
                and point.stream_epoch == self.epoch)

    def bind(self, operation):
        intent = self.intent
        key = intent.leg.subject
        prior = self.trips.get(key)
        if prior and (prior.stage != "aboard" or intent.leg.arguments.from_id != key):
            raise ValueError("conflict")
        trip = Journey(**intent.model_dump(), operation=operation, stage="approval", pickup=prior)
        self.trips[key] = trip
        self.intent = None
        return trip

    def rejected(self, ship):
        trip = self.trips.pop(ship)
        if trip.pickup:
            self.trips[ship] = trip.pickup

    def update_stock(self, rows):
        inventory = stock(rows, self.route.destination_station_id, self.route.ware_id)
        self.current = inventory["quantity"] if inventory else None

    def need(self):
        if self.route.module_id:
            if self.shortfall is None:
                return None
            return min(self.shortfall, self.route.target_stock - self.delivered)
        if self.current is not None:
            return self.route.target_stock - self.current

    def finish(self):
        need = self.need()
        if self.recovering or self.state not in ("active", "paused") or need is None or need > 0:
            return
        if all(t.stage == "aboard" for t in self.trips.values()):
            reason = "Целевой запас достигнут."
            if self.route.module_id:
                reason = "Дефицит устранён." if self.shortfall == 0 else "Лимит этой поставки исчерпан."
            self.halt("completed", reason + (
                " Неиспользованный груз остался на кораблях." if self.trips else ""))
            self.trips.clear()

    def observe(self, ship, rows):
        """A receipt proves reservation only. Require a matching pair of native stock deltas."""
        trip = self.trips[ship]
        args = trip.leg.arguments
        self.update_stock(rows)
        related = [r for r in rows if r["schema_id"] == "x4.ship_order.v1" and r["ship_id"] == ship]
        order = next((r for r in related if r["order_id"] == trip.order), None)
        if order:
            if order.get("failure"):
                self.halt("review", "X4 сообщила об ошибке приказа. Сверьте очередь и груз.", trip)
            elif not trip.loading:
                vessel = next(r for r in rows if r["schema_id"] == "x4.ship.v1")
                trip.in_space |= vessel.get("docked") is False
                docked = trip.in_space and vessel.get("docked") and order["index"] == 1
                trip.stage = "unloading" if docked else "transit"
            trip.missing = 0
            return
        cargo = stock(rows, ship, args.ware_id)
        station = stock(rows, args.from_id if trip.loading else args.to_id, args.ware_id)
        delta = trip.amount if trip.loading else -trip.amount
        if (not cargo or not station or cargo["quantity"] != trip.cargo + delta
                or station["quantity"] != trip.station - delta):
            trip.missing += 1
            if trip.missing >= 3:
                self.halt("review", "Приказ исчез. Изменения груза и склада не подтверждают результат.", trip)
            return
        if trip.loading:
            trip.stage = "aboard"
            self.record(f"{self.names[ship]} · на борт принято {trip.amount} ед.", trip)
        else:
            self.delivered += trip.amount
            del self.trips[ship]
            self.record(f"{self.names[ship]} · доставлено {trip.amount} ед.", trip)
        if self.route.module_id:
            self.shortfall = None
        self.finish()


def propose(jobs, job, ship, rows):
    """Allocate one immediately preparable leg. Never count future cargo as delivered."""
    goal = job.route
    job.update_stock(rows)
    job.finish()
    if job.closed:
        return None
    if job.current is None or job.need() is None:
        job.problems[ship] = "stock"
        return None
    allocation = Allocation()
    demand = job.need()
    own = job.trips.get(ship)
    cargo = stock(rows, ship, goal.ware_id)
    if not cargo or cargo.get("reserved") is None:
        job.problems[ship] = "stock"
        return None
    unloading = cargo["quantity"] > cargo["reserved"]
    if own:
        # Never turn a lost or reserved shipment into a second pickup.
        if own.stage != "aboard" or not unloading or cargo["quantity"] < own.cargo + own.amount:
            job.halt("review", "Состав груза изменился до выгрузки. Сверьте трюм.", own)
            return None
        demand = min(demand, own.amount)
    for other in jobs:
        if other.closed or other.source != job.source or other.campaign != job.campaign:
            continue
        if other is not job and other.intent and other.intent.leg.subject == ship:
            job.problems[ship] = "allocated"
            return None
        for key, trip in other.trips.items():
            if trip is own:
                continue
            allocation.used.add(key)
            allocation.space[other.route.destination_station_id, trip.transport] += trip.volume * trip.amount
            if other is job and not own:
                demand -= trip.amount
            # A single stock delta must remain attributable to a single order.
            station = goal.destination_station_id if unloading else goal.station_id
            endpoint = trip.leg.arguments.from_id if trip.loading else trip.leg.arguments.to_id
            if trip.stage != "aboard" and endpoint == station and other.route.ware_id == goal.ware_id:
                job.problems[ship] = "warehouse"
                return None
    if demand <= 0:
        job.problems[ship] = "incoming"
        return None
    option = SupplyCandidate(ship_id=ship)
    reason = allocation.allocate(goal, rows, option, demand, unloading)
    if reason:
        job.problems[ship] = reason
        return None
    job.problems.pop(ship, None)
    return option.next_leg
