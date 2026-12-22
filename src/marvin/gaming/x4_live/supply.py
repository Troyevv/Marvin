"""One planning pass over bounded X4 observations. Never reserve or dispatch."""
from collections import defaultdict

from ..protocol.x4 import SupplyCandidate, SupplyResult, Transfer, TransferArgs


def stock(rows, owner, ware):
    found = [r for r in rows if r.get("container_id") == owner and r["ware_id"] == ware]
    return found[0] if len(found) == 1 else None


def free(entity, transport):
    return max((h["free_m3"] for h in entity.get("storage", []) if h["transport"] == transport), default=0)


class Allocation:
    """Share ship slots, outgoing stock and incoming m³ across priority-ordered goals."""

    def __init__(self):
        self.used = set()
        self.outgoing = defaultdict(int)
        self.space = defaultdict(int)

    def plan(self, goal, observations, current):
        remaining = None if current is None else max(0, goal.target_stock - current)
        candidates = []
        # Prefer cargo already aboard. Preserve the user's order within each group.
        def loaded(key):
            cargo = stock(observations[key], key, goal.ware_id)
            return bool(cargo and cargo.get("reserved") is not None and cargo["quantity"] > cargo["reserved"])

        for key in sorted(goal.ship_ids, key=loaded, reverse=True):
            candidate = SupplyCandidate(ship_id=key)
            candidates.append(candidate)
            if remaining is None:
                candidate.reason = "stock"
            elif not remaining:
                candidate.reason = "covered"
            else:
                candidate.reason = self.allocate(goal, observations[key], candidate, remaining, loaded(key))
                if candidate.next_leg:
                    remaining -= candidate.next_leg.arguments.quantity
        return SupplyResult(goal=goal, current_stock=current, unallocated=remaining, candidates=candidates)

    def allocate(self, goal, rows, candidate, remaining, unloading):
        key = candidate.ship_id
        donor, destination, ware = goal.station_id, goal.destination_station_id, goal.ware_id
        if key in self.used:
            return "allocated"
        ship = next((r for r in rows if r["schema_id"] == "x4.ship.v1" and r["ship_id"] == key), None)
        sites = {r["station_id"]: r for r in rows if r["schema_id"] == "x4.station.v1" and r["owned"]}
        if (not ship or not ship["owned"] or not ship["pilot"] or ship.get("occupied") is not False
                or not {donor, destination} <= sites.keys()):
            return "unavailable"
        if ship.get("commander_id"):
            return "assigned"
        if any(r["schema_id"] == "x4.ship_order.v1" and r["ship_id"] == key for r in rows):
            return "busy"
        docks = {d["station_id"] for d in ship.get("docking", []) if d.get("possible")}
        if destination not in docks or not unloading and donor not in docks:
            return "dock"
        source, target = (key, destination) if unloading else (donor, key)
        inventory = stock(rows, source, ware)
        if not inventory or inventory.get("reserved") is None:
            return "stock"
        available = inventory["quantity"] - inventory["reserved"] - self.outgoing[source, ware]
        if not unloading:
            available -= goal.keep
        if available <= 0:
            return "stock"
        offers = [r for r in rows if r["schema_id"] == "x4.trade_offer.v1" and r["exchange"]
                  and r["ship_id"] == key and r["ware_id"] == ware
                  and r["station_id"] == (destination if unloading else donor)
                  and r["side"] == ("sell" if unloading else "buy")]
        if len(offers) != 1 or not offers[0]["available"] or not offers[0]["quantity"]:
            return "exchange"
        offer = offers[0]
        volume, transport = offer["volume_m3"], offer["transport"]
        if not volume:
            return "capacity"
        space = free(sites[destination], transport) - self.space[destination, transport]
        if not unloading:
            space = min(space, free(ship, transport))
        count = min(remaining, available, offer["quantity"], space // volume)
        if count <= 0:
            return "capacity"
        candidate.next_leg = Transfer(effect="x4_queue_transfer", subject=key, arguments=TransferArgs(
            from_id=source, to_id=target, ware_id=ware, quantity=count))
        self.used.add(key)
        self.outgoing[source, ware] += count
        self.space[destination, transport] += count * volume
        return None
