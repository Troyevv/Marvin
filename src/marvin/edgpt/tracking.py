"""Projection facts consumed by later local trackers. Distances are in light years."""

import itertools
import json
import math

from .values import identifier, records, select


def observation_id(row):
    return f"edgpt/{row['generation']}/{row['position']}/{row['prefix_hash'].hex()}"


def coordinate(stop):
    pos = stop.get("StarPos")
    if (
        isinstance(pos, list)
        and len(pos) == 3
        and all(type(n) in (float, int) and abs(n) < 1e9 for n in pos)
    ):
        return pos
    return None


def length(stops):
    if not stops:
        return None
    if len(stops) == 1:
        return 0
    positions = [coordinate(s) for s in stops]
    if any(p is None for p in positions):
        return None
    return sum(math.dist(a, b) for a, b in itertools.pairwise(positions))


def invalidate_route(e, reason):
    previous = e.get("navigation", e.session, "route")
    if previous:
        e.record(
            "routes",
            {"revision_id": previous["revision_id"], "status": reason},
            previous["revision_id"],
        )
    e.remove("navigation", e.session, "route")
    e.remove("navigation", e.session, "target")


def plot(e, d):
    invalidate_route(e, "replaced" if e.action == "NavRoute" else "cleared")
    revision = observation_id(e.row)
    if e.action == "NavRouteClear":
        e.record("routes", {"revision_id": revision, "status": "cleared"}, revision)
        return
    stops = [
        select(stop, "StarSystem SystemAddress StarClass StarPos")
        for stop in records(d, "Route")
    ]
    anchored = bool(
        e.system and stops and identifier(stops[0].get("SystemAddress")) == e.system
    )
    route = {
        "revision_id": revision,
        "route_source_seq": e.seq,
        "ship_id": e.ship,
        "stops": stops,
        "status": "plotted" if anchored else "unverified_origin",
        "jump_index": 0 if anchored else None,
        "total_jumps": len(stops) - 1 if stops else None,
        "remaining_jumps": len(stops) - 1 if anchored else None,
        "destination": stops[-1] if stops else None,
        "route_length_ly": length(stops),
        "remaining_route_ly": length(stops) if anchored else None,
        "flown_ly": 0 if anchored else None,
    }
    start = coordinate(stops[0]) if anchored else None
    goal = coordinate(stops[-1]) if stops else None
    route["direct_to_destination_ly"] = (
        math.dist(start, goal) if start and goal else None
    )
    if not anchored:
        route["reason"] = "missing_route_snapshot_or_origin"
    e.put(
        "navigation", route, e.session, "route", "known" if anchored else "last_known"
    )
    e.record("routes", route, revision)


def travel(e, d, previous_system):
    route = e.get("navigation", e.session, "route")
    revision = route.get("revision_id")
    if e.action != "FSDJump":
        if route and e.system != previous_system:
            invalidate_route(e, "relocated")
        return
    jump = select(
        d,
        "StarSystem SystemAddress StarPos JumpDist FuelUsed FuelLevel BoostUsed Taxi Multicrew",
    )
    if (e.ship and e.vehicle == "Ship" and not d.get("Taxi") and not d.get("Multicrew")
            and isinstance(d.get("FuelLevel"), (int, float))):
        e.put("instruments", {"FuelLevel": d["FuelLevel"]}, key=e.ship, merge=True)
    jump.update(from_system=previous_system, ship_id=e.ship, revision_id=revision)
    e.remove("navigation", e.session, "target")
    index = route.get("jump_index")
    if revision and type(index) is int:
        stops = route["stops"]
        step = index + 1
        follows = (
            step < len(stops)
            and identifier(stops[index].get("SystemAddress")) == previous_system
            and identifier(stops[step].get("SystemAddress")) == e.system
            and e.ship == route["ship_id"]
            and not d.get("Taxi")
            and not d.get("Multicrew")
        )
        if follows:
            dist = d.get("JumpDist")
            flown = route.get("flown_ly")
            flown = (
                flown + dist
                if flown is not None and type(dist) in (int, float) and 0 <= dist < 1e9
                else None
            )
            remaining = stops[step:]
            result = {
                "jump_index": step,
                "total_jumps": len(stops) - 1,
                "remaining_jumps": len(remaining) - 1,
                "remaining_route_ly": length(remaining),
                "flown_ly": flown,
                "status": "arrived" if len(remaining) == 1 else "en_route",
            }
            a, b = coordinate(remaining[0]), coordinate(remaining[-1])
            result["direct_to_destination_ly"] = math.dist(a, b) if a and b else None
            e.put("navigation", result, e.session, "route", merge=True)
            jump.update(result)
        else:
            jump["status"] = "off_route"
            invalidate_route(e, "off_route")
    e.record("jumps", jump, revision or "")


def progress(action, mission, data):
    if action == "CargoDepot":
        delivered = data.get("ItemsDelivered")
        total = data.get("TotalItemsToDeliver")
        if type(delivered) is int and type(total) is int and 0 <= delivered <= total:
            return {
                "unit": "items",
                "required": total,
                "confirmed": delivered,
                "remaining": total - delivered,
                "basis": "CargoDepot.ItemsDelivered",
            }
    if action == "MissionAccepted" and type(data.get("KillCount")) is int:
        return {
            "unit": "kills",
            "required": data["KillCount"],
            "confirmed": None,
            "remaining": None,
            "reason": "journal_has_no_per_kill_mission_credit",
        }
    return mission.get("objective_progress")


def candidate_missions(e, d):
    victim = d.get("VictimFaction")
    if not isinstance(victim, str) or not victim:
        return []
    location = e.get("navigation", e.session, "location").get("StarSystem")
    candidates = []
    for key, raw in e.db.execute(
        """SELECT object,data FROM entities WHERE edition=? AND scope=? AND section='missions'
            AND owner='' AND json_extract(data,'$.status')='active' AND json_type(data,'$.KillCount')='integer'
            ORDER BY object""",
        e.base,
    ):
        mission = json.loads(raw)
        target = mission.get("TargetFaction")
        destination = mission.get("DestinationSystem")
        if not isinstance(target, str) or target.casefold() != victim.casefold():
            continue
        if destination and location and destination != location:
            continue
        candidates.append(
            {
                "mission_id": key,
                "basis": ["victim_faction", "system"]
                if destination and location
                else ["victim_faction"],
                "confirmed_credit": None,
            }
        )
    return candidates
