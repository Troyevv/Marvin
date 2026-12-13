"""Private, on-demand Spansh adapter. Never persist the provider's raw response."""
import asyncio
import json
import math
import time
from collections import OrderedDict
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

from .module_search import ModuleOffer, journal_offer
from .stations import PORTS, SERVICES, Station, number, service_codes, text, trader_type, uid

URL = "https://spansh.co.uk/api/stations/search"
MAX_BYTES = 6 * 1024 * 1024
SAMPLE = 12
TYPES = {v: k for k, v in PORTS.items()}


class Unavailable(Exception):
    def __init__(self, reason, delay=0):
        super().__init__(reason)
        self.reason, self.delay = reason, delay


def payload(page, query):
    filters = {"type": {"value": list(TYPES)}}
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


def parse(body, origin, address, require_trader=False, module=None):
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
            matched_module=offer, outfitting_updated_at=text(r.get("outfitting_updated_at")) if offer else None,
            source="Spansh", source_time=stamp, trader_time=stamp if trader else None, fetched_at=now)
    if results and not rows and not module:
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

    async def fetch(self, request, address, check, module=None):
        try:
            async with asyncio.timeout(7):
                async with httpx.AsyncClient(transport=self.transport, timeout=5, follow_redirects=False,
                        headers={"User-Agent": "Marvin-EDGPT/0.1 (personal lookup; github.com/Troyevv/Marvin)"}) as client:
                    check()
                    async with client.stream("POST", URL, json=request) as reply:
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
                return await asyncio.to_thread(parse, body, request["reference_system"], address,
                                               "material_trader" in request["filters"], module)
        except (httpx.TimeoutException, TimeoutError):
            raise Unavailable("timeout", 15) from None
        except httpx.HTTPError:
            raise Unavailable("offline", 15) from None
        except (KeyError, TypeError, AttributeError, UnicodeError, json.JSONDecodeError, RecursionError):
            raise Unavailable("schema_changed", 60) from None

    async def search(self, key, request, address, check, before_send=None, module=None):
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
                result = await self.fetch(request, address, check, module)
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
