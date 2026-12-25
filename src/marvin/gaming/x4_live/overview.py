"""Small owner-only X4 view. Never combine observations from different worlds."""
import json
from pathlib import Path
import time

from ..protocol.stream import checkpoint
from ..protocol.x4 import EFFECTS, SupplyGoal
from .supply import Allocation, stock
from .install import BUNDLE, build_id, BUILD

LABELS = {"fleet":"Флот", "stations":"Станции", "economy":"Экономика", "control":"Управление"}
CAUSES = {"resources":"Не хватает ресурсов", "storage":"Нет места", "damaged":"Повреждение",
          "manual":"Ручная пауза", "hacked":"Взлом"}
ORDERS = {"Undock":"Взлёт", "DockAndWait":"Стыковка", "MoveToObject":"Перелёт", "MoveWait":"Ожидание",
          "Trade":"Торговля", "TradePerform":"Обмен", "AssignCommander":"Подчинение"}


def recent(service, source):
    provider = getattr(service, "actions", None)
    if not provider:
        return []
    ops = provider.ops

    def read(db):
        rows = db.execute("""SELECT id, (SELECT at FROM audit WHERE event='operation.prepared'
            AND object_id=operations.id ORDER BY id LIMIT 1) FROM operations WHERE owner=? AND kind='gaming_action'
            AND json_extract(manifest,'$.source_id')=? ORDER BY rowid DESC LIMIT 8""", (ops.profile, source))
        results = []
        for oid, created in rows:
            try:
                op = ops._view(db, oid)
            except ValueError:
                continue
            step = op.plan.steps[0]
            results.append(dict(effect=step.effect, title=step.caption or EFFECTS.get(step.effect, (None,"Игровой приказ"))[1],
                                detail=step.summary, state=op.state, error=op.error, created=created,
                                denied=bool(db.execute("SELECT 1 FROM audit WHERE event='operation.denied' AND object_id=?",
                                                       (oid,)).fetchone())))
        return results
    return ops.core.run(read)


REASONS = {
    "unavailable": "Нужен ваш корабль с пилотом, без игрока на борту",
    "assigned": "Корабль подчинён командиру",
    "busy": "Есть приказы в очереди",
    "dock": "Совместимость с причалом не подтверждена",
    "stock": "Нет подтверждённого свободного запаса",
    "capacity": "Нет подходящего свободного места для груза",
    "exchange": "Нужен один доступный обмен. Выберите перевозчика первым и укажите товар",
    "allocated": "Корабль уже учтён в другом рейсе",
}


def supply_cards(rows, controls, assess):
    # Module availability is not station inventory. Do not sum possibly shared deficits.
    needs, labels, stations, modules = {}, {}, {}, {}
    for row in rows:
        if row["schema_id"] == "x4.station.v1" and row.get("owned"):
            stations[row["station_id"]] = row.get("code") or row["name"]
        if row.get("cause") != "resources" or row.get("paused"):
            continue
        for part in row["inputs"]:
            if part.get("available") is None:
                continue
            key = row["station_id"], part["ware_id"]
            missing = part["quantity"] - part["available"]
            if missing > needs.get(key, 0):
                needs[key] = missing
                modules[key] = row
                labels[key] = part.get("ware_name") or part["ware_id"]
    cards = {}
    allocation = Allocation()
    ships = {r["ship_id"]:controls[r["ship_id"]] for r in rows
             if r["schema_id"] == "x4.ship.v1" and r["ship_id"] in controls}
    observations = [r for r in rows if r["schema_id"] != "x4.ship.v1"] + list(ships.values())
    for (dest, ware), missing in needs.items():
        if dest not in stations:
            continue
        module = modules[dest, ware]
        card = dict(title=f"{labels[dest, ware]} → {stations[dest]}", detail=f"Не хватает {missing} ед. на партию",
                    destination=dest, station=stations[dest], ware=ware, product=labels[dest, ware],
                    module=module["module_id"], facility=module["name"], missing=missing,
                    note="Для расчёта нужны свежие данные кораблей, станций, экономики и управления.")
        cards[dest, ware] = card
        if not assess:
            continue
        donor = next((s for s in stations if s != dest), None)
        if not donor or not ships:
            card["note"] = "Добавьте вторую станцию и перевозчика в область наблюдения."
            continue
        # The local goal is relative to the reported module shortfall.
        keep = 0
        if (donor, ware) in needs:
            keep = (stock(observations, donor, ware) or {}).get("quantity", 0)
        goal = SupplyGoal(station_id=donor, destination_station_id=dest, ware_id=ware,
                          target_stock=min(missing, 2147483647), ship_ids=list(ships), keep=keep)
        result = allocation.plan(goal, dict.fromkeys(ships, observations), 0)
        notes = []
        for option in result.candidates:
            ship = ships[option.ship_id]
            name = ship.get("code") or ship["name"]
            if option.next_leg:
                args = option.next_leg.arguments
                if args.from_id == donor:
                    notes.append(f"Погрузка до {args.quantity} · {stations[donor]} → {name}. Затем проверьте выгрузку.")
                else:
                    notes.append(f"Выгрузка до {args.quantity} · {name} → {stations[dest]}")
            elif option.reason in REASONS:
                notes.append(f"{name} · {REASONS[option.reason]}")
        rest = missing - goal.target_stock + result.unallocated
        card["detail"] += f" · без перевозки {rest} ед."
        card["note"] = "\n".join(notes)
    return cards


def compact(rows, controls=None, assess=False):
    routes = supply_cards(rows, controls or {}, assess)
    ships, stations, offers, issues, balance = [], [], [], [], None
    for d in rows:
        kind = d["schema_id"]
        if kind == "x4.ambient.v1":
            balance = d
        if kind in ("x4.ship.v1", "x4.station.v1"):
            ship = kind == "x4.ship.v1"
            key = d.get("ship_id") or d["station_id"]
            notes = []
            if ship:
                check = (controls or {}).get(key, {})
                if check.get("occupied"):
                    notes.append("Вы на борту · дистанционные приказы закрыты")
                for pair in check.get("docking", []):
                    target = next((s for s in rows if s["schema_id"] == "x4.station.v1"
                                   and s["station_id"] == pair["station_id"]), None)
                    if target:
                        status = {True:"возможна, без резерва", False:"X4 не разрешает · причина неизвестна"}.get(
                            pair.get("possible"), "нет данных о совместимости")
                        notes.append(f"Стыковка · {target['name']} {target.get('code') or ''} — {status}")
                if check.get("dock_selectable") is False:
                    notes.append("Приказ стыковки сейчас недоступен")
                if d.get("fleet_name"):
                    notes.append(d["fleet_name"])
                if not d["pilot"]:
                    notes.append("Нет пилота")
                if d.get("docked"):
                    notes.append("Пристыкован")
                orders = sorted((o for o in rows if o.get("order_id") and o["ship_id"] == key),
                                key=lambda o: o["index"])
                notes.append(" → ".join(ORDERS.get(o["order"], o["order"]) +
                              (" · Marvin" if o.get("marvin") else "") for o in orders[:3])
                             if orders else "В выборке нет приказов")
                if len(orders) > 3:
                    notes.append(f"Ещё {len(orders)-3} в очереди")
            stock = [f"{v.get('ware_name') or v['ware_id']} × {v['quantity']}" for v in rows
                     if v.get("container_id") == key]
            if stock:
                notes.append("   ·   ".join(stock)[:380])
            holds = d.get("storage") or []
            if holds:
                notes.append(f"Свободно {sum(h['free_m3'] for h in holds)} м³")
            for m in rows:
                if ship or not m.get("module_id") or m["station_id"] != key:
                    continue
                reason = CAUSES.get(m["cause"], {"producing":"Производство", "empty":"Нет заказа"}.get(
                    m["state"], "Нет подтверждённой причины"))
                title = m["name"] + (f" · № {m['ordinal']}" if m.get("ordinal") else "")
                notes.append(title + " — " + reason)
                if m["cause"] in CAUSES:
                    missing = []
                    if m["cause"] == "resources":
                        for part in m["inputs"]:
                            available = part.get("available")
                            name = part.get("ware_name") or part["ware_id"]
                            if available is None:
                                missing.append(f"{name} · нужно {part['quantity']}, остаток неизвестен")
                            elif available < part["quantity"]:
                                deficit = part["quantity"] - available
                                missing.append(f"{name} · не хватает {deficit} из {part['quantity']}")
                                if (key, part["ware_id"]) in routes:
                                    missing.append("Подробнее в разделе «Снабжение»")
                        if not missing:
                            missing.append("Игра не уточнила дефицит. Проверьте требования в X4.")
                        if m.get("truncated"):
                            missing.append("Список ресурсов неполный")
                    issues.append(dict(title=title, detail=" · ".join(filter(None,[d["name"],d.get("code"),reason])),
                                       note="\n".join(missing)[:480]))
            (ships if ship else stations).append(dict(key=key, kind="ships" if ship else "stations", title=d["name"],
                detail=" · ".join(filter(None, [d.get("code"),d.get("ship_class"),d.get("sector"),"Ваш корабль" if ship else "Ваша станция"])),
                note="\n".join(notes)[:900]))
        if kind == "x4.trade_offer.v1":
            price = d.get("unit_price")
            offers.append(dict(title=(d.get("ware_name") or d["ware_id"]) + f" × {d['quantity']}",
                detail=d["name"] + " · " + ("обмен" if d["exchange"] else "рынок"),
                note=("Забрать" if d["side"] == "buy" else "Передать") +
                     (" · цена неизвестна" if price is None and not d["exchange"] else
                      f" · {price} ед. X4 за шт." if price is not None else "") +
                     ("" if d["available"] else " · сейчас недоступно")))
    return dict(ships=ships, stations=stations, offers=offers, issues=issues, empire=balance,
                supply=list(routes.values()))


def overview(manager, state, cmd):
    service = manager.service
    registry = service.connections
    items = manager.bindings()
    control = next((i for i in items if i.target.stream == "control"), None)
    readable = {i.target.stream for i in items if i.permit.local}
    rights = {k:sum(i.permit.allows(k) for i in items) for k in ("collect","local","external")}
    meta = manager.directory.meta
    link = meta.get("status", {})
    def read(db):
        points, records, sources = {}, [], []
        for i in items:
            name = i.target.stream
            point = checkpoint(db, i) if name in readable else None
            if point:
                points[name] = point
            status, stale = registry.freshness(i, point)
            sources.append(dict(name=name, label=LABELS[name], rights=i.permit.public(), status=status,
                                stale=stale, revision=point.revision if point else None, gap=bool(point and point.gap)))
        session = max(points.values(), key=lambda p:p.stream_epoch, default=None)
        checks = {}
        for i in items:
            point = points.get(i.target.stream)
            if (not point or point.world() != session.world()
                    or point.stream_epoch != session.stream_epoch):
                continue
            if i.target.stream == "control":
                if point.complete:
                    checks = {row[0]:json.loads(row[1])["data"] for row in db.execute(
                        "SELECT subject,body FROM live_state WHERE source=? AND "
                        "json_extract(body,'$.data.schema_id')='x4.ship.v1' LIMIT 4", (i.id,))}
                continue
            records.extend(json.loads(row[0])["data"] for row in db.execute(
                "SELECT body FROM live_state WHERE source=? ORDER BY subject LIMIT 128", (i.id,)))
        return session, records, sources, points, checks
    session, rows, sources, points, checks = service.store.run(read)
    active = state.get("enabled") and manager.child and manager.child.poll() is None
    live = bool(active and session and session.session == meta.get("session") and
                session.stream_epoch == meta.get("epoch") and link.get("ticking") and link.get("connected") and
                time.monotonic() - manager.directory.updated <= 5 and not meta.get("failure") and
                any(not s["stale"] and points[s["name"]].stream_epoch == session.stream_epoch for s in sources))
    wanted = cmd.condition or {}
    directory = manager.directory.search(wanted.get("picker"),cmd.search,cmd.page,readable,
        session.session if live else None) if wanted.get("picker") else {}
    version = json.loads((BUNDLE/"manifest.json").read_text("utf8"))["version"]
    update = bool(state and state["version"] != version)
    hint = ""
    existing = [] if state else [folder for folder in manager.paths if any(
        (Path(folder)/f).exists() for f in ("extensions/marvin_x4","MarvinX4.dll"))]
    recoverable = existing if not manager.testing and not items else []
    if manager.deploy.tx.exists():
        hint = "Закройте X4 и восстановите прерванное обновление."
    elif state and build_id(Path(state["root"])) != BUILD:
        hint = "Сборка X4 не подтверждена. Нужна Steam 9.00 Hotfix 1. Доступны сохранения."
    elif update:
        hint = "Закройте игру и обновите мод для поиска и новых проверок приказов."
    elif not state and len(manager.paths) == 1 and build_id(Path(manager.paths[0])) != BUILD:
        hint = "Нужна Steam X4 9.00 Hotfix 1. Проверьте версию и папку игры или откройте сохранения."
    elif len(manager.paths) == 1 and existing:
        hint = ("Найден мод вне профиля. Закройте X4. Можно проверить комплект и заново связать его с Marvin."
                if recoverable else "Найден мод вне профиля. Используйте отдельную чистую установку для приёмки.")
    elif not state:
        hint = "Закройте игру перед установкой. Для приёмки используйте отдельную установку и копию сохранения."
    elif not state["enabled"]:
        hint = "Включите подключение для получения новых данных."
    elif not rights["collect"]:
        hint = "Для обновлений разрешите сбор игровых данных."
    elif not rights["local"]:
        hint = "Для обзора включите показ данных в Marvin."
    elif manager.status:
        hint = manager.status
    elif not manager.pid:
        hint = "Запустите X4, включите Marvin Gaming в расширениях и загрузите сохранение."
    elif not active or link.get("bind_error"):
        hint = "Мост не запущен. Закройте второй экземпляр Marvin, проверьте порты 48765 и 48766."
    elif link.get("rejected_connections") and not link.get("connected"):
        hint = "Не удалось подтвердить процесс X4. Проверьте выбранную установку и версию мода."
    elif not link.get("connected"):
        hint = "Нет связи с модом. Проверьте расширение и Protected UI Mode, затем перезапустите X4."
    elif not link.get("savegame_loaded"):
        hint = "Мод подключён. Загрузите сохранение."
    elif not link.get("ticking"):
        hint = "Игра не обновляет интерфейс. Вернитесь в X4 и дождитесь связи."
    elif not live:
        hint = "Нет свежего снимка. Проверьте выбор объектов или вернитесь к автоматическому выбору."
    elif link.get("paused"):
        hint = "Игра на паузе. Для приказов продолжите игру."
    elif any(s["stale"] for s in sources):
        hint = "Часть данных недоступна или устарела. Проверьте доступ и диагностику."
    elif session and not session.campaign:
        hint = "Ждём подтверждения кампании. Приказы пока недоступны."
    elif not rights["external"]:
        hint = "Для вопросов в ChatGPT разрешите передачу данных."
    elif rights["external"] < len(items):
        hint = "ChatGPT доступны только выбранные разделы."
    elif control and manager.testing and not any(control.permit.allows(k) for k in manager.allowed()):
        hint = "Просмотр доступен. Для управления разрешите нужные приказы в подключении."
    elif control and not registry.offered.get(control.id, ([],))[0] and manager.testing:
        hint = "Управление недоступно. Проверьте полноту данных и разрешения."
    available = registry.offered.get(control.id, ([],))[0] if control else []
    history = recent(service, control.source) if control and control.permit.local else []
    selected = {k:v for k,v in meta.get("selected", {}).items()
                if live and ("fleet" if k == "ships" else "stations") in readable}
    focus = state.get("focus", {})
    filters = {}
    for entry in rows:
        if entry.get("module_id") and entry["module_id"] == focus.get("module"):
            filters["module"] = entry["name"] + (f" № {entry['ordinal']}" if entry.get("ordinal") else "")
        if entry.get("ware_id") and entry["ware_id"] == focus.get("ware"):
            filters["ware"] = entry.get("ware_name") or entry["ware_id"]
    if live:
        status = "Игра на паузе" if link.get("paused") else "На связи"
    elif state and not state["enabled"]:
        status = "Отключено"
    elif state:
        status = "Ожидаем данные"
    else:
        status = "Требуется установка"
    fresh = {s["name"] for s in sources if live and not s["stale"] and s["name"] in points
             and points[s["name"]].world() == session.world() and points[s["name"]].stream_epoch == session.stream_epoch}
    if not {"control", "fleet", "stations"} <= fresh:
        checks = {}
    return dict(**compact(rows, checks, bool(checks and "economy" in fresh)), live=live, headline=status, selected=selected, filters=filters, hint=hint, rights=rights, sources=sources,
                observed=session.observed if session else None, directory=directory, history=history,
                changes=meta.get("changes", [])[-4:] if control and control.permit.local and live else [],
                versionAvailable=version, recoverable=recoverable, update=update, link=link if readable else {},
                source=control.source if control else "",
                permissions=[dict(key=k, name=EFFECTS[k][1], enabled=bool(control and control.permit.allows(k)),
                                  ready=bool(live and control and control.permit.external and k in available))
                             for k in manager.allowed()])
