"""Gateway adapters. A local decision is bound to the exact Store mutation."""
import asyncio
import logging

from marvin.mcp.results import call_id

from marvin.mcp.probe import Key, READ, WRITE, Result, result
from ..outfitting import engineering_slot_label
from .budget import catalog, localized_module
from ..contracts import Cursor, Limit, Short
from .contracts import Change, Details, Options, PlanList, Receipt, Section, Status

WRITE_GRANT = "edgpt_engineering_plan_write"
ACTIONS = {"create":"Создать", "edit_targets":"Изменить цели", "activate":"Активировать",
           "select":"Выбрать для HUD", "pause":"Приостановить", "resume":"Возобновить",
           "cancel":"Отменить", "release_reserve":"Освободить резерв"}


def confirmation(intent):
    def targets(plan):
        if not plan:
            return "—"
        lines = []
        data = catalog()
        for target in plan["targets"]:
            slot, symbol = target["slot_id"], target["expected_module_symbol"]
            module = localized_module({"Slot":slot, "Item":symbol})
            name = module["title"]
            blueprint = data["blueprints"].get(target["blueprint_id"],{}).get("name",target["blueprint_id"])
            effect_id = target.get("experimental_effect_id")
            effect = (data["effects"].get(effect_id,{}).get("display_name",effect_id) if effect_id
                      else "Без эффекта" if "experimental_effect_id" in target else "Сохранить эффект")
            person = data["engineers"].get(target.get("engineer"),{}).get("display_name",target.get("engineer"))
            lines.append(" · ".join(filter(None,[engineering_slot_label(slot),name,module["rating"],
                                                f"{blueprint} G{target['grade']}",effect,person])))
        return "\n".join(lines)
    p, before, budget = intent["after"], intent["before"], intent["budget"]
    status = {"draft":"черновик","active":"активен","paused":"на паузе","cancelled":"отменён",
              "blocked":"заблокирован","completed":"завершён","revalidating":"повторная сверка"}[p["status"]]
    lines = [p["title"], f"Корабль {p['ship_id']} · приоритет {p['priority']} · {status}",
             f"План {p['plan_id']} · ревизия {p['revision']} · {p['catalog_version']}",
             "Прежние цели", targets(before), "После подтверждения", targets(p),
             "Фокус HUD: " + (intent["old_focus"] or "—") + " → " + (intent["focus"] or "—"),
             budget["next_action"]]
    if not budget["exact"]:
        lines.append("Частичный расчёт. Резерв учитывает только известную потребность."
                     if budget["materials"] else "Стоимость пока неизвестна.")
    for r in budget["materials"]:
        mat = r["material_id"]
        lines.append(f"{r['name']} · нужно {r['needed']} · доступно {r['available'] if r['available'] is not None else 'неизвестно'}"
                     + f" · резерв {(before or {}).get('reserve', {}).get(mat, 0)} → {p['reserve'].get(mat, 0)}")
    shown = {r["material_id"] for r in budget["materials"]}
    for mat, qty in (before or {}).get("reserve", {}).items():
        if mat not in shown and qty:
            lines.append(f"{catalog()['materials'].get(mat, {}).get('name', mat)} · резерв {qty} → {p['reserve'].get(mat, 0)}")
    return {"title": ACTIONS[intent["op"]], "details": "\n".join(lines)}


def plan_result(data):
    response = result(data, "EDGPT")
    if not data.exact or data.deficit is None:
        response.meta.completeness = "partial"
        response.meta.limitations.append("engineering_budget_partial" if not data.exact else "materials_unknown")
    return response


def register(gateway, module):
    from . import ERRORS
    gateway.errors.update(ERRORS)
    service = module.engineering

    @gateway.guarded("edgpt_game", annotations=READ)
    async def edgpt_list_engineering_plans(ship_id: Short | None = None, statuses: list[Status] | None = None,
                                           cursor: Cursor | None = None, limit: Limit = 20) -> Result[PlanList]:
        """List local plans for the current Live commander/save, highest priority first. Requires edgpt_game. Returns the current HUD focus and its revision. Follow next_cursor with identical filters. Restart on stale_cursor."""
        return result(PlanList(**await asyncio.to_thread(service.listing, ship_id, statuses, cursor, limit)), "EDGPT")

    @gateway.guarded("edgpt_game", annotations=READ)
    async def edgpt_get_engineering_options(ship_id: Short, slot_id: Short,
                                            cursor: Cursor | None = None, limit: Limit = 20) -> Result[Options]:
        """Read compatible blueprint IDs, grades, effects and candidate engineer access for an owned ship and Journal slot. Use edgpt_get_ship or edgpt_get_fleet to identify a ship. Pass the module symbol, catalog version and snapshot ID into the target. An empty list has a reason. Requires edgpt_game."""
        return result(Options(**await asyncio.to_thread(service.options, ship_id, slot_id, cursor, limit)), "EDGPT")

    @gateway.guarded("edgpt_game", annotations=READ)
    async def edgpt_get_engineering_plan(plan_id: Short, section: Section = "configuration",
                                         cursor: Cursor | None = None, limit: Limit = 20) -> Result[Details]:
        """Read a plan with configuration, material counts, progress or decision history in the current commander/save. Counts are individual units. Null stock, needed or deficit means unknown. With exact=false, numeric needed and row deficits cover known requirements only. Progress distinguishes matching blueprint and full grade quality from effect evidence. Null effect_complete means unverified. Read reasons and next_action. Repeat the same query with next_cursor. Requires edgpt_game."""
        return plan_result(Details(**await asyncio.to_thread(service.detail, plan_id, section, cursor, limit)))

    @gateway.guarded(WRITE_GRANT, annotations=WRITE.model_copy(update={"destructiveHint":True}))
    async def edgpt_change_engineering_plan(idempotency_key: Key, change: Change) -> Result[Receipt]:
        """Propose one local change to a Live engineering plan. Requires edgpt_game and edgpt_engineering_plan_write and one local decision. Create defaults to a draft. For immediate activation set activate=true. To select also set select_for_guidance=true and expected_focus_revision from list. edit_targets replaces all targets. Use expected_revision from details. Pause holds reserve, release_reserve releases a paused plan's allocation, resume rechecks it, cancel releases it. Retry identical body and key after lost response. Re-read on conflict. Denial, timeout or revoked permission leaves the plan intact. Low rank can yield an active plan with a partial reserve. Null needed means unknown. engineering_unverified requires a fresh loadout or engineer access, engineering_inventory_unknown requires Materials. Wait for engineering_rebuilding to finish. engineering_consent_unavailable means check the local Marvin panel. Never changes the game or navigation."""
        probe = gateway.probe
        epoch = probe.check(WRITE_GRANT)
        def authorize():
            probe.check("edgpt_game", epoch)
            probe.check(WRITE_GRANT, epoch)
        stage = "prepare"
        def approve(intent):
            nonlocal stage
            stage = "consent"
            payload = confirmation(intent)
            if len(payload["details"].encode()) > 12000:
                raise ValueError("edgpt_response_too_large")
            try:
                probe.window.call(WRITE_GRANT, epoch, payload)
            except ValueError as exc:
                if str(exc) == "source_unavailable":
                    raise ValueError("engineering_consent_unavailable") from exc
                raise
            stage = "commit"
        try:
            output = await asyncio.to_thread(service.change, idempotency_key, change, authorize, approve)
            stage = "receipt"
            authorize()
            return plan_result(Receipt(**output))
        except Exception as exc:
            code = str(exc) if isinstance(exc, ValueError) and str(exc) in gateway.errors else type(exc).__name__
            logging.getLogger(__name__).warning("Engineering request=%s op=%s stage=%s error=%s",
                                                call_id.get(), change.op, stage, code)
            raise
