"""Private, on-demand Spansh adapter. Never persist the provider's raw response."""
import asyncio
import json
import math
import time
from collections import OrderedDict
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

from . import atlas, shipyard
from .tracking import coordinate
from .module_search import ModuleOffer, journal_offer
from .stations import PORTS, SERVICES, Station, number, service_codes, text, trader_type, uid

API = "https://spansh.co.uk/api/"
URL = API + "stations/search"
MAX_BYTES = 6 * 1024 * 1024
SAMPLE = 12
TYPES = {v: k for k, v in PORTS.items()}


class Unavailable(Exception):
    def __init__(self, reason, delay=0):
        super().__init__(reason)
        self.reason, self.delay = reason, delay


def payload(page, query):
    filters = {"type": {"value": list(TYPES)}}
    if query.ship:
        code = shipyard.symbol(query.ship)
        name = shipyard.SHIPS[code][0]
        if code in {"python_nx","panthermkii","krait_mkii","cobramkiii","cobramkiv","cobramkv","viper","viper_mkiv"}:
            name = name.replace(" Mk ", " Mk")
        filters["ships"] = [{"name":{"value":[name]}}]
    if query.module:
        item = query.module
        filters["modules"] = [{"name": {"value": [item.full_name]}, "class": {"value": [item.size]},
                               "rating": {"value": [item.rating]}}]
    if query.trader:
        filters["material_trader"] = {"value": [query.trader.title()]}
    if query.services:
        filters["services"] = [{"name": {"value": [SERVICES[k]]}} for k in sorted(set(query.services))]
    if page.required_pad == "L":
        filters["has_large_pad"] = {"value": True}
    for field, bound in (("distance", query.max_ly), ("distance_to_arrival", query.max_ls)):
        if bound is not None:
            filters[field] = ({"min": 0, "max": bound} if field == "distance" else
                              {"comparison": "<=>", "value": [0, bound]})
    # Colonisation ships can be indexed as stationary planetary outposts at 0 ls.
    if page.sort == "arrival_ls" and (query.max_ls is None or query.max_ls >= 0.001):
        filters["distance_to_arrival"] = {"comparison": "<=>", "value": [0.001, query.max_ls or 1e9]}
    order = ["distance", "distance_to_arrival"]
    if page.sort == "arrival_ls":
        order.reverse()
    return dict(reference_system=page.origin, filters=filters, size=SAMPLE, page=0,
                sort=[{key: {"direction": "asc"}} for key in order])


def matching_offer(modules, wanted):
    # Spansh can ignore a combined filter. Never join fields across offers.
    if not isinstance(modules, list):
        raise Unavailable("schema_changed", 60)
    for item in modules:
        if not isinstance(item, dict):
            raise Unavailable("schema_changed", 60)
        # Spansh also returns mercgear with names and symbols overlapping ship modules.
        if item.get("category") not in ("standard", "internal", "utility", "hardpoint"):
            continue
        if (text(item.get("name")) or "").casefold() != wanted.full_name.casefold():
            continue
        if (type(item.get("class")) is not int or item["class"] != wanted.size
                or item.get("rating") != wanted.rating):
            continue
        symbol = text(item.get("ed_symbol"))
        known = journal_offer(symbol)
        if known and not wanted.matches(known):
            continue
        return ModuleOffer(**wanted.model_dump(), ed_symbol=symbol)


def parse(body, origin, address, require_trader=False, module=None, ship=None):
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise Unavailable("schema_changed", 60) from None
    ref = data["reference"]
    if not text(ref["name"]) or ref["name"].casefold() != origin.casefold() or not uid(ref["id64"]):
        raise Unavailable("unknown_origin")
    if address and uid(ref["id64"]) != address:
        raise Unavailable("ambiguous_origin")
    results, count = data["results"], data["count"]
    if (not isinstance(results, list) or len(results) > SAMPLE or type(count) is not int
            or count < len(results) or (count and not results)):
        raise Unavailable("schema_changed")
    now = datetime.now(UTC).isoformat()
    rows = {}
    for r in results:
        kind = text(r["type"])
        if kind not in TYPES or r.get("name") in ("System Colonisation Ship", "Stronghold Carrier"):
            continue
        offer = matching_offer(r.get("modules"), module) if module else None
        if module and not offer:
            continue
        sold = None
        if ship:
            if r.get("has_shipyard") is False or r.get("is_closed") is True:
                continue
            if not isinstance(r.get("ships"), list):
                raise Unavailable("schema_changed", 60)
            for entry in r["ships"]:
                if isinstance(entry, dict) and text(entry.get("name")):
                    sold = shipyard.offer(ship, entry.get("symbol"), entry["name"])
                    if sold:
                        break
            if not sold:
                continue
        market, system = uid(r["market_id"]), uid(r["system_id64"])
        name, system_name = text(r["name"]), text(r["system_name"])
        if not all((market, system, name, system_name)) or number(r.get("distance")) is None:
            raise Unavailable("schema_changed")
        if not isinstance(r.get("services"), list):
            raise Unavailable("schema_changed")
        pads = {}
        for size in ("large", "medium", "small"):
            value = r.get(size + "_pads")
            if type(value) is int and 0 <= value <= 1000:
                pads[size[0].upper()] = value
        stamp = text(r.get("updated_at"))
        trader = trader_type(r.get("material_trader"))
        if require_trader and not trader:
            raise Unavailable("schema_changed", 60)
        rows[market] = Station(market_id=market, system_address=system, name=name, system=system_name,
            port_type=TYPES[kind], services=service_codes(r["services"]), trader=trader, pads=pads,
            distance_ly=number(r["distance"]), arrival_ls=number(r.get("distance_to_arrival")),
            matched_ship=sold, shipyard_updated_at=text(r.get("shipyard_updated_at")) if sold else None,
            matched_module=offer, outfitting_updated_at=text(r.get("outfitting_updated_at")) if offer else None,
            source="Spansh", source_time=stamp, trader_time=stamp if trader else None, fetched_at=now)
    if results and not rows and not module and not ship:
        raise Unavailable("schema_changed")
    return list(rows.values()), count > len(rows)


def retry_after(value):
    try:
        if value and value.isascii() and value.isdecimal():
            return max(1, int(value)) if len(value) <= 10 else 2**31 - 1
        when = parsedate_to_datetime(value)
        return max(1, math.ceil((when - datetime.now(UTC)).total_seconds()))
    except (TypeError, ValueError, OverflowError, AttributeError):
        return 60


class Spansh:
    TTL = 300
    MAX_AGE = 3600
    CAPACITY = 16

    def __init__(self, transport=None):
        self.transport = transport
        self.lock = asyncio.Lock()
        self.cache = OrderedDict()
        self.blocked_until = self.next_call = 0
        self.failure = "rate_limited"

    async def fetch(self, endpoint, request, check, decode):
        method = "GET" if request is None else "POST"
        try:
            async with asyncio.timeout(7):
                async with httpx.AsyncClient(transport=self.transport, timeout=5, follow_redirects=False,
                        headers={"User-Agent": "Marvin-EDGPT/0.1 (personal lookup; github.com/Troyevv/Marvin)"}) as client:
                    check()
                    async with client.stream(method, endpoint, json=request) as reply:
                        if reply.status_code == 429 or reply.status_code >= 500:
                            reason = "rate_limited" if reply.status_code == 429 else "server_error"
                            raise Unavailable(reason, retry_after(reply.headers.get("retry-after")))
                        if reply.status_code != 200:
                            raise Unavailable("provider_rejected", 60)
                        body = bytearray()
                        async for chunk in reply.aiter_bytes(65536):
                            check()
                            if len(body) + len(chunk) > MAX_BYTES:
                                raise Unavailable("response_too_large", 60)
                            body.extend(chunk)
                try:
                    return await asyncio.to_thread(decode, body)
                except (KeyError, TypeError, AttributeError, ValueError, IndexError, OverflowError, RecursionError):
                    raise Unavailable("schema_changed", 60) from None
        except (httpx.TimeoutException, TimeoutError):
            raise Unavailable("timeout", 15) from None
        except httpx.HTTPError:
            raise Unavailable("offline", 15) from None

    async def search(self, key, request, address, check, before_send=None, module=None, ship=None):
        def decode(body):
            return parse(body, request["reference_system"], address, "material_trader" in request["filters"], module, ship)

        return await self.cached(key, URL, request, check, before_send, decode)

    async def atlas(self, scope, kind, value, check, before_send):
        request = None
        if kind == "names":
            endpoint = httpx.URL(API + "search/systems", params={"q":value})
        elif kind == "system":
            endpoint = API + "system/" + value
        else:
            endpoint = API + "bodies/search"
            request = dict(filters={"system_id64":{"value":[int(value)]}}, page=0, size=256,
                           sort=[{"distance_to_arrival":{"direction":"asc"}}])

        def decode(body):
            return decode_atlas(kind, value, json.loads(body)), datetime.now(UTC).isoformat()

        return await self.cached((scope, kind, value), endpoint, request, check, before_send, decode)

    async def cached(self, key, endpoint, request, check, before_send, decode):
        # One in flight. Equal requests reuse its normalized answer, including an empty result.
        try:
            await asyncio.wait_for(self.lock.acquire(), timeout=2)
        except TimeoutError:
            raise Unavailable("busy", 2) from None
        try:
            check()
            now = time.monotonic()
            for old in list(self.cache):
                if now - self.cache[old][0] >= self.MAX_AGE:
                    del self.cache[old]
            hit = self.cache.get(key)
            if hit and now - hit[0] < self.TTL:
                self.cache.move_to_end(key)
                return *hit[1], True, None
            try:
                if self.blocked_until > now:
                    raise Unavailable(self.failure, math.ceil(self.blocked_until - now))
                if self.next_call > now:
                    await asyncio.sleep(self.next_call - now)
                if before_send:
                    await before_send()
                check()
                self.next_call = time.monotonic() + 1
                result = await self.fetch(endpoint, request, check, decode)
                check()
                self.cache[key] = time.monotonic(), result
                if len(self.cache) > self.CAPACITY:
                    self.cache.popitem(last=False)
                return *result, False, None
            except Unavailable as error:
                if error.delay:
                    self.failure = error.reason
                    self.blocked_until = time.monotonic() + error.delay
                if hit and time.monotonic() - hit[0] < self.MAX_AGE:
                    return *hit[1], True, error
                raise
        finally:
            self.lock.release()


def system_card(row):
    name, address = text(row["name"]), uid(row["id64"])
    if not name or not address:
        raise Unavailable("schema_changed")
    def count(field):
        v = row.get(field)
        return v if type(v) is int and 0 <= v < 2**53 else None
    return atlas.SystemCard(name=name, system_address=address, source="Spansh", source_time=text(row.get("updated_at")),
        coordinates_ly=coordinate({"StarPos":[row.get(k) for k in "xyz"]}), region=text(row.get("region")),
        needs_permit=atlas.truth(row.get("needs_permit")), population=count("population"), expected_bodies=count("body_count"))


def decode_atlas(kind, value, data):
    if kind == "system":
        row = data["record"]
        card = system_card(row)
        if card.system_address != value:
            raise Unavailable("ambiguous_origin")
        ports = {}
        for entry in row.get("stations", []):
            port_type = TYPES.get(entry.get("type"))
            key, name = uid(entry.get("market_id")), text(entry.get("name"))
            if key and name and port_type and name not in ("System Colonisation Ship", "Stronghold Carrier"):
                ports[key] = atlas.AtlasPort(name=name, market_id=key, port_type=port_type, source="Spansh",
                    source_time=text(entry.get("updated_at")), arrival_ls=number(entry.get("distance_to_arrival")))
        return card, ports
    rows, count = data["results"], data["count"]
    if not isinstance(rows, list) or len(rows)>256 or type(count) is not int or count<len(rows):
        raise Unavailable("schema_changed")
    if kind == "names":
        return [system_card(r) for r in rows[:20]], count > min(20, len(rows))
    ids = {}
    for r in rows:
        bid, ext = atlas.body_id(r["body_id"]), uid(r["id64"])
        if (uid(r["system_id64"]) != value or not ext or bid is None or not text(r["name"])
                or ext in ids or bid in ids.values()):
            raise Unavailable("schema_changed")
        ids[ext] = bid
    bodies = {}
    for r in rows:
        ext = uid(r["id64"])
        chain = r.get("parents") or []
        parent = chain[0] if chain else {}
        parent_id = ids.get(uid(parent.get("id64"))) if parent.get("type") in ("Planet","Star") else None
        category = "unknown"
        if r["type"] == "Star":
            category = "star"
        elif r["type"] == "Planet":
            category = "moon" if parent.get("type") == "Planet" else "planet"
        bodies[ids[ext]] = atlas.Body(body_id=ids[ext], external_id=ext, name=text(r["name"]), kind=category,
            source="Spansh", source_time=text(r.get("updated_at")), parent_id=parent_id,
            subtype=text(r.get("subtype")), arrival_ls=number(r.get("distance_to_arrival")),
            temperature_k=number(r.get("surface_temperature")), gravity_g=number(r.get("gravity")),
            atmosphere=text(r.get("atmosphere")), landable=atlas.truth(r.get("is_landable")),
            composition_pct=atlas.shares(r.get("atmosphere_composition"), "name", "share"),
            materials_pct=atlas.shares(r.get("materials"), "name", "share"),
            limitations=["unresolved_parent"] if chain and parent_id is None else [])
    return bodies, count
