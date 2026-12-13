"""Read-only, scope-bound facts for the Command and MCP system atlas."""
import json
from datetime import UTC, datetime
from typing import Literal

from pydantic import Field

from marvin.core.config import Model
from .stations import PORTS, age, number, text, uid
from .tracking import coordinate

Source = Literal["Journal", "Spansh"]


class SystemCard(Model):
    name: str
    system_address: str
    source: Source
    source_time: str | None = None
    coordinates_ly: list[float] | None = None
    region: str | None = None
    population: int | None = None
    needs_permit: bool | None = None
    expected_bodies: int | None = None


class AtlasPort(Model):
    market_id: str
    name: str
    port_type: str
    arrival_ls: float | None
    source: Source
    source_time: str | None


class Body(Model):
    body_id: str
    external_id: str | None = None
    name: str
    kind: Literal["star", "planet", "moon", "unknown"]
    subtype: str | None = None
    parent_id: str | None = None
    source: Source
    source_time: str | None
    arrival_ls: float | None = None
    temperature_k: float | None = None
    gravity_g: float | None = None
    landable: bool | None = None
    atmosphere: str | None = None
    composition_pct: dict[str, float] = Field(default_factory=dict, description="Atmospheric constituents by percentage.")
    materials_pct: dict[str, float] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)


class AtlasPage(Model):
    kind: Literal["system"] = "system"
    system: SystemCard | None = None
    candidates: list[SystemCard] = Field(default_factory=list)
    items: list[Body] = Field(default_factory=list)
    ports: list[AtlasPort] = Field(default_factory=list)
    origin: str | None = None
    origin_mode: str
    ship: str | None = None
    ship_pad: str | None = None
    total: int = 0
    known_bodies: int = 0
    next_cursor: str | None = None
    source: Literal["Journal", "Spansh", "Journal+Spansh"] = "Journal"
    provider: str = "disabled"
    cached: bool = False
    fetched_at: str | None = None
    retry_after_s: int | None = None
    revision: str = ""
    limitations: list[str] = Field(default_factory=list)


def body_id(value):
    if type(value) in (int, str):
        raw = str(value)
        if raw.isascii() and raw.isdecimal() and len(raw) <= 10:
            return str(int(raw))


def shares(values, name, amount):
    if not isinstance(values, list):
        return {}
    result = {}
    for row in values:
        if isinstance(row, dict) and (label := text(row.get(name))) and len(label) <= 48:
            value = number(row.get(amount))
            if value is not None and value <= 100 and len(result) < 48:
                result[label] = value
    return result


def truth(value):
    return value if type(value) is bool else None


def local_body(data, stamp):
    bid, name = body_id(data.get("BodyID")), text(data.get("BodyName"))
    if bid is None or not name or not (data.get("StarType") or data.get("PlanetClass")):
        return None
    chain = data.get("Parents")
    parent = chain[0] if isinstance(chain, list) and chain and isinstance(chain[0], dict) else {}
    gravity = number(data.get("SurfaceGravity"))
    return Body(body_id=bid, name=name, source="Journal", source_time=stamp,
                kind="star" if data.get("StarType") else "moon" if "Planet" in parent else "planet",
                parent_id=body_id(parent.get("Star", parent.get("Planet"))),
                subtype=text(data.get("StarType") or data.get("PlanetClass")),
                arrival_ls=number(data.get("DistanceFromArrivalLS")), landable=truth(data.get("Landable")),
                gravity_g=None if gravity is None else gravity/9.80665,
                temperature_k=number(data.get("SurfaceTemperature")), atmosphere=text(data.get("Atmosphere")),
                composition_pct=shares(data.get("AtmosphereComposition"), "Name", "Percent"),
                materials_pct=shares(data.get("Materials"), "Name", "Percent"))


def local_systems(db, base, query, address):
    if not base[1]:
        return []
    matches = {}
    # Exact addresses use history_object. Names use the existing raw Journal dimension
    # to prune rows before decoding. SQLite lower() only folds ASCII.
    clause, param = ("h.object=?", address) if address else (
        "(d.system IS NULL OR length(CAST(d.system AS BLOB))!=length(d.system) OR instr(lower(d.system),?))",
        (query or "").casefold())
    for row in db.execute(f"""SELECT h.details,o.source_time FROM game_history h
            LEFT JOIN legacy_dimensions d ON d.seq=h.seq
            JOIN observations o ON o.seq=h.seq WHERE h.edition=? AND h.scope=? AND h.section='visits'
            AND {clause} AND h.action IN ('Location','FSDJump','CarrierJump','Docked')
            ORDER BY h.ordering DESC""", (*base,param)):
        data = json.loads(row["details"])
        key, name = uid(data.get("SystemAddress")), text(data.get("StarSystem"))
        if (not key or not name or key in matches or (address and key != address)
                or (address and query and query.casefold() != name.casefold())
                or (query and query.casefold() not in name.casefold())):
            continue
        pos = coordinate(data)
        matches[key] = SystemCard(name=name, system_address=key, source="Journal",
                                  source_time=row["source_time"], coordinates_ly=list(pos) if pos else None)
        if address:
            break
    return sorted(matches.values(), key=lambda x: (x.name.casefold() != (query or "").casefold(), x.name))


def local_facts(db, base, system):
    bodies, ports = {}, {}
    if not base[1]:
        return bodies, ports
    for row in db.execute("""SELECT o.raw,o.source_time FROM entities e JOIN observations o ON o.seq=e.seq
            WHERE e.edition=? AND e.scope=? AND e.section='surveys' AND e.owner=? AND e.object LIKE '%/Scan'""",
            (*base, system.system_address)):
        data = json.loads(row["raw"])
        if "SystemAddress" in data and uid(data["SystemAddress"]) != system.system_address:
            continue
        if body := local_body(data, row["source_time"]):
            bodies[body.body_id] = body
    for row in db.execute("""SELECT e.data,o.raw,o.source_time FROM entities e JOIN observations o ON o.seq=e.seq
            WHERE e.edition=? AND e.scope=? AND e.section='stations'
            AND e.seq IN (SELECT seq FROM game_history WHERE edition=? AND scope=?
                          AND section='visits' AND object=?)""", (*base,*base,system.system_address)):
        data = json.loads(row["data"])
        if uid(data.get("SystemAddress")) != system.system_address:
            continue
        key, name, kind = uid(data.get("MarketID")), text(data.get("StationName")), data.get("StationType")
        if key and name and kind in PORTS and name not in ("System Colonisation Ship", "Stronghold Carrier"):
            ports[key] = AtlasPort(name=name, port_type=kind, market_id=key, source="Journal",
                source_time=row["source_time"], arrival_ls=number(json.loads(row["raw"]).get("DistFromStarLS")))
    return bodies, ports


def assemble(page, query, local, external):
    bodies, ports = local
    remote, remote_ports = external
    sources = {page.system.source}
    now = datetime.now(UTC)
    def newer(record, current):
        if current is None:
            return True
        a, b = age(record.source_time, now), age(current.source_time, now)
        return a is not None and (b is None or a < b)

    for key, body in remote.items():
        if key in bodies and bodies[key].name.casefold() != body.name.casefold():
            page.limitations.append("body_identity_conflict")
            continue
        if newer(body,bodies.get(key)):
            bodies[key] = body
    for key, port in remote_ports.items():
        if newer(port,ports.get(key)):
            ports[key] = port
    page.known_bodies = len(bodies)
    if page.system.expected_bodies != len(bodies):
        page.limitations.append("partial_body_coverage")
    if len(ports) > 64:
        page.limitations.append("limited_ports")
    page.ports = sorted(ports.values(), key=lambda p: (p.arrival_ls is None, p.arrival_ls, p.name))[:64]
    sources.update(port.source for port in page.ports)
    sources.update(body.source for body in bodies.values())
    page.source = "Journal+Spansh" if len(sources)>1 else page.system.source
    selected = []
    for key, body in bodies.items():
        if (query.body_type and body.kind != query.body_type or query.body_id and key != query.body_id
                or query.body_name and query.body_name.casefold() not in body.name.casefold()):
            continue
        parent = body.parent_id
        seen = {key}
        while parent is not None and parent in bodies and parent not in seen:
            seen.add(parent)
            parent = bodies[parent].parent_id
        if parent is not None:
            body = body.model_copy(update={"parent_id":None, "limitations":["unresolved_parent"]})
        selected.append(body)
    if not selected:
        page.limitations.append("no_matching_bodies")
    page.limitations = list(dict.fromkeys(page.limitations + ["missing_fields_unknown", "station_access_unverified", "stationary_ports_only"]))
    return sorted(selected, key=lambda b:int(b.body_id))
