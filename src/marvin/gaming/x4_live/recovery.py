"""Rebind observations, never consent. All helpers here are read-only towards X4."""
from marvin.core.operations import GamingPlan

from ..protocol.actions import decode
from .supply import stock

WAITING = ("approval", "sending")


def linked(ops, job, trip):
    """The local queue is not an authority to cancel arbitrary Operations."""
    op = ops.get(trip.operation)
    plan = op.plan
    if (not isinstance(plan, GamingPlan) or plan.profile != ops.profile or plan.game != "x4"
            or plan.source_id != job.source or plan.stream != "control" or plan.campaign != job.campaign
            or not plan.idempotency_key.startswith("supply_")
            or trip.request_key and plan.idempotency_key != trip.request_key
            or decode(plan.steps[0]) != trip.leg):
        raise ValueError("conflict")
    return op


def attach(ops, job, *, failed_prepare=False):
    """Resolve the crash window between prepare_provider and the ledger's second commit."""
    intent = job.intent
    if not intent:
        return
    row = ops.core.run(lambda db: db.execute(
        "SELECT id FROM operations WHERE owner=? AND kind='gaming_action' AND request_key=?",
        (ops.profile, job.permit + "." + intent.request_key)).fetchone())
    if not row:
        if failed_prepare:
            # Synchronous provider rejection and no committed operation.
            job.intent = None
            return
        # Never submit the old intent to discover whether it ran.
        job.halt("review", "Не найдена запись подготовки в Operations. Повтор исключён.")
        return
    trip = job.bind(row[0])
    linked(ops, job, trip)
    job.record("Восстановлена связь с операцией.", trip)


def withdraw(ops, job):
    """Withdraw pending consent through Operations. A running order may already be in X4."""
    attach(ops, job)
    for ship, trip in list(job.trips.items()):
        if trip.stage not in WAITING:
            continue
        op = linked(ops, job, trip)
        if op.state in ("awaiting_approval", "approved", "running"):
            op = ops.cancel(trip.operation)
            job.record("Запрошена остановка в Operations.", trip)
        # Core.recover marks even unapproved plans needs_review. Only the durable
        # pending step proves that the write-ahead intent was never reached.
        if op.state in ("cancelled", "expired", "needs_review") and op.steps == ["pending"]:
            job.rejected(ship)
            job.record("Операция снята до отправки в игру.", trip)


def verify(job, ship, rows):
    """One fresh signed detail for each outstanding carrier before new planning."""
    goal = job.route
    vessel = next((r for r in rows if r.get("schema_id") == "x4.ship.v1" and r["ship_id"] == ship), None)
    stations = {r["station_id"]: r for r in rows if r["schema_id"] == "x4.station.v1"}
    for key, obj in ((ship, vessel), (goal.station_id, stations.get(goal.station_id)),
                     (goal.destination_station_id, stations.get(goal.destination_station_id))):
        if not obj or not obj["owned"] or not stock(rows, key, goal.ware_id):
            raise ValueError("x4_incomplete")
        if obj.get("code") and not job.names[key].endswith(" · " + obj["code"]):
            job.halt("review", "Игровой код объекта изменился. Проверьте корабль и обе станции.")
            return
    job.update_stock(rows)
    trip = job.trips.get(ship)
    if not trip:
        return
    orders = [r for r in rows if r["schema_id"] == "x4.ship_order.v1" and r["ship_id"] == ship]
    match = next((o for o in orders if o["order_id"] == trip.order), None)
    if not trip.order or trip.stage in WAITING:
        job.halt("review", "Не удалось связать приказ с квитанцией.", trip)
    elif not match and orders:
        job.halt("review", "В очереди другой приказ. Сверьте его с грузом и складом.", trip)
    elif trip.stage == "aboard":
        cargo = stock(rows, ship, goal.ware_id)
        if match or cargo["quantity"] != trip.cargo + trip.amount:
            job.halt("review", "После восстановления груз или очередь отличаются от ожидаемых.", trip)
    elif match and (match["order"] not in ("Trade", "TradePerform") or
                    match["state"] in ("failed", "disabled") or not match.get("marvin")):
        job.halt("review", "Приказ в очереди не удалось однозначно связать с Marvin.", trip)
    else:
        job.observe(ship, rows)
        if trip.missing:
            job.halt("review", "Приказ отсутствует. Остатки не подтверждают передачу груза.", trip)
