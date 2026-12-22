"""Restrict native lookups to the player's perspective before pagination or disclosure."""


def visible(condition):
    if not condition:
        raise ValueError("source_unavailable")


def known(pipe):
    return {entry["country_id"] for entry in pipe.call("get_contacts", mode="empires").get("empires", [])
            if entry.get("has_communications") is True}


def system_visible(pipe, key):
    rows = pipe.call("get_galaxy_map", center_system_id=key, jumps=0).get("rows", [])
    return any(row[0] == key and row[5] > 0 for row in rows)


def inspect(pipe, method, params, player, status):
    if "leader_id" in params:
        leaders = pipe.call("get_leaders").get("hired_leaders", [])
        visible(any(leader["id"] == params["leader_id"] for leader in leaders))
    if "fleet_id" in params and method != "get_fleets":
        military = pipe.call("get_military_fleets").get("fleets", [])
        if not any(f["fleet_id"] == params["fleet_id"] for f in military):
            civilian = pipe.call("get_civilian_fleets")
            visible(any(f["fleet_id"] == params["fleet_id"]
                        for group in ("science_ships", "construction_ships", "colony_ships", "transport_fleets")
                        for f in civilian.get(group, [])))
    if "planet_id" in params:
        sectors = pipe.call("get_sectors").get("sectors", [])
        visible(any(c.get("planet_id") == params["planet_id"] for s in sectors for c in s["colonies"]))
    if "species_id" in params:
        species = pipe.call("get_species", mode="empire").get("species", [])
        visible(any(s["species_id"] == params["species_id"] for s in species))
    if "country_id" in params:
        visible(params["country_id"] in known(pipe))
    for field in ("system_id", "center_system_id", "from_system_id", "to_system_id"):
        if field in params:
            visible(system_visible(pipe, params[field]))
    data = status if method == "get_status" else pipe.call(method, **params)
    if isinstance(data, list):
        return data
    visible("error" not in data and data.get("success") is not False)
    for field in ("user_design_file", "user_dir", "user_file", "game_dir", "design_file", "total_species_in_galaxy"):
        data.pop(field, None)
    if method == "get_screen":
        return {key: data.get(key) for key in ("screen", "quick_start_pending")}
    if method == "get_status":
        data.get("species", {}).pop("total_species_in_galaxy", None)
    if method == "get_contacts":
        data.pop("first_contacts", None)
    if method in ("get_galaxy_overview", "get_galaxy_map", "get_system", "get_megastructure", "find_path", "find_systems"):
        contacts = known(pipe) | {player}
        if method == "get_galaxy_overview":
            return {k: data[k] for k in ("player", "surveyed_systems", "unresearched_anomalies") if k in data} | {
                "known_empires": [e for e in data["known_empires"] if e["country_id"] in contacts]}
        if method == "get_galaxy_map":
            data["rows"] = [r for r in data["rows"] if r[5] > 0]
            ids = {r[0] for r in data["rows"]}
            for row in data["rows"]:
                if row[4] not in contacts:
                    row[4] = None
            data["hyperlanes"] = [lane for lane in data["hyperlanes"] if lane[0] in ids and lane[1] in ids]
            data["owners"] = {k: v for k, v in data["owners"].items() if int(k) in contacts}
        if method == "get_system":
            visible(data["intel"] > 0)
            neighbours = pipe.call("get_galaxy_map", center_system_id=data["id"], jumps=1)["rows"]
            ids = {r[0] for r in neighbours if r[5] > 0}
            data["hyperlanes"] = [lane for lane in data["hyperlanes"] if lane["to"] in ids]
            data["fleets"] = [f for f in data["fleets"] if f.get("own")]
            data.pop("unknown_planets", None)
            for entry in data.get("bypasses", []):
                entry.pop("leads_to", None)
            if data.get("owner_id") != player:
                data.pop("starbase", None)
                data.pop("debris", None)
                if data["intel"] < 2:
                    data.pop("planets", None)
        if method == "get_megastructure":
            visible(data.get("owner_id") == player)
        if method == "find_path":
            # The pathfinder also names unexplored intermediate systems.
            for hop in data.get("systems", []):
                for key in tuple(hop):
                    if key not in ("arrival_days", "via"):
                        del hop[key]
        if method == "find_systems":
            if "systems" in data:
                data["systems"] = [s for s in data["systems"] if s.get("intel", 0) > 0]
        for obj in [data, *data.get("systems", []), *data.get("planets", []), *data.get("megastructures", [])]:
            if obj.get("owner_id") not in contacts:
                for key in ("owner_id", "owner_name", "owner"):
                    obj.pop(key, None)
    return data
