"""E1 station facts shared by the local Command and the read-only MCP query."""
import json
import math
import os
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import Field, model_serializer, field_validator
from marvin.core.config import Model
from marvin.core.station_search import ModuleFilter, ShipName
from . import shipyard
from .module_search import ModuleOffer, journal_offer
from .tracking import coordinate
from .values import identifier

Trader = Literal["raw", "manufactured", "encoded"]
Pad = Literal["S", "M", "L"]
Sort = Literal["distance_ly", "arrival_ls"]
Origin = Annotated[str, Field(min_length=1, max_length=96, pattern=r"^[^\x00-\x1f]+$")]
Service = Literal["repair", "refuel", "restock", "outfitting", "shipyard", "market",
                  "material_trader", "technology_broker", "interstellar_factors", "cartographics"]
SERVICES = {
    "repair": "Repair", "refuel": "Refuel", "restock": "Restock", "outfitting": "Outfitting",
    "shipyard": "Shipyard", "market": "Market", "material_trader": "Material Trader",
    "technology_broker": "Technology Broker", "interstellar_factors": "Interstellar Factors Contact",
    "cartographics": "Universal Cartographics",
}
SERVICE_KEYS = {v.lower().replace(" ", ""): k for k, v in SERVICES.items()}
SERVICE_KEYS.update(facilitator="interstellar_factors",
                    exploration="cartographics")
PORTS = {
    "Coriolis": "Coriolis Starport", "Orbis": "Orbis Starport", "Ocellus": "Ocellus Starport",
    "Outpost": "Outpost", "AsteroidBase": "Asteroid base", "CraterOutpost": "Planetary Outpost",
    "CraterPort": "Planetary Port", "Dodec": "Dodec Starport",
}
# Journal ship symbols. Unknown hulls must not silently become small ships.
HULLS = {
    "L": "anaconda belugaliner cutter federation_corvette type9 type9_military type7 independent_trader orca panthermkii imperial_cutter",
    "M": "asp asp_scout federation_dropship federation_dropship_mkii federation_gunship ferderlance "
         "empire_trader krait_mkii krait_light mamba python python_nx type6 typex "
         "typex_2 typex_3 type8 mandalay corsair",
    "S": "adder cobra_mkiii cobra_mkiv cobra_mkv diamondback diamondbackxl eagle empire_eagle "
         "empire_courier hauler sidewinder viper viper_mkiv vulture dolphin",
}
PADS = {model: pad for pad, models in HULLS.items() for model in models.split()}


class StationFilter(Model):
    ship: ShipName | None = Field(None, description="Exact ship for sale, e.g. Python Mk II or Python_NX. Pad uses the active hull.")

    @field_validator("ship")
    @classmethod
    def known_ship(cls, value):
        if value is not None and not shipyard.symbol(value):
            raise ValueError("unknown ship model")
        return value

    module: ModuleFilter | None = None
    services: list[Service] = Field(default_factory=list, max_length=10,
                                   description="All requested services must match the same stationary port.")
    trader: Trader | None = None
    pad: Literal["auto", "S", "M", "L"] = Field("auto", description="Minimum pad. Auto uses the active hull.")
    max_ly: float | None = Field(None, ge=0, le=100000, allow_inf_nan=False, description="Straight-line light years.")
    max_ls: float | None = Field(None, ge=0, le=1e9, allow_inf_nan=False, description="Light seconds from arrival.")


class Station(Model):
    market_id: str
    system_address: str
    system: str
    name: str
    port_type: str
    services: list[Service]
    trader: Trader | None
    pads: dict[str, int]
    distance_ly: float | None
    arrival_ls: float | None
    source: Literal["Journal", "Spansh"]
    source_time: str | None
    trader_time: str | None
    matched_ship: shipyard.ShipOffer | None = None
    shipyard_updated_at: str | None = None
    matched_module: ModuleOffer | None = None
    outfitting_updated_at: str | None = None
    fetched_at: str | None = None
    freshness: Literal["recent", "stale", "unknown"] = "unknown"
    eligibility: Literal["eligible", "unverified"] = "unverified"
    reasons: list[str] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def station_fields(self, serialize):
        # E1 clients reject additional properties. Keep a null date for undated E2 offers.
        fields = serialize(self)
        if self.matched_ship is None:
            fields.pop("matched_ship", None)
            fields.pop("shipyard_updated_at", None)
        if self.matched_module is None:
            fields.pop("matched_module", None)
            fields.pop("outfitting_updated_at", None)
        return fields


class StationPage(Model):
    items: list[Station] = Field(default_factory=list)
    origin: str | None = None
    origin_mode: Literal["live", "last_known", "manual", "unknown"] = "unknown"
    origin_time: str | None = None
    ship: str | None = None
    ship_pad: Pad | None = None
    required_pad: Pad | None = None
    sort: Sort
    total: int = 0
    next_cursor: str | None = None
    source: Literal["Journal", "Spansh"] = "Journal"
    provider: str = "disabled"
    limitations: list[str] = Field(default_factory=list)
    revision: str = ""
    cached: bool = False
    retry_after_s: int | None = None


def uid(value):
    v = identifier(value)
    return str(int(v)) if v and v.isascii() and v.isdecimal() and len(v) <= 20 and 0 < int(v) < 2**64 else None


def text(value):
    if isinstance(value, str) and 0 < len(value.strip()) <= 128 and value.isprintable():
        return value.strip()


def number(v):
    return v if type(v) in (int, float) and 0 <= v <= 1e12 else None


def service_codes(values):
    found = set()
    for item in values if isinstance(values, list) else ():
        raw = item.get("name") if isinstance(item, dict) else item
        if isinstance(raw, str) and (code := SERVICE_KEYS.get(raw.lower().replace(" ", ""))):
            found.add(code)
    return sorted(found)


def trader_type(v):
    v = v.casefold() if isinstance(v, str) else None
    return v if v in ("raw", "manufactured", "encoded") else None


def age(stamp, now):
    try:
        delta = (now - datetime.fromisoformat(stamp)).total_seconds()
        if delta >= -120:
            return delta
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def select_ports(records, query, page, *, now=None, expired=False):
    now = now or datetime.now(UTC)
    ordered = []
    for row in records:
        if query.ship and (not row.matched_ship or not shipyard.offer(query.ship, row.matched_ship.ed_symbol, row.matched_ship.name)):
            continue
        if query.module and not query.module.matches(row.matched_module):
            continue
        if (query.trader and query.trader != row.trader) or not set(query.services) <= set(row.services):
            continue
        if any(limit is not None and (value is None or value > limit)
               for value, limit in ((row.distance_ly, query.max_ly), (row.arrival_ls, query.max_ls))):
            continue
        reasons = []
        if page.required_pad:
            allowed = "SML"["SML".index(page.required_pad):]
            if not any(row.pads.get(p) for p in allowed):
                if all(p in row.pads for p in allowed):
                    continue
                reasons.append("pad_unknown")
        else:
            reasons.append("ship_unknown")
        if page.ship_pad and page.required_pad and "SML".index(page.required_pad) < "SML".index(page.ship_pad):
            if not any(row.pads.get(p) for p in "SML"["SML".index(page.ship_pad):]):
                reasons.append("check_ship")
        if row.distance_ly is None:
            reasons.append("distance_unknown")
        if row.arrival_ls is None:
            reasons.append("arrival_unknown")
        stamps = [row.source_time] + ([row.trader_time] if query.trader else [])
        for active, category, stamp in ((query.ship, "shipyard", row.shipyard_updated_at),
                                        (query.module, "outfitting", row.outfitting_updated_at)):
            if not active:
                continue
            stamps.append(stamp)
            observed = age(stamp, now)
            if observed is None or observed > 7 * 86400:
                reasons.append(category + ("_unknown" if observed is None else "_stale"))
        ages = [age(t, now) for t in stamps]
        freshness = ("unknown" if None in ages else
                     "stale" if expired or max(ages) > 7 * 86400 else "recent")
        if freshness != "recent":
            reasons.append("check_date")
        ordered.append(row.model_copy(update=dict(reasons=reasons, freshness=freshness,
                       eligibility="unverified" if reasons else "eligible")))
    def sort_key(r):
        distances = [r.distance_ly, r.arrival_ls]
        if page.sort == "arrival_ls":
            distances.reverse()
        return (r.eligibility != "eligible", *(math.inf if x is None else x for x in distances), int(r.market_id))
    return sorted(ordered, key=sort_key)


def context(module, db, c, scope, origin, query, sort):
    directory = os.path.normcase(str(module.source.parent.resolve()))
    row = db.execute("""SELECT s.scope,s.id FROM sessions s JOIN observations o ON o.seq=s.last_seq
        JOIN journal_sources f ON f.id=o.source JOIN journal_order j ON j.seq=o.seq
        WHERE s.edition=? AND f.directory=? ORDER BY j.ordering DESC LIMIT 1""",
        (c["active"], directory)).fetchone()
    scope = scope or (row["scope"] if row else None)
    manual = origin.strip() if origin else None
    if origin and not manual:
        raise ValueError("invalid_argument")
    page = StationPage(sort=sort, origin=manual, origin_mode="manual" if manual else "unknown",
                       required_pad=None if query.pad == "auto" else query.pad)
    if not scope:
        page.limitations.append("no_telemetry")
        return page, (c["active"], None), None, None
    game = module.game
    session = game.scope_context(db, c, scope)
    base = (c["active"], scope)
    current = row and row["id"] == session["id"] and row["scope"] == scope
    live = bool(current and module.state == "running" and module.available is True and
                game.session_live(session, {"game_running": module.game_running}) and game.envelope(db, c)["up_to_date"])
    location = db.execute("""SELECT data,source_time FROM entities e JOIN observations o ON o.seq=e.seq
        WHERE edition=? AND scope=? AND section='navigation' AND owner=? AND object='location'""",
        (*base, session["id"])).fetchone()
    loc = json.loads(location[0]) if location else {}
    if not manual and text(loc.get("StarSystem")):
        page.origin = text(loc["StarSystem"])
        page.origin_mode = "live" if live else "last_known"
        page.origin_time = location[1]
    ship = db.execute("""SELECT data FROM entities WHERE edition=? AND scope=? AND section='ships'
        AND owner='' AND object=?""", (*base, session["ship"])).fetchone()
    if ship:
        model = json.loads(ship[0])
        page.ship = text(model.get("Ship")) or text(model.get("ShipType"))
        page.ship_pad = PADS.get((page.ship or "").casefold())
    page.required_pad = page.required_pad or page.ship_pad
    if not live:
        page.limitations.append("last_known")
    if not page.ship_pad:
        page.limitations.append("ship_unknown")
    return page, base, session, loc


def journal_ports(db, base, page, loc, module=None, ship=None):
    """Only committed, scope-bound observations, ordered by Journal, including late imports."""
    visits, trades, systems = {}, {}, {}
    if not base[1] or not page.origin:
        return []
    # Only port systems and the reference system need coordinates. Keep the
    # original ordering within each address (history_object), including late imports.
    # Manual names still need every possible match for ambiguity detection.
    targets = ""
    params = base
    if page.origin_mode != "manual":
        targets = """AND h.object IN (
            SELECT object FROM game_history WHERE edition=? AND scope=? AND section='visits'
            AND action IN ('Location','Docked','CarrierJump') AND json_type(details,'$.MarketID') IS NOT NULL
            UNION ALL SELECT ?)"""
        params = (*base,*base,uid((loc or {}).get("SystemAddress")))
    for row in db.execute(f"""SELECT h.action,h.details,o.raw,o.source_time FROM game_history h
            LEFT JOIN observations o ON o.seq=h.seq AND h.action!='FSDJump'
            WHERE h.edition=? AND h.scope=? AND h.section='visits' {targets}
            AND h.action IN ('Location','Docked','FSDJump','CarrierJump') ORDER BY h.ordering DESC""", params):
        visit = json.loads(row["details"])
        address = uid(visit.get("SystemAddress"))
        name = text(visit.get("StarSystem"))
        if not address or not name:
            continue
        if pos := coordinate(visit):
            systems.setdefault(address, (name, pos))
        market = uid(visit.get("MarketID"))
        if market and row["raw"] and market not in visits and (visit.get("Docked") or row["action"] == "Docked"):
            visits[market] = address, name, json.loads(row["raw"]), row["source_time"]
    for row in db.execute("""SELECT DISTINCT h.seq,o.raw,o.source_time,h.ordering FROM game_history h
            JOIN observations o ON o.seq=h.seq WHERE h.edition=? AND h.scope=?
            AND h.action='MaterialTrade' ORDER BY h.ordering DESC""", base):
        data = json.loads(row["raw"])
        if market := uid(data.get("MarketID")):
            trades.setdefault(market, (trader_type(data.get("TraderType")), row["source_time"]))
    matches = {key: pos for key, (name, pos) in systems.items() if name.casefold() == page.origin.casefold()}
    if page.origin_mode == "manual":
        if len(matches) != 1:
            page.limitations.append("ambiguous_origin" if matches else "unknown_origin")
            return []
        origin = next(iter(matches.values()))
    else:
        origin = coordinate(loc) or matches.get(uid(loc.get("SystemAddress")))
    offers, yards = {}, {}
    for category, wanted, found in (("Outfitting", module, offers), ("Shipyard", ship, yards)):
        if not wanted:
            continue
        for row in db.execute("""SELECT e.owner, e.data, o.source_time FROM entities e
                JOIN observations o ON o.seq=e.seq WHERE e.edition=? AND e.scope=?
                AND e.section='services' AND e.object=?""", (*base, category)):
            market = row["owner"]
            if market not in visits:
                continue
            snapshot = json.loads(row["data"])
            address, system, _, _ = visits[market]
            if (uid(snapshot.get("MarketID")) != market
                    or ("SystemAddress" in snapshot and uid(snapshot["SystemAddress"]) != address)
                    or ("StarSystem" in snapshot and snapshot["StarSystem"] != system)):
                continue
            for item in snapshot["items"]:
                if category == "Shipyard":
                    offer = shipyard.offer(ship, item.get("ShipType"))
                else:
                    offer = journal_offer(item.get("Name"))
                    if not module.matches(offer):
                        continue
                if offer:
                    found[market] = offer, row["source_time"]
                    break
    ports = []
    for market, (address, system, data, stamp) in visits.items():
        kind = text(data.get("StationType"))
        name = text(data.get("StationName"))
        if kind not in PORTS or not name or name in ("System Colonisation Ship", "Stronghold Carrier"):
            continue
        pads = data.get("LandingPads")
        pads = {k[0]: v for k,v in pads.items() if k in ("Small","Medium","Large")
                and type(v) is int and 0 <= v <= 1000} if isinstance(pads, dict) else {}
        xyz = systems.get(address)
        distance = math.dist(origin, xyz[1]) if origin and xyz else None
        offer, outfitting_time = offers.get(market, (None, None))
        sold, yard_time = yards.get(market, (None, None))
        if (module and not offer) or (ship and not sold):
            continue
        trader, trade_time = trades.get(market, (None, None))
        services = service_codes(data.get("StationServices"))
        if trader and "material_trader" not in services:
            services.append("material_trader")
        ports.append(Station(market_id=market, system_address=address, system=system, name=name,
            port_type=kind, pads=pads, trader=trader, services=services, distance_ly=distance,
            arrival_ls=number(data.get("DistFromStarLS")), source="Journal", source_time=stamp,
            matched_ship=sold, shipyard_updated_at=yard_time,
            trader_time=trade_time, matched_module=offer, outfitting_updated_at=outfitting_time))
    return ports
