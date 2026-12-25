"""One projection per immutable X4 intent, shared by Operations and the local producer."""
from marvin.core.operations import canonical, sha
from .x4 import Assign, Cancel, Dock, Move, SetPause, SetRule, Trade, Transfer, validate_effect


def guard(step, rows):
    label = validate_effect(step, rows)
    by_id = {r.subject: r.data for r in rows}
    key, a = step.subject, step.arguments
    entity = by_id[key]

    def identity(obj):
        return (obj.schema_id, obj.owned, obj.name, obj.code)

    def title(obj):
        return " · ".join(" ".join(v.split())[:56] for v in (obj.name, obj.code, obj.sector) if v)

    def seal(*parts):
        return sha(canonical([step.model_dump(), *parts]))

    if isinstance(step, SetPause):
        station = by_id[entity.station_id]
        ordinal = f" · № {entity.ordinal}" if entity.ordinal else ""
        status = "Снять ручную паузу" if not a.paused else "Приостановить производство"
        return (seal(identity(station), entity.station_id, entity.name, entity.ordinal, entity.paused, entity.state,
                     entity.cause, [v.model_dump() for v in entity.products]),
                status, f"{title(station)}\n{entity.name}{ordinal} · только этот модуль")
    if isinstance(step, SetRule):
        rule = by_id[f"r_{a.rule_id}"]
        stock = next(r.data for r in rows if getattr(r.data, "container_id", None) == key and r.data.ware_id == a.ware_id)
        prior = stock.buy_rule if a.side == "buy" else stock.sell_rule
        before = by_id.get(f"r_{prior}")
        side = "закупки" if a.side == "buy" else "продажи"
        return (seal(identity(entity), prior, before.name if before else None, rule.name), f"Изменить правило {side}",
                f"{title(entity)}\n{stock.ware_name or a.ware_id} · {before.name[:64] if before else 'текущее правило' if prior and prior > 0 else 'без именованного правила'} → {rule.name[:64]}")
    queue = sorted((r.data for r in rows if r.data.schema_id == "x4.ship_order.v1" and r.data.ship_id == key),
                   key=lambda row: row.index)
    vessel = (identity(entity), entity.pilot, entity.commander_id, entity.assignment,
              [v.model_dump() for v in queue])
    name = title(entity)
    if isinstance(step, Dock):
        station = by_id[a.station_id]
        size = f" · {entity.ship_class}" if entity.ship_class else ""
        return (seal(vessel, identity(station), entity.ship_class), "Добавить стыковку",
                f"{name}{size}\nК станции {title(station)} · без резерва причала")
    if isinstance(step, Move):
        sector = next((getattr(v, "sector", None) for v in by_id.values()
                       if getattr(v, "sector_id", None) == a.sector_id and v.sector), None)
        return seal(vessel, sector), "Направить корабль в сектор", f"{name}\n{sector or 'Выбранный сектор'}"
    if isinstance(step, Assign):
        commander = by_id[a.commander_id]
        role = "торговля" if a.assignment == "trade" else "защита"
        return (seal(vessel, entity.subordinate_group, identity(commander), getattr(commander, "commander_id", None)),
                "Назначить командира", f"{name}\n{title(commander)} · {role}, группа {a.group}")
    if isinstance(step, Cancel):
        order = by_id["o_" + a.order_id]
        target = by_id.get(order.target)
        verb = {"DockAndWait":"Стыковка", "MoveToObject":"Перелёт", "AssignCommander":"Подчинение",
                "Trade":"Обмен", "TradePerform":"Обмен"}.get(order.order, order.order)
        return seal(vessel), "Снять приказ из очереди", f"{name}\n№ {order.index} · {verb}" + (
            " · " + target.name if getattr(target, "name", None) else "")
    if isinstance(step, Transfer):
        stock = sorted((r.subject, r.data.quantity, r.data.reserved, r.data.volume_m3, r.data.transport)
                       for r in rows if getattr(r.data, "container_id", None) in (a.from_id, a.to_id)
                       and r.data.ware_id == a.ware_id)
        target = by_id[a.from_id if key == a.to_id else a.to_id]
        quote = next(v for v in by_id.values() if getattr(v, "exchange", False) and v.ship_id == key
                     and v.station_id == target.station_id and v.ware_id == a.ware_id
                     and v.side == ("buy" if key == a.to_id else "sell"))
        storage = [v.model_dump() for v in by_id[a.to_id].storage if v.transport == quote.transport]
        return (seal(vessel, identity(target), stock, storage, quote.model_dump()), "Добавить перевозку",
                f"{title(by_id[a.from_id])} → {title(by_id[a.to_id])}\n{quote.ware_name or a.ware_id} × {a.quantity}")
    if isinstance(step, Trade):
        return seal(vessel, by_id["q_" + a.offer_id].model_dump()), "Торговый приказ", label
    raise ValueError("unsupported")


def control(registry, item, step):
    from .domain import RECORD
    from .stream import checkpoint

    def read(db):
        point = checkpoint(db, item)
        if not point or not point.complete:
            raise ValueError("x4_incomplete")
        rows = [RECORD.validate_json(row[0]) for row in db.execute(
            "SELECT body FROM live_state WHERE source=?", (item.id,))]
        return point, guard(step, rows)
    return registry.store.run(read)
