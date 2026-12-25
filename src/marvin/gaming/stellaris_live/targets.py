"""Resolve indirect Yidhar selectors to the object the owner is about to approve.

Read only the affected slot(s). Dates, balances, research progress and other
unrelated state must not participate in the immutable Operations precondition.
"""

from marvin.core.operations import canonical, sha


def require(condition):
    if not condition:
        raise ValueError("stale_target")


def one(rows, field, value):
    matches = [row for row in rows if row[field] == value]
    require(len(matches) == 1)
    return matches[0]


def identity(pipe, method, p, status):
    if method in ("cancel_research", "select_research"):
        area = p["area"]
        if isinstance(area, int):
            area = ("physics", "society", "engineering")[area]
        department = pipe.call("get_research_state")[area]
        active = department["current"]
        key = active["key"] if active["is_researching"] else None
        require(bool(key) or active["is_researching"] is False and method == "select_research")
        if method == "select_research":
            one(department["candidates"], "key", p["tech_key"])
        return {"Исследование": key or "свободно"}
    if method == "open_notification":
        row = one(pipe.call("get_notifications"), "index", p["index"])
        require(row["can_click"] and (row["title_key"] or row["param"]))
        return [row["type"], row["title_key"], row["param"]]
    if method == "open_alert":
        row = one(pipe.call("get_alerts"), "alert_id", p["alert_id"])
        return [row["type"], row["title"], row["description"], row["tooltip"]]
    if method == "resolve_event":
        pending = one(status["pending_events"], "window_id", p["window_id"])
        event = one(pipe.call("get_active_events"), "window_id", p["window_id"])
        option = one(event["options"], "index", p["option_index"])
        require(option["is_valid"])
        key = event.get("event_key") or pending.get("event_key")
        require(key or event["title"] or event["description"])
        return [pending["kind"], key, event["title"], option["text"], event["description"], option.get("effects")]
    if method in ("launch_council_agenda", "set_council_agenda"):
        agenda = pipe.call("get_government")["agenda"]["key"]
        require(agenda or method == "set_council_agenda")
        return {"Повестка": agenda or "свободно"}
    if method == "set_monthly_trade" and p.get("cancel"):
        order = one(pipe.call("get_market")["monthly_trades"], "order_id", p["order_id"])
        return [order[k] for k in ("resource", "action", "amount", "max_unit_price")]
    if method == "cancel_terraforming" or method == "start_terraforming" and p.get("link_index", -1) >= 0:
        data = pipe.call("get_terraforming_options", planet_id=p["planet_id"])
        if method == "cancel_terraforming":
            require(data["is_terraforming"])
            target = data["current_process"]
        else:
            target = one(data["options"], "link_index", p["link_index"])
            # The DLL matches either selector, whichever comes first.
            p.pop("target_class", None)
        require(target["target_planet_class"])
        return [data["current_planet_class"], target["target_planet_class"]]
    if method == "set_district_zone":
        data = pipe.call("get_available_district_zones", planet_id=p["planet_id"])
        district = one(data["districts"], "district_id", p["district_id"])
        slot = one(district["slots"], "slot", p["slot"])
        return [district["district_type"], slot.get("zone_id"), slot["zone"]]
    if method == "build_building" and p.get("slot_index", -1) < 0:
        zones = pipe.call("get_buildable_buildings", planet_id=p["planet_id"], building_key=p["building_key"])
        zone = next(z for z in zones["zones"] if z["can_build"])
        p["slot_index"] = zone["zone_id"]
        return [zone["zone"], zone["zone_id"]]
    if method == "clear_blocker" and not p.get("deposit_id"):
        rows = pipe.call("get_clearable_blockers", planet_id=p["planet_id"])["blockers"]
        blocker = next(b for b in rows if b["key"] == p["deposit_key"])
        p["deposit_id"] = blocker["deposit_id"]
        return {"Препятствие": p["deposit_id"]}
    if method == "embark_all_armies":
        rows = pipe.call("get_planet_armies", planet_id=p["planet_id"])["stationed_armies"]
        armies = sorted(a["army_id"] for a in rows if not a["is_defense"])
        require(armies)
        return {"Армии": armies}
    if method == "upgrade_building":
        data = pipe.call("get_planet_details", planet_id=p["planet_id"])
        buildings = [b for district in data["districts"] for zone in district["zones"] for b in zone["buildings"]]
        return one(buildings, "id", p["building_id"])["key"]
    if method == "collect_data" and "project_id" not in p:
        projects = pipe.call("get_system", system_id=p["system_id"])["special_projects"]
        require(projects)
        return sorted((r["id"], r["kind"]) for r in projects)
    if method == "research_anomalies":
        system = pipe.call("get_system", system_id=p["system_id"])
        require(system["intel"] > 0)
        anomalies = sorted((r["id"], r["anomaly"]["key"]) for r in system["planets"] if "anomaly" in r)
        require(anomalies)
        return anomalies
    if method == "cancel_fleet_orders":
        rows = pipe.call("get_military_fleets")["fleets"]
        if not set(p["fleet_ids"]).issubset({f["fleet_id"] for f in rows}):
            civilian = pipe.call("get_civilian_fleets")
            rows = rows + [f for k in ("science_ships", "construction_ships", "colony_ships", "transport_fleets")
                           for f in civilian[k]]
        return [(fid, one(rows, "fleet_id", fid)["status"]) for fid in p["fleet_ids"]]
    if method in ("upgrade_fleet", "reinforce_fleet"):
        fleets = pipe.call("get_fleets", fleet_id=p["fleet_id"])["fleets"]
        fleet = one(fleets, "fleet_id", p["fleet_id"])
        # New template or new design IDs change what is ordered. Ship movement and power do not.
        plans = sorted((d["design_id"], d["target_quota"]) for d in fleet["designs"])
        return [fleet["template_id"], plans]
    if method == "build_ship":
        yard = pipe.call("get_buildable_ships", **{k:v for k,v in p.items() if k != "count"})
        design = one(yard["buildable"], "design_id", p["design_id"])
        p["starbase_id"] = yard["starbase_id"]
        return [yard["starbase_id"], yard["queue_id"], design["name"], design["ship_size"]]
    if method in ("update_ship_design", "delete_ship_design"):
        designs = pipe.call("get_ship_designs", design_id=p["design_id"])["designs"]
        return one(designs, "design_id", p["design_id"])
    if method in ("modify_species_template", "delete_species_template", "apply_species_template"):
        species = p.get("template_species_id", p.get("species_id"))
        data = pipe.call("get_species_modification_info", species_id=species)
        require(data["species_id"] == species)
        colonies = None
        if method == "apply_species_template" and not p.get("colony_ids"):
            colonies = sorted(c["colony_id"] for sector in pipe.call("get_sectors")["sectors"]
                              for c in sector["colonies"])
            require(colonies)
        return [data["key"], data["base_species_id"], sorted(t["key"] for t in data["current_traits"]), colonies]
    if method == "assign_leader" and p["slot"] == "council":
        seat = one(pipe.call("get_government")["council_seats"], "position_id", p["target_id"])
        return [seat["position_key"], seat["leader"] and seat["leader"]["id"]]
    if method in ("new_game", "delete_empire_design"):
        key = p.get("empire", p.get("key"))
        design = None if method == "new_game" and key == "random" else pipe.call("get_empire_design", key=key)
        require(design is None or design["key"] == key)
        return [design, pipe.call("get_galaxy_settings")["settings"] if method == "new_game" else None]
    if method == "finish_load":
        return {"Загрузка ожидает завершения": bool(status.get("quick_start_pending"))}
    # Explicit game handles/keys or session-wide commands such as pause and speed.
    return None


def label(value):
    if isinstance(value, dict):
        return " · ".join(f"{key} — {label(v)}" for key, v in value.items() if v is not None)
    if isinstance(value, (tuple, list)):
        return " · ".join(label(v) for v in value if v is not None and v != "")
    if isinstance(value, bool):
        return "да" if value else "нет"
    return str(value)


def resolve(pipe, status, session, intent, step):
    params = step.arguments.params.copy()
    try:
        target = identity(pipe, step.subject, params, status)
    except (KeyError, IndexError, TypeError, AttributeError, StopIteration):
        raise ValueError("stale_target") from None
    proof = sha(canonical([session, intent.arguments_json, target]))
    summary = label(target)[:512] if target is not None else ""
    return proof, summary, params
